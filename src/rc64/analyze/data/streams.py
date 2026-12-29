"""`stream_walk`: bound command streams by decoding them with their interpreter's grammar.

A `command_table` says how many argument bytes each command takes and what it does to the
fetch pointer. From every start value of that pointer the walk reads a command, skips its
arguments and follows its effect, so patterns, scripts and the word lists between them get
extents and edges without a trace. Anything it cannot decode stops the walk with an unknown.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any

from rc64.analyze.base import Pass, RunContext, StoreView
from rc64.analyze.util import decoder, hx, image, parse_hex
from rc64.store.records import Record, weakest

MAX_STEPS = 20000  # commands decoded from one root
INDEXED = {"abx": "x", "zpx": "x", "aby": "y", "zpy": "y"}
A_CHANGED = frozenset(
    {"txa", "tya", "pla", "adc", "sbc", "and", "ora", "eor", "asl", "lsr", "rol", "ror", "jsr"}
)
REG_CHANGED = {
    "x": frozenset({"ldx", "inx", "dex", "tax", "tsx"}),
    "y": frozenset({"ldy", "iny", "dey", "tay"}),
}


@dataclass
class Cmd:
    args: int | None
    effect: str
    handler: str | None = None
    target: dict[str, int] | None = None
    claimed: bool = False  # the count came from a format claim


@dataclass
class Grammar:
    id: str  # the command table, or the claim when there is no table
    authority: str
    values: dict[int, Cmd]
    default: Cmd | None
    kind: str
    pointers: list[int]
    lists: dict[int, list[int]]  # fetch pointer -> list pointers that fill it
    supports: list[str] = field(default_factory=list)
    starts: list[int] = field(default_factory=list)  # a claim's own start

    def cmd(self, value: int) -> Cmd | None:
        return self.values.get(value, self.default)


@dataclass
class Root:
    id: str
    grammar: Grammar
    authority: str
    supports: list[str]
    seq: list[tuple[int, str]] = field(default_factory=list)  # (address, role) in read order
    claimed: bool = False
    lost: bool = False  # the walk ran into code or out of memory: it was never a stream
    edges: list[str] = field(default_factory=list)


def _keys(key: str) -> list[int] | None:
    """`$80`, `$80-$8F`: the command values a grammar key covers (`other` gives None)."""
    if key == "other":
        return None
    lo, _, hi = key.partition("-")
    return list(range(parse_hex(lo), parse_hex(hi or lo) + 1))


class StreamWalk(Pass):
    name = "stream_walk"
    needs = frozenset({"pointer", "command_table", "image"})
    uses = frozenset({"ins", "proposal_claim", "block", "xref"})
    produces = frozenset({"stream_object", "stream_edge", "stream_conflict"})

    def run(self, view: StoreView, ctx: RunContext) -> Iterable[Record]:
        self.view = view
        self.img = image(view)
        self.code: set[int] = set()
        for r in view.of("ins"):
            if r.authority != "inferred":
                a = parse_hex(r.data["stored_at"] if r.data.get("stored_at") else r.data["addr"])
                self.code.update(range(a, a + int(r.data["len"])))
        self.dec = decoder(view)
        self.blocks = {parse_hex(b.data["start"]): b for b in view.of("block")}
        self.block_at = {
            parse_hex(a): start for start, b in self.blocks.items() for a in b.data["ins"]
        }
        self.preds: dict[int, list[int]] = {}
        for at, b in self.blocks.items():
            for d, kind in b.data.get("succ", []):
                if kind in ("fallthrough", "branch", "jump"):
                    self.preds.setdefault(parse_hex(d), []).append(at)
        self.out: dict[str, Record] = {}
        self.edges: dict[str, Record] = {}
        self.starts: dict[int, set[str]] = {}  # stream start -> the roots that reached it
        self.list_starts: set[int] = set()
        roots: list[Root] = []
        for g in self._grammars():
            for root, start, cursor in self._roots(g):
                self.cur = root
                self._walk(root, start, cursor)
                roots.append(root)
        # a walk that ran into proven code or off loaded memory decoded something that is not
        # a stream of this interpreter (a scratch pointer's other use): nothing of it is kept
        kept = {e for w in roots if not w.lost for e in w.edges}
        for w in roots:
            if w.lost:
                w.seq = []
                for e in w.edges:
                    if e not in kept:
                        self.edges.pop(e, None)
                for rs in self.starts.values():
                    rs.discard(w.id)
        self.starts = {a: rs for a, rs in self.starts.items() if rs}
        yield from self._objects(roots)
        yield from self.edges.values()
        yield from self.out.values()

    # ---- grammars ------------------------------------------------------------------------------

    def _grammars(self) -> list[Grammar]:
        out: list[Grammar] = []
        for t in self.view.of("command_table"):
            values: dict[int, Cmd] = {}
            default: Cmd | None = None
            for c in t.data["commands"]:
                cmd = Cmd(c["args"], c["effect"], c["handler"], c.get("target"))
                if "value" in c:
                    values[int(c["value"])] = cmd
                else:
                    default = cmd
            lists: dict[int, list[int]] = {}
            for entry in t.data.get("lists", []):
                for p in entry["fills"]:
                    lists.setdefault(parse_hex(p), []).append(parse_hex(entry["pointer"]))
            out.append(
                Grammar(
                    t.id,
                    t.authority,
                    values,
                    default,
                    "music" if t.data.get("sink") == "sid" else "command_stream",
                    [parse_hex(p) for p in t.data["fetch"]["pointers"]],
                    lists,
                    [t.id],
                )
            )
        for claim in self.view.of("proposal_claim"):
            if claim.data["command"] != "format":
                continue
            g = claim.data["grammar"]
            cmds = g.get("commands") if isinstance(g.get("commands"), dict) else {}
            hs = {c.get("handler") for c in cmds.values() if isinstance(c, dict)} - {None}
            match = [
                t for t in out
                if t.id in claim.supports
                or hs & {c.handler for c in [*t.values.values(), t.default] if c}
            ]  # fmt: skip
            if not match and len(out) == 1 and not hs:
                match = out[:1]
            if match:
                self._merge(match[0], claim, cmds)
            else:
                out.append(self._own(claim, cmds, g))
        return out

    def _merge(self, g: Grammar, claim: Record, cmds: dict[str, Any]) -> None:
        """A claim fills the counts the handlers did not give; a derived count wins."""
        for key, c in sorted(cmds.items()):
            if not isinstance(c, dict) or not isinstance(c.get("args"), int):
                continue
            vals = _keys(key)
            for v in vals if vals is not None else [None]:
                have = g.default if v is None else g.cmd(v)
                if have is None or have.args is None:
                    new = Cmd(
                        int(c["args"]),
                        c.get("effect") or (have.effect if have else "plain"),
                        have.handler if have else c.get("handler"),
                        have.target if have else None,
                        claimed=True,
                    )
                    if v is None:
                        g.default = new
                    else:
                        g.values[v] = new
                    if claim.id not in g.supports:
                        g.supports.append(claim.id)
                elif have.args != int(c["args"]):
                    rid = f"stream_conflict:grammar:{claim.id}:{key}"
                    self.out[rid] = self.rec(
                        "stream_conflict",
                        rid,
                        "derived",
                        {
                            "kind": "grammar",
                            "command": key,
                            "derived": have.args,
                            "claimed": int(c["args"]),
                            "table": g.id,
                            "claim": claim.id,
                        },
                        [g.id, claim.id],
                    )

    def _own(self, claim: Record, cmds: dict[str, Any], g: dict[str, Any]) -> Grammar:
        values: dict[int, Cmd] = {}
        default: Cmd | None = None
        for key, c in cmds.items():
            if not isinstance(c, dict):
                continue
            n = c.get("args")
            cmd = Cmd(n if isinstance(n, int) else None, c.get("effect") or "plain", claimed=True)
            vals = _keys(key)
            if vals is None:
                default = cmd
            for v in vals or []:
                values[v] = cmd
        kind = "music" if g.get("kind") == "music" else "command_stream"
        return Grammar(
            claim.id, "inferred", values, default, kind, [], {}, [claim.id],
            [parse_hex(claim.data["start"])],
        )  # fmt: skip

    # ---- starts --------------------------------------------------------------------------------

    def _values(self, cell: int) -> tuple[list[int], str, list[str]]:
        p = self.view.get(f"pointer:{hx(cell)}")
        if p is None:
            return [], "derived", []
        vals = {parse_hex(v) for v in p.data.get("values", [])}
        vals |= {parse_hex(w["target"]) for w in p.data.get("writers", []) if w.get("target")}
        auth, sup = p.authority, [p.id]
        copied, cauth, csup = self._copied(cell)
        if copied:  # a scratch pointer has other writers too: every start is tried
            vals |= set(copied)
            auth, sup = weakest(auth, cauth), [*sup, *csup]
        return sorted(vals), auth, sup

    def _copied(self, cell: int) -> tuple[list[int], str, list[str]]:
        """Start values a table copy gives the pointer: `LDA tbl,Y / STA cells,Y` over a range
        that covers both of its bytes (how a player sets one pointer per voice)."""
        vals: set[int] = set()
        sup: list[str] = []
        auth = "derived"
        written = [
            (parse_hex(lo), parse_hex(hi))
            for x in self.view.of("xref")
            if x.data["kind"] in ("write", "modify") and x.data["bounded"]
            for lo, hi in x.data["ranges"]
        ]
        for x in self.view.of("xref"):
            d = x.data
            if d["kind"] != "write" or d["mode"] not in INDEXED or not d["bounded"]:
                continue
            spans = [(parse_hex(lo), parse_hex(hi)) for lo, hi in d["ranges"]]
            if not all(any(lo <= c < hi for lo, hi in spans) for c in (cell, cell + 1)):
                continue
            off = cell - parse_hex(d["base"])
            wide = sum(hi - lo for lo, hi in spans) > 32
            if wide and off >= 8:
                continue  # an index with no bound: only the first few cells are believed
            for table in self._sources(parse_hex(d["site"]), INDEXED[d["mode"]]):
                at = table + off
                if not (0 <= at < 0xFFFF and self.img.loaded(at) and self.img.loaded(at + 1)):
                    continue
                vals.add(self.img.byte(at) | self.img.byte(at + 1) << 8)
                sup.append(x.id)
                if wide or any(lo < at + 2 and at < hi for lo, hi in written):
                    auth = "inferred"  # the table itself is written: its bytes may differ
                auth = weakest(auth, x.authority)
        return sorted(vals), auth, sorted(set(sup))

    def _sources(self, site: int, reg: str) -> list[int]:
        """The tables `A` was loaded from (indexed by `reg`) when it is stored at `site`,
        looking back through the block and, at its top, one block further."""

        def back(seq: list[int]) -> list[int] | None:
            for a in reversed(seq):
                ins = self.dec.at(a)
                if ins.mnemonic == "lda":
                    ok = INDEXED.get(ins.mode) == reg
                    return [int(ins.operand or 0)] if ok else []
                if ins.mnemonic in A_CHANGED or ins.mnemonic in REG_CHANGED[reg]:
                    return []
            return None  # nothing in this block touches A

        start = self.block_at.get(site)
        if start is None:
            return []
        seq = [parse_hex(a) for a in self.blocks[start].data["ins"]]
        got = back(seq[: seq.index(site)])
        if got is not None:
            return got
        out: list[int] = []
        for q in self.preds.get(start, []):
            more = back([parse_hex(a) for a in self.blocks[q].data["ins"]])
            if not more:
                return []
            out += more
        return out

    def _roots(self, g: Grammar) -> list[tuple[Root, int | None, int | None]]:
        out: list[tuple[Root, int | None, int | None]] = []
        for s in g.starts:
            out.append((Root(f"{g.id}@{hx(s)}", g, "inferred", list(g.supports)), s, None))
        for p in g.pointers:
            svals, sauth, ssup = self._values(p)
            cursors: list[tuple[int | None, str, list[str]]] = []
            for q in g.lists.get(p, []):
                lvals, lauth, lsup = self._values(q)
                cursors += [(v, lauth, lsup) for v in lvals]
            none: list[int | None] = [None]
            for sv in svals or none:
                for cur, lauth, lsup in cursors or [(None, "derived", [])]:
                    if sv is None and cur is None:
                        continue
                    auth = weakest(g.authority, sauth if sv is not None else "derived", lauth)
                    rid = f"{g.id}@{hx(sv) if sv is not None else '-'}" + (
                        f"+{hx(cur)}" if cur is not None else ""
                    )
                    out.append((Root(rid, g, auth, [*g.supports, *ssup, *lsup]), sv, cur))
        return out

    # ---- the walk ------------------------------------------------------------------------------

    def _stop(self, kind: str, at: int, why: str, settle: str) -> None:
        u = self.unknown(kind, hx(at), why, settle, "inferred")
        self.out[u.id] = u

    def _readable(self, at: int, n: int, what: str) -> bool:
        ok = self._readable1(at, n, what)
        if not ok:
            self.cur.lost = True
        return ok

    def _readable1(self, at: int, n: int, what: str) -> bool:
        for a in range(at, at + n):
            if not 0 <= a <= 0xFFFF or not self.img.loaded(a):
                self._stop("unloaded", a, f"{what} at {hx(at)} is not in loaded memory",
                           "a snapshot or trace that has the memory")  # fmt: skip
                return False
            if a in self.code:
                self._stop("in_code", a, f"{what} at {hx(at)} is inside proven code",
                           "the stream's real start, or a directive")  # fmt: skip
                return False
        return True

    def _edge(self, kind: str, src: int, dst: int, ops: tuple[int, int], root: Root) -> None:
        rid = f"stream_edge:{hx(src)}>{hx(dst)}:{kind}"
        root.edges.append(rid)
        self.edges.setdefault(
            rid,
            self.rec(
                "stream_edge",
                rid,
                root.authority,
                {
                    "from": hx(src),
                    "to": hx(dst),
                    "kind": kind,
                    "operands": [hx(ops[0]), hx(ops[1])],
                    "table": root.grammar.id,
                },
                root.grammar.supports,
            ),
        )

    def _word(self, root: Root, cursor: int) -> int | None:
        """The stream the next list entry names; the entry is marked as read."""
        if not self._readable(cursor, 2, "the word-list entry"):
            return None
        target = self.img.byte(cursor) | self.img.byte(cursor + 1) << 8
        root.seq += [(cursor, "word"), (cursor + 1, "word")]
        self._edge("list", cursor, target, (cursor, cursor + 2), root)
        return target

    def _walk(self, root: Root, start: int | None, cursor: int | None) -> None:
        g = root.grammar
        if cursor is not None:
            self.list_starts.add(cursor)
        pos = start
        if pos is None:
            assert cursor is not None
            pos = self._word(root, cursor)
            cursor += 2
        calls: list[int] = []
        seen: set[tuple[int, int | None, tuple[int, ...]]] = set()
        for _ in range(MAX_STEPS):
            if pos is None or (pos, cursor, tuple(calls)) in seen:
                return
            if not self._readable(pos, 1, "the stream"):
                return
            seen.add((pos, cursor, tuple(calls)))
            if not root.seq or root.seq[-1][0] + 1 != pos or root.seq[-1][1] == "word":
                self.starts.setdefault(pos, set()).add(root.id)
            value = self.img.byte(pos)
            cmd = g.cmd(value)
            if cmd is None or cmd.args is None:
                where = f"the handler at {cmd.handler}" if cmd and cmd.handler else "no handler"
                self._stop(
                    "command", pos,
                    f"command ${value:02X} at {hx(pos)} has no known argument count ({where})",
                    "`rc64 propose format` with the argument count",
                )  # fmt: skip
                return
            n = cmd.args
            if n and not self._readable(pos + 1, n, f"an argument of the command at {hx(pos)}"):
                return
            root.claimed = root.claimed or cmd.claimed
            root.seq += [(pos, "cmd"), *((pos + 1 + k, "arg") for k in range(n))]
            after = pos + 1 + n
            if cmd.effect in ("jump", "call"):
                t = cmd.target
                if not t or max(t["lo"], t["hi"]) >= n:
                    self._stop("target", pos, f"the {cmd.effect} at {hx(pos)} takes its target "
                               "from bytes the analysis could not place",
                               "`rc64 propose format` naming the target bytes")  # fmt: skip
                    return
                dst = self.img.byte(pos + 1 + t["lo"]) | self.img.byte(pos + 1 + t["hi"]) << 8
                lo = pos + 1 + min(t["lo"], t["hi"])
                self._edge(cmd.effect, pos, dst, (lo, lo + 2), root)
                if cmd.effect == "call":
                    calls.append(after)
                pos = dst
            elif cmd.effect == "next":
                if cursor is None:
                    self._stop("list", pos, f"the command at {hx(pos)} loads the next stream "
                               "from a list whose start is not known",
                               "the list pointer's value (a trace, or a directive)")  # fmt: skip
                    return
                pos = self._word(root, cursor)
                if pos is not None:
                    self._edge("next", after - 1 - n, pos, (cursor, cursor + 2), root)
                cursor += 2
            elif cmd.effect == "return" and calls:
                pos = calls.pop()
            elif cmd.effect in ("end", "return"):
                return
            else:
                pos = after

    # ---- objects -------------------------------------------------------------------------------

    def _objects(self, roots: list[Root]) -> Iterable[Record]:
        marks: dict[int, tuple[str, str]] = {}  # address -> (reading, first root)
        by: dict[int, set[str]] = {}
        drop: set[int] = set()
        byid = {r.id: r for r in roots}
        for root in roots:
            for a, role in root.seq:
                reading = role if role == "word" else f"{role}:{root.grammar.id}"
                by.setdefault(a, set()).add(root.id)
                have = marks.setdefault(a, (reading, root.id))
                if have[0] == reading or a in drop:
                    continue
                # two walks read this byte differently: neither reading is claimed from here to
                # the end of the shorter walk's run
                other = byid[have[1]]
                ends = [self._run_end(r.seq, a) for r in (other, root)]
                drop.update(range(a, min(ends)))
                rid = f"stream_conflict:{hx(a)}"
                self.out[rid] = self.rec(
                    "stream_conflict",
                    rid,
                    "derived",
                    {
                        "kind": "decode",
                        "addr": hx(a),
                        "walks": [other.id, root.id],
                        "readings": [have[0].split(":")[0], role],
                        "end": hx(min(ends)),
                    },
                    sorted({*other.supports, *root.supports}),
                )
        for a in drop:
            marks.pop(a, None)
        cuts = set(self.starts) | self.list_starts
        cur: list[int] = []
        order: list[int | None] = [*sorted(marks), None]
        for at in order:
            brk = (
                at is None
                or not cur
                or at != cur[-1] + 1
                or at in cuts
                or (marks[at][0] == "word") != (marks[cur[-1]][0] == "word")
                or marks[at][0].split(":", 1)[1:] != marks[cur[-1]][0].split(":", 1)[1:]
            )
            if brk and cur:
                yield self._object(cur, marks, by, byid)
                cur = []
            if at is not None:
                cur.append(at)

    @staticmethod
    def _run_end(seq: list[tuple[int, str]], a: int) -> int:
        have = {x for x, _ in seq}
        while a in have:
            a += 1
        return a

    def _object(
        self,
        run: list[int],
        marks: dict[int, tuple[str, str]],
        by: dict[int, set[str]],
        byid: dict[str, Root],
    ) -> Record:
        start, end = run[0], run[-1] + 1
        reached = sorted({r for a in run for r in by[a]})
        roots = [byid[r] for r in reached]
        g = roots[0].grammar
        word = marks[start][0] == "word"
        auth = weakest(*(r.authority for r in roots))
        if any(r.claimed for r in roots):
            auth = "inferred"
        data: dict[str, Any] = {
            "start": hx(start),
            "end": hx(end),
            "kind": "word_list" if word else g.kind,
            "size_evidence": "grammar",
            "table": g.id,
            "walks": reached,
        }
        if word:
            data["stride"] = 2
        return self.rec(
            "stream_object",
            f"stream:{hx(start)}",
            auth,
            data,
            sorted({s for r in roots for s in r.supports}),
        )
