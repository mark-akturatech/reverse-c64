"""Local labels in the readable tree (multi-labels design).

A code label that only its own routine branches or jumps to says nothing when its name is a
tool's (`lbl_8d3a`) or repeats the routine's (`return_from_move_player_x`): the readable tree
writes it as a KickAssembler multi-label named from the shape of the code, `!loop`, `!next`,
`!skip` or `!return`. A name that says something (`check_next_piece`) stays as it is, and so does
any label another routine, a table, a link or an operand names. The orig tree keeps every flat
name; `build/linemap.json` and `build/main.vs` give a multi-label's address under its flat name.

Everything is decided on the rendered rows, where every use of a name can be seen. KickAssembler
binds `!name-` and `!name+` to the nearest definition before or after the line and reports no
error when that is another one, so a name is given only when each reference binds to its own
target. Comments that name a replaced label describe it (`the loop above`); a label whose mention
cannot be put into words stays flat.
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field
from typing import Any

from rc64.analyze.util import parse_hex
from rc64.render import homes, prose, repeats
from rc64.render.output import QUOTED, WORD, Output, Row

BRANCHES = "bcc|bcs|beq|bmi|bne|bpl|bvc|bvs|jmp"
BRANCH = re.compile(rf"^ +({BRANCHES}) ([A-Za-z_]\w*)$")
STOP = re.compile(rf"^ +({BRANCHES}|jsr|rts|rti)\b")
# the name a label takes when another of its own stands between (the end of an if/else: `!next`)
SECOND = {"loop": "outer_loop", "skip": "next", "next": "skip"}
RESTATES = ("loop", "next", "skip", "return", "exit", "end", "done")
ORDINALS = ("first", "second", "third", "fourth", "fifth", "sixth", "seventh", "eighth", "ninth")
NOUNS = {"loop": "loop", "outer_loop": "outer loop", "next": "next step", "skip": "skip",
         "return": "return"}  # fmt: skip


@dataclass
class Report:
    written: Counter[str] = field(default_factory=Counter)  # multi-label name -> how many
    flat: Counter[str] = field(default_factory=Counter)  # why a label without a meaning stays
    flags: list[str] = field(default_factory=list)  # mentions no phrase fits
    described: int = 0  # mentions put into words
    falls: int = 0  # `// fall through` lines


@dataclass
class Label:
    addr: int
    flat: str
    file: str
    row: int  # its definition
    region: int  # the routine, by order in the file
    refs: list[int] = field(default_factory=list)  # the rows that branch to it
    name: str = ""

    def span(self) -> int:
        return max(self.refs[-1], self.row) - min(self.refs[0], self.row)


def code(row: Row) -> str:
    """The statement on a row of the readable tree."""
    return QUOTED.sub("", row.text or "").split("//", 1)[0].rstrip()


def finish(r: Any, out: Output, flat: bool = False) -> None:
    """The last steps of a render: fall-through marks, labels nothing uses dropped, local labels,
    repeated code, then both trees."""
    rep = Report()
    _fall_through(r, out, rep)
    out.drop_unused(r.keep())
    _Names(r, out, rep).run()
    out.local = rep
    if not flat:
        _gaps(out)
    out.repeats = repeats.Repeats(r, out)
    out.repeats.apply([] if flat else None)


def summary(rep: Report) -> list[str]:
    """The build report's lines."""
    out = []
    if rep.written:
        by = ", ".join(f"!{n} {k}" for n, k in rep.written.most_common())
        out.append(f"local labels: {sum(rep.written.values())} ({by})"
                   + (f", {rep.described} comments reworded" if rep.described else ""))  # fmt: skip
    if rep.flat:
        by = ", ".join(f"{why} {k}" for why, k in rep.flat.most_common())
        out.append(f"tool-named labels left as they are: {sum(rep.flat.values())} ({by})")
    if rep.flags:
        out.append(f"kept because a comment names them: {', '.join(rep.flags)[:100]}")
    return out


def _gaps(out: Output) -> None:
    """An empty line between a named table and the bytes behind it that belong to no name."""
    for rows in out.rows.values():
        new: list[Row] = []
        named: str | None = None  # the data object the last label was for
        label = False
        for row in rows:
            if row.label is not None:
                label = True
            elif row.text is not None and row.span is not None:
                oid = row.span[2] or ""
                if label:
                    named, label = (oid if oid[:2] in ("d:", "u:") else None), False
                elif named is not None and oid != named:
                    above = next((q.text for q in reversed(new) if q.text is not None), "")
                    if oid[:2] in ("d:", "u:") and above and not above.startswith("*="):
                        new.append(Row("", None))
                    named = None
            new.append(row)
        rows[:] = new


