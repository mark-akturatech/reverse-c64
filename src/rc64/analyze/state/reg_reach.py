"""Which writes of a chip register can be the last one when control reaches a site.

The oracle does not keep I/O registers (a read of `$DD00` is not the value last written), so a
pass that needs "what does `$DD00` hold when `$D018` is stored" would otherwise have to take
every value the program ever writes, and the value the machine starts with: a program that
selects VIC bank 1 once at start would seem to show every later charset in bank 0 too.

This is a reaching-definitions analysis over routines. A definition is a store site (or `SEED`:
nothing has written the register yet). Calls go through per-routine summaries (which registers
a routine always rewrites, and which of its stores can be the last when it returns), so a
subroutine that sets the bank kills the seed value for everything after the call. Interrupt
handlers start from the definitions that reach any point after their vector is installed.
The result is context-insensitive inside a routine (the union over its callers), which is sound.

The facts are relational: a set of boxes, each a tuple of definition
sets that hold together on some path, so a pass can ask which definitions of two registers
reach a site *together* (`joint`): a bank and a `$D018` value set one after the other in setup
never pair the old bank with the new `$D018`. `at` is the union of the boxes, the per-register
answer. More than `JOINT_MAX` boxes collapse into their hull (one box: the per-register sets,
as an analysis without relations would give).
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field

from rc64.analyze.base import StoreView
from rc64.analyze.util import parse_hex
from rc64.cpu.domain_abstract import AV

SEED = -1  # the register still holds what the machine started with
ENTRY = -2  # summary placeholder: whatever the caller had
# the start value seen only because an interrupt handler the program does not install itself
# (it was live when the snapshot was taken) may run before the program's own setup
SEED_ASYNC = -3
Box = tuple[frozenset[int], ...]  # per register (in `regs` order): definitions that hold together
Fact = frozenset[Box]  # the boxes of every path to a point
PASSES = 8
JOINT_MAX = 32


@dataclass
class _Block:
    start: int
    sites: list[int]
    succ: list[int]
    calls: list[int]
    returns: bool
    jumps: list[int] = field(default_factory=list)  # resolved indirect targets


def _hull(fact: Fact | None, n: int) -> Box:
    """The per-register union of the boxes."""
    out: list[frozenset[int]] = [frozenset()] * n
    for box in fact or ():
        out = [x | y for x, y in zip(out, box, strict=True)]
    return tuple(out)


def _norm(boxes: set[Box] | frozenset[Box]) -> Fact:
    """Boxes another box contains dropped; more than `JOINT_MAX` collapse into their hull."""
    if len(boxes) > JOINT_MAX:
        return frozenset({_hull(frozenset(boxes), len(next(iter(boxes))))})
    if len(boxes) < 2:
        return frozenset(boxes)
    keep = [
        b for b in boxes
        if not any(o != b and all(map(frozenset.issuperset, o, b)) for o in boxes)
    ]  # fmt: skip
    return frozenset(keep)


def _maximal(boxes: set[Box]) -> set[Box]:
    """The boxes no other box contains, fewest checks first (a box is only tested against the
    boxes kept so far, larger ones first)."""
    keep: list[Box] = []
    for b in sorted(boxes, key=lambda x: -sum(map(len, x))):
        if not any(all(map(frozenset.issuperset, o, b)) for o in keep):
            keep.append(b)
    return set(keep)


def _join(a: Fact | None, b: Fact) -> Fact:
    if a is None or a is b or a == b:
        return b
    if b <= a:
        return a  # (nothing new, as on most visits)
    return _norm(a | b)


def _store(fact: Fact, at: list[tuple[int, bool]], site: int) -> Fact:
    """The boxes after a store at `site` to the registers `at` lists (strong: replaced)."""
    out = set()
    for box in fact:
        cur = list(box)
        for i, strong in at:
            cur[i] = frozenset({site}) if strong else cur[i] | {site}
        out.add(tuple(cur))
    return _norm(out)


class RegReach:
    def __init__(
        self,
        view: StoreView,
        regs: Iterable[int],
        stores: Mapping[int, Sequence[tuple[AV, AV, object]]],
        hits: Callable[[AV], set[int]],
    ) -> None:
        self.regs = sorted(regs)
        idx = {r: i for i, r in enumerate(self.regs)}
        # site -> [(register index, strong)]: a store to one address always replaces the value
        self.defs: dict[int, list[tuple[int, bool]]] = {}
        for site, lst in stores.items():
            got: dict[int, bool] = {}
            for addr, _v, _post in lst:
                m = addr.members(16)
                for r in hits(addr):
                    strong = m is not None and len(m) == 1
                    got[idx[r]] = got.get(idx[r], True) and strong
            if got:
                self.defs[site] = sorted(got.items())
        mn = {parse_hex(i.data["addr"]): i.data["mn"] for i in view.of("ins")}
        self.blocks: dict[int, _Block] = {}
        for b in view.of("block"):
            sites = [parse_hex(a) for a in b.data["ins"]]
            self.blocks[parse_hex(b.data["start"])] = _Block(
                parse_hex(b.data["start"]),
                sites,
                [parse_hex(t) for t, _k in b.data.get("succ", [])],
                [parse_hex(c) for c in b.data.get("calls", [])],
                bool(sites) and mn.get(sites[-1]) in ("rts", "rti"),
            )
        block_of = {s: b.start for b in self.blocks.values() for s in b.sites}
        # sites after which a change is half made (between two stores of one block: the bank
        # set, `$D018` not yet), which an interrupt taken there would see for a few cycles
        self.mid: set[int] = set()
        for blk in self.blocks.values():
            at = [i for i, site in enumerate(blk.sites) if site in self.defs]
            if len(at) > 1:
                self.mid.update(blk.sites[at[0] : at[-1]])
        for e in view.of("edge"):
            if e.data["kind"] in ("indirect_jump", "rts_dispatch") and not e.data.get("external"):
                src = block_of.get(parse_hex(e.data["src"]))
                if src is not None:
                    self.blocks[src].jumps.append(parse_hex(e.data["dst"]))
        self.routines: dict[int, list[int]] = {}
        self.kind: dict[int, str] = {}
        for rt in view.of("routine"):
            ent = parse_hex(rt.data["entry"])
            self.routines[ent] = [
                parse_hex(b)
                for b in rt.data["blocks"] + rt.data.get("shared", [])
                if parse_hex(b) in self.blocks
            ]
            self.kind[ent] = rt.data["kind"]
        self.block_of = block_of
        self._routines_of: dict[int, list[int]] | None = None  # block -> its routines
        self.summary: dict[int, Fact | None] = {}
        self.entry_in: dict[int, Fact] = {}
        self.before: dict[int, Fact] = {}
        self._callers: dict[int, set[int]] = {}  # routine -> blocks that call or jump into it
        if self.defs:
            self._summaries()
            self._solve(view)

    # one routine ------------------------------------------------------------------------------

    def _apply(self, fact: Fact, callee: int) -> Fact:
        s = self.summary.get(callee)
        if s is None:
            return fact  # unknown or never-returning callee: nothing is known to be rewritten
        return _norm({
            tuple((f if ENTRY in e else frozenset()) | (e - {ENTRY})
                  for f, e in zip(box, sbox, strict=True))
            for box in fact for sbox in s
        })  # fmt: skip

    def _flow(self, entry: int, start: Fact, record: bool) -> Fact | None:
        """Propagate `start` from a routine's entry over its blocks; returns the fact at its
        returns (None when it has none). With `record`, notes the fact before every site and
        what reaches each callee."""
        own = set(self.routines.get(entry, []))
        if entry not in own:
            return None
        ins: dict[int, Fact] = {entry: start}
        work = [entry]
        out: Fact | None = None
        while work:
            b = self.blocks[work.pop()]
            fact = ins[b.start]
            for site in b.sites:
                if record:
                    self.before[site] = _join(self.before.get(site), fact)
                at = self.defs.get(site)
                if at:
                    fact = _store(fact, at, site)
            for c in b.calls:
                if c in self.routines:
                    if record:
                        self._enter(c, fact, b.start)
                    fact = self._apply(fact, c)
            if b.returns:
                out = _join(out, fact)
            for t in [*b.succ, *b.jumps]:
                if t in own:
                    new = _join(ins.get(t), fact)
                    if new != ins.get(t):
                        ins[t] = new
                        work.append(t)
                elif t in self.routines:  # a tail call: its return is this routine's
                    if record:
                        self._enter(t, fact, b.start)
                    if self.summary.get(t) is not None:
                        out = _join(out, self._apply(fact, t))
        return out

    def _enter(self, callee: int, fact: Fact, block: int) -> None:
        self._callers.setdefault(callee, set()).add(block)
        new = _join(self.entry_in.get(callee), fact)
        if new != self.entry_in.get(callee):
            self.entry_in[callee] = new
            self._dirty.add(callee)

    # the program ------------------------------------------------------------------------------

    def _summaries(self) -> None:
        start: Fact = frozenset({tuple(frozenset({ENTRY}) for _ in self.regs)})
        for _ in range(PASSES):
            changed = False
            for e in sorted(self.routines):
                s = self._flow(e, start, False)
                if s != self.summary.get(e):
                    self.summary[e] = s
                    changed = True
            if not changed:
                break

    def _solve(self, view: StoreView) -> None:
        seed: Fact = frozenset({tuple(frozenset({SEED}) for _ in self.regs)})
        installs: dict[int, list[int]] = {}
        for h in view.of("irq_handler"):
            installs[parse_hex(h.data["addr"])] = [parse_hex(s) for s in h.data["installs"]]
        for h in view.of("handler_root"):
            installs.setdefault(
                parse_hex(h.data["addr"]),
                [parse_hex(s[4:]) for s in h.supports if s.startswith("ins:")],
            )
        # a handler the input already had installed (a snapshot's live vector) has no install
        # site: it can run from the first instruction on
        handlers = set(installs) | {e for e, k in self.kind.items() if k == "handler"}
        self._dirty: set[int] = set()
        for e, k in self.kind.items():
            if k == "program" and e not in handlers:
                self._enter(e, seed, -1)
        self._drain()
        # (taken before any handler is entered: what a handler reaches must not decide what
        # the handlers start from)
        steady = self._steady()
        # handlers start from what reaches any point after their vector is installed; a
        # vector nothing in the program installs is live from the start
        # a routine nothing was seen to enter (a dispatch target whose jump is unresolved) is
        # reached from somewhere in the running program: it starts like a live handler
        orphans = {e for e in self.routines if e not in self.entry_in and e not in handlers}
        for _ in range(PASSES):
            for a in sorted(handlers | orphans):
                if a not in self.routines:
                    continue
                sites = installs.get(a, [])
                if sites and all(s in self.before for s in sites):
                    fact = self._after(sites)
                else:
                    # every write there is. The start value is plainly there when it is still
                    # held where the program settles (a loop); when the program has replaced
                    # it by then, only an early interrupt can see it
                    # (the start state is one of the boxes: the program's first instruction)
                    fact = _norm({tuple(
                        (f - {SEED}) | ({SEED} if SEED in st else {SEED_ASYNC}) if SEED in f else f
                        for f, st in zip(box, steady, strict=True)
                    ) for box in self._everywhere()})  # fmt: skip
                self._enter(a, fact, -1)
            if not self._dirty:
                break
            self._drain()

    def _drain(self) -> None:
        while self._dirty:
            e = min(self._dirty)
            self._dirty.discard(e)
            self._flow(e, self.entry_in[e], True)

    def _steady(self) -> Box:
        """The facts in the loops the program never leaves (where it settles): a back edge
        whose blocks, from its target to its source, neither return nor branch out. A loop
        the program does leave (a delay or a clear at start) says nothing about what holds
        once it is running."""
        out: Box = tuple(frozenset() for _ in self.regs)
        for b in self.blocks.values():
            for t in [*b.succ, *b.jumps]:
                if t > b.start:
                    continue
                body = [x for x in self.blocks.values() if t <= x.start <= b.start]
                inside = {x.start for x in body}
                if any(x.returns or not set(x.succ + x.jumps) <= inside for x in body):
                    continue
                for x in body:
                    for site in x.sites:
                        f = self.before.get(site)
                        if f is not None:
                            out = tuple(a | c for a, c in zip(out, _hull(f, len(out)), strict=True))
        return out

    def _everywhere(self) -> Fact:
        """Every state the program is in after some site (but in the middle of a change), and
        every write the analysis did not reach (in code it never entered) with each."""
        boxes: set[Box] = set()
        for site, f in self.before.items():
            if site not in self.mid:
                boxes |= self._step(site, f)
        if not boxes:
            boxes = {tuple(frozenset() for _ in self.regs)}
        seen = _hull(frozenset(boxes), len(self.regs))
        left = [
            {s for s, ds in self.defs.items() if any(i == n for i, _ in ds)} - seen[n]
            for n in range(len(self.regs))
        ]
        return _norm({tuple(c | x for c, x in zip(b, left, strict=True)) for b in boxes})

    def _after(self, sites: list[int]) -> Fact:
        """The union of the facts at every site that can run after one of `sites` has."""
        if self._routines_of is None:  # (once per solver: asked again for every handler)
            self._routines_of = {}
            for e, bs in self.routines.items():
                for b in bs:
                    self._routines_of.setdefault(b, []).append(e)
        routines_of = self._routines_of
        seen: set[int] = set()
        work = [self.block_of[s] for s in sites if s in self.block_of]
        returned: set[int] = set()
        while work:
            b = work.pop()
            if b in seen or b not in self.blocks:
                continue
            seen.add(b)
            blk = self.blocks[b]
            work += blk.succ + blk.jumps
            for c in blk.calls:
                work += self.routines.get(c, [])
            if blk.returns:
                for e in routines_of.get(b, []):
                    if e in returned:
                        continue
                    returned.add(e)
                    for caller in self._callers.get(e, ()):
                        if caller in self.blocks:
                            work += self.blocks[caller].succ
        boxes: set[Box] = set()
        first = {self.block_of[s]: s for s in sites if s in self.block_of}
        for b in seen:
            for site in self.blocks[b].sites:
                if b in first and site <= first[b] and len(seen) > 1:
                    continue  # before the install in its own block
                if site in self.mid:
                    continue
                f = self.before.get(site)
                if f is not None:
                    boxes |= self._step(site, f)
        return _norm(_maximal(boxes))  # (one join of them all: the same boxes, in one pass)

    def _step(self, site: int, fact: Fact) -> Fact:
        at = self.defs.get(site)
        return _store(fact, at, site) if at else fact

    # queries ----------------------------------------------------------------------------------

    def at(self, site: int) -> dict[int, frozenset[int]] | None:
        """Register -> the definitions that can hold when `site` has run (`SEED` among them
        when nothing may have written it yet). None when no analysed path reaches the site."""
        f = self.before.get(site)
        if f is None:
            return None
        return dict(zip(self.regs, _hull(self._step(site, f), len(self.regs)), strict=True))

    def joint(self, site: int) -> list[dict[int, frozenset[int]]] | None:
        """The definitions that hold together when `site` has run: one register -> definitions
        map per box (their union is `at`). None when no analysed path reaches the site."""
        f = self.before.get(site)
        if f is None:
            return None
        boxes = sorted(self._step(site, f), key=lambda b: [sorted(x) for x in b])
        return [dict(zip(self.regs, box, strict=True)) for box in boxes]
