"""A call that keeps the registers, as a macro.

`pha / txa / pha / tya / pha / ldx #n / jsr r / pla / tay / pla / tax / pla` says one thing: call
`r` with n and keep A, X and Y. At three or more sites in three or more routines it is written as
`r_keeping_registers(n)`; the macro stands above `r`. Nothing else becomes a macro.
"""

from __future__ import annotations

import bisect
import re
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any

from rc64.render import homes, prose, repeat_loop
from rc64.render.output import Row
from rc64.render.repeat_fit import Unit

SITES = 3
PUSH = {"pha": "a", "txa": "x", "tya": "y"}
PULL = {"x": "tax", "y": "tay"}
SAID = {"a": "A", "x": "X", "y": "Y"}


@dataclass
class Site:
    file: str
    units: list[Unit]
    values: list[str]  # the immediates, without `#`

    @property
    def rows(self) -> tuple[int, int]:
        return self.units[0].pre, self.units[-1].row + 1

    def write(self, rows: list[Row], m: Macro) -> list[Row]:
        """The call, with the comments of the lines it stands for."""
        lo, hi = self.rows
        first, last = self.units[0], self.units[-1]
        out = [Row(q.text, None, label=q.label, local=q.local, raw=q.raw)
               for q in rows[lo : first.row] if q.text is not None]  # fmt: skip
        inner = [t for u in self.units[1:] for part in repeat_loop.comments(rows[u.pre : u.row])
                 for t in part]  # fmt: skip
        said = [rows[u.row].said or "" for u in self.units]
        said = [t for t in said if t]
        text = f"{prose.INDENT}{m.name}({', '.join(self.values)})"
        full = f"{prose.left(text.strip())} {said[0]}" if len(said) == 1 else text
        if len(said) > 1 or len(full) > prose.WIDTH:
            inner, full = [*inner, *said], text
        for t in inner:
            out += [Row(x, None) for x in prose.wrap(t, prose.INDENT)]
        a, b = rows[first.row].span, rows[last.row].span
        assert a is not None and b is not None
        out.append(Row(full, None, (a[0], b[1], a[2])))
        return out + [Row(None, q.orig, q.span, q.label) for q in rows[lo:hi] if q.orig is not None]


@dataclass
class Macro:
    name: str
    call: str  # the routine as its own file writes it
    home: tuple[str, int]  # the file and row the definition stands above
    wide: bool  # callable from every module
    sites: list[Site] = field(default_factory=list)

    def definition(self, spaced: bool) -> list[Row]:
        """The rows of the macro; `spaced`: an empty line follows as it is."""
        units = self.sites[0].units
        kept = [SAID[PUSH[u.mn]] for u in units if u.mn in PUSH and u.at < self._jsr().at]
        kept = [r for r in ("A", "X", "Y") if r in kept]
        args = [u for u in units if u.mode == "imm"]
        regs = [u.mn[2].upper() for u in args]
        what = f" with a value in {' and '.join(regs)}" if regs else ""
        out = [
            Row("", None),
            Row(f"// Calls {self.call}{what} and keeps {listed(kept)}.", None),
            Row(f".macro {'@' if self.wide else ''}{self.name}"
                f"({', '.join(param(u) for u in args)}) {{", None),
        ]  # fmt: skip
        for u in units:
            stmt = u.text
            if u.mode == "imm":
                stmt = f"{u.mn} #{param(u)}"
            elif u.mn == "jsr":
                stmt = f"jsr {self.call}"
            out.append(Row(f"{prose.INDENT}{stmt}", None))
        return [*out, Row("}", None), *([] if spaced else [Row("", None)])]

    def _jsr(self) -> Unit:
        return next(u for u in self.sites[0].units if u.mn == "jsr")


def param(u: Unit) -> str:
    return f"value_in_{u.mn[2]}"


def listed(names: list[str]) -> str:
    return names[0] if len(names) == 1 else f"{', '.join(names[:-1])} and {names[-1]}"


def shape(units: list[Unit], i: int) -> tuple[int, list[str]] | None:
    """(length, the registers saved) when a kept call starts at `i`."""
    j, saved = i, []
    while j < len(units):
        mn = units[j].mn
        if mn in ("txa", "tya") and j + 1 < len(units) and units[j + 1].mn == "pha":
            saved.append(PUSH[mn])
            j += 2
        elif mn == "pha" and not saved:
            saved.append("a")
            j += 1
        else:
            break
    if len(saved) < 2 or len(set(saved)) < len(saved):
        return None
    while j < len(units) and units[j].mode == "imm" and units[j].mn in ("lda", "ldx", "ldy"):
        j += 1
    if j >= len(units) or units[j].mn != "jsr" or units[j].mode != "abs":
        return None
    j += 1
    want = [mn for r in reversed(saved) for mn in (["pla", PULL[r]] if r != "a" else ["pla"])]
    if [u.mn for u in units[j : j + len(want)]] != want:
        return None
    end = j + len(want)
    inside = units[i + 1 : end]
    if any(u.label for u in inside) or any(u.fixed for u in units[i:end]):
        return None
    return end - i, saved


def find(rep: Any, cut: dict[str, list[list[Unit]]], inside: set[tuple[str, int]]) -> list[Macro]:
    """The kept calls, by the routine they call and what they save and load."""
    groups: dict[tuple[Any, ...], list[Site]] = defaultdict(list)
    for file, segments in cut.items():
        for units in segments:
            i = 0
            while i < len(units):
                got = shape(units, i)
                part = units[i : i + got[0]] if got else []
                if got is None or any((file, u.row) in inside for u in part):
                    i += 1
                    continue
                values = [u.operand.removeprefix("#") for u in part if u.mode == "imm"]
                key = tuple(u.value if u.mn == "jsr" else u.mn for u in part)
                groups[key].append(Site(file, part, values))
                i += got[0]
    entries = sorted(rep.r.entries)
    out = []
    for key, sites in groups.items():
        routines = {bisect.bisect_right(entries, s.units[0].at) for s in sites}
        target = next(int(v) for v in key if isinstance(v, int))
        if len(sites) < SITES or len(routines) < SITES or target not in rep.r.labels:
            continue
        if any(v[:1] in ("<", ">") for s in sites for v in s.values):
            continue
        flat = str(rep.r.labels[target])
        name = f"{flat}_keeping_registers"
        home = _home(rep, target, inside) or _home(rep, _routine(entries, sites[0]), inside)
        if name in rep.names or home is None:
            continue
        cur = homes.module_of_file(home[0])
        call = rep.r.homes.name(target, cur) if target in rep.r.named else flat
        out.append(Macro(name, call, home, rep.r.homes.multi, sites))
    return sorted(out, key=lambda m: m.name)


def _routine(entries: list[int], s: Site) -> int:
    return entries[max(0, bisect.bisect_right(entries, s.units[0].at) - 1)]


def _home(rep: Any, a: int, inside: set[tuple[str, int]]) -> tuple[str, int] | None:
    """The row above the label at `a` and its comments."""
    for file, rows in rep.base.items():
        for i, row in enumerate(rows):
            if row.label is None or row.label[0] != a or not re.match(r"\w+:", row.text or ""):
                continue
            while i and (rows[i - 1].text is None or not rows[i - 1].text
                         or str(rows[i - 1].text).startswith("//")):  # fmt: skip
                i -= 1
            return None if (file, i) in inside else (file, i)
    return None
