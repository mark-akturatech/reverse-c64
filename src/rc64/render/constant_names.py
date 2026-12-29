"""What the entries of an index set are called: from what the facts, the data
pass and the architect already say, first source first. Nothing here makes a name up: an entry
no source names stays a number, and one that only repeats its value is no name.

1. `_constants` overrides (`{set, value}`), a person's word.
2. The architect's state names of the set's machine.
3. The data pass: `asset.elements.entries` and `_formats.values[].name`.
4. The data pass's own words: an index said as `side (0 light, 1 dark)`, a format value whose
   meaning is a short plain phrase (`end of the tune: stop`), nothing it calls a guess.
5. The text a table of addresses reaches (`MSG_WHICH_ICON_WILL_YOU_HEAL`).
6. The label of the routine or object such an entry reaches, when it is not a tool name.
7. The hardware: a SID voice's offset."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from rc64.analyze.finish.text_values import decode_text
from rc64.analyze.util import hx, parse_hex
from rc64.facts import Facts

TOOL = re.compile(r"^(sub|lbl|dat|u|l|zp|snd|irq|copy_to|screen_data)_(.*_)?[0-9a-f]{2,4}$"
                  r"|_(?=[0-9a-f]*[0-9])[0-9a-f]{4}$", re.I)  # fmt: skip
CONST = re.compile(r"^[A-Z][A-Z0-9]*(_[A-Z0-9]+)+$")
STOP = {"THE", "A", "AN", "IS", "ARE"}
TAIL = {"OF", "TO", "AT", "IN", "ON", "FOR", "AND", "WITH", "BE", "WAS", "WILL", "BY", "OR", "THAT"}
HEDGE = re.compile(r"hypothes|probabl|unknown|perhaps|maybe|\?", re.I)
GENERIC = {"COMMAND", "ROW", "BYTE", "VALUE", "SEQUENCE", "LIST", "TABLE", "DATA"}
SINGULAR = {"LIST", "TABLE", "DATA", "ADDR", "PTR", "LO", "HI"}
MAX_WORDS = 6
MAX_TEXT = 48
VOICES = {0: "SID_VOICE_1", 7: "SID_VOICE_2", 14: "SID_VOICE_3"}


@dataclass
class Named:
    names: dict[int, str] = field(default_factory=dict)  # value -> constant
    stem: str = ""
    count: tuple[str, int] | None = None  # `<NOUN>_COUNT` and its value
    what: str = ""  # what the values number, for the comment above the block
    reaches: dict[int, str] = field(default_factory=dict)  # value -> what it selects (wanted list)
    flagged: bool = False  # bit 7 of a value is a flag the table read drops
    whole: bool = False  # show every name, not only those the code uses


def words(text: str, limit: int = MAX_WORDS) -> list[str]:
    """The words of a phrase or a message, in upper case, without articles."""
    text = re.sub(r"\{\$..\}", " ", text)
    text = re.sub(r"\([^)]*\)", " ", text) if re.sub(r"\([^)]*\)", " ", text).strip() else text
    got = [w for w in re.findall(r"[A-Z0-9]+", text.upper().replace("'", "")) if w not in STOP]
    if got[:1] == ["IT"] and re.match(r"\s*it is\b", text, re.I) and len(got) > 1:
        got = got[1:]
    out = got[:limit]
    while len(out) > 1 and len(got) > limit and out[-1] in TAIL:
        out.pop()
    return out


def tool_name(name: str) -> bool:
    return bool(TOOL.search(name))


def made_up(facts: Facts) -> set[str]:
    """The labels the tools made (`dat_1f00`, `sprites_2000`): they say an address, no meaning."""
    got: set[str] | None = facts.memo.get("tool_labels")
    if got is None:
        tiers = ("auto", "derived")
        got = {str(r.data["name"]) for r in facts.of("label") if r.data.get("tier") in tiers}
        facts.memo["tool_labels"] = got
    return got


def label_words(name: str) -> list[str]:
    """A label's words without its role prefixes (`snd__pick_up` -> PICK UP)."""
    return [w for w in name.split("__")[-1].upper().split("_") if w]


