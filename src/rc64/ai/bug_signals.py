"""Static bug signals: places where the facts leave room for a bug.

Seven kinds, each a function of the facts (and the profile runs), never written to them:

- `index_past_end`: an index the facts give runs past the end of the object it starts in, or a
  routine's pointer stores drew a screen and ran on into the sprite pointers in a profile run;
- `read_before_write`: the value a cell held before the program wrote it still reaches a read,
  though the program initialises the cell;
- `counter_wrap`: a stepped cell used as an index with nothing that tests or limits it;
- `unhandled_state`: a stored state no table entry or compare handles, a target that is no code;
- `stale_operand`: a patched instruction can run with the operand it was assembled with;
- `shared_unguarded`: the main line changes in more than one instruction what an interrupt
  also uses, with interrupts on;
- `assumed_flag`: an add or subtract whose carry (or decimal flag) its path never sets.

A signal is a lead, not a bug: a bug-analyst judges it with the code in hand. `strength` (0 to
100) is weight x certainty x consequence x reach, the factors in `tiers.json`
(`kinds.bugs.signals`); a site whose facts are unknown gives no signal and is counted.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from rc64.ai.bug_facts import SETS_NZ, Known, values
from rc64.analyze.util import hx, parse_hex
from rc64.facts import Facts

KINDS = (
    "index_past_end", "read_before_write", "counter_wrap", "unhandled_state", "stale_operand",
    "shared_unguarded", "assumed_flag",
)  # fmt: skip
SCREEN_CELLS, POINTERS = 1000, 0x3F8
COLOUR_END = 0xDBE8
WIDE = 192  # an index range this wide is no known index: only what its type allows
DRAWN = 800  # screen cells: a routine that wrote this many was filling the screen
KERNAL_CLOCK = range(0xA0, 0xA3)
Unknown = Counter[str]


@dataclass
class Signal:
    kind: str
    site: int
    routine: str
    why: str
    certainty: str  # known | guess | guesses
    consequence: str  # memory | control | value | shown
    cells: list[str] = field(default_factory=list)
    cites: list[str] = field(default_factory=list)
    reach: str = "static"
    strength: int = 0

    @property
    def id(self) -> str:
        return f"signal:{self.kind}:{hx(self.site)}" + (f":{self.cells[0]}" if self.cells else "")

    def row(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "kind": self.kind,
            "site": hx(self.site),
            "routine": self.routine,
            "cells": self.cells,
            "why": self.why,
            "cites": self.cites,
            "strength": self.strength,
            "certainty": self.certainty,
            "consequence": self.consequence,
            "reach": self.reach,
        }


def _span(a: int, b: int) -> str:
    return hx(a) if b == a + 1 else f"{hx(a)}-{hx(b - 1)}"


def _records(pieces: list[tuple[int, int]]) -> bool:
    """The accesses are one field of an array of records: equal steps of more than a byte."""
    at = [a for a, b in pieces if b == a + 1]
    steps = {y - x for x, y in zip(at, at[1:], strict=False)}
    return len(at) == len(pieces) > 1 and len(steps) == 1 and steps != {1}


def _past(
    k: Known, site: int, write: bool, pieces: list[tuple[int, int]], cites: list[str], via: str
) -> Signal | None:
    """The part of an indexed access that leaves the object it starts in for other known use."""
    pieces = sorted(pieces)
    if not pieces or _records(pieces):  # (none: nothing says where the access lands)
        return None
    home = k.object(pieces[0][0])
    rid = k.routine(site)
    if home is None or rid is None or home.data["class"] != "data":
        return None
    end = parse_hex(home.data["end"])
    out = [(max(a, end), b) for a, b in pieces if b > end]
    if not out:
        return None
    a, b = out[0]
    apart = all(x != end for x, _ in out)  # (a gap: the index wrapped, no neighbouring table)
    code = a in k.ins
    other = k.object(a)
    if not (code or apart) and (
        other is None or other.data["class"] != "data" or not k.profile(hx(a))
    ):
        return None  # (it runs on into bytes nothing else uses: the table is longer than drawn)
    what = "code" if code else other.id if other is not None else "unclaimed memory"
    return Signal(
        "index_past_end",
        site,
        rid,
        f"{'stores' if write else 'reads'} {_span(a, b)} ({what}), past {home.id} which ends at "
        f"{hx(end - 1)} ({via})",
        "known" if apart or code else "guess",
        "memory" if write else "value",
        [hx(a)],
        [*cites, home.id],
    )


def index_past_end(k: Known, miss: Unknown) -> list[Signal]:
    out = []
    screens = {
        parse_hex(v.data["screen"])
        for v in k.facts.of("vic_layout_fact")
        if v.data.get("screen") and not v.data.get("weak")
    }
    for x in k.facts.of("xref"):
        d = x.data
        if d["index"] is None or not str(d["mode"]).startswith(("ab", "zp")):
            continue
        site = parse_hex(d["site"])
        if not d["bounded"]:
            miss["index_past_end"] += 1
            continue
        pieces = [(parse_hex(a), parse_hex(b)) for a, b in d["ranges"]]
        if any(b - a >= WIDE for a, b in pieces) and f"index_range:{d['site']}" not in k.by:
            miss["index_past_end"] += 1
            continue
        write = d["kind"] != "read"
        got = _past(k, site, write, pieces, [x.id], "by the index values the code gives")
        if got is not None:
            out.append(got)
        rid = k.routine(site)
        for a, b in pieces if write and rid else []:
            for s in screens:
                if s <= a < s + SCREEN_CELLS and b > s + POINTERS and rid:
                    out.append(
                        Signal(
                            "index_past_end",
                            site,
                            rid,
                            f"a screen store from {hx(a)} "
                            f"reaches the sprite pointers at {hx(s + POINTERS)}",
                            "known",
                            "memory",
                            [hx(s + POINTERS)],
                            [x.id],
                        )
                    )
            if 0xD800 <= a < COLOUR_END < b and rid:
                out.append(
                    Signal(
                        "index_past_end",
                        site,
                        rid,
                        "a colour RAM store runs past its last cell $DBE7",
                        "known",
                        "shown",
                        ["$DBE8"],
                        [x.id],
                    )
                )
    for c in k.facts.of("call_arg"):
        for s in c.data.get("selects") or []:
            if not isinstance(s.get("addresses"), list) or not s["addresses"]:
                miss["index_past_end"] += 1
                continue
            site, mn = parse_hex(s["site"]), k.ins.get(parse_hex(s["site"]), {}).get("mn", "")
            got = _past(
                k,
                site,
                mn in ("sta", "stx", "sty"),
                [(parse_hex(a), parse_hex(a) + 1) for a in s["addresses"]],
                [c.id, f"ins:{s['site']}"],
                f"by the arguments of the call at {c.data['site']}",
            )
            if got is not None:
                out.append(got)
    return out + _overruns(k)


def _overruns(k: Known) -> list[Signal]:
    """A routine that drew a screen through a pointer and wrote its sprite pointers in the same
    runs, with no store of its own aimed at them."""
    aimed = {
        k.routine(parse_hex(x.data["site"]))
        for x in k.facts.of("xref")
        if x.data["kind"] != "read" and parse_hex(x.data["base"]) % 0x400 >= POINTERS
    }
    walks: dict[str, list[str]] = {}
    for s in k.facts.of("store_reach"):
        if s.data["reach"] == "every":
            for r in s.data["routines"]:
                walks.setdefault(r, []).append(s.data["site"])
    out = []
    for p in k.facts.of("run_profile"):
        rid, w = p.data["routine"], p.data.get("writes") or {}
        cells = sum(x[4] for x in w.get("screen") or [])
        if rid in walks and rid not in aimed and w.get("sprite_pointer") and cells >= DRAWN:
            site = min(map(parse_hex, walks[rid]))
            out.append(
                Signal(
                    "index_past_end",
                    site,
                    rid,
                    f"drew {cells} screen cells through a pointer in the "
                    "profile runs and also wrote the sprite pointers of sprites "
                    f"{', '.join(map(str, w['sprite_pointer']))} (the 24 bytes after the screen's "
                    "1000 cells and the 8 pointers): it may draw past the end of the screen",
                    "known",
                    "memory",
                    ["screen+$3F8"],
                    [p.id, *(f"store_reach:{s}" for s in walks[rid])],
                )
            )
    return out


def read_before_write(k: Known, miss: Unknown) -> list[Signal]:
    out = []
    for x in k.facts.of("xref"):
        d = x.data
        cell = d["base"]
        if d["index"] is not None or d["kind"] != "read" or d["mode"] not in ("abs", "zp"):
            continue
        p, a, site = k.profile(cell), parse_hex(cell), parse_hex(d["site"])
        if not (p.get("stores") or p.get("unknown_stores")) or a >= 0xD000 and a < 0xE000:
            continue
        first, vs, rid = k.first_value(a), values(k.state(site, cell)), k.routine(site)
        if vs is None or first is None or rid is None:
            miss["read_before_write"] += 1
            continue
        consts, _any = k.stored(cell)
        inits = [w for w in p.get("writers") or [] if k.context(w).get("phase") == "init"]
        if first not in vs or first in consts or k.context(rid).get("phase") == "init":
            continue
        if k.facts.image.loaded(a) and not inits:
            continue  # (a start value in the file is how a variable is given one)
        out.append(
            Signal(
                "read_before_write",
                site,
                rid,
                f"{cell} can still hold ${first:02X}, its value before "
                "any store"
                + (
                    f", though {', '.join(inits)} initialises it"
                    if inits
                    else " (it lies outside the loaded program)"
                ),
                "known" if vs == {first} else "guess",
                "value",
                [cell],
                [x.id, f"cell_profile:{cell}"],
            )
        )
    return out


def counter_wrap(k: Known, miss: Unknown) -> list[Signal]:
    out = []
    ranged = {r.data["cell"] for r in k.facts.of("cell_range")}
    for r in k.facts.of("cell_profile"):
        d = r.data
        cell = d["cell"]
        if not d.get("steps") or cell in ranged or parse_hex(cell) in KERNAL_CLOCK:
            continue
        if not d.get("indexes") and (
            not k.stored(cell)[0] or not d.get("readers") or d.get("partner")
        ):
            continue  # (a free-running clock; half of a pointer or a 16-bit count)
        if d.get("masks") or d.get("compares") or d.get("tests"):
            continue
        for how, sites in d["steps"].items():
            if how not in ("+1", "-1"):
                continue  # (a sum: its carry is the next byte's business)
            for s in map(parse_hex, sites):
                rid = k.routine(s)
                nxt = k.after(s)
                if rid is None or not nxt:
                    miss["counter_wrap"] += 1
                    continue
                if _tested(nxt, cell):
                    continue
                use = "indexes " + ", ".join(d["indexes"]) if d.get("indexes") else "is read"
                out.append(
                    Signal(
                        "counter_wrap",
                        s,
                        rid,
                        f"{cell} is stepped by {how} and {use}, and no code "
                        "tests, masks or compares it",
                        "known",
                        "value" if d.get("indexes") else "shown",
                        [cell],
                        [r.id],
                    )
                )
    return out


def _tested(nxt: list[tuple[int, dict[str, Any]]], cell: str) -> bool:
    """The step's result is tested at once, or the cell is loaded and compared or masked."""
    live = True  # (the step's own flags)
    for _a, i in nxt:
        mn = i["mn"]
        if mn in ("beq", "bne", "bmi", "bpl") and live:
            return True
        if mn in ("cmp", "cpx", "cpy", "and"):
            return True
        if mn in SETS_NZ:
            live = mn in ("lda", "ldx", "ldy") and hx(int(i.get("op") or 0)) == cell
    return False


