"""Write one loop, and the names of its copies everywhere else."""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from rc64.render import prose, repeat_prose
from rc64.render.output import WORD, Row

BODY = "        "  # an instruction of a loop's body
LABEL = "    "
TABLE = re.compile(r"^    \.(word|byte) ([^/]*?)\s*$")
COPY = re.compile(r"([<>]?)([\w.]+)\[0\](.*)")


@dataclass
class Subs:
    """The labels loops replaced: how code and how a comment writes them now."""

    code: dict[str, str]
    said: dict[str, str]
    loops: dict[str, tuple[int, str]] = field(default_factory=dict)  # name -> copies, the bound

    def _swap(self, text: str, names: dict[str, str]) -> str:
        return WORD.sub(lambda m: names.get(m[0], m[0]), text)

    def comment(self, text: str) -> str:
        new = self._swap(text, self.said)
        if new != text:
            for loop, (n, _bound) in self.loops.items():
                new = repeat_prose.collapse(new, loop, n)
        return new

    def statement(self, text: str) -> str:
        return self._swap(text, self.code)

    def rows(self, rows: list[Row], i: int) -> tuple[int, list[Row]]:
        """(how many rows from `i`, what stands there now)."""
        row = rows[i]
        if row.text is None or not self.code:
            return 1, [row]
        if row.raw is not None:
            n, text, indent = row.raw
            new = self.comment(text)
            if new == text:
                return n, rows[i : i + n]
            olds = [Row(None, q.orig, q.span, q.label) for q in rows[i : i + n]]
            return n, [Row(t, None) for t in prose.wrap(new, indent)] + olds
        stmt, mark, said = row.text.partition("//")
        if not any(w in self.code for w in WORD.findall(row.text)):
            return 1, [row]
        if (table := self._table(rows, i)) is not None:
            return table
        now = self.statement(stmt)
        said = self.comment(said)
        if now != stmt and mark:
            now = prose.left(now.strip()).removesuffix("//")
        text = f"{now}{mark}{said}"
        above: list[Row] = []
        if len(text) > prose.WIDTH and mark and stmt.strip():
            above = [Row(t, None) for t in prose.wrap(said.strip(), prose.INDENT)]
            text = now.rstrip()
        return 1, [*above, Row(text, row.orig, row.span, row.label, local=row.local)]

    def _table(self, rows: list[Row], i: int) -> tuple[int, list[Row]] | None:
        """A table of the copies' addresses: one `.fillword` (`.fill` for one half of each) when
        it lists every copy in order, else rows that fit the line."""
        m = TABLE.match(rows[i].text or "")
        if m is None or rows[i].span is None:
            return None
        kind, n = m[1], i
        entries: list[str] = []
        spans: list[tuple[int, int, str | None]] = []
        while n < len(rows):
            q = rows[n]
            if q.text is not None:
                got = TABLE.match(q.text)
                if got is None or got[1] != kind or q.span is None or q.said:
                    break
                entries += [self.statement(e.strip()) for e in got[2].split(",")]
                spans.append(q.span)
            n += 1
        if not spans:
            return None
        while rows[n - 1].text is None:  # (what follows the table keeps its own rows)
            n -= 1
        olds = [Row(None, q.orig, q.span, q.label) for q in rows[i:n]]
        lo, hi, obj = spans[0][0], spans[-1][1], spans[0][2]
        first = COPY.fullmatch(entries[0])
        if first is not None and (loop := first[2].rsplit(".", 1)[-1]) in self.loops:
            count, bound = self.loops[loop]
            if entries == [f"{first[1]}{first[2]}[{k}]{first[3]}" for k in range(count)]:
                fill = "fillword" if kind == "word" else "fill"
                text = f"    .{fill} {bound}, {first[1]}{first[2]}[i]{first[3]}"
                return n - i, [Row(text, None, (lo, hi, obj)), *olds]
        size, out, line = 2 if kind == "word" else 1, [], ""
        for e in entries:
            if line and len(line) + len(e) + 2 > prose.WIDTH:
                out.append(line)
                line = ""
            line = f"{line}, {e}" if line else f"    .{kind} {e}"
        at, new = lo, []
        for part in [*out, line]:
            end = at + size * (part.count(",") + 1)
            new.append(Row(part, None, (at, end, obj)))
            at = end
        return n - i, [*new, *olds]


