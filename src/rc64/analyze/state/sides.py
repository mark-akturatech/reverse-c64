"""Which side of the program code runs on: the main line, or an interrupt handler root (irq-sides).

The reach is per block: from each root along the blocks' successors (fallthrough,
branch, jump, indirect jump) and calls. A routine is on a side when one of its own blocks is;
an instruction is on its block's sides. Code no root reaches is main line.

Roots: every `handler_root` but a RESET vector's is an interrupt root (`handler:$XXXX`);
`program` routines, RESET targets, routine entries no edge or call reaches and stack restarts
(a `TXS` of an X an `LDX` set in the block, where an interrupt walk stops) are main-line
roots. A dispatch target is no root: whoever jumps to it decides its side.

An indirect jump follows the targets of its `vector_value` records, except that
- when every path back from the site sets the pointer before any entry, only the targets of the
  writers that reach it (`local`);
- elsewhere, not a target whose writers all feed another site's own dispatch (`set_and_go`),
  nor one only a guessed table bound gives that a recorded run of the site never took
  (`unseen_guess`). Those two are judgements: the side such an edge would add is kept (`maybe`).

Per side the evidence: the root, the routine entries on the first path found and the
authority (`derived` when derived edges alone lead there).
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any

from rc64.analyze.base import StoreView
from rc64.analyze.util import hx, parse_hex

MAINLINE = "mainline"
RESET = 0xFFFC
INTRA = ("fallthrough", "branch", "jump")
X_CHANGES = frozenset({"tsx", "tax", "inx", "dex", "ldx", "plx"})

Edge = tuple[int, int]  # (site, target)


@dataclass
class Sides:
    """Per block and per routine entry the side names (`mainline`, `handler:$XXXX`); per routine
    entry and side kind (`irq`, `mainline`) the evidence and what an excluded edge would add."""

    blocks: dict[int, set[str]] = field(default_factory=dict)
    routines: dict[int, set[str]] = field(default_factory=dict)
    evidence: dict[int, dict[str, dict[str, Any]]] = field(default_factory=dict)
    maybe: dict[int, dict[str, dict[str, Any]]] = field(default_factory=dict)
    ins: dict[int, set[str]] | None = None  # (per instruction, made on first use)
    # (what `reach_from` and `follows` read: the graph, the targets and the restarts)
    graph: Any = None
    targets: Any = None
    restarts: set[int] = field(default_factory=set)
    from_root: dict[int, tuple[set[int], set[int]]] = field(default_factory=dict)


def kind_of(name: str) -> str:
    return MAINLINE if name == MAINLINE else "irq"


class _Graph:
    def __init__(self, view: StoreView) -> None:
        self.blocks = {parse_hex(b.data["start"]): b.data for b in view.of("block")}
        self.ins = {parse_hex(i.data["addr"]): i.data for i in view.of("ins")}
        self.block_of: dict[int, int] = {}
        for s, b in self.blocks.items():
            for a in b["ins"]:
                self.block_of[parse_hex(a)] = s
        self.routines = {parse_hex(r.data["entry"]): r.data for r in view.of("routine")}
        self.owner: dict[int, int] = {}
        for e, r in sorted(self.routines.items()):
            for b in r["blocks"]:
                self.owner.setdefault(parse_hex(b), e)
        self.edge_auth: dict[Edge, str] = {}
        for x in view.of("edge"):
            k = (parse_hex(x.data["src"]), parse_hex(x.data["dst"]))
            if self.edge_auth.get(k) != "derived":
                self.edge_auth[k] = x.authority
        # successors per block: (target block, site, kind)
        self.succ: dict[int, list[tuple[int, int, str]]] = {}
        self.preds: dict[int, set[int]] = {}
        self.entered: set[int] = set()  # targets of calls and indirect jumps
        for s, b in self.blocks.items():
            last = parse_hex(b["ins"][-1])
            out = []
            for dst, kind in b["succ"]:
                t = parse_hex(dst)
                out.append((t, last, kind))
                if kind in INTRA:
                    self.preds.setdefault(t, set()).add(s)
                else:
                    self.entered.add(t)
            for c in b.get("calls", []):
                t = parse_hex(c)
                out.append((t, self._call_site(b, t), "call"))
                self.entered.add(t)
            self.succ[s] = out

    def _call_site(self, b: dict[str, Any], target: int) -> int:
        for a in b["ins"]:
            i = self.ins.get(parse_hex(a))
            if i is not None and i["mn"] == "jsr" and i["mode"] == "abs" and int(i["op"]) == target:
                return parse_hex(a)
        return parse_hex(b["ins"][-1])

    def restarts(self) -> set[int]:
        """Blocks holding a `TXS` of an X an `LDX` set before it in the block."""
        out = set()
        for s, b in self.blocks.items():
            loaded = False
            for a in b["ins"]:
                i = self.ins.get(parse_hex(a))
                if i is None:
                    continue
                if i["mn"] == "txs" and loaded:
                    out.add(s)
                    break
                if i["mn"] == "ldx":
                    loaded = True
                elif i["mn"] in X_CHANGES:
                    loaded = False
        return out


class _Targets:
    """The indirect-jump targets each site follows, and the ones it leaves out."""

    def __init__(self, view: StoreView, g: _Graph) -> None:
        self.g = g
        self.writers: dict[int, dict[int, set[int]]] = {}
        self.direct: set[Edge] = set()
        self.seen_vv: set[Edge] = set()
        for v in view.of("vector_value"):
            d = v.data
            if "site" not in d:
                continue
            k = (parse_hex(d["site"]), parse_hex(d["target"]))
            got = self.writers.setdefault(k[0], {}).setdefault(k[1], set())
            got.update(parse_hex(w) for w in d.get("writers", []))
            if "table" not in d:
                self.direct.add(k)
            if d.get("seen"):
                self.seen_vv.add(k)
        self.guess: dict[Edge, set[str]] = {}
        for t in view.of("dispatch_table"):
            site = parse_hex(t.data["site"])
            for x in t.data["targets"]:
                self.guess.setdefault((site, parse_hex(x)), set()).add(t.data["index_basis"])
        self.observed: dict[int, set[int]] = {}
        for t in view.of("trace_transfer"):
            if t.data["kind"] == "jmp_ind":
                got = self.observed.setdefault(parse_hex(t.data["site"]), set())
                got.update(parse_hex(x) for x in t.data["targets"])
        self.local = {s: self._local(s) for s in self.writers}
        self.set_and_go: set[int] = set()
        for s, loc in self.local.items():
            if loc:
                for ws in self.writers[s].values():
                    if ws & loc:
                        self.set_and_go |= ws
        # (site, target) -> why it is left out; "local" ones are never followed at all
        self.excluded: dict[Edge, str] = {}
        self.dropped: set[Edge] = set()
        for site, by_t in self.writers.items():
            loc = self.local[site]
            for target, ws in by_t.items():
                if loc is not None:
                    if not ws & loc:
                        self.dropped.add((site, target))
                elif ws and ws <= self.set_and_go:
                    self.excluded[(site, target)] = "set_and_go"
                elif self._unseen_guess(site, target):
                    self.excluded[(site, target)] = "unseen_guess"

    def _local(self, site: int) -> set[int] | None:
        """The writers that reach `site` when every path back from it meets one first."""
        g = self.g
        ws = {w for got in self.writers[site].values() for w in got}
        if not ws or site not in g.block_of:
            return None
        found: set[int] = set()
        seen: set[int] = set()
        work: list[tuple[int, int | None]] = [(g.block_of[site], site)]
        while work:
            b, upto = work.pop()
            hit = None
            for a in reversed(g.blocks[b]["ins"]):
                x = parse_hex(a)
                if upto is not None and x >= upto:
                    continue
                if x in ws:
                    hit = x
                    break
            if hit is not None:
                found.add(hit)
                continue
            if b in seen:
                continue
            seen.add(b)
            if b in g.entered or b in g.routines or not g.preds.get(b):
                return None
            work += [(p, None) for p in g.preds[b]]
        return found

    def _unseen_guess(self, site: int, target: int) -> bool:
        k = (site, target)
        if site not in self.observed or target in self.observed[site]:
            return False
        if k in self.direct or k in self.seen_vv:
            return False
        bases = self.guess.get(k, set())
        return bool(bases) and bases <= {"plausible_prefix"}


@dataclass
class _Walk:
    reached: dict[int, tuple[int, int | None]]  # block -> (root block, parent block)
    excluded: dict[int, Edge] = field(default_factory=dict)  # block -> the left-out edge on the way


def _walk(
    g: _Graph,
    tg: _Targets,
    roots: Iterable[int],
    stop: set[int],
    only_derived: bool = False,
    with_excluded: bool = False,
) -> _Walk:
    w = _Walk({})
    work: list[tuple[int, int, int | None, Edge | None]] = [(r, r, None, None) for r in roots]
    while work:
        b, root, parent, ex = work.pop()
        if b in w.reached or b not in g.blocks or b in stop:
            continue
        w.reached[b] = (root, parent)
        if ex is not None:
            w.excluded[b] = ex
        for t, site, kind in g.succ[b]:
            k = (site, t)
            nex = ex
            if kind in INTRA or kind == "call":
                a = g.edge_auth.get(k, "inferred")
            else:
                if k in tg.dropped:
                    continue
                if k in tg.excluded:
                    if not with_excluded:
                        continue
                    nex = ex or k
                a = g.edge_auth.get(k, "inferred")
            if only_derived and a != "derived":
                continue
            work.append((t, root, b, nex))
    return w


def _via(g: _Graph, w: _Walk, b: int) -> list[str]:
    path = []
    cur: int | None = b
    while cur is not None:
        path.append(cur)
        cur = w.reached[cur][1]
    out: list[str] = []
    for x in reversed(path):
        e = g.owner.get(x)
        if e is not None and (not out or out[-1] != hx(e)):
            out.append(hx(e))
    return out


def _own(r: dict[str, Any], e: int, reached: set[int]) -> list[int]:
    """The blocks that decide a routine's sides: its entry when any walk reaches it (a block
    it jumps on to, such as a restart, runs on its own side), else all its own blocks."""
    if e in reached:
        return [e]
    return [parse_hex(x) for x in r["blocks"]]


INPUTS = ("block", "ins", "routine", "edge", "handler_root", "vector_value", "dispatch_table",
          "trace_transfer")  # fmt: skip


def compute(view: StoreView) -> Sides:
    """The sides, computed once per set of input records (the passes that read them share it)."""
    key = tuple(id(r) for t in INPUTS for r in view.map(t).values())
    got = view.artifacts.get("sides")
    if got is not None and got[0] == key:
        return got[1]  # type: ignore[no-any-return]
    out = _compute(view)
    view.artifacts["sides"] = (key, out)
    return out


def _stops(restarts: set[int], root: int) -> set[int]:
    """Where the walk from an interrupt root ends: at every stack restart but the root itself."""
    return restarts - {root}


def _compute(view: StoreView) -> Sides:
    g = _Graph(view)
    tg = _Targets(view, g)
    restarts = g.restarts()
    irq_roots: list[int] = []
    main_roots: set[int] = set()
    for h in view.of("handler_root"):
        a = parse_hex(h.data["addr"])
        if a not in g.blocks:
            continue
        if parse_hex(h.data["cell"]) == RESET:
            main_roots.add(a)
        elif a not in irq_roots:
            irq_roots.append(a)
    main_roots |= restarts - set(irq_roots)  # (an interrupt that resets the stack stays one)
    targets = {t for outs in g.succ.values() for t, _s, _k in outs}
    for e, r in g.routines.items():
        if e in irq_roots or e not in g.blocks:
            continue
        if r["kind"] == "program" or (e not in targets and r["kind"] != "handler"):
            main_roots.add(e)
    walks: list[tuple[str, list[int], set[int]]] = [(MAINLINE, sorted(main_roots), set())]
    walks += [(f"handler:{hx(r)}", [r], _stops(restarts, r)) for r in sorted(irq_roots)]
    out = Sides(graph=g, targets=tg, restarts=restarts)
    fulls = [_walk(g, tg, roots, stop) for _n, roots, stop in walks]
    entered = {b for f in fulls for b in f.reached}
    for (name, roots, stop), full in zip(walks, fulls, strict=True):
        side = kind_of(name)
        sure = _walk(g, tg, roots, stop, only_derived=True)
        wide = _walk(g, tg, roots, stop, with_excluded=True)
        for b in full.reached:
            out.blocks.setdefault(b, set()).add(name)
        for e, r in g.routines.items():
            own = _own(r, e, entered)
            hit = next((b for b in own if b in full.reached), None)
            if hit is not None:
                out.routines.setdefault(e, set()).add(name)
                ev = out.evidence.setdefault(e, {})
                auth = "derived" if any(b in sure.reached for b in own) else "inferred"
                if side not in ev or (auth == "derived" and ev[side]["authority"] != "derived"):
                    ev[side] = {
                        "root": hx(full.reached[hit][0]),
                        "via": _via(g, full, hit),
                        "authority": auth,
                    }
                continue
            maybe = next((b for b in own if b in wide.reached), None)
            if maybe is None or side in out.evidence.get(e, {}):
                continue
            k = wide.excluded.get(maybe)
            if k is None:
                continue
            out.maybe.setdefault(e, {}).setdefault(
                side,
                {
                    "root": hx(wide.reached[maybe][0]),
                    "via": _via(g, wide, maybe),
                    "site": hx(k[0]),
                    "target": hx(k[1]),
                    "why": tg.excluded[k],
                },
            )
    for e in g.routines:
        if e not in out.routines:
            out.routines[e] = {MAINLINE}
        for s in out.routines[e]:
            out.maybe.get(e, {}).pop(kind_of(s), None)
        if e in out.maybe and not out.maybe[e]:
            del out.maybe[e]
    return out


def reach_from(view: StoreView, root: int) -> tuple[set[int], set[int]]:
    """(blocks, routine entries) one interrupt root reaches per block (any vector's root, a RESET
    target included): what `irq_model` treats as the handler's code."""
    s = compute(view)
    if root not in s.from_root:
        g = s.graph
        w = _walk(g, s.targets, [root], _stops(s.restarts, root))
        blocks = set(w.reached)
        entries = {e for e, r in g.routines.items() if any(b in blocks for b in _own(r, e, blocks))}
        s.from_root[root] = (blocks, entries)
    return s.from_root[root]


def follows(view: StoreView, site: int, target: int) -> bool:
    """Whether the sides follow the indirect jump at `site` to `target` (not left out by a
    local definition, `set_and_go` or `unseen_guess`)."""
    tg = compute(view).targets
    return (site, target) not in tg.dropped and (site, target) not in tg.excluded


def routine_sides(view: StoreView) -> dict[int, set[str]]:
    """Routine entry -> `mainline` and/or `handler:$XXXX` names."""
    return compute(view).routines


def ins_sides(view: StoreView) -> dict[int, set[str]]:
    """Instruction address -> the sides of the block that holds it (main line when none)."""
    s = compute(view)
    if s.ins is None:
        s.ins = {}
        for b in view.of("block"):
            names = s.blocks.get(parse_hex(b.data["start"]), {MAINLINE})
            for a in b.data["ins"]:
                s.ins.setdefault(parse_hex(a), set()).update(names)
    return s.ins


def left_out(view: StoreView) -> set[Edge]:
    """The (site, target) pairs of indirect jumps the sides do not follow: those a local
    definition drops and those `set_and_go` or `unseen_guess` leave out."""
    tg = compute(view).targets
    return set(tg.dropped) | set(tg.excluded)