class Namer:
    def __init__(self, facts: Facts, labels: dict[int, str]) -> None:
        self.f = facts
        self.labels = {a: n for a, n in labels.items() if n not in made_up(facts)}
        self.read = facts.image.read
        sem = facts.semantics
        prog = sem.get("_program")
        arch = (prog.get("architecture") if isinstance(prog, dict) else None) or {}
        self.machines = {m["machine"]: m for m in arch.get("state_machines") or []}
        self.formats: dict[str, dict[str, Any]] = {
            k: v for k, v in (sem.get("_formats") or {}).items() if isinstance(v, dict)
        }
        self.elements: dict[int, dict[str, Any]] = {}
        for key, rec in sem.items():
            asset = rec.get("asset") if isinstance(rec, dict) else None
            e = asset.get("elements") if isinstance(asset, dict) else None
            if isinstance(e, dict) and re.match(r"^[du]:\$[0-9A-F]{4}$", key):
                self.elements[parse_hex(key[2:])] = e
        self.texts = sorted(
            (parse_hex(s["start"]), parse_hex(s["end"]), s)
            for t in facts.of("text_value")
            for s in t.data["strings"]
        )
        self.pairs = {
            parse_hex(a.data["start"]): parse_hex(a.data["pair"])
            for a in facts.of("accessor")
            if a.data.get("pair") and a.data.get("part") == "lo"
        }
        self.code = {parse_hex(r.data["entry"]) for r in facts.of("routine")}

    def named(self, rec: Any) -> Named:
        d = rec.data
        out = Named()
        tables = [(parse_hex(t["base"]), int(t["scale"])) for t in d["tables"]]
        for m in d.get("machines", []):
            self._machine(out, m)
        if not out.names:
            self._elements(out, tables, d["members"])
        if not out.names:
            self._format(out, d)
        several = any(m["value"] for m in d["members"])  # (0 alone is as likely a plain 0)
        if d.get("sid_voice") and not out.names and several:
            out.names = dict(VOICES)
            out.what = "the offset of a voice's registers in the SID"
        if not out.names:
            self._reached(out, tables, d["members"])
        out.count = self._count(tables, d["members"])
        out.names = {v: n for v, n in out.names.items() if CONST.match(n)}
        twice = {n for n in out.names.values() if list(out.names.values()).count(n) > 1}
        out.names = {v: n for v, n in out.names.items() if n not in twice}
        return out

    # ---- the sources --------------------------------------------------------------------------

    def _machine(self, out: Named, machine: str) -> None:
        m = self.machines.get(machine)
        if m is None:
            return
        stem = str(m.get("name") or "").upper()
        for s in m.get("states") or []:
            name = str(s.get("name") or "")
            if isinstance(s.get("value"), int) and name:
                out.names.setdefault(s["value"], name if "_" in name else f"{stem}_{name}")
        out.stem, out.whole = stem, True
        out.what = f"the values of {str(m.get('name')).replace('_', ' ')}"

    def _noun(self, e: dict[str, Any]) -> tuple[str, list[str]]:
        text = str(e.get("index") or "")
        noun = text.split("(")[0].strip()
        if (of := re.fullmatch(r"([\w -]+) of (?:the |a |an )?([\w -]+)", noun)) is not None:
            noun = f"{of[2]} {of[1]}"  # (`cell of the tile`: a tile cell)
        got = words(noun)
        good = 0 < len(got) <= 3 and re.fullmatch(r"[A-Za-z0-9 _-]+", noun) is not None
        return noun, [w for w in got if w not in ("NUMBER", "INDEX")] if good else []

    def _elements(
        self, out: Named, tables: list[tuple[int, int]], members: list[dict[str, Any]]
    ) -> None:
        found: list[tuple[dict[int, str], str, str]] = []
        given: list[tuple[dict[int, str], str, str]] = []
        for base, scale in tables:
            e = self.elements.get(base)
            if e is None:
                continue
            noun, stem = self._noun(e)
            names = {
                int(x["value"]): str(x["name"])
                for x in e.get("entries") or []
                if isinstance(x, dict) and isinstance(x.get("value"), int) and x.get("name")
            }
            if names:
                given.append((names, noun, "_".join(stem)))
                continue
            if stem and scale == int(e.get("stride") or 1):
                inner = re.search(r"\((.*)\)", str(e.get("index") or ""))
                if inner and not HEDGE.search(inner.group(1)):
                    said = [re.fullmatch(r"\s*(\d+) ([A-Za-z][A-Za-z ]*)", p)
                            for p in inner.group(1).split(",")]  # fmt: skip
                    if len(said) == e.get("count") and all(said):
                        names = {int(m[1]): "_".join([*stem, *words(m[2])]) for m in said if m}
            if names:
                found.append((names, noun, "_".join(stem)))
        if not given:  # (a table read only at constant entries is cut into objects there)
            read = {b + k * m["value"] for b, k in tables for m in members}
            for a in sorted(read - {b for b, _k in tables}):
                e = self.elements.get(a) or {}
                given += [({int(x["value"]): str(x["name"])}, "", "")
                          for x in e.get("entries") or [] if isinstance(x, dict)
                          and isinstance(x.get("value"), int) and x.get("name")]  # fmt: skip
            if given:
                merged = {v: n for names, _w, _s in given for v, n in names.items()}
                given = [(merged, "", "")]
        found = given or found  # (names somebody chose, before those read from the index's words)
        if found and all(f[0] == found[0][0] for f in found):
            out.names, out.what, out.stem = dict(found[0][0]), found[0][1], found[0][2]
            out.whole = len(out.names) <= 16

    def _format(self, out: Named, d: dict[str, Any]) -> None:
        """A format's values: tied by the command table or the fetch it cites, or by the object
        it describes."""
        mine = {*d.get("command_tables", []), *(f"xref:{a}" for a in d.get("fetches", []))}
        objects = {f"{k}:{a}" for k in "du" for a in d.get("elements_of", [])}
        for name, f in sorted(self.formats.items()):
            if not (mine & set(f.get("cites") or []) or f.get("object") in objects):
                continue
            stem = [w for w in name.upper().split("_") if w]
            while len(stem) > 1 and stem[-1] in GENERIC:
                stem.pop()
            for v in f.get("values") or []:
                value = str(v.get("value") or "")
                if not re.fullmatch(r"\$[0-9A-F]{2}", value):
                    continue
                given = str(v.get("name") or "") or self._phrase(stem, str(v.get("meaning") or ""))
                if given:
                    out.names.setdefault(parse_hex(value), given)
            out.stem, out.what = "_".join(stem), f"{name.replace('_', ' ')} values"
            if out.names:
                return

    @staticmethod
    def _phrase(stem: list[str], meaning: str) -> str:
        """`end of the tune: stop` under TUNE -> TUNE_END; "" when it is a guess or too long."""
        if HEDGE.search(meaning):
            return ""
        got = words(re.split(r"[:;,(]", meaning)[0], 20)
        got = [w for w in got if w not in stem]
        while got and got[-1] in TAIL:
            got.pop()
        return "_".join([*stem, *got]) if 0 < len(got) <= 4 else ""

    def _reached(
        self, out: Named, tables: list[tuple[int, int]], members: list[dict[str, Any]]
    ) -> None:
        bases = set(tables)
        columns = [(b, b + 1, 2) for b, k in tables if k == 2 and (b + 1, 2) in bases]
        columns += [(lo, hi, 1) for lo, hi in self.pairs.items() if {(lo, 1), (hi, 1)} <= bases]
        if len(columns) != 1:
            return
        lo, hi, k = columns[0]
        # (`asl` drops bit 7, so a number with it set selects the same entry as without)
        at = {
            m["value"]: self.read(lo + (k * m["value"] & 0xFF))
            | self.read(hi + (k * m["value"] & 0xFF)) << 8
            for m in members
            if m["how"] not in ("count", "last")
        }
        # (messages stored one after the other: each ends where the next begins)
        entries = range(max(at, default=0) + 2)
        stops = {self.read(lo + k * v) | self.read(hi + k * v) << 8 for v in entries}
        said = {v: t for v, a in at.items() if (t := self._text(a, stops)) is not None}
        if len(said) > 1 and len(said) * 2 > len(at):  # (some may be pictures or rules)
            out.stem, out.what = "MSG", "the program's messages, by number"
            for v, t in said.items():
                out.reaches[v] = f'"{t.strip()}"'
                name = self.labels.get(at[v], "")
                got = label_words(name) if name and not tool_name(name) else []
                got = got or words(re.split(r"[.!?]", t.strip(" .!?"))[0])
                if got and v < 0x80:
                    out.names[v] = "_".join(["MSG", *got])
                elif got:
                    out.names.setdefault(v & 0x7F, "_".join(["MSG", *got]))
                    out.flagged = True
            return
        table = self.labels.get(lo, "")
        stem = [] if tool_name(table) else label_words(table)
        while len(stem) > 1 and stem[-1] in SINGULAR:
            stem.pop()
        out.stem, out.what = "_".join(stem), " ".join(stem).lower()
        for v, a in at.items():
            name = self.labels.get(a, "")
            out.reaches[v] = name or hx(a)
            if name and stem and not tool_name(name):
                rest = [w for w in label_words(name) if w not in stem]
                if rest and not rest[-1].isdigit():
                    out.names[v] = "_".join([*stem, *rest[:MAX_WORDS]])

    def _text(self, a: int, stops: set[int]) -> str | None:
        """The string an address starts, up to the next of `stops` (the other messages): as the
        detectors read it, else to a last character with its high bit set, in the encoding of
        the strings beside it."""
        whole = None
        for s, e, t in self.texts:
            if not s <= a < e or (s < a and t["terminator"] == "high_bit"):
                continue
            if t["terminator"] == "high_bit":
                return _plain(str(t["text"]))
            last = e - (t["terminator"] != "none")
            end = min((x for x in stops if a < x < last), default=last)
            text = decode_text(bytes(self.read(x) for x in range(a, end)), str(t["encoding"]))
            # (a detector may stop short of a last character it cannot read, its high bit set)
            if "{$" not in text and not (end == e and self.read(e) & 0x80):
                return _plain(text)
            whole = _plain(text)
        return self._marked(a) or whole

    def _marked(self, a: int) -> str | None:
        chars = bytearray()
        for x in range(a, a + MAX_TEXT):
            chars.append(self.read(x) & 0x7F)
            if self.read(x) & 0x80:
                break
        else:
            return None
        near = [(abs(s - a), str(t["encoding"])) for s, _e, t in self.texts
                if abs(s - a) < 0x100 and t["terminator"] in ("high_bit", "none")]  # fmt: skip
        for _far, encoding in sorted(near):
            if (text := _plain(decode_text(bytes(chars), encoding))) is not None:
                return text
        return None

    def _count(
        self, tables: list[tuple[int, int]], members: list[dict[str, Any]]
    ) -> tuple[str, int] | None:
        loops = [m for m in members if m["how"] in ("count", "last")]
        sizes = {m["value"] + (m["how"] == "last") for m in loops}
        got = set()
        for base, scale in tables:
            e = self.elements.get(base)
            if e is None or scale != 1 or int(e.get("stride") or 1) != 1:
                continue
            _noun, stem = self._noun(e)
            if stem and e.get("count") in sizes:
                got.add(("_".join([*stem, "COUNT"]), int(e["count"])))
        return got.pop() if len(got) == 1 else None


def _plain(text: str) -> str | None:
    """`text` when it reads as text, else None: mostly letters and digits, and no more codes
    than those (`F5{$00}{$00}` is a word and its gap)."""
    bare = re.sub(r"\{\$..\}| ", "", text)
    said, codes = len(re.findall(r"[A-Za-z0-9]", bare)), text.count("{$")
    letters = re.search(r"[A-Za-z]", bare) is not None
    return text if letters and said * 2 > len(bare) and codes <= said + 1 else None