@dataclass
class Said:
    """The comments of one place in the body, per copy."""

    heads: list[tuple[int, str]] = field(default_factory=list)
    blocks: list[tuple[int, str]] = field(default_factory=list)
    lines: list[tuple[int, str]] = field(default_factory=list)  # an analyst's
    notes: list[tuple[int, str]] = field(default_factory=list)  # a tool's


def comments(rows: list[Row]) -> tuple[list[str], list[str], list[str]]:
    """(headers, block comments, a tool's own lines) among the rows above an instruction."""
    heads: list[str] = []
    blocks: list[str] = []
    tools: list[str] = []
    i, after = 0, False
    while i < len(rows):
        row = rows[i]
        if row.raw is not None and row.text is not None:
            (heads if after else blocks).append(row.raw[1])
            i += row.raw[0]
            after = False
            continue
        if row.text is not None:
            t = row.text.strip()
            after = t == prose.DIVIDER
            if t.startswith("// ") and not t.startswith("// fall through"):
                tools.append(t[3:])
        i += 1
    return heads, blocks, tools


# (what one copy moves or clears, by its own addresses: the loop's statement says it for all)
MOVED = re.compile(r"(?:copies|fills) \d+ bytes ")


def gather(rep: Any, lp: Any) -> list[Said]:
    f, rows = lp.fit, rep.base[lp.file]
    out = [Said() for _ in range(f.size)]
    for k in range(f.copies):
        for i in range(f.size):
            u = f.unit(k, i)
            heads, blocks, tools = comments(rows[u.pre : u.row])
            out[i].heads += [(k, t) for t in heads]
            out[i].blocks += [(k, t) for t in blocks if not MOVED.match(t)]
            out[i].notes += [(k, t) for t in tools]
            said = rows[u.row].said
            if said and MOVED.search(said):
                said = "; ".join(p for p in said.split("; ") if not MOVED.match(p))
            if said:
                (out[i].lines if u.at in rep.r.prose.inline else out[i].notes).append((k, said))
    return out


def binder(lp: Any, said: list[Said]) -> repeat_prose.Binder:
    """What the texts of each copy may call its own."""
    f = lp.fit
    names: list[dict[str, str]] = [{} for _ in range(f.copies)]
    for k in range(f.copies):
        for j in range(f.copies):
            for i in range(f.size):
                lab = f.unit(j, i).label
                if lab is None or lab[2] or (lp.lead and i == 0) or lp.name is None and i == 0:
                    continue
                at = f.var if j == k else f"{f.var} + 1" if j == k + 1 else str(j)
                inner = lp.body.get(i, "") if i else ""
                if j == k and inner:
                    names[k][lab[1]] = inner
                elif lp.name is not None:
                    names[k][lab[1]] = f"{lp.name}[{at}]" + (f".{inner}" if inner else "")
        for v in f.varies:
            names[k][v.names[k].rsplit(".", 1)[-1]] = v.text.replace("\0", f.var)
    b = repeat_prose.Binder(f.var, lp.first, names)
    b.learn((k, t) for s in said for part in (s.heads, s.blocks, s.lines) for k, t in part)
    return b


