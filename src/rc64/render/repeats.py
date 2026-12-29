"""Repeated code written once in the readable tree (repeated-code design): a `.for` for unrolled
code, a `.macro` for a call that keeps the registers (`repeat_calls`).

`finish` in `local.py` runs this on the final rows. The rows as they were are kept, so
`Repeats.apply` can write the trees again with fewer blocks when the proof (`repeat_proof`)
refuses one. The orig tree keeps every row of every copy.
"""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from typing import Any

from rc64 import kbdata
from rc64.analyze.util import parse_hex
from rc64.render import repeat_calls, repeat_fit, repeat_loop
from rc64.render.output import QUOTED, WORD, Output, Row
from rc64.render.repeat_fit import Fit, Unit

ARGUMENT = re.compile(r"^\S+ [(#<>]*[A-Za-z_]\w*: ")
MULTI = re.compile(r"![a-z_]+[+-]")
RESERVED = frozenset({"var", "for", "byte", "word", "text", "fill", "label", "const", "return"})


@dataclass
class Family:
    before: str
    after: str
    first: int


@dataclass
class Loop:
    file: str
    fit: Fit
    name: str | None = None  # the loop's label
    first: int = 0  # the number copy 0 has in its name
    bound: str = ""
    lead: bool = False  # only the first copy has a label: it stands before the loop
    start: bool = False  # `start:` is used
    body: dict[int, str] = field(default_factory=dict)  # instruction -> its label in the body
    onward: str = ""  # the label at the end of the body
    hide: set[int] = field(default_factory=set)  # rows after the loop nothing uses any more
    # the copies' starts that only the copy before branches to: address, name, what it is now
    onward_names: list[tuple[int, str, str]] = field(default_factory=list)

    @property
    def rows(self) -> tuple[int, int]:
        return self.fit.units[0].pre, self.fit.units[-1].row + 1

    def outside(self, k: int, i: int) -> str:
        """The label of instruction `i` in copy `k` as code outside the loop writes it."""
        return f"{self.name}[{k}].{self.body.get(i, 'start')}"

    def said(self, k: int, i: int) -> str:
        """The same in a comment."""
        return f"{self.name}[{k}]" + (f".{self.body[i]}" if i in self.body and i else "")