# ---- fall through ---------------------------------------------------------------------------


def _fall_through(r: Any, out: Output, rep: Report) -> None:
    """`// fall through` after the instruction that runs into the next routine's entry."""
    ends: dict[int, int] = {}  # storage address of an instruction -> the entry it runs into
    for e in r.f.of("edge"):
        dst = parse_hex(e.data["dst"])
        if e.data["kind"] == "fallthrough" and dst in r.entries and dst in r.named:
            src = parse_hex(e.data["src"])
            ends[parse_hex((r.ins.get(src) or {}).get("stored_at", e.data["src"]))] = dst
    if not ends:
        return
    for file, rows in out.rows.items():
        cur = homes.module_of_file(file)
        for i in range(len(rows) - 1, -1, -1):
            span = rows[i].span
            if span is None or span[0] not in ends or not file.startswith("src/"):
                continue
            if "fall" in (rows[i].said or "") and "through" in (rows[i].said or ""):
                continue  # (the analyst said so)
            dst = ends[span[0]]
            home = out.defined.get(dst)
            to = "" if home == file else f" to {r.homes.name(dst, cur)}"
            text = f"{prose.INDENT}// fall through{to}"
            new = [Row(text, text)]
            if i + 1 < len(rows) and next((x.text for x in rows[i + 1 :] if x.text is not None),
                                          "") not in ("", "}"):  # fmt: skip
                new.append(Row("", ""))
            rows[i + 1 : i + 1] = new
            rep.falls += 1


# ---- which labels, and their names ----------------------------------------------------------


def restates(name: str, routine: str) -> bool:
    """The name says only what the shape of the code says: `return_from_...`, or a control word
    beside the routine's own name (`draw_row_loop` in `draw_row`)."""
    if name.startswith("return_from_") or name in RESTATES:
        return True
    words = name.split("_")
    rest = [w for w in words if w not in RESTATES]
    return len(rest) < len(words) and sorted(rest) == sorted(routine.split("_"))


