"""What a handler arms and installs through a routine it shares.

Handlers that arm the next interrupt through one setter subroutine (`setirq: STA $FFFE /
STX $FFFF / STY $D012 / RTS`) share its stores: joined over every caller, each handler would
arm every line and install every handler. The oracle keeps the setter's entry state per calling
context (`oracle_calls`); a context whose call sites all lie in one handler's code is that
handler's. The setter is walked again from each such context with the oracle's own step
(`finish.call_walk`), and the line each raster store arms and the word each pair of vector
stores leaves are that handler's alone. A routine no other code calls keeps the joined stores.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from rc64.analyze import hwfields as hw
from rc64.analyze.finish.call_walk import CallWalker
from rc64.analyze.util import parse_hex
from rc64.cpu import domain_abstract as d
from rc64.cpu import interp
from rc64.cpu.state import AState, Env

if TYPE_CHECKING:
    from rc64.analyze.state.irq_model import IrqModel

VECTORS = (0x0314, 0x0316, 0x0318, 0xFFFA, 0xFFFE)

Arms = dict[int, set[tuple[int, int | None]]]  # store site -> (site, line)
Installs = dict[int, set[int]]  # store site -> the words it leaves in a vector


def per_handler(m: IrqModel, roots: list[int]) -> dict[int, tuple[Arms, Installs]]:
    """Handler root -> its own arms and installs at store sites in routines it shares."""
    out: dict[int, tuple[Arms, Installs]] = {}
    w: CallWalker | None = None
    for r in roots:
        arms: Arms = {}
        installs: Installs = {}
        for e in sorted(m.reach[r] - {r}):
            sites = [s for s in m.members[e] if _raster(m, s) or _vector(m, s) is not None]
            if not sites:
                continue
            if w is None:
                w = CallWalker(m.view)
                if not w.ok or w.env is None:
                    return {}
            ctxs = w.contexts.get(e, {})
            mine = [st for key, st in sorted(ctxs.items()) if key and set(key) <= m.code[r]]
            if not mine or len(mine) == len(ctxs):
                continue  # (only this handler calls it: the joined stores are its own)
            for st in mine:
                _walk(m, w, e, st, sites, arms, installs)
        if arms or installs:
            out[r] = (arms, installs)
    return out


def paired_lines(m: IrqModel, handlers: set[int]) -> tuple[dict[int, set[int | None]], set[int]]:
    """Handler -> the raster lines armed in the same run of a setter routine that installs it
    (a run that leaves one word in the vector). Where the setter reads a cell a wrapping counter
    keeps in a range (`cell_range`), it is run once per value of the cell: table-driven chains
    (`LDX idx / LDA lo,X / STA $0314 / ... / LDA line,X / STA $D012`) pair each table entry's
    handler with its own line. Also the vector store sites those runs cover."""
    w = CallWalker(m.view)
    if not w.ok or w.env is None:
        return {}, set()
    env = w.env
    ranges: dict[int, frozenset[int]] = getattr(env, "ranges", {})
    out: dict[int, set[int | None]] = {}
    covered: set[int] = set()
    for e in sorted(m.routines):
        sites = [s for s in m.members.get(e, []) if _raster(m, s) or _vector(m, s) is not None]
        if not any(_raster(m, s) for s in sites) or not any(_vector(m, s) for s in sites):
            continue
        read = sorted(
            c
            for a in m.members[e]
            if (i := w.ins_at(a)).mnemonic in ("lda", "ldx", "ldy")
            and i.mode in ("abs", "zp")
            and (c := int(i.operand or 0)) in ranges
            and len(ranges[c]) <= 16
        )
        ctxs = [st for key, st in sorted(w.contexts.get(e, {}).items()) if key]
        if not ctxs:
            continue  # (not called: its own stores, as the handler that runs it)
        ok = True
        found: dict[int, set[int | None]] = {}
        for st in ctxs:
            splits = [st]
            for c in read[:1]:
                now = st.cell(c, env).members(16)
                splits = []
                for v in sorted(ranges[c] if now is None else ranges[c] & now):
                    s2 = st.copy()
                    s2.mem[c] = d.const(v)
                    splits.append(s2)
            for s2 in splits:
                arms: Arms = {}
                installs: Installs = {}
                _walk(m, w, e, s2, sites, arms, installs)
                words = {x for got in installs.values() for x in got}
                if len(words) != 1 or not arms:
                    ok = False  # (a run that leaves no one word: no pairing for this setter)
                    continue
                (word,) = words
                if word in handlers:
                    found.setdefault(word, set()).update(ln for g in arms.values() for _s, ln in g)
        if ok and found:
            for word, lines in found.items():
                out.setdefault(word, set()).update(lines)
            covered.update(s for s in sites if _vector(m, s) is not None)
    _block_pairs(m, handlers, env, out, covered)
    return out, covered


def _block_pairs(
    m: IrqModel,
    handlers: set[int],
    env: Env,
    out: dict[int, set[int | None]],
    covered: set[int],
) -> None:
    """One block that installs one word and arms the raster: the handler fires at that line
    (the main line picking the next stage, a handler arming its successor)."""
    for b in m.view.of("block"):
        seq = [parse_hex(a) for a in b.data["ins"]]
        vec = [s for s in seq if _vector(m, s) is not None]
        ras = [s for s in seq if _raster(m, s)]
        if not vec or not ras or any(s in covered for s in vec):
            continue
        words: set[int] = set()
        cells = {_vector(m, s) for s in vec}
        for c in cells:
            assert c is not None
            last = max(s for s in vec if _vector(m, s) == c)
            for _addr, _v, post in m.stores.get(last, []):
                lo, hi = post.cell(c, env).members(16), post.cell(c + 1, env).members(16)
                if lo is None or hi is None:
                    words.add(-1)
                else:
                    words |= {h << 8 | x for x in lo for h in hi}
        if len(words) != 1 or len(cells) != 1:
            continue
        (word,) = words
        lines = {ln for s in ras for s2, ln in m._arms({s}) if s2 == s}
        if word in handlers and lines:
            out.setdefault(word, set()).update(lines)
            covered.update(vec)


def _raster(m: IrqModel, site: int) -> bool:
    return any(m._hits(addr, hw.FIELDS["raster"][0]) for addr, _v, _p in m.stores.get(site, []))


def _vector(m: IrqModel, site: int) -> int | None:
    """The vector (its low byte's address) a store site writes either byte of."""
    for addr, _v, _p in m.stores.get(site, []):
        for c in VECTORS:
            if m._hits(addr, c) or m._hits(addr, c + 1):
                return c
    return None


def _walk(
    m: IrqModel,
    w: CallWalker,
    e: int,
    entry: AState,
    sites: list[int],
    arms: Arms,
    installs: Installs,
) -> None:
    env = w.env
    assert env is not None
    run = w.walk(e, entry)
    last: dict[int, int] = {}  # vector -> its last store site in the routine
    for s in sites:
        c = _vector(m, s)
        if c is not None:
            last[c] = max(last.get(c, s), s)
    for s in sites:
        pre = run.states.get(s)
        if pre is None:
            continue
        step = interp.step(pre, w.ins_at(s), env)
        post = step.succs[0].state if step.succs else pre
        for addr, v in step.writes:
            if m._hits(addr, hw.FIELDS["raster"][0]):
                highs = hw.pairs(post.cell(hw.FIELDS["rst8"][0], env))
                got = arms.setdefault(s, set())
                for lo in hw.pairs(v):
                    for hi in highs:
                        got.add((s, hw.raster_line(lo, hi)))
        c = _vector(m, s)
        if c is not None and last.get(c) == s:
            lv, hv = post.cell(c, env).members(16), post.cell(c + 1, env).members(16)
            if lv is not None and hv is not None:
                words = {h << 8 | x for x in lv for h in hv}
                for s2 in sites:  # (every store of the pair installs it)
                    if _vector(m, s2) == c:
                        installs.setdefault(s2, set()).update(words)
