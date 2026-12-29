"""The commands of a small language as macros: their names, their
parameters and how an argument is written.

A command is called what the data pass's format calls its value, else what its handler does with
the sound chip (`note`, `strike_again`), the fetch pointer (`next_pattern`, `start_again`) or a
count (`set_duration`). A language is used only when every command its data holds has such a name:
one byte nobody can name leaves all its streams as they are.
"""

from __future__ import annotations

import itertools
import math
import re
from collections import Counter
from dataclasses import dataclass, field
from typing import Any

from rc64.analyze.finish import generators
from rc64.analyze.finish.command_roles import VOICE
from rc64.analyze.util import parse_hex
from rc64.facts import Facts
from rc64.render.constant_names import Namer

PAIRS = {"frequency": ("frequency_lo", "frequency_hi"), "pulse_width": ("pulse_lo", "pulse_hi"),
         "target": ("target_lo", "target_hi")}  # fmt: skip
WAVES = {0x01: "GATE", 0x02: "SYNC", 0x04: "RING", 0x08: "TEST", 0x10: "TRIANGLE",
         0x20: "SAWTOOTH", 0x40: "PULSE", 0x80: "NOISE"}  # fmt: skip
NOTES = ("C_", "CS", "D_", "DS", "E_", "F_", "FS", "G_", "GS", "A_", "AS", "B_")
NOTES_MIN = 5  # distinct frequencies: fewer lie near some scale by chance
NEAR = 12.0  # cents: a voice detuned for its beat is still the note
MOST = 0.85  # of the frequencies must be that near one scale
OWN = 3.0  # cents: the program's own value for a note, rounded its own way
SAYS = {
    "strike": "the gate off and on: the same note struck again",
    "gate_off": "the gate off, which takes no time",
    "rest": "the gate off for the time of a note",
    "restart": "go on at the start the player keeps for this voice",
    "next": "the end of this pattern: go on with the next in the sequence",
    "end": "the end",
    "jump": "go on at another place",
    "call": "play another stream, then come back",
    "return": "back to where this stream was called",
    "wait": "nothing for `duration` calls of the player",
    "duration": "how long each note after this one lasts, in calls of the player",
    "note": "a note, for the time set last",
    "timed_note": "a note of `duration` calls of the player",
}


@dataclass
class Param:
    name: str
    slots: tuple[int, ...]  # the bytes it fills, low byte first (0 is the command byte)
    role: str | None

    def value(self, raw: bytes) -> int:
        return sum(raw[k] << 8 * n for n, k in enumerate(self.slots))


@dataclass
class Command:
    name: str
    value: int | None  # None: any byte that is no other command, and is itself an argument
    args: int
    effect: str
    params: list[Param]
    says: str = ""
    const: str = ""
    joins: bool = False  # it goes on with the command before: they stay on one line

    @property
    def leads(self) -> bool:
        """It starts a line: it changes what follows, or the stream ends."""
        kinds = {p.role for p in self.params}
        return self.effect != "plain" or len(self.params) > 2 or (
            self.value is not None and bool(kinds) and "frequency" not in kinds)  # fmt: skip


@dataclass
class Language:
    data: dict[str, Any]
    kind: str = ""  # the word its names start with
    stem: str = ""
    sound: bool = False
    commands: list[Command] = field(default_factory=list)
    notes: dict[int, int] = field(default_factory=dict)  # frequency -> note number
    scale: dict[int, int] = field(default_factory=dict)  # note number -> its constant's value
    tuning: str = ""

    def cmd(self, v: int) -> Command | None:
        return next((c for c in self.commands if c.value == v),
                    next((c for c in self.commands if c.value is None), None))  # fmt: skip

    @property
    def streams(self) -> list[tuple[int, int]]:
        return [(parse_hex(s["start"]), parse_hex(s["end"])) for s in self.data["streams"]]

    @property
    def lists(self) -> list[tuple[int, int]]:
        return [(parse_hex(s["start"]), parse_hex(s["end"])) for s in self.data["lists"]]

    @property
    def tables(self) -> list[tuple[int, int]]:
        return [(a, a + 2 * int(t["count"])) for t in self.data["tables"]
                for a in [parse_hex(t["start"])]]  # fmt: skip

    def spans(self) -> list[tuple[int, int]]:
        return sorted([*self.streams, *self.lists, *self.tables])

    def decode(self, read: Any, s: int, e: int) -> list[tuple[int, Command]]:
        out, a = [], s
        while a < e:
            c = self.cmd(read(a))
            assert c is not None  # (`usable`)
            out.append((a, c))
            a += 1 + c.args
        return out


def usable(facts: Facts) -> list[Language]:
    """The languages of the program whose every command in the data has a name."""
    held = facts.memo.get("languages")  # (the semantics it was made from, the answer)
    if held is not None and held[0] is facts.semantics:
        got: list[Language] = held[1]
        return got
    out: list[Language] = []
    records = facts.of("stream_language")
    if records:
        namer = Namer(facts, facts.labels())
        sets = {t: r for r in facts.of("index_set") for t in r.data.get("command_tables") or []}
        for rec in records:
            named = namer.named(sets[rec.data["table"]]) if rec.data["table"] in sets else None
            g = _language(facts, rec.data, dict(named.names) if named else {},
                          named.stem if named and named.names else "")  # fmt: skip
            if g is not None:
                out.append(g)
        _distinct(out)
    facts.memo["languages"] = (facts.semantics, out)
    return out


