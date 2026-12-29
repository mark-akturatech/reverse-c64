"""The `index_sets` pass: which values select an entry of one table, a state of one machine or a
command of one format, and which immediates in the code are such values,
so the renderer can write them as named constants.

The tie is where the value goes (`index_flow`), never that two numbers are equal. Nodes are the
tables (by base and scale), the cells and entry registers that carry an index, and the state
machines and command tables; whatever one register or cell selects is one *space* (parallel
tables read with one index number the same things). A cell joins a space only while its uses all
share one value (`cell_profile.web_count` 1): a scratch byte numbers nothing.

One `index_set` record per space with at least one immediate. Addresses only, no names: the
renderer names the entries (`render/constants.py`).
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from rc64.analyze.base import Pass, RunContext, StoreView
from rc64.analyze.finish import address_halves
from rc64.analyze.finish.index_flow import Event, Flow, Term
from rc64.analyze.util import hx, image, parse_hex
from rc64.store.records import Record

Node = tuple[Any, ...]
SID = range(0xD400, 0xD407)  # the registers of voice 1; voices 2 and 3 are 7 and 14 up
VOICES = (0, 7, 14)
IO = range(0xD000, 0xE000)


class IndexSets(Pass):
    name = "index_sets"
    stage = "finish"
    needs = frozenset({"ins", "block", "routine", "object"})
    uses = frozenset({"summary", "loop", "index_range", "state_machine", "command_table",
                      "cell_profile", "vic_sprite", "stream_object", "pointer",
                      "imm_link"})  # fmt: skip
    produces = frozenset({"index_set", "sprite_frame_use", "address_half"})

    def run(self, view: StoreView, ctx: RunContext) -> Iterable[Record]:
        self.view = view
        self.up: dict[Node, Node] = {}
        self.members: dict[Node, dict[tuple[int, str], dict[str, Any]]] = {}
        self.bytes: dict[Node, list[tuple[int, int]]] = {}  # command bytes in the data
        self.flow = Flow(view)
        # cells and tables something counts up or down in place: a counter is no choice
        self.counted = {
            int(d["op"]) for d in self.flow.ins.values()
            if d["mn"] in ("inc", "dec") and d["mode"] != "acc"
        }  # fmt: skip
        # one value for all its uses; an indexed store that might reach the cell leaves
        # that open, except for a cell the code tells states by
        states = {m.data["variable"] for m in view.of("state_machine") if "variable" in m.data}
        self.steady = {
            parse_hex(p.data["cell"])
            for p in view.of("cell_profile")
            if p.data.get("web_count") == 1
            and (not p.data.get("wide_writes") or p.data["cell"] in states)
        } - self.counted
        events = {e: self.flow.events(e) for e in sorted(self.flow.routines)}
        for entry, evs in events.items():
            for ev in evs:
                self._link(entry, ev)
        self._cell_arguments(events)
        self._machines()
        self._commands()
        for entry, evs in events.items():
            for ev in evs:
                self._compare(entry, ev)
        self._loops()
        yield from self._records()
        yield from self._sprites(events)
        for site, data, cited in address_halves.find(view, self.flow, events):
            yield self.rec("address_half", f"address_half:{hx(site)}", "derived", data, cited)

    # ---- spaces -------------------------------------------------------------------------------

    def _root(self, n: Node) -> Node:
        self.up.setdefault(n, n)
        while self.up[n] != n:
            self.up[n] = self.up[self.up[n]]
            n = self.up[n]
        return n

    def _union(self, a: Node, b: Node) -> None:
        a, b = sorted((self._root(a), self._root(b)), key=_order)
        self.up[b] = a

    def _sources(self, entry: int, t: Term) -> list[Node]:
        """The nodes a value comes from, when it numbers something as it stands."""
        kind = t.src[0]
        out: list[Node] = []
        if kind in ("in", "cell"):
            out.append(("in", entry, t.src[1]))
        if kind in ("cell", "now") and t.src[1] in self.steady:
            out.append(("cell", t.src[1]))
        if kind == "elem" and t.src[1] not in IO:
            out.append(("elem", t.src[1]))  # (what the table holds is itself an index)
        return out

    def _add(self, n: Node, site: int, value: int, how: str, **more: Any) -> None:
        self._root(n)
        self.members.setdefault(n, {})[(site, how)] = {"site": hx(site), "value": value,
                                                       "how": how, **more}  # fmt: skip

    def _link(self, entry: int, ev: Event) -> None:
        if ev.kind in ("compare", "cells", "fill") or None in ev.terms:
            return  # (a path that brings something else: a loop's counter, not a choice)
        for t in ev.terms:
            assert t is not None
            if ev.kind == "index":
                self._tie(entry, t, self._table(ev.at + t.off, t.scale), "direct", True)
            elif t.scale != 1 or t.off:
                continue
            elif ev.kind == "call":
                self._tie(entry, t, ("in", ev.at, ev.reg), ev.how)
            elif ev.at in self.steady:
                self._tie(entry, t, ("cell", ev.at), "store")

    def _tie(self, entry: int, t: Term, to: Node, how: str, index: bool = False) -> None:
        if t.mask not in (0xFF, 0x7F):  # (bit 7 off: a flag beside the number)
            return
        if t.src[0] == "imm":
            self._add(to, t.src[1], t.src[2], "first" if t.plus else how)
        elif not t.plus:
            for src in self._sources(entry, t):
                if src[0] != "elem" or (index and t.scale == 1):
                    self._union(src, to)

    def _cell_arguments(self, events: dict[int, list[Event]]) -> None:
        """Numbers handed over in a cell: what a caller left in each cell its callee, or a
        routine further down, reads before writing it. Exact along the path, so a cell with
        other uses elsewhere serves too."""
        reads: dict[int, set[int]] = {
            e: {
                t.src[1]
                for ev in evs
                if ev.kind != "fill"
                for t in ev.terms
                if t is not None and t.src[0] == "cell"
            }
            for e, evs in events.items()
        }
        calls = [(e, ev, dict(ev.cells)) for e, evs in events.items()
                 for ev in evs if ev.kind == "cells"]  # fmt: skip
        grew = True
        while grew:
            grew = False
            for e, ev, given in calls:
                if ev.rest and (more := reads.get(ev.at, set()) - set(given) - reads[e]):
                    reads[e] |= more
                    grew = True
        for e, ev, given in calls:
            for c in sorted(reads.get(ev.at, ())):
                if c not in given:
                    if ev.rest:
                        self._union(("in", e, c), ("in", ev.at, c))
                elif None not in given[c]:
                    for t in given[c]:
                        if t is not None and t.scale == 1 and not t.off:
                            self._tie(e, t, ("in", ev.at, c), ev.how)

    def _table(self, base: int, scale: int) -> Node:
        if base in SID and scale == 1:
            return ("sid",)
        return ("table", base, scale)

    # ---- machines, compares and loops ---------------------------------------------------------

    def _machines(self) -> None:
        for m in self.view.of("state_machine"):
            if m.data["form"] == "compare_chain":
                cell = parse_hex(m.data["variable"])
                self._union(("machine", m.id), ("cell", cell))
                states = {s["value"] for s in m.data["states"]}
                for site in m.data["compares"]:
                    d = self.flow.ins.get(parse_hex(site))
                    if d is not None and d["mode"] == "imm" and d["op"] in states:
                        self._add(("machine", m.id), parse_hex(site), int(d["op"]), "compare")
            else:
                self._union(("machine", m.id), ("table", parse_hex(m.data["table"]), 1))
                self._union(("table", parse_hex(m.data["table"]), 1),
                            ("table", parse_hex(m.data["hi_table"]), 1))  # fmt: skip

    def _compare(self, entry: int, ev: Event) -> None:
        if ev.kind != "compare" or None in ev.terms:
            return
        many = len(ev.terms) > 1
        terms = sorted((t for t in ev.terms if t is not None), key=repr)
        for t in terms:  # (all of them before the first is tied: one bad path spoils the test)
            read = t.src[0] in ("elem", "fetch")  # (a byte of the data, whichever path read it)
            counter = t.src[0] in ("elem", "cell", "now") and t.src[1] in self.counted
            if t.scale != 1 or t.off or t.plus or counter or (many and not read):
                return
        for t in terms:
            read = t.src[0] in ("elem", "fetch")
            more = {} if t.mask == 0xFF else {"mask": t.mask}
            for src in [(t.src[0], t.src[1])] if read else self._sources(entry, t):
                if (src in self.up or read) and self._equality(ev.site):
                    self._add(src, ev.site, ev.at, "compare", **more)

    def _equality(self, site: int) -> bool:
        """The compare asks for this very value (`beq`, `bne`): a range test's bound (`bcc`) is a
        threshold, not an entry."""
        nxt = self.flow.ins.get(site + int(self.flow.ins[site]["len"]), {})
        return nxt.get("mn") in ("beq", "bne")

    def _commands(self) -> None:
        """A command table's own compares, and the command bytes of the streams it decodes. A
        stream whose start came only from a fetch pointer another interpreter shares, and that
        decodes to its end under that one's commands too, may be either's: none are listed."""
        tables = self.view.of("command_table")
        streams = [s for s in self.view.of("stream_object") if s.data["kind"] != "word_list"]
        for t in tables:
            n = ("commands", t.id)
            values = {c["value"] for c in t.data["commands"] if "value" in c}
            for site in t.data["compares"]:
                d = self.flow.ins.get(parse_hex(site))
                if d is not None and d["mode"] == "imm" and d["op"] in values:
                    self._add(n, parse_hex(site), int(d["op"]), "compare")
            mine = set(t.data["fetch"].get("pointers") or [])
            rivals = [o for o in tables if o is not t
                      and mine & set(o.data["fetch"].get("pointers") or [])]  # fmt: skip
            for s in streams:
                if s.data.get("table") != t.id:
                    continue
                start = any(f"@{s.data['start']}" in w for w in s.data.get("walks") or [])
                if start and any(self._decode(o, s) is not None for o in rivals):
                    continue
                self.bytes.setdefault(n, []).extend(self._decode(t, s) or [])

    def _decode(self, table: Record, stream: Record) -> list[tuple[int, int]] | None:
        """The command bytes of a stream by a table's argument counts; None when the walk does
        not end where the stream does."""
        read = image(self.view).read
        values = {c["value"]: c for c in table.data["commands"] if "value" in c}
        other: dict[str, Any] = next(
            (c for c in table.data["commands"] if c.get("range") == "other"), {}
        )
        at, end = parse_hex(stream.data["start"]), parse_hex(stream.data["end"])
        found: list[tuple[int, int]] = []
        while at < end:
            cmd = values.get(read(at), other)
            if cmd.get("args") is None:
                return None
            if read(at) in values:
                found.append((at, read(at)))
            at += 1 + int(cmd["args"])
        return found if at == end else None

    def _loops(self) -> None:
        """A loop's own bound (`cpx #18`: how many entries) or, counting down, its start
        (`ldx #17`: the last entry)."""
        loops = {r.id: r.data for r in self.view.of("loop")}
        ins = self.flow.ins
        for x in self.view.of("index_range"):
            lo, hi = x.data["values"][0][0], x.data["values"][-1][1]
            site = parse_hex(x.data["site"])
            d = ins.get(site)
            if lo != 0 or hi < 1 or d is None or d["mode"] not in ("abx", "aby", "zpx", "zpy"):
                continue
            n = self._table(int(d["op"]), 1)
            for i in loops.get(x.data["loop"], {}).get("induction", []):
                if i["reg"] != x.data["reg"] or not i.get("ranged") or not i.get("test"):
                    continue
                before = self._before(parse_hex(i["test"]))
                if i["step"] == 1 and before is not None and i.get("bound") == hi + 1:
                    c = ins[before]
                    if c["mn"] == "cp" + i["reg"] and c["mode"] == "imm" and i["init"] == [0]:
                        self._add(n, before, hi + 1, "count")
                elif i["step"] == -1 and i["init"] == [hi]:
                    at = self._init(loops[x.data["loop"]], i["reg"], hi)
                    if at is not None:
                        self._add(n, at, hi, "last")
        for loop in loops.values():
            self._search(loop)

    def _search(self, loop: dict[str, Any]) -> None:
        """A loop that may leave early (a search) has no index range, but its bound still counts
        the entries when its one way round is `inx / cpx #n / bcc` and the table is read before
        the step. A caller that compares what the search returns with n asks "none found"."""
        head = parse_hex(loop["header"])
        latches = [self.flow.blocks.get(parse_hex(a)) for a in loop["latches"]]
        for i in loop.get("induction", []):
            if i.get("ranged") or i["init"] != [0] or i["step"] != 1 or len(latches) != 1:
                continue
            last = latches[0] or {"ins": [], "succ": []}
            around = [parse_hex(a) for a in last["ins"]]
            if len(around) < 3 or [hx(around[-3])] != i["steps"]:
                continue
            reg, (test, back) = i["reg"], (self.flow.ins[a] for a in around[-2:])
            if test["mn"] != f"cp{reg}" or test["mode"] != "imm" or int(test["op"]) < 2:
                continue
            if back["mn"] not in ("bcc", "bne") or [hx(head), "branch"] not in last["succ"]:
                continue
            n = int(test["op"])
            modes = (f"ab{reg}", f"zp{reg}")
            read = {
                int(d["op"])
                for b in loop["blocks"]
                for a in self.flow.blocks[parse_hex(b)]["ins"]
                if parse_hex(a) not in around[-3:]
                and (d := self.flow.ins[parse_hex(a)])["mode"] in modes
            }
            asked = [around[-2], *self._asked(loop, reg, n)] if read else []
            for base in sorted(read):
                for site in asked:
                    self._add(self._table(base, 1), site, n, "count")

    def _asked(self, loop: dict[str, Any], reg: str, n: int) -> list[int]:
        """`jsr search / cpx #n`, when the routine returns only from the loop's exits and with
        the counter untouched."""
        entry = parse_hex(loop["routine"][2:])
        writes = {f"ld{reg}", f"ta{reg}", f"in{reg}", f"de{reg}", "tsx", "jsr"}
        own = self.flow.routines[entry]["blocks"]
        ends = []
        for b in own:
            if any(to not in own for to, _ in self.flow.blocks[parse_hex(b)].get("succ", [])):
                return []
            mns = [self.flow.ins[parse_hex(a)]["mn"] for a in self.flow.blocks[parse_hex(b)]["ins"]]
            if b in loop["exits"] and (mns[-1] != "rts" or writes & set(mns)):
                return []
            if b not in loop["blocks"] and mns[-1] in ("rts", "jmp", "rti"):
                ends.append(b)
        if not ends or not set(ends) <= set(loop["exits"]):
            return []
        after = [a + 3 for a, d in self.flow.ins.items() if d["mn"] == "jsr" and d["op"] == entry]
        return [
            a for a in sorted(after)
            if (d := self.flow.ins.get(a)) and d["mn"] == f"cp{reg}"
            and d["mode"] == "imm" and d["op"] == n
        ]  # fmt: skip

    def _before(self, a: int) -> int | None:
        for back in (2, 1, 3):
            d = self.flow.ins.get(a - back)
            if d is not None and int(d["len"]) == back:
                return a - back
        return None

    def _init(self, loop: dict[str, Any], reg: str, value: int) -> int | None:
        """The `ldx #n` that starts the loop: in the block that falls into its header."""
        head = parse_hex(loop["header"])
        for b in self.flow.blocks.values():
            if parse_hex(b["end"]) != head or b["start"] in loop["blocks"]:
                continue
            for a in reversed(b["ins"]):
                d = self.flow.ins.get(parse_hex(a))
                if d is not None and d["mn"] == f"ld{reg}":
                    good = d["mode"] == "imm" and d["op"] == value
                    return parse_hex(a) if good else None
        return None

    # ---- records ------------------------------------------------------------------------------

    def _records(self) -> Iterable[Record]:
        spaces: dict[Node, list[Node]] = {}
        for n in sorted(self.up, key=_order):
            spaces.setdefault(self._root(n), []).append(n)
        for root, nodes in spaces.items():
            got = [m for n in nodes for m in self.members.get(n, {}).values()]
            if not got:
                continue
            tables = [n for n in nodes if n[0] == "table" and n[1] not in IO]
            sid = any(n[0] == "sid" for n in nodes)
            machines = [n[1] for n in nodes if n[0] == "machine"]
            elems = [n[1] for n in nodes if n[0] == "elem"]
            formats = [n[1] for n in nodes if n[0] == "commands"]
            fetches = [n[1] for n in nodes if n[0] == "fetch"]
            if not (tables or sid or machines or elems or formats or fetches):
                continue
            data: dict[str, Any] = {"tables": [{"base": hx(n[1]), "scale": n[2]} for n in tables]}
            if sid:
                data["sid_voice"] = True
            if machines:
                data["machines"] = machines
            if elems:
                data["elements_of"] = [hx(b) for b in elems]
            if formats:
                data["command_tables"] = formats
            if fetches:
                data["fetches"] = [hx(a) for a in fetches]
            found = sorted(x for n in nodes for x in self.bytes.get(n, []))
            if found:
                data["bytes"] = [{"addr": hx(a), "value": v} for a, v in found]
            cells = [hx(n[1]) for n in nodes if n[0] == "cell"]
            if cells:
                data["cells"] = cells
            params = [{"routine": f"r:{hx(n[1])}",
                       "register" if isinstance(n[2], str) else "cell":
                       n[2] if isinstance(n[2], str) else hx(n[2])}
                      for n in nodes if n[0] == "in"]  # fmt: skip
            if params:
                data["parameters"] = params
            seen: dict[tuple[str, str], dict[str, Any]] = {}
            for m in got:
                seen.setdefault((m["site"], m["how"]), m)
            data["members"] = [seen[k] for k in sorted(seen)]
            rests = [r for i in [*machines, *formats] if (r := self.view.get(i))]
            guess = cells or any(r.authority == "inferred" for r in rests)
            auth = "inferred" if guess else "derived"
            cited = sorted({*machines, *formats, *(f"ins:{m['site']}" for m in got),
                            *(p["routine"] for p in params)})  # fmt: skip
            yield self.rec("index_set", f"index_set:{_name(root)}", auth, data, cited)

    def _sprites(self, events: dict[int, list[Event]]) -> Iterable[Record]:
        """An immediate stored in a sprite pointer whose record gives the picture it shows."""
        shown: dict[int, dict[int, set[int]]] = {}
        for v in self.view.of("vic_sprite"):
            if v.data.get("shapes"):
                bank = parse_hex(v.data["bank"])
                for s in v.data["shapes"]:
                    at = shown.setdefault(parse_hex(v.data["site"]), {})
                    at.setdefault((parse_hex(s) - bank) // 64, set()).add(parse_hex(s))
        out: dict[int, tuple[int, set[int]]] = {}
        for evs in events.values():
            for ev in evs:
                if ev.site not in shown or ev.kind not in ("store", "fill"):
                    continue
                for t in ev.terms:
                    if t is not None and t.src[0] == "imm" and not t.off:
                        for a in shown[ev.site].get(t.src[2], ()):
                            out.setdefault(t.src[1], (t.src[2], set()))[1].add(a)
        for site, (value, frames) in sorted(out.items()):
            if len(frames) == 1:
                data = {"site": hx(site), "value": value, "frame": hx(next(iter(frames)))}
                rid = f"sprite_frame_use:{hx(site)}"
                yield self.rec("sprite_frame_use", rid, "derived", data, [f"ins:{hx(site)}"])


def _order(n: Node) -> tuple[int, str]:
    kinds = ("machine", "table", "sid", "commands", "elem", "fetch", "cell", "in")
    return kinds.index(n[0]), str(n[1:])


def _name(n: Node) -> str:
    return ":".join(hx(x) if isinstance(x, int) and x > 8 else str(x) for x in n)
