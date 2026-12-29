"""The `stream_languages` pass: a command table and its streams as one small language,
so that the renderer can write the data as commands.

One `stream_language` record per `command_table`: every command with the role of each byte it
takes and with how it leaves the stream, and every stretch of data the language explains whole.
`stream_walk` gives the streams it could follow. Here come those whose addresses go through cells
or stand in a table of addresses: an entry counts only while each stream it names ends with a
command of its own right where another begins, so data that merely decodes is not taken.
Addresses only, no names (`render/language_names.py`).
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any

from rc64.analyze.base import Pass, RunContext, StoreView
from rc64.analyze.finish import command_roles
from rc64.analyze.finish.command_roles import Does, Roles
from rc64.analyze.finish.pointer_sources import Copies, Source
from rc64.analyze.util import decoder, hx, image, parse_hex
from rc64.store.records import Record

LEAVES = ("end", "next", "restart", "jump", "return")
MAX_STREAM = 4096  # commands of one stream
MAX_ENTRIES = 256


@dataclass
class Language:
    table: Record
    commands: list[dict[str, Any]]
    by: dict[int, dict[str, Any]] = field(default_factory=dict)
    other: dict[str, Any] | None = None
    known: dict[int, int] = field(default_factory=dict)  # start -> end, walked
    found: dict[int, int] = field(default_factory=dict)  # start -> end, from address tables
    lists: list[tuple[int, int]] = field(default_factory=list)  # the word lists walked
    words: dict[int, tuple[int, str]] = field(default_factory=dict)  # table -> entries, to

    def cmd(self, v: int) -> dict[str, Any] | None:
        return self.by.get(v, self.other)


class StreamLanguages(Pass):
    name = "stream_languages"
    stage = "finish"
    needs = frozenset({"ins", "block", "routine", "object"})
    uses = frozenset({"command_table", "stream_object", "stream_conflict"})
    produces = frozenset({"stream_language"})

    def run(self, view: StoreView, ctx: RunContext) -> Iterable[Record]:
        tables = view.of("command_table")
        if not tables:
            return
        self.img, dec = image(view), decoder(view)
        blocks = {parse_hex(b.data["start"]): b for b in view.of("block")}
        self.code: set[int] = set()
        for r in view.of("ins"):
            a = parse_hex(r.data["stored_at"] if r.data.get("stored_at") else r.data["addr"])
            self.code.update(range(a, a + int(r.data["len"])))
        self.copies = Copies(dec, blocks, self.img)
        fetches: dict[int, int] = {}
        for t in tables:
            f = t.data["fetch"]
            if str(f.get("routine", "")).startswith("r:"):
                fetches[parse_hex(f["routine"][2:])] = int(f.get("step", 1))
        roles = Roles(dec, blocks, view.of("routine"), self.copies, fetches)
        langs = [Language(t, self._commands(t, roles)) for t in tables]
        for g in langs:
            g.by = {c["value"]: c for c in g.commands if "value" in c}
            g.other = next((c for c in g.commands if "range" in c), None)
            for s in view.of("stream_object"):
                if s.data["table"] != g.table.id:
                    continue
                span = parse_hex(s.data["start"]), parse_hex(s.data["end"])
                if s.data["kind"] == "word_list":
                    g.lists.append(span)
                elif self._ends(g, *span):
                    g.known[span[0]] = span[1]
        self.listed = {s for g in langs for s, _ in g.lists}  # (no address table runs into one)
        for g in langs:
            self._from_lists(g)
            self._from_tables(g)
        for g in langs:
            for h in langs:
                if g is not h:
                    self._settle(g, h)
        for g in langs:
            self._pointer_tables(g)
            if g.known or g.found:
                yield self._record(g)

    # ---- the commands -------------------------------------------------------------------------

    def _commands(self, t: Record, roles: Roles) -> list[dict[str, Any]]:
        site, top = parse_hex(t.data["site"]), parse_hex(t.data["top"])
        cells = [parse_hex(p) for p in t.data["fetch"]["pointers"]]
        pointers = {*cells, *(p + 1 for p in cells)}
        voices = roles.voices(site)
        guards = roles.guards(site)
        paths = {
            n: roles.paths(parse_hex(c["handler"]), top, pointers, voices)
            for n, c in enumerate(t.data["commands"])
        }
        every: list[Does] = [p for ps in paths.values() for p in ps]
        times = command_roles.counted(every, roles.counters(site))
        out = []
        for n, c in enumerate(t.data["commands"]):
            value = c.get("value")
            new: dict[str, Any] = {k: c[k] for k in ("value", "range", "args") if k in c}
            effect = c["effect"]
            if effect == "plain" and paths[n]:
                if all(p.moves for p in paths[n]):
                    effect = "restart"
                elif c["continues"] == ["exit"] and not c["args"] and command_roles.clears(
                    paths[n], guards, value
                ):  # fmt: skip
                    effect = "end"  # (nothing calls the interpreter for this stream any more)
            new["effect"] = effect
            got: list[str | None] = [
                command_roles.role_of(paths[n], ("arg", k), times) for k in range(c["args"] or 0)
            ]
            if c.get("target") and effect in ("jump", "call"):
                got[c["target"]["lo"]], got[c["target"]["hi"]] = "target_lo", "target_hi"
            new["roles"] = got
            if "range" in c:
                new["opcode"] = command_roles.role_of(paths[n], ("op",), times)
            if act := command_roles.action(paths[n], value):
                new["does"] = act
            if c["continues"] == ["exit"] and effect == "plain":
                new["waits"] = True  # (the player leaves: the next command comes a time later)
            out.append(new)
        return out

    # ---- the streams --------------------------------------------------------------------------

    def _ends(self, g: Language, s: int, e: int) -> bool:
        """[s, e) is whole commands."""
        a = s
        while a < e:
            c = g.cmd(self.img.byte(a))
            if c is None or c["args"] is None:
                return False
            a += 1 + c["args"]
        return a == e

    def _decode(self, g: Language, s: int) -> set[int] | None:
        """The addresses of the commands of the stream at `s` and the address after it, up to
        the first that leaves it; None when it is no stream."""
        a, out = s, {s}
        for _ in range(MAX_STREAM):
            c = g.cmd(self.img.byte(a)) if self._data(a) else None
            if c is None or c["args"] is None or c["effect"] in ("call", "jump"):
                return None
            after = a + 1 + c["args"]
            if not all(self._data(x) for x in range(a, after)):
                return None
            out.add(after)
            if c["effect"] in LEAVES:
                return out
            a = after
        return None

    def _data(self, a: int) -> bool:
        return a <= 0xFFFF and self.img.loaded(a) and a not in self.code

    def _sources(self, g: Language) -> list[Source]:
        f = g.table.data["fetch"]["pointers"]
        return sorted({s for p in f for s in self.copies.sources(parse_hex(p))})

    def _word(self, at: int) -> int:
        return self.img.byte(at) | self.img.byte(at + 1) << 8

    def _from_lists(self, g: Language) -> None:
        """The streams a walked sequence names, where two walks read the bytes differently and
        `stream_walk` kept neither (`_settle` says whose they are)."""
        inner: dict[int, set[int]] = {}
        for s, e in g.lists:
            for a in range(s, e, 2):
                w = self._word(a)
                got = None if w in g.known else self._decode(g, w)
                if got is not None:
                    inner[w] = got
        starts = {*inner, *g.known}
        for w, got in inner.items():
            g.found[w] = min([a for a in got if a in starts and a > w], default=max(got))

    def _from_tables(self, g: Language) -> None:
        """The streams the addresses in tables and constants name, while they stand end to end."""
        srcs = self._sources(g)
        bases = {s.at for s in srcs if s.kind != "value"} | self.listed
        picked: list[list[int]] = []
        inner: dict[int, set[int]] = {}
        listed = dict(g.found)
        for s in srcs:
            if s.kind == "value":
                entries = [s.at]
            elif s.kind == "word":
                entries = [self._word(s.at)] if self._data(s.at) else []
            else:
                entries = []
                for a in range(s.at, s.at + 2 * MAX_ENTRIES, 2):
                    if not (self._data(a) and self._data(a + 1)) or (a != s.at and a in bases):
                        break
                    entries.append(self._word(a))
            row: list[int] = []
            for w in entries:
                got = inner.get(w) or self._decode(g, w)
                if got is None or not self._apart(w, got, inner):
                    break
                inner[w] = got
                row.append(w)
            picked.append(row)
        ends = {w: max(got) for w, got in inner.items()}
        # an entry whose stream touches no other ends its table: nothing shows it is one
        while True:
            starts = {w for row in picked for w in row}
            stop = {ends[w] for w in starts}
            loose = {w for w in starts if w not in stop and ends[w] not in starts
                     and w not in g.known and w not in listed}  # fmt: skip
            if not loose:
                break
            picked = [row[: next((n for n, w in enumerate(row) if w in loose), len(row))]
                      for row in picked]  # fmt: skip
        g.found = {w: ends[w] for w in starts if w not in g.known} | listed

    @staticmethod
    def _apart(w: int, got: set[int], others: dict[int, set[int]]) -> bool:
        """The stream at `w` shares no byte with another: one that runs on into the start of the
        next has not ended with a command of its own."""
        end = max(got)
        return all(w == o or end <= o or max(x) <= w for o, x in others.items())

    @staticmethod
    def _settle(g: Language, h: Language) -> None:
        """A stream two languages claim belongs to the one whose other streams it touches."""

        def touches(x: Language, s: int, e: int) -> bool:
            have = {**x.known, **x.found}
            return any(o != s and (end == s or o == e) for o, end in have.items())

        spans = {**h.known, **h.found}
        for s, e in sorted({**g.known, **g.found}.items()):
            if not any(o < e and s < end for o, end in spans.items()):
                continue
            here, there = touches(g, s, e), touches(h, s, spans.get(s, e))
            if not here or there:
                g.known.pop(s, None)
                g.found.pop(s, None)
            if not there or here:
                for o in [o for o, end in spans.items() if o < e and s < end]:
                    h.known.pop(o, None)
                    h.found.pop(o, None)
                    spans.pop(o)

    def _pointer_tables(self, g: Language) -> None:
        """The tables whose entries are the streams' addresses, and those of the word lists."""
        streams = {**g.known, **g.found}
        lists = {s for s, _ in g.lists}
        fills = [parse_hex(x["pointer"]) for x in g.table.data.get("lists", [])]
        srcs = [(s, "stream") for s in self._sources(g)]
        srcs += [(s, "list") for q in fills for s in self.copies.sources(q)]
        bases = {s.at for s, _ in srcs if s.kind != "value"}
        joined: dict[int, int] = {}
        for s, to in sorted(srcs, key=lambda x: x[0].at):
            want: Any = streams if to == "stream" else lists
            if s.kind == "value":
                continue
            n = 0
            while n < (1 if s.kind == "word" else MAX_ENTRIES):
                a = s.at + 2 * n
                if (n and a in bases) or not (self._data(a) and self._data(a + 1)):
                    break
                if self._word(a) not in want:
                    break
                n += 1
            if not n or any(a <= s.at < b for a, b in [*streams.items(), *g.lists]):
                continue
            before = g.words.get(s.at - 2)
            if s.kind == "word" and before and before[1] == to:  # (copied byte by byte)
                joined[s.at] = joined.get(s.at - 2, s.at - 2)
                g.words[joined[s.at]] = (g.words[joined[s.at]][0] + 1, to)
                g.words[s.at] = (0, to)
            else:
                g.words[s.at] = (n, to)
        g.words = {s: w for s, w in g.words.items() if w[0]}

    def _record(self, g: Language) -> Record:
        site = g.table.data["site"]
        data = {
            "table": g.table.id,
            "commands": g.commands,
            "streams": [
                {"start": hx(s), "end": hx(e), "how": "walk" if s in g.known else "table"}
                for s, e in sorted({**g.known, **g.found}.items())
            ],
            "lists": [{"start": hx(s), "end": hx(e)} for s, e in sorted(g.lists)],
            "tables": [{"start": hx(s), "count": n, "to": to}
                       for s, (n, to) in sorted(g.words.items())],
        }  # fmt: skip
        return self.rec("stream_language", f"stream_language:{site}", "inferred", data,
                        [g.table.id])  # fmt: skip