def _language(
    facts: Facts, data: dict[str, Any], names: dict[int, str], stem: str
) -> Language | None:
    g = Language(data, stem=stem)
    roles = {r for c in data["commands"] for r in [*c["roles"], c.get("opcode"), c.get("does")]}
    g.sound = bool(roles & {*VOICE, "gate_off", "strike"})
    means = _meanings(facts, data["table"])
    for c in data["commands"]:
        if c["args"] is None:
            continue
        cmd = _command(c, names.get(c.get("value", -1), ""), stem)
        cmd.says = cmd.says or means.get(c.get("value", -1), "")
        g.commands.append(cmd)
    read = facts.image.read
    seen: list[tuple[int, Command]] = []
    for s, e in g.streams:
        a = s
        while a < e:
            hit = g.cmd(read(a))
            if hit is None or not hit.name:
                return None
            seen.append((a, hit))
            a += 1 + hit.args
    used = {id(c) for _a, c in seen}
    g.commands = [c for c in g.commands if id(c) in used or (c.name and c.value is not None)]
    freqs = [p.value(bytes(read(a + k) for k in range(1 + c.args)))
             for a, c in seen for p in c.params if p.role == "frequency"]  # fmt: skip
    _scale(g, freqs)
    return g


def _meanings(facts: Facts, table: str) -> dict[int, str]:
    out: dict[int, str] = {}
    fm = facts.semantics.get("_formats")
    for f in fm.values() if isinstance(fm, dict) else ():
        if isinstance(f, dict) and table in (f.get("cites") or []):
            for v in f.get("values") or []:
                if re.fullmatch(r"\$[0-9A-F]{2}", str(v.get("value"))) and v.get("meaning"):
                    out.setdefault(parse_hex(v["value"]), str(v["meaning"]))
    return out


# ---- one command ------------------------------------------------------------------------------


def _command(c: dict[str, Any], const: str, stem: str) -> Command:
    value = c.get("value")
    slots = [None if value is not None else c.get("opcode"), *c["roles"]]
    params: list[Param] = []
    names: Counter[str] = Counter()
    for k, role in enumerate(slots):
        if k == 0 and value is not None:
            continue
        pair = next((n for n, both in PAIRS.items() if role in both
                     and all(slots.count(r) == 1 for r in both)), None)  # fmt: skip
        if pair and any(p.name == pair for p in params):
            continue
        base = pair or role or "value"
        names[base] += 1
        at = tuple(slots.index(r) for r in PAIRS[pair]) if pair else (k,)
        name = base if names[base] == 1 else f"{base}_{names[base]}"
        params.append(Param(name, at, pair or role))
    name, says = _role_name(c, params)
    if const:
        words = const.lower().split("_")
        rest = words[len(stem.split("_")) :] if stem and const.startswith(stem + "_") else words
        name = "_".join(rest if len(rest) > 1 else words)
    return Command(name, value, c["args"], c["effect"], params, says, const,
                   value is not None and c.get("does") == "strike")  # fmt: skip


def _role_name(c: dict[str, Any], params: list[Param]) -> tuple[str, str]:
    """(name, what it does) from what the handler does; ("", "") when that says nothing."""
    effect, does, kinds = c["effect"], c.get("does"), {p.role for p in params}
    if effect == "end" and not params:
        return "end", SAYS["end"]
    if effect == "plain" and kinds == {"duration"} and c.get("waits"):
        return "wait", SAYS["wait"]
    if "range" in c:
        ok = effect == "plain" and "frequency" in kinds and None not in kinds
        timed = "timed_note" if "duration" in kinds else "note"
        return ("note", SAYS[timed]) if ok else ("", "")
    fixed = {"next": "next_pattern", "restart": "start_again", "return": "return_to_caller"}
    if effect in fixed and not params:
        return fixed[effect], SAYS[effect]
    if effect in ("jump", "call") and kinds == {"target"}:
        return f"{effect}_to", SAYS[effect]
    if effect == "plain" and not params and does:
        got = "rest" if does == "gate_off" and c.get("waits") else does
        return {"strike": "strike_again"}.get(got, got), SAYS[got]
    if effect == "plain" and params and None not in kinds:
        return ("set_" + "_and_".join(p.name for p in params),
                SAYS["duration"] if kinds == {"duration"} else "")  # fmt: skip
    return "", ""