def write(rep: Any, lp: Any, subs: Subs) -> list[Row]:
    f, rows = lp.fit, rep.base[lp.file]
    lo, hi = lp.rows
    said = gather(rep, lp)
    b, kept = binder(lp, said), repeat_prose.Kept()
    tell: Callable[[str], str] = subs.comment
    out: list[Row] = []
    lp.onward_names = []

    def comment(text: str, indent: str) -> None:
        out.extend(Row(t, None) for t in prose.wrap(tell(text), indent))

    if any(rows[i].text == "" for i in range(lo, f.units[0].row)):
        out.append(Row("", None))
    if said[0].heads:
        out.append(Row(prose.DIVIDER, None))
        comment(repeat_prose.headers(said[0].heads, b, kept), "")
        out.append(Row(prose.DIVIDER, None))
        said[0].heads = []
    if lp.lead:
        q = next(rows[i] for i in range(lo, f.units[0].row) if rows[i].label and rows[i].text)
        out.append(Row(q.text, None, label=q.label, local=q.local))
    if lp.name is not None:
        flats = [lab[1] for k in (0, f.copies - 1) if (lab := f.unit(k, 0).label)]
        each = f.var if f.var != "i" else "value of i"
        out.append(Row(f"// {' to '.join(flats)}: one copy for each {each}.", None))
    head = f".for (var {f.var} = 0; {f.var} < {lp.bound}; {f.var}++) {{"
    out.append(Row(f"{lp.name}: {head}" if lp.name else f"{prose.INDENT}{head}", None))
    for i in range(f.size):
        _place(rep, lp, i, said[i], b, kept, comment, out, subs)
    if lp.onward:
        at = f"{LABEL}{lp.onward}:"
        text = "the next copy; behind the last one, the code after the loop"
        out.append(Row(f"{at:<{prose.CODE_COL}}// {text}", None, names=lp.onward_names))
    out.append(Row("}" if lp.name else f"{prose.INDENT}}}", None))
    out += [Row(None, q.orig, q.span, q.label) for q in rows[lo:hi] if q.orig is not None]
    return out


def _place(rep: Any, lp: Any, i: int, s: Said, b: repeat_prose.Binder, kept: repeat_prose.Kept,
           comment: Callable[[str, str], None], out: list[Row], subs: Subs) -> None:  # fmt: skip
    """One instruction of the body with its label and its comments."""
    f = lp.fit
    for k, text in s.heads:
        got = repeat_prose.note(text, b, k, kept)
        if got:
            comment(got, BODY)
    label = lp.body.get(i) or ("start" if i == 0 and lp.start else None)
    names = []
    for k in range(f.copies):
        lab = f.unit(k, i).label
        if lab is None or (lab[2] and not label) or (lp.lead and i == 0):
            if lab is not None and (k or not lp.lead) and lp.onward:
                lp.onward_names.append((lab[0], lab[1], lp.onward))
            continue
        if label and label[0] == "!":
            text = label
        elif lp.name:
            text = lp.outside(k, i) if label else lp.said(k, i)
        else:
            text = lab[2] or str(label)
        names.append((lab[0], lab[1], text))
    if label:
        out.append(Row(f"{LABEL}{label}:", None, names=names))
    elif names:  # (nothing uses the start of a copy: the loop's own label says it)
        out[-1].names = names
    if s.blocks:
        base, more = repeat_prose.merge(s.blocks, b, kept)
        comment("\n".join([base, *more]), BODY)
    line, more = repeat_prose.merge(s.lines, b, kept) if s.lines else ("", [])
    notes = {t: sum(x == t for _k, x in s.notes) for _k, t in s.notes}
    whole = [t for t, n in notes.items() if n == f.copies]
    if not line and len(whole) == 1:
        line = whole[0]
    elif not line and s.notes and len({b.bind(k, t) for k, t in s.notes}) == 1 \
            and len(s.notes) == f.copies:  # fmt: skip
        line = b.bind(*s.notes[0])
    stmt = _statement(lp, i, subs)
    line = subs.comment(line)
    text = f"{BODY}{stmt}"
    if line:
        full = f"{text:<{prose.CODE_COL}}{'' if len(text) < prose.CODE_COL else '  '}// {line}"
        if len(full) > prose.WIDTH:
            more = [line, *more]
        else:
            text = full
    for t in more:
        comment(t, BODY)
    spans = [rep.base[lp.file][f.unit(k, i).row].span for k in range(f.copies)]
    out.append(Row(text, None, spans[0], more=[x for x in spans[1:] if x is not None]))


def _statement(lp: Any, i: int, subs: Subs) -> str:
    f = lp.fit
    u, text = f.unit(0, i), f.operands[i]
    if text == "\1":
        if i in f.own:
            to = f.own[i]
            text = lp.body.get(to, "start")
            if text.startswith("!"):
                text += "+" if to > i else "-"
        else:
            text = lp.onward
    mn = u.text.split(" ", 1)[0]
    return re.sub(r"\s+$", "", f"{mn} {subs.statement(text.replace(chr(0), f.var))}")