class _Names:
    def __init__(self, r: Any, out: Output, rep: Report) -> None:
        self.r, self.out, self.rep = r, out, rep
        self.regions: dict[str, list[int]] = {}  # file -> the routine of each row
        self.entry: dict[tuple[str, int], str] = {}  # (file, region) -> the routine's name
        self.loops: dict[tuple[str, int], list[tuple[int, int]]] = {}  # (head, latch) rows
        self.labels: dict[str, Label] = {}  # flat name -> a label that may be replaced
        # comments to change: file, first row, rows, the new text, its indent
        self.changes: list[tuple[str, int, int, str, str]] = []

    def run(self) -> None:
        self._find()
        self._uses()
        self._name()
        while bad := self._describe():
            for n in sorted(bad):
                del self.labels[n]
                self.rep.flat["a comment names it"] += 1
                self.rep.flags.append(n)
        self._write()
        for path, at, count, new, indent in reversed(self.changes):  # (row numbers stay right)
            self._replace(self.out.rows[path], at, count, new, indent)

    def _find(self) -> None:
        for file, rows in self.out.rows.items():
            region, regs = 0, []
            for i, row in enumerate(rows):
                a, n = row.label or (-1, "")
                if a in self.r.entries:
                    region += 1
                    self.entry[file, region] = n
                regs.append(region)
                if (
                    a in self.r.ins
                    and a not in self.r.entries
                    and a not in self.r.prose.headers
                    and row.text == f"{n}:"
                    and (self.r.tiers.get(a) in ("auto", "derived")
                         or restates(n, self.entry.get((file, region), "")))
                ):  # fmt: skip
                    self.labels[n] = Label(a, n, file, i, region)
            self.regions[file] = regs

    def _uses(self) -> None:
        """The branches to each label; any other use keeps it flat."""
        where = {(x.file, x.row): x for x in self.labels.values()}
        defs = {row.label[1]: (f, i) for f, rows in self.out.rows.items()
                for i, row in enumerate(rows) if row.label and row.text}  # fmt: skip
        bad: dict[str, str] = {}
        for file, rows in self.out.rows.items():
            regs = self.regions[file]
            for i, row in enumerate(rows):
                stmt = code(row)
                if not stmt or (file, i) in where:
                    continue
                m = BRANCH.match(stmt)
                if m:
                    f, at = defs.get(m.group(2), ("", 0))
                    if f == file and at < i and regs[at] == regs[i]:
                        self.loops.setdefault((file, regs[i]), []).append((at, i))
                for w in WORD.findall(stmt):
                    x = self.labels.get(w)
                    if x is None:
                        continue
                    if not m:
                        bad[w] = "operand"
                    elif x.file != file or x.region != regs[i]:
                        bad.setdefault(w, "other routine")
                    else:
                        x.refs.append(i)
        for n in [n for n, x in self.labels.items() if n in bad or not x.refs]:
            self.rep.flat[bad.get(n, "no branch")] += 1
            del self.labels[n]

    def shape(self, x: Label) -> str:
        rows = self.out.rows[x.file]
        body = [code(q) for q in rows[x.row + 1 :] if q.span is not None and q.text][:1]
        if x.flat.startswith("return_from_") or body in (["    rts"], ["    rti"]):
            return "return"
        if any(i > x.row for i in x.refs):
            return "loop"
        return "next" if all(self._continues(x, i) for i in x.refs) else "skip"

    def _continues(self, x: Label, ref: int) -> bool:
        """The branch leaves the loop around it, or goes to the step before the loop's end."""
        around = [q for q in self.loops.get((x.file, x.region), []) if q[0] <= ref <= q[1]]
        if not around:
            return False
        _head, latch = min(around, key=lambda q: q[1] - q[0])
        step = self.out.rows[x.file][x.row + 1 : latch]
        return x.row > latch or not any(q.label or STOP.match(code(q)) for q in step)

    def _name(self) -> None:
        """Shortest reach first, so an inner loop keeps the plain name."""
        given: dict[tuple[str, int], list[Label]] = {}
        for x in sorted(self.labels.values(), key=lambda x: (x.span(), x.addr)):
            others = given.setdefault((x.file, x.region), [])
            shape = self.shape(x)
            tool = self.r.tiers.get(x.addr) in ("auto", "derived")
            if not tool and shape not in x.flat.split("_"):
                del self.labels[x.flat]  # (its name says something else)
                continue
            for name in (shape, SECOND.get(shape, shape)):
                x.name = name
                same = [o for o in [*others, x] if o.name == name]
                if all(self._binds(o, same) for o in same):
                    others.append(x)
                    break
            else:
                self.rep.flat["another label of that name between"] += 1
                del self.labels[x.flat]

    @staticmethod
    def _binds(x: Label, same: list[Label]) -> bool:
        """Every reference finds `x` first among the definitions of its name."""
        for i in x.refs:
            back = x.row < i
            if any(o is not x and (x.row < o.row < i if back else i < o.row < x.row)
                   for o in same):  # fmt: skip
                return False
        return True

    # ---- comments ---------------------------------------------------------------------------

    def _describe(self) -> set[str]:
        """Put every mention of a replaced label into words (`changes`); returns the labels with
        a mention that cannot be (they stay flat)."""
        bad: set[str] = set()
        self.changes, self.rep.described = [], 0
        for file, rows in self.out.rows.items():
            i = 0
            while i < len(rows):
                row = rows[i]
                text = row.said or (row.text or "").partition("//")[2]
                if row.raw is None and not text:
                    i += 1
                    continue
                n, raw, indent = row.raw or (1, text, "")
                hit = [w for w in dict.fromkeys(WORD.findall(raw)) if w in self.labels]
                if hit and row.raw is None and row.said is None:
                    bad.update(hit)  # (a line the renderer made: a list, a map)
                elif hit:
                    new, miss = self._words(raw, file, i, n, indent)
                    bad.update(miss)
                    self.changes.append((file, i, n, new, indent))
                    self.rep.described += len(hit)
                i += n
        return bad

    @staticmethod
    def _replace(rows: list[Row], i: int, n: int, new: str, indent: str) -> None:
        """The readable tree's comment changed, the orig tree's kept."""
        row = rows[i]
        if row.raw is None:
            old, stmt = row.said or "", (row.text or "")
            line = stmt[: len(stmt) - len(old)] + new
            row.said = new
            if len(line) <= prose.WIDTH:
                row.text = line
                return
            row.text = line.split("//", 1)[0].rstrip()
            above = [Row(t, None) for t in prose.wrap(new, prose.INDENT)]
            above[0].raw = (len(above), new, prose.INDENT)
            rows[i:i] = above
            return
        olds = [Row(None, q.orig, q.span, q.label) for q in rows[i : i + n]]
        news = [Row(t, None) for t in prose.wrap(new, indent)]
        news[0].raw = (len(news), new, indent)
        rows[i : i + n] = news + olds

    def _words(self, raw: str, file: str, at: int, n: int, indent: str) -> tuple[str, set[str]]:
        miss: set[str] = set()
        header = self.out.rows[file][at].raw is not None and not indent
        names = "|".join(sorted((re.escape(w) for w in self.labels), key=len, reverse=True))
        pat = re.compile(
            r"(?:\b(the|a|an|this|that) )?(`?)(?<![\w.$/+-])(" + names + r")(?![\w/(])(`?)"
            r"(?: (?:loop|skip|return|label|branch target)\b)?",
            re.IGNORECASE,
        )

        def sub(m: re.Match[str]) -> str:
            tail = raw[m.end(4) : m.end(4) + 2]
            if bool(m.group(2)) != bool(m.group(4)) or re.match(r"[+-]\w|'s|\+", tail):
                miss.add(m.group(3))
                return m.group(0)
            start = not raw[: m.start()].strip() or re.search(
                r"[.!?:]\s+$|\n\W*$", raw[: m.start()]
            )
            said = self._phrase(self.labels[m.group(3)], file, at, n, header)
            if said is None:
                miss.add(m.group(3))
                return m.group(0)
            return said[0].upper() + said[1:] if start and m.start() == 0 else said

        new = pat.sub(sub, raw)
        miss |= {w for w in WORD.findall(new) if w in self.labels}
        return new, miss

    def _phrase(self, x: Label, file: str, at: int, n: int, header: bool) -> str | None:
        """`the loop above`, `the return at the end`, `the second loop in draw_board`."""
        noun = NOUNS[x.name]
        peers = sorted((o for o in self.labels.values() if (o.file, o.region, o.name)
                        == (x.file, x.region, x.name)), key=lambda o: o.row)  # fmt: skip
        if len(peers) > len(ORDINALS):
            return None
        which = "the " + (f"{ORDINALS[peers.index(x)]} " if len(peers) > 1 else "") + noun
        rows, here = self.out.rows[file], self.regions[file][at]
        if header:  # (a header stands above its label: a routine's entry, or data)
            j = next((j for j in range(at + n, len(rows)) if rows[j].label), None)
            a = rows[j].label if j is not None else None
            here = self.regions[file][j] if j is not None and a and a[0] in self.r.entries else -1
        if (x.file, x.region) != (file, here):
            routine = self.entry.get((x.file, x.region))
            return f"{which} in {routine}" if routine else None
        if header:
            return which + (" at the end" if x.name == "return" and len(peers) == 1 else "")
        if x.row < at and not any(q.span and q.text for q in rows[x.row : at]):
            return f"this {noun}"
        between = [o for o in peers if min(at, x.row) <= o.row <= max(at, x.row)]
        if between != [x]:
            return which
        return f"the {noun} " + ("above" if x.row < at else "below")

    # ---- the readable rows ------------------------------------------------------------------

    def _write(self) -> None:
        for file, rows in self.out.rows.items():
            mine = {n: x for n, x in self.labels.items() if x.file == file}
            if not mine:
                continue
            seen: set[str] = set()
            for row in rows:
                if row.label is not None and row.label[1] in mine and row.text:
                    x = mine[row.label[1]]
                    seen.add(x.flat)
                    row.text, row.local = f"!{x.name}:", f"!{x.name}"
                    self.rep.written[x.name] += 1
                    continue
                m = BRANCH.match(code(row)) if row.span is not None else None
                if m is None or m.group(2) not in mine:
                    continue
                x = mine[m.group(2)]
                sign = "-" if x.flat in seen else "+"
                stmt = f"{m.group(1)} !{x.name}{sign}"
                row.text = (f"{prose.left(stmt)} {row.said}" if row.said
                            else f"{prose.INDENT}{stmt}")  # fmt: skip