def _distinct(langs: list[Language]) -> None:
    """Macro names are global: a name two languages have, and every name of one without a word of
    its own beside another, says which it is."""
    kinds: Counter[str] = Counter()
    for g in langs:
        plays = "tune" if any(c.effect == "next" for c in g.commands) else "sound"
        kind = g.stem.lower() or (plays if g.sound else "script")
        kinds[kind] += 1
        g.kind = kind if kinds[kind] == 1 else f"{kind}_{kinds[kind]}"
    for g in langs:
        for c in g.commands:
            if c.name == "end" or (c.name and not g.stem and not c.const and len(langs) > 1):
                c.name = f"{g.kind}_{c.name}"
    seen = Counter(c.name for g in langs for c in g.commands)
    for g in langs:
        for c in g.commands:
            if c.name and seen[c.name] > 1:
                c.name = f"{g.kind}_{c.name}"
    again = Counter(c.name for g in langs for c in g.commands if c.name)
    langs[:] = [g for g in langs if all(again[c.name] == 1 for c in g.commands if c.name)]


# ---- notes ------------------------------------------------------------------------------------


def cents(a: int, b: int) -> float:
    return 1200 * math.log2(a / b)


def _scale(g: Language, freqs: list[int]) -> None:
    """The tuning the frequencies lie in: each near a note, exact or detuned a little."""
    distinct = {f for f in freqs if f}
    if len(distinct) < NOTES_MIN:
        return
    best: tuple[float, dict[int, int], dict[str, Any]] | None = None
    for _fn, info in generators.note_functions():
        table = info["values"]
        near = {f: min(range(len(table)), key=lambda i: abs(cents(f, max(1, table[i]))))
                for f in distinct}  # fmt: skip
        off = {f: abs(cents(f, table[i])) for f, i in near.items()}
        good = {f: i for f, i in near.items() if off[f] <= NEAR}
        if sum(f in good for f in freqs) < MOST * len(freqs):
            continue
        mean = sum(off[f] for f in freqs if f in good) / len(freqs)
        if best is None or mean < best[0]:
            best = (mean, good, info)
    if best is None:
        return
    _mean, g.notes, info = best
    g.tuning = f"A4 = {info['hz']} Hz on {'an' if info['machine'][0] in 'NAEIO' else 'a'} " \
               f"{info['machine']} machine"  # fmt: skip
    for i in set(g.notes.values()):
        exact = info["values"][i]
        mine = [f for f, n in g.notes.items() if n == i and abs(cents(f, exact)) <= OWN]
        g.scale[i] = min(mine, key=lambda f: (abs(f - exact), f)) if mine else exact


def note_name(i: int) -> str:
    return f"{NOTES[i % 12]}{i // 12}"


# ---- arguments and macros ---------------------------------------------------------------------


def argument(g: Language, p: Param, v: int, waves: bool, target: Any) -> str | None:
    """How the value `v` of the parameter `p` is written; None when it cannot be."""
    if p.role == "duration":
        return str(v)
    if p.role == "frequency" and v in g.notes:
        i = g.notes[v]
        d = v - g.scale[i]
        return note_name(i) + (f" {'+' if d > 0 else '-'} {abs(d)}" if d else "")
    if p.role == "control" and waves:
        return " | ".join(n for bit, n in reversed(WAVES.items()) if v & bit) or "0"
    if p.role == "target":
        got: str | None = target(v)
        return got
    return f"${v:0{2 * len(p.slots)}X}"


def macro(g: Language, c: Command) -> list[str]:
    """The definition, with a check for each argument that could be written wrong."""
    said = c.says.strip().rstrip(".")
    out = [f"// {said}"] if said else []
    out.append(f".macro @{c.name}({', '.join(p.name for p in c.params)}) {{")
    parts = ["" for _ in range(1 + c.args)]
    if c.value is not None:
        parts[0] = c.const or f"${c.value:02X}"
    for p in c.params:
        for n, k in enumerate(p.slots):
            parts[k] = p.name if len(p.slots) == 1 else f"{'<>'[n]}{p.name}"
        if p.slots[0] and p.role == "duration":
            out.append(f'    .errorif {p.name} < 0 || {p.name} > $FF, "a {p.name} is one byte"')
    if c.value is None and c.params:
        lead = next(p for p in c.params if 0 in p.slots)
        wide = len(lead.slots) > 1
        at = "high" if wide else lead.name
        others = sorted(x.value for x in _all(g) if x.value is not None)
        tests = []
        for _k, run in itertools.groupby(enumerate(others), lambda x: x[1] - x[0]):
            vals = [v for _n, v in run]
            a, b = vals[0], vals[-1]
            tests.append(f"{at} == ${a:02X}" if a == b else f"{at} >= ${a:02X}" if b == 0xFF
                         else f"({at} >= ${a:02X} && {at} <= ${b:02X})")  # fmt: skip
        if tests:
            what = f"the high byte of this {lead.name}" if wide else f"this {lead.name}"
            out += [f"    .const high = {lead.name} >> 8"] if wide else []
            out.append(f'    .errorif {" || ".join(tests)}, "{what} is another command"')
    out += [f"    .byte {', '.join(parts)}", "}"]
    return out


def _all(g: Language) -> list[Command]:
    have = {c.value for c in g.commands}
    extra = [Command("", c["value"], 0, "", []) for c in g.data["commands"]
             if "value" in c and c["value"] not in have]  # fmt: skip
    return [*g.commands, *extra]