def unhandled_state(k: Known, miss: Unknown) -> list[Signal]:
    out = []
    for m in k.facts.of("state_machine"):
        d = m.data
        if d["form"] == "table":
            site = parse_hex((d.get("loads") or d["sites"])[0])
            rid = k.routine(site)
            for st in d["states"]:
                if rid and parse_hex(st["target"]) not in k.ins:
                    out.append(
                        Signal(
                            "unhandled_state",
                            site,
                            rid,
                            f"entry {st['index']} of the "
                            f"jump table {d['table']} points at {st['target']}, which is "
                            "no code",
                            "known",
                            "control",
                            [d["table"]],
                            [m.id],
                        )
                    )
            var = (d.get("index") or {}).get("variable")
            if not var or rid is None:
                miss["unhandled_state"] += 1
                continue
            scale = int(d["index"].get("scale") or 1)
            stride, top = int(d["stride"]), int(d["bound"]["count"])
            legal = (
                {i * stride // scale for i in range(top)}
                if scale == stride
                else {i * stride for i in range(top)}
            )
            sure = "guess" if d["bound"]["basis"] == "plausible_prefix" else "known"
        else:
            var, site = d["variable"], parse_hex(d["load"])
            rid = k.routine(site)
            if d.get("default") or rid is None:
                continue
            legal, sure = {int(s["value"]) for s in d["states"]}, "known"
        consts, more = k.stored(var)
        if more:
            miss["unhandled_state"] += 1
        bad = sorted(consts - legal)
        if bad:
            out.append(
                Signal(
                    "unhandled_state",
                    site,
                    rid,
                    f"{var} is given {', '.join(f'${v:02X}' for v in bad)}"
                    f", which {'the jump table' if d['form'] == 'table' else 'no compare'} here "
                    f"{'has no entry for' if d['form'] == 'table' else 'handles'}",
                    sure,
                    "control",
                    [var],
                    [m.id, f"cell_profile:{var}"],
                )
            )
    return out


def stale_operand(k: Known, miss: Unknown) -> list[Signal]:
    out = []
    for p in k.facts.of("patched_ins"):
        d = p.data
        cell, site = d["cell"], parse_hex(d["ins"])
        rid, first = k.routine(site), k.first_value(parse_hex(cell))
        vs = values(k.state(site, cell))
        if rid is None or not d.get("writers"):
            continue
        ws = {w: k.context(k.routine(parse_hex(w)) or "") for w in d["writers"]}
        side = k.context(rid).get("side")
        other = [
            w
            for w, c in ws.items()
            if c.get("side") and side and c["side"] != side and "both" not in (side, c["side"])
        ]
        late = k.context(rid).get("phase") == "init" and all(
            c.get("phase") == "steady" for c in ws.values()
        )
        why = None
        if first is not None and vs is not None and first in vs and first not in k.stored(cell)[0]:
            why, sure = (
                f"can run with ${first:02X}, the operand it was assembled with",
                "known" if vs == {first} else "guess",
            )
        elif late:
            why, sure = "runs during set-up, before any of its writers has run", "guess"
        elif other:
            why, sure = (
                f"is patched from the other side of an interrupt ({', '.join(other)})",
                "guess",
            )
        elif vs is None:
            miss["stale_operand"] += 1
        if why:
            store = str(d["mn"]).startswith("st")
            hard = d["mn"] in ("jmp", "jsr")
            out.append(
                Signal(
                    "stale_operand",
                    site,
                    rid,
                    f"the {d['mn']} {why} ({d['role']})",
                    sure,
                    "memory" if store else "control" if hard else "value",
                    [cell],
                    [p.id],
                )
            )
    return out


def shared_unguarded(k: Known, miss: Unknown) -> list[Signal]:
    out = []

    def open_at(site: int) -> bool | None:
        i = k.state(site, "I")
        return None if i is None else str(i) != "1"

    for r in k.facts.of("irq_race"):
        d = r.data
        if not d.get("interrupt"):
            continue
        for lo, hi in d.get("mainline") or []:
            a, rid = parse_hex(lo), k.routine(parse_hex(lo))
            if rid and open_at(a) is not False:
                out.append(
                    Signal(
                        "shared_unguarded",
                        a,
                        rid,
                        f"the pointer {d['cell']}/{d['hi']} is "
                        f"changed in two stores ({lo}, {hi}) and an interrupt uses it",
                        "known" if open_at(a) else "guess",
                        "memory",
                        [d["cell"]],
                        [r.id],
                    )
                )
    for c in k.facts.of("cell_class"):
        d = c.data
        if not d.get("irq_write") or not d.get("mainline_write"):
            continue
        reads = set(d.get("mainline_read") or [])
        for w in d["mainline_write"]:
            a = parse_hex(w)
            blk, rid = k.blocks.get(a), k.routine(a)
            if blk is None or rid is None or k.ins[a]["mn"] not in ("sta", "stx", "sty"):
                continue  # (INC, DEC and the shifts are one instruction: nothing comes between)
            before = [i for i in blk["ins"] if i in reads and parse_hex(i) < a]
            if not before:
                continue
            on = open_at(a)
            if on is None:
                miss["shared_unguarded"] += 1
            elif on:
                out.append(
                    Signal(
                        "shared_unguarded",
                        a,
                        rid,
                        f"{d['cell']} is loaded at {before[-1]}"
                        f", changed and stored back at {w} with interrupts on, and an "
                        f"interrupt stores it too ({', '.join(d['irq_write'][:4])}): its "
                        "store can be lost",
                        "known",
                        "value",
                        [d["cell"]],
                        [c.id],
                    )
                )
    return out


def assumed_flag(k: Known, miss: Unknown) -> list[Signal]:
    out = []
    decimal = [a for a, i in k.ins.items() if i["mn"] == "sed"]
    for a, i in sorted(k.ins.items()):
        if i["mn"] not in ("adc", "sbc"):
            continue
        rid = k.routine(a)
        if rid is None:
            continue
        c = k.state(a, "C")
        if c is not None and str(c) in ("0", "1"):
            continue
        src = k.carry_from(a)
        odd = {s: mn for s, mn in src.items() if mn in ("cmp", "cpx", "cpy", "entry", "jsr", "plp")}
        if odd:
            where = ", ".join(
                "the caller" if s is None else f"the {mn} at {hx(s)}"
                for s, mn in sorted(odd.items(), key=lambda x: x[0] or 0)
            )
            sure = "known" if c is not None and len(odd) == len(src) else "guess"
            out.append(
                Signal(
                    "assumed_flag",
                    a,
                    rid,
                    f"the {i['mn']} takes a carry left by {where}, which can be set or clear",
                    sure,
                    "value",
                    [],
                    [f"ins:{hx(a)}"],
                )
            )
        elif c is None:
            miss["assumed_flag"] += 1
        if decimal and "irq" in str(k.context(rid).get("side")) and str(k.state(a, "D")) != "0":
            out.append(
                Signal(
                    "assumed_flag",
                    a,
                    rid,
                    f"the {i['mn']} runs in an interrupt that never "
                    f"clears decimal mode, and the program sets it at {hx(decimal[0])}",
                    "guess",
                    "value",
                    ["D"],
                    [f"ins:{hx(a)}"],
                )
            )
    return out


FINDERS: tuple[Callable[[Known, Unknown], list[Signal]], ...] = (
    index_past_end, read_before_write, counter_wrap, unhandled_state, stale_operand,
    shared_unguarded, assumed_flag,
)  # fmt: skip


def factors(cfg: Any = None) -> dict[str, Any]:
    """The strength factors and the threshold (`tiers.json`, `kinds.bugs.signals`)."""
    from rc64.ai import plan  # noqa: PLC0415

    got: dict[str, Any] = (cfg or plan.load_tiers()).kinds["bugs"]["signals"]
    return got


def compute(facts: Facts, factors: dict[str, Any]) -> tuple[list[Signal], dict[str, int]]:
    """(every signal, strongest first; per kind the sites left out because a fact is unknown)."""
    k, miss = Known(facts), Counter[str]()
    seen: dict[str, Signal] = {}
    for find in FINDERS:
        for s in find(k, miss):
            s.reach = k.reach(s.routine, s.site)
            s.strength = round(
                100
                * factors["weight"][s.kind]
                * factors["certainty"][s.certainty]
                * factors["consequence"][s.consequence]
                * factors["reach"][s.reach]
            )
            if s.id not in seen or seen[s.id].strength < s.strength:
                seen[s.id] = s
    rows = sorted(seen.values(), key=lambda s: (-s.strength, s.site, s.id))
    return rows, {n: miss.get(n, 0) for n in KINDS}


def by_routine(rows: list[Signal], threshold: int) -> dict[str, list[Signal]]:
    """The routines with a signal at or above the threshold, strongest first, each with all its
    signals (a weak one costs nothing once its routine is read)."""
    top = [s.routine for s in rows if s.strength >= threshold]
    return {r: [s for s in rows if s.routine == r] for r in dict.fromkeys(top)}