class Repeats:
    def __init__(self, r: Any, out: Output) -> None:
        self.r, self.out = r, out
        self.base = {file: list(rows) for file, rows in out.rows.items()}
        self.run: dict[int, int] = {
            parse_hex(d["stored_at"]) if d.get("stored_at") else a: a for a, d in r.ins.items()
        }
        self.names = {row.label[1] for rows in self.base.values() for row in rows if row.label}
        self.names |= set(r.labels.values())
        self.where: dict[str, int] = {str(n): a for a, n in kbdata.symbols().items()}
        self.where |= {str(n): int(a) for a, n in r.labels.items()}
        self.where |= {str(n): int(a) for a, n in r.named.items()}
        c = out.constants
        self.where |= {n: v for n, v in (c.values if c else {}).items() if n.isupper()}
        self.uses: dict[str, list[tuple[str, int]]] = defaultdict(list)
        self.blocks: list[Loop | repeat_calls.Macro] = []
        self.chosen = self.blocks  # (the proof takes out those that do not pass)
        self._find()

    # ---- facts about names ------------------------------------------------------------------

    def resolve(self, name: str) -> int | None:
        return self.where.get(name, self.where.get(name.rsplit(".", 1)[-1]))

    def tool(self, name: str) -> bool:
        """The name says an address: nothing is lost with it."""
        a = self.resolve(name)
        return a is not None and self.r.tiers.get(a) in ("auto", "derived")

    # ---- finding ----------------------------------------------------------------------------

    def _find(self) -> None:
        cut = {f: self._segments(f) for f in self.base if f.startswith("src/")}
        if not any(cut.values()):
            return
        for file, rows in self.base.items():
            for i, row in enumerate(rows):
                stmt = statement(row)
                if stmt and not (row.label and stmt.endswith(":")):
                    for w in WORD.findall(stmt):
                        self.uses[w].append((file, i))
        for file, segments in cut.items():
            for units in segments:
                taken: list[Loop] = []

                def accept(f: Fit, file: str = file, taken: list[Loop] = taken) -> bool:
                    lp = self._plan(file, f)
                    if lp is not None:
                        taken.append(lp)
                    return lp is not None

                repeat_fit.best(units, self.resolve, self.tool, accept)
                self.blocks += taken
        inside = {(b.file, i) for b in self.blocks if isinstance(b, Loop) for i in range(*b.rows)}
        self.blocks += repeat_calls.find(self, cut, inside)

    def _segments(self, file: str) -> list[list[Unit]]:
        """The file's instructions, cut where data, a directive or a gap stands between two."""
        out: list[list[Unit]] = []
        cur: list[Unit] = []
        pre: int | None = None
        labels: list[tuple[int, str, str | None]] = []
        for i, row in enumerate(self.base[file]):
            if row.text is None:
                continue
            t = row.text.strip()
            if not t or t.startswith("//"):
                pre = i if pre is None else pre
                continue
            if row.label is not None and row.span is None and t.endswith(":"):
                pre = i if pre is None else pre
                labels.append((*row.label, row.local))
                continue
            at = self.run.get(row.span[0]) if row.span else None
            if at is None or row.span is None or t.startswith("."):
                out, cur, pre, labels = [*out, cur], [], None, []
                continue
            if cur and cur[-1].end != at:
                out, cur = [*out, cur], []
            cur.append(self._unit(i, i if pre is None else pre, at, row, labels))
            pre, labels = None, []
        return [s for s in [*out, cur] if len(s) >= repeat_fit.MIN]

    def _unit(
        self, i: int, pre: int, at: int, row: Row, labels: list[tuple[int, str, str | None]]
    ) -> Unit:
        d = self.r.ins[at]
        assert row.span is not None
        s, e, _obj = row.span
        code, stmt = self.r.img.read(s), statement(row)
        op = d.get("op")
        value = None if op is None else int(op)
        if d["mode"] == "rel":
            off = self.r.img.read(s + 1)
            value = (at + 2 + off - (0x100 if off > 0x7F else 0)) & 0xFFFF
        elif e - s > 1:
            value = self.r.img.read(s + 1) | (self.r.img.read(s + 2) << 8 if e - s > 2 else 0)
        fixed = (len(labels) > 1 or bool(ARGUMENT.match(stmt))
                 or "patched by" in self.r.comments.get(at, ""))  # fmt: skip
        return Unit(i, pre, at, e - s, code, str(d["mode"]), value if e - s > 1 else None, stmt,
                    labels[0] if labels else None, fixed)  # fmt: skip

    # ---- one loop ---------------------------------------------------------------------------

    def _plan(self, file: str, f: Fit) -> Loop | None:
        if repeat_fit.check(f, self.resolve) is not None:
            return None
        lp = Loop(file, f)
        found: list[Family] = []
        for i in range(f.size):
            labs = [(k, lab) for k in range(f.copies) if (lab := f.unit(k, i).label) is not None]
            if not labs:
                continue
            flats = [(k, lab[1]) for k, lab in labs if lab[2] is None]
            if i == 0 and labs[0][0] == 0 and [k for k, _ in flats] in ([0], []):
                lp.lead = True  # (the others' multi-labels are what the copy before branches to)
            elif not flats:
                multi = {lab[2] for _k, lab in labs}
                if i not in f.own.values():
                    continue  # (only the copy before branches to it: a branch to the next copy)
                if len(multi) > 1:
                    return None
                lp.body[i] = str(multi.pop())
            else:
                fam = common(flats)
                if fam is not None:
                    found.append(fam)
                    name = fam.before.rstrip("_") + fam.after
                elif all(self.tool(n) for _k, n in flats):
                    name = flats[0][1] if i == 0 else self._plain(lp, f, i, labs)
                else:
                    return None
                if i and name[0] == "!":
                    lp.body[i] = name
                elif i:
                    if name in lp.body.values() or name in self.names:
                        return None
                    lp.body[i] = name
                else:
                    lp.name = f"{name}_copies" if name in self.names - {flats[0][1]} else name
                    lp.first = fam.first if fam is not None else 0
        f.var = self._var(f, found, lp)
        lp.bound = self._bound(f)
        if f.onward:
            lp.onward = f"next_{f.var}" if f.var != "i" else "next_copy"
        flat = [n for n in lp.body.values() if n[0] != "!"]
        inner = [*flat, *([lp.onward] if lp.onward else []), "start"]
        if len(set(inner)) < len(inner) or {lp.onward, "start"} & self.names:
            return None
        return lp if self._reachable(lp) else None

    def _plain(self, lp: Loop, f: Fit, i: int, labs: list[tuple[int, Any]]) -> str:
        """A label whose names say an address: the multi-label most copies have there, else what
        it is for, numbered when the body has one."""
        multi = Counter(lab[2] for _k, lab in labs if lab[2])
        if multi and multi.most_common(1)[0][1] * 2 > len(labs):
            return str(multi.most_common(1)[0][0])
        name = "skip" if all(j < i for j, to in f.own.items() if to == i) else "loop"
        n, taken = 1, {*lp.body.values(), *self.names}
        while (got := name if n == 1 else f"{name}_{n}") in taken:
            n += 1
        return got

    def _var(self, f: Fit, found: list[Family], lp: Loop) -> str:
        """What is counted, as the names say it."""
        heads = [(x.before, x.first) for x in found]
        varied = [repeat_fit.family(v.names) for v in f.varies if v.names[0].islower()]
        heads += [(x.before, x.first) for x in varied if x is not None and x.step == 1]
        for before, first in heads:
            m = re.search(r"(?:^|_)([a-z]{3,})_$", before)
            if m and first == 0 and m[1] not in self.names | RESERVED | set(lp.body.values()):
                return m[1]
        return "i"

    def _bound(self, f: Fit) -> str:
        """The count of a table the loop steps through, when it is the loop's own."""
        counts = getattr(self.out.constants, "counts", {}) or {}
        for i, text in enumerate(f.operands):
            a, b = f.unit(0, i).value, f.unit(1, i).value
            if "\0" in text and a in counts and b == (a or 0) + 1:
                name, n = counts[a]
                if n == f.copies:
                    return str(name)
        return str(f.copies)

    def _reachable(self, lp: Loop) -> bool:
        """Every use of a copy's label can be written; notes whether `start:` is
        used."""
        f, (lo, hi) = lp.fit, lp.rows
        starts = {f.unit(k, 0).at for k in range(f.copies)}
        lp.start = 0 in f.own.values()
        for j, to in f.own.items():
            if (to and to not in lp.body) or (not to and f.unit(0, j).label and lp.lead):
                return False
            name, (a, b) = lp.body.get(to, ""), (min(j, to), max(j, to))
            if name[:1] == "!" and any(lp.body.get(x) == name for x in range(a + 1, b)):
                return False  # (another label of that name is nearer)
        for j, text in enumerate(f.operands):
            if text not in ("\0", "\1") and f.unit(0, j).jumps and f.unit(0, j).value in starts:
                if lp.lead and f.unit(0, j).value == f.units[0].at:
                    continue
                if lp.name is None:
                    return False
                lp.start = True
        rows = self.base[lp.file]
        for k in range(f.copies):
            for i in range(f.size):
                lab = f.unit(k, i).label
                if lab is None or (lp.lead and k == i == 0):
                    continue
                if lab[2]:
                    if self._crosses(rows, lab[2], lo, hi):
                        return False
                    continue
                for file, at in self.uses.get(lab[1], []):
                    if file == lp.file and lo <= at < hi:
                        continue
                    stmt = statement(self.base[file][at])
                    if lp.body.get(i, "")[:1] == "!":
                        return False
                    # (`-1`: the address less one, in a table of addresses for RTS)
                    if lp.name is None or re.search(rf"\b{lab[1]}\s*[+-](?!1\b)", stmt) \
                            or re.search(rf"\b{lab[1]}\s*\+1\b", stmt):  # fmt: skip
                        return False
                    lp.start = lp.start or i == 0
        if f.onward:
            self._after(lp, rows, hi)
        return True

    @staticmethod
    def _crosses(rows: list[Row], name: str, lo: int, hi: int) -> bool:
        """A multi-label inside the block is meant by a branch outside it."""
        for part, sign in ((rows[hi:], "-"), (rows[lo - 1 :: -1] if lo else [], "+")):
            for row in part:
                stmt = statement(row)
                if stmt == f"{name}:":
                    break
                if f"{name}{sign}" in stmt:
                    return True
        return False

    def _after(self, lp: Loop, rows: list[Row], hi: int) -> None:
        """The label behind the last copy goes when only the branches to the next copy used it."""
        lo, f = lp.rows[0], lp.fit
        onward = {f.unit(k, j).row for k in range(f.copies) for j, text in enumerate(f.operands)
                  if text == "\1" and j not in f.own}  # fmt: skip
        for i in range(hi, len(rows)):
            row = rows[i]
            if row.span is not None:
                return
            if row.label is None or not row.text:
                continue
            a, flat = row.label
            if row.local:
                back = self._crosses(rows, row.local, i, i + 1)
                last = set()  # (the branches that mean this one, not one inside the copy)
                for at in range(hi - 1, lo, -1):
                    stmt = statement(rows[at])
                    if stmt == f"{row.local}:":
                        break
                    if f"{row.local}+" in stmt:
                        last.add(at)
                outer = self._crosses([*rows[:lo], *rows[hi:]], row.local,
                                      i - (hi - lo), i + 1 - (hi - lo))  # fmt: skip
                if back and last and last <= onward and not outer:
                    lp.hide.add(i)
            elif (
                self.r.tiers.get(a) in ("auto", "derived")
                and a not in self.r.entries
                and all(file == lp.file and at in onward for file, at in self.uses.get(flat, []))
            ):
                lp.hide.add(i)

    # ---- writing ----------------------------------------------------------------------------

    def apply(self, chosen: list[Loop | repeat_calls.Macro] | None = None) -> None:
        """Write both trees with the chosen blocks (all of them by default)."""
        todo = self.blocks if chosen is None else chosen
        self.chosen = todo
        code: dict[str, str] = {}
        said: dict[str, str] = {}
        for lp in todo:
            if isinstance(lp, Loop) and lp.name is not None:
                for k in range(lp.fit.copies):
                    for i in range(lp.fit.size):
                        lab = lp.fit.unit(k, i).label
                        if lab is not None and lab[2] is None:
                            code[lab[1]] = lp.outside(k, i)
                            said[lab[1]] = lp.said(k, i)
        subs = repeat_loop.Subs(code, said, {lp.name: (lp.fit.copies, lp.bound) for lp in todo
                                             if isinstance(lp, Loop) and lp.name})  # fmt: skip
        put: dict[tuple[str, int], tuple[int, list[Row]]] = {}
        above: dict[tuple[str, int], list[Row]] = {}
        hide: set[tuple[str, int]] = set()
        for b in todo:
            if isinstance(b, Loop):
                lo, hi = b.rows
                put[b.file, lo] = (hi, repeat_loop.write(self, b, subs))
                hide |= {(b.file, i) for i in b.hide}
            else:
                file, at = b.home
                above[b.home] = b.definition(
                    spaced=next((q.text for q in self.base[file][at:] if q.text is not None), "")
                    == ""
                )
                for site in b.sites:
                    lo, hi = site.rows
                    put[site.file, lo] = (hi, site.write(self.base[site.file], b))
        for file, rows in self.base.items():
            new: list[Row] = []
            i = 0
            while i < len(rows):
                new += above.get((file, i), [])
                if (file, i) in put:
                    i, more = put[file, i]
                    new += more
                    if more[0].text == "" and i < len(rows) and rows[i].text:
                        new.append(Row("", None))  # (as before it)
                    continue
                if (file, i) in hide:
                    new.append(Row(None, rows[i].orig, rows[i].span, rows[i].label))
                    i += 1
                    continue
                n, more = subs.rows(rows, i)
                new += more
                i += n
            self.out.rows[file] = new
        self.out.finish()

    def report(self) -> list[str]:
        loops = [b for b in self.chosen if isinstance(b, Loop)]
        calls = [b for b in self.chosen if not isinstance(b, Loop)]
        out = []
        if loops:
            lines = sum(b.fit.saved for b in loops)
            out.append(f"repeated code: {len(loops)} loops for {sum(b.fit.copies for b in loops)}"
                       f" copies, {lines} lines fewer")  # fmt: skip
        out += [f"macro {b.name}: {len(b.sites)} calls" for b in calls]
        if left := len(self.blocks) - len(self.chosen):
            out.append(f"repeated code left as it was, the proof refused it: {left}")
        return out


def statement(row: Row) -> str:
    return QUOTED.sub("", row.text or "").split("//", 1)[0].strip()


def common(names: list[tuple[int, str]]) -> Family | None:
    """The family most of the names belong to, each with its copy's number in it."""
    by: Counter[tuple[str, str, int]] = Counter()
    for k, n in names:
        for m in re.finditer(r"\d+", n):
            by[n[: m.start()], n[m.end() :], int(m[0]) - k] += 1
    if not by:
        return None
    (before, after, first), count = by.most_common(1)[0]
    if count < 2 or count * 2 <= len(names) or first < 0:
        return None
    return Family(before, after, first)
