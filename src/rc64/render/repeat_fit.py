"""Where unrolled code repeats, and what each copy's operands have in common.

Input is a file's code as `Unit`s, one per instruction of the readable tree, cut into segments
wherever something other than a label or a comment stands between two instructions. `repeats`
finds the stretches where a block of instructions stands three or more times in a row with the
same opcodes; `fit` decides whether every operand follows from the copy's number, and writes the
one operand that stands for all of them. A name that only one copy uses is never given up: the
operands that vary share a base name, or their names differ in one number that steps with the copy.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field

from rc64 import kickexpr

BRANCHES = ("bcc", "bcs", "beq", "bmi", "bne", "bpl", "bvc", "bvs", "jmp", "jsr")
LOADS = ("lda", "ldx", "ldy")
LITERAL = re.compile(r"\$[0-9A-Fa-f]+|%[01]+|\d+")
NAME = re.compile(r"[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*")
CORE = re.compile(rf"({NAME.pattern})(?:\s*([+-])\s*(\$[0-9A-Fa-f]+|\d+))?")
# an operand around its expression: brackets and the index, or `#`, `<` and the index
BRACKETS = re.compile(r"(\()([^()]*)(\),y|,x\)|\))")
PLAIN = re.compile(r"(#?[<>]?)(.*?)(,[xy]|)")
MIN = 3  # copies: any two values lie on a line


@dataclass
class Unit:
    row: int  # its row in the file
    pre: int  # the first row of the labels and comments above it
    at: int  # where it runs
    size: int
    code: int  # the opcode
    mode: str
    value: int | None  # the operand; a branch's target
    text: str  # the statement
    label: tuple[int, str, str | None] | None = None  # address, flat name, multi-label
    fixed: bool = False  # its operand has a label or is written by the program

    @property
    def mn(self) -> str:
        return self.text.split(" ", 1)[0].split(".")[0]

    @property
    def jumps(self) -> bool:
        return self.mn in BRANCHES and self.mode in ("rel", "abs")

    @property
    def operand(self) -> str:
        return self.text.partition(" ")[2].strip()

    @property
    def end(self) -> int:
        return self.at + self.size


@dataclass
class Vary:
    """A name that steps with the copy: what each copy calls it, and the one expression."""

    names: list[str]
    text: str


@dataclass
class Fit:
    units: list[Unit]
    size: int  # instructions of one copy
    copies: int
    var: str = "i"
    operands: list[str] = field(default_factory=list)
    varies: list[Vary] = field(default_factory=list)
    own: dict[int, int] = field(default_factory=dict)  # instruction -> the one it branches to
    onward: bool = False  # a branch goes to the next copy

    def unit(self, copy: int, i: int) -> Unit:
        return self.units[copy * self.size + i]

    @property
    def saved(self) -> int:
        return self.copies * self.size - self.size - 2

    @property
    def share(self) -> float:
        """Of the lines, how many the loop saves: many short copies before a few long ones."""
        return self.saved / (self.copies * self.size)


Resolve = Callable[[str], int | None]
Tool = Callable[[str], bool]


def pays(copies: int, size: int) -> bool:
    """The loop at least halves the lines."""
    return copies >= MIN and copies * size >= 2 * (size + 2)


def split(text: str) -> re.Match[str] | None:
    """(before, expression, after) of an operand."""
    return BRACKETS.fullmatch(text) or PLAIN.fullmatch(text)


# ---- where opcodes repeat -------------------------------------------------------------------


def stretches(codes: list[int]) -> Iterator[tuple[int, int, int]]:
    """(start, length, period) of each stretch whose opcodes repeat at least three times."""
    seen: dict[tuple[int, ...], int] = {}
    done: dict[int, int] = {}  # period -> how far it was followed
    for i in range(len(codes)):
        periods = {1, 2, 3}
        gram = tuple(codes[i : i + 4])
        if gram in seen:
            periods.add(i - seen[gram])
        seen[gram] = i
        for p in sorted(periods):
            a = i - p
            if a < 0 or done.get(p, 0) > a or codes[a] != codes[i]:
                continue
            while a > 0 and codes[a - 1] == codes[a - 1 + p]:
                a -= 1
            b = i
            while b < len(codes) and codes[b] == codes[b - p]:
                b += 1
            done[p] = b - p
            if b - a >= MIN * p:
                yield a, b - a, p


def best(
    units: list[Unit], resolve: Resolve, tool: Tool, accept: Callable[[Fit], bool]
) -> list[Fit]:
    """The repeats of one segment that pay and `accept` takes, none overlapping: the largest share
    of the lines saved first."""
    found: list[tuple[float, int, int, Fit]] = []
    for a, length, p in stretches([u.code for u in units]):
        for s in range(a, a + p):
            if units[s + p - 1].mn in LOADS and units[s].mn not in LOADS:
                continue  # (it would end by loading what the next copy stores)
            c = s
            while (n := (a + length - c) // p) >= MIN:
                if not pays(n, p):
                    break
                f = fit(units[c : c + n * p], p, resolve, tool)
                if f is not None and pays(f.copies, p):
                    starts = sum(f.unit(k, 0).label is not None for k in range(f.copies))
                    found.append((-f.share, -starts, c, f))
                c += max(1, (f.copies - 1 if f is not None else 1)) * p
    found.sort(key=lambda x: x[:3])
    out: list[Fit] = []
    used: set[int] = set()
    barred: dict[int, set[int]] = {}  # a block's size -> where a longer loop of it was refused
    for *_, c, f in found:
        span = range(c, c + f.copies * f.size)
        if not used.isdisjoint(span) or not barred.get(f.size, set()).isdisjoint(span):
            continue
        if accept(f):
            used.update(span)
            out.append(f)
        else:  # (the same loop begun one instruction later would hide what stood in the way)
            barred.setdefault(f.size, set()).update(span)
    return out


# ---- operands -------------------------------------------------------------------------------


def fit(units: list[Unit], size: int, resolve: Resolve, tool: Tool) -> Fit | None:
    """The longest run of copies from the first unit whose operands all follow the copy's
    number."""
    n = len(units) // size
    if any(u.fixed for u in units[: MIN * size]):
        return None
    for k in range(n):
        if any(u.fixed for u in units[k * size : (k + 1) * size]):
            n = k
            break
    for i in range(size):
        n = min(n, _reach([units[k * size + i] for k in range(n)], units, size, i))
        if n < MIN:
            return None
    while n >= MIN:
        f = Fit(units[: n * size], size, n)
        if all(_operand(f, i, resolve, tool) for i in range(size)):
            varied = f.varies or any("\0" in t for t in f.operands)
            return f if varied or size >= 3 else None
        n -= 1
    return None


def _reach(us: list[Unit], units: list[Unit], size: int, i: int) -> int:
    """How many copies the values of one instruction follow a rule, before looking at names."""
    vals = [u.value for u in us]
    if vals[0] is None:
        return len(us)
    if us[0].jumps:
        starts = [units[k * size].at for k in range(len(us))]
        steps = [v - s for v, s in zip(vals, starts, strict=True) if v is not None]
        if len(set(steps[:MIN])) == 1:
            return _same(steps)
    nums = [int(v or 0) for v in vals]
    n = _same([b - a for a, b in zip(nums, nums[1:], strict=False)]) + 1
    if n < MIN and us[0].mode == "imm":
        for seq in (nums, [255 - v for v in nums]):
            k = 1
            while k < len(seq) and seq[k - 1] and seq[k] in (seq[k - 1] * 2, seq[k - 1] / 2) \
                    and (k < 2 or (seq[k] > seq[k - 1]) == (seq[1] > seq[0])):  # fmt: skip
                k += 1
            n = max(n, k)
    return n


def _same(xs: list[int]) -> int:
    n = 0
    while n < len(xs) and xs[n] == xs[0]:
        n += 1
    return n


def _operand(f: Fit, i: int, resolve: Resolve, tool: Tool) -> bool:
    """Write the operand of instruction `i` of the body; `\\0` stands for the variable."""
    us = [f.unit(k, i) for k in range(f.copies)]
    texts, vals = [u.operand for u in us], [u.value for u in us]
    if vals[0] is None:
        f.operands.append(texts[0])
        return len(set(texts)) == 1
    lo, hi = f.units[0].at, f.units[-1].end
    if us[0].jumps:
        starts = [f.unit(k, 0).at for k in range(f.copies)]
        ends = [f.unit(k, f.size - 1).end for k in range(f.copies)]
        offs = {v - s for v, s in zip(vals, starts, strict=True) if v is not None}
        if all(v == e for v, e in zip(vals, ends, strict=True)):
            f.onward = True
            f.operands.append("\1")
            return True
        if len(offs) == 1 and all(s <= (v or 0) < e
                                  for v, s, e in zip(vals, starts, ends, strict=True)):  # fmt: skip
            at = starts[0] + offs.pop()
            to = next((j for j in range(f.size) if f.unit(0, j).at == at), None)
            if to is None:
                return False
            f.own[i] = to
            f.operands.append("\1")
            return True
        # one place outside, or the start of one of the copies
        if len(set(vals)) > 1 or (lo <= (vals[0] or 0) < hi and vals[0] not in starts):
            return False
        f.operands.append(texts[0])
        return not (lo <= (vals[0] or 0) < hi and texts[0].startswith("!"))
    if us[0].mode != "imm" and any(lo <= (v or 0) < hi for v in vals):
        return False  # (the copies read or write their own instructions)
    if len(set(vals)) == 1:
        named = [t for t in texts if not LITERAL.fullmatch(t.lstrip("#"))]
        f.operands.append(max(named or texts, key=texts.count))
        return True
    text = _varying(f, texts, [int(v or 0) for v in vals], resolve, tool)
    if text is None:
        return False
    f.operands.append(text)
    return True


def _varying(f: Fit, texts: list[str], vals: list[int], resolve: Resolve, tool: Tool) -> str | None:
    got = [split(t) for t in texts]
    if any(m is None for m in got) or len({(m[1], m[3]) for m in got if m}) != 1:
        return None
    first = got[0]
    assert first is not None
    before, after = first[1], first[3]
    cores = [m[2] for m in got if m]
    if all(LITERAL.fullmatch(c) for c in cores):
        text = _number(vals) if before == "#" else _step(cores[0], vals)
        return None if text is None else f"{before}{text}{after}"
    parts = [CORE.fullmatch(c) for c in cores]
    if any(m is None for m in parts):
        return None
    names = [m[1] for m in parts if m]
    if len(set(names)) > 1 and family(names) is None and not all(tool(x) for x in names):
        return None
    where = []
    for m in parts:
        assert m is not None
        a = resolve(m[1])
        if a is None:
            return None
        where.append(a + (int(m[2] + str(_int(m[3]))) if m[2] else 0))
    text = _step(cores[0], where)
    if text is None:
        return None
    if len(set(names)) > 1:
        f.varies.append(Vary(names, _step(names[0], where) or names[0]))
    return f"{before}({text}){after}" if before in ("#<", "#>") else f"{before}{text}{after}"


def _int(text: str) -> int:
    base = {"$": 16, "%": 2}.get(text[0], 10)
    return int(text.lstrip("$%"), base)


def _step(base: str, vals: list[int]) -> str | None:
    """`base + 40*i`."""
    d = vals[1] - vals[0]
    if d == 0 or any(b - a != d for a, b in zip(vals, vals[1:], strict=False)):
        return None
    return f"{base} {'+' if d > 0 else '-'} {_times(abs(d))}"


def _times(d: int) -> str:
    return "\0" if d == 1 else f"{d if d < 256 or d % 256 else kickexpr.number(d, 2)}*\0"


def _number(vals: list[int]) -> str | None:
    """An immediate that is a plain number: a line, one bit, or all bits but one."""
    line = _step(kickexpr.number(vals[0]), vals)
    if line is not None:
        return line.removeprefix("$00 + ")
    for seq, form in ((vals, "{}"), ([255 - v for v in vals], "$FF - ({})")):
        if any(v <= 0 or v & (v - 1) for v in seq):
            continue
        for sign in ("<<", ">>"):
            one = seq[0]
            if all(v == (one << k if sign == "<<" else one >> k) for k, v in enumerate(seq)):
                first = "1" if one == 1 else kickexpr.number(one)
                return form.format(f"{first} {sign} \0")
    return None


# ---- names that differ in one number --------------------------------------------------------


@dataclass(frozen=True)
class Family:
    before: str
    after: str
    first: int  # the number in copy 0
    step: int


def family(names: list[str], copies: list[int] | None = None) -> Family | None:
    """What the names have in common when one number steps with the copy (`copies`: which copy
    each name is of)."""
    ks = copies if copies is not None else list(range(len(names)))
    parts = [re.split(r"(\d+)", n) for n in names]
    if len(names) < 2 or len({len(p) for p in parts}) != 1:
        return None
    differ = [j for j in range(len(parts[0])) if len({p[j] for p in parts}) > 1]
    if len(differ) != 1 or differ[0] % 2 == 0:
        return None
    j = differ[0]
    nums = [int(p[j]) for p in parts]
    step, rest = divmod(nums[1] - nums[0], ks[1] - ks[0])
    if rest or not step or any(n != nums[0] + step * (k - ks[0])
                               for n, k in zip(nums, ks, strict=True)):  # fmt: skip
        return None
    return Family("".join(parts[0][:j]), "".join(parts[0][j + 1 :]),
                  nums[0] - step * ks[0], step)  # fmt: skip


def check(f: Fit, resolve: Resolve) -> str | None:
    """Evaluate every operand that varies for every copy against the image (PLAN 2.7 rule 14):
    what does not agree, or None."""
    for i, text in enumerate(f.operands):
        if "\0" not in text:
            continue
        m = split(text)
        core = m[2] if m else text
        names = {n: a for n in NAME.findall(core) if (a := resolve(n)) is not None}
        for k in range(f.copies):
            want = f.unit(k, i).value or 0
            try:
                v, _ = kickexpr.evaluate(core.replace("\0", "i"), k, names, {})
            except kickexpr.ExprError as exc:
                return str(exc)
            got = int(v)
            if m and m[1] in ("#<", "#>"):
                got = got & 0xFF if m[1] == "#<" else got >> 8 & 0xFF
            if got != want:
                return f"copy {k}: {text!r} gives {got}, the image holds {want}"
    return None
