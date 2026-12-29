"""KickAssembler expressions as the renderer writes them, evaluated with the assembler's meaning.
Shared by the `table_formulas` pass, which keeps a fit only when the
expression gives every byte back, and the renderer, which checks every generator line it writes
against the image before any file is written (PLAN 2.7 rule 14).

The subset: numbers (`$hex`, `%binary`, decimals with a fraction), the index `i`, labels,
`+ - * /`, `<< >>`, `& ^ |`, unary `-`, `<` (low byte) and `>` (high byte), parentheses, and the
calls `round floor mod min max pow sin cos toRadians` plus the `.function`s given. As in the
assembler, `/` is floating point, `round` is half up (`Math.round`), and a `.fill` value is
truncated toward zero and then masked to its width.

Python's `math.sin` and `pow` and Java's `Math` may differ in the last bit. A value that rests on
one of them is *tainted*; the evaluation reports its margin, the least distance of a tainted
value from the boundary of the `round`, `floor` or truncation that uses it, so a caller can refuse
a fit a last-bit difference could flip (`MARGIN`). Sums, products and quotients are IEEE in both
languages and give the same bits.
"""

from __future__ import annotations

import functools
import math
import re
from collections.abc import Callable
from dataclasses import dataclass, field

MARGIN = 1e-6  # a tainted value closer than this to a rounding boundary refuses the fit
_TOKEN = re.compile(
    r"\s*(?:(?P<num>\$[0-9A-Fa-f]+|%[01]+|\d+(?:\.\d+)?)|(?P<name>[A-Za-z_]\w*(?:\.\w+)*)"
    r"|(?P<op><<|>>|[-+*/()<>&|^,]))"
)
_BINARY = (("|",), ("^",), ("&",), ("<<", ">>"), ("+", "-"), ("*", "/"))  # lowest first


class ExprError(ValueError):
    pass


@dataclass(frozen=True)
class Node:
    kind: str  # num | name | call | unary | binary
    value: float = 0.0
    text: str = ""  # a name, a call's function or an operator
    args: tuple[Node, ...] = ()


@dataclass(frozen=True)
class Function:
    """A `.function name(params) { .return body }` definition."""

    name: str
    params: tuple[str, ...]
    body: str

    def source(self) -> str:
        return f".function {self.name}({', '.join(self.params)}) {{ .return {self.body} }}"


@dataclass
class _Ctx:
    names: dict[str, float]
    functions: dict[str, Function]
    margin: float = math.inf
    depth: int = 0
    seen: set[str] = field(default_factory=set)


def _tokens(text: str) -> list[str]:
    out, at = [], 0
    text = text.rstrip()
    while at < len(text):
        m = _TOKEN.match(text, at)
        if m is None or m.end() == at:
            raise ExprError(f"cannot read {text[at:]!r} in {text!r}")
        out.append(m.group(m.lastgroup or "op"))
        at = m.end()
    return out


@functools.lru_cache(maxsize=4096)
def parse(text: str) -> Node:
    toks = _tokens(text)
    pos = 0

    def peek() -> str | None:
        return toks[pos] if pos < len(toks) else None

    def take(want: str | None = None) -> str:
        nonlocal pos
        if pos >= len(toks) or (want is not None and toks[pos] != want):
            raise ExprError(f"expected {want or 'more'} in {text!r}")
        pos += 1
        return toks[pos - 1]

    def binary(level: int) -> Node:
        if level == len(_BINARY):
            return unary()
        left = binary(level + 1)
        while peek() in _BINARY[level]:
            op = take()
            left = Node("binary", text=op, args=(left, binary(level + 1)))
        return left

    def unary() -> Node:
        if peek() in ("-", "<", ">"):
            op = take()
            return Node("unary", text=op, args=(unary(),))
        return primary()

    def primary() -> Node:
        t = take()
        if t == "(":
            inner = binary(0)
            take(")")
            return inner
        if t[0] == "$":
            return Node("num", float(int(t[1:], 16)))
        if t[0] == "%":
            return Node("num", float(int(t[1:], 2)))
        if t[0].isdigit():
            return Node("num", float(t))
        if not (t[0].isalpha() or t[0] == "_"):
            raise ExprError(f"unexpected {t!r} in {text!r}")
        if peek() != "(":
            return Node("name", text=t)
        take("(")
        args = [binary(0)]
        while peek() == ",":
            take(",")
            args.append(binary(0))
        take(")")
        return Node("call", text=t, args=tuple(args))

    node = binary(0)
    if pos != len(toks):
        raise ExprError(f"unexpected {toks[pos]!r} in {text!r}")
    return node


def atom(text: str) -> bool:
    """The expression needs no parentheses after `<`, `>` or an operator."""
    return parse(text).kind in ("num", "name", "call")


def wrap(text: str) -> str:
    return text if atom(text) else f"({text})"


def _round(x: float) -> float:
    f = math.floor(x)
    return float(f + 1 if x - f >= 0.5 else f)


def _near(ctx: _Ctx, dist: float, tainted: bool) -> None:
    if tainted:
        ctx.margin = min(ctx.margin, dist)


def _builtin(ctx: _Ctx, name: str, vals: list[tuple[float, bool]]) -> tuple[float, bool]:
    xs = [v for v, _t in vals]
    taint = any(t for _v, t in vals)
    if name == "round" and len(xs) == 1:
        x = xs[0]
        _near(ctx, abs(x - math.floor(x) - 0.5), taint)
        return _round(x), False  # (a whole number both libraries agree on, past the margin)
    if name == "floor" and len(xs) == 1:
        x = xs[0]
        _near(ctx, min(x - math.floor(x), math.ceil(x) - x), taint)
        return float(math.floor(x)), False
    if name == "mod" and len(xs) == 2 and xs[1]:
        return math.fmod(xs[0], xs[1]), taint
    if name in ("min", "max") and len(xs) >= 1:
        return (min if name == "min" else max)(xs), taint
    if name == "pow" and len(xs) == 2:
        return math.pow(xs[0], xs[1]), True
    if name in ("sin", "cos") and len(xs) == 1:
        fn: Callable[[float], float] = math.sin if name == "sin" else math.cos
        return fn(xs[0]), taint or xs[0] != 0.0  # (both libraries give sin 0 and cos 0 exactly)
    if name == "toRadians" and len(xs) == 1:
        return math.radians(xs[0]), taint
    raise ExprError(f"unknown function {name}/{len(xs)}")


def _int(v: float) -> int:
    return int(v)  # (toward zero, as the assembler truncates)


def _eval(node: Node, ctx: _Ctx) -> tuple[float, bool]:
    k = node.kind
    if k == "num":
        return node.value, False
    if k == "name":
        if node.text not in ctx.names:
            raise ExprError(f"unknown name {node.text}")
        return ctx.names[node.text], False
    if k == "unary":
        v, t = _eval(node.args[0], ctx)
        if node.text == "-":
            return -v, t
        _near(ctx, abs(v - round(v)), t)
        n = _int(v)
        return float(n & 0xFF if node.text == "<" else (n >> 8) & 0xFF), False
    if k == "binary":
        (a, ta), (b, tb) = _eval(node.args[0], ctx), _eval(node.args[1], ctx)
        t, op = ta or tb, node.text
        if op == "+":
            return a + b, t
        if op == "-":
            return a - b, t
        if op == "*":
            return a * b, t
        if op == "/":
            if b == 0:
                raise ExprError("division by zero")
            return a / b, t
        x, y = _int(a), _int(b)
        if op == "<<":
            return float(x << y), t
        if op == ">>":
            return float(x >> y), t
        return float({"&": x & y, "^": x ^ y, "|": x | y}[op]), t
    vals = [_eval(a, ctx) for a in node.args]
    fn = ctx.functions.get(node.text)
    if fn is None:
        return _builtin(ctx, node.text, vals)
    if len(fn.params) != len(vals) or ctx.depth > 16:
        raise ExprError(f"bad call of {fn.name}")
    inner = _Ctx(
        {**ctx.names, **{p: v for p, (v, _t) in zip(fn.params, vals, strict=True)}},
        ctx.functions,
        ctx.margin,
        ctx.depth + 1,
    )
    v, t = _eval(parse(fn.body), inner)
    ctx.margin = inner.margin
    return v, t


def evaluate(
    text: str,
    i: int = 0,
    labels: dict[str, int] | None = None,
    functions: dict[str, Function] | None = None,
) -> tuple[float, float]:
    """(value, margin) of `text` with the index `i`."""
    ctx = _Ctx({**{k: float(v) for k, v in (labels or {}).items()}, "i": float(i)}, functions or {})
    v, t = _eval(parse(text), ctx)
    return v, ctx.margin if not t else min(ctx.margin, abs(v - round(v)))


def fill(
    text: str,
    count: int,
    width: int = 1,
    labels: dict[str, int] | None = None,
    functions: dict[str, Function] | None = None,
) -> tuple[list[int], float]:
    """What `.fill count, text` (width 1) or `.fillword count, text` (width 2) puts in memory, as
    one value per entry, and the least margin over them."""
    mask = 0xFF if width == 1 else 0xFFFF
    out, margin = [], math.inf
    for i in range(count):
        v, m = evaluate(text, i, labels, functions)
        out.append(_int(v) & mask)
        margin = min(margin, m)
    return out, margin


def number(v: int, width: int = 1) -> str:
    """`$XX` for a byte, `$XXXX` for a word; negative numbers keep their sign."""
    digits = 2 if width == 1 else 4
    return f"-${-v:0{digits}X}" if v < 0 else f"${v:0{digits}X}"


def decimal(v: float) -> str:
    """A parameter as the shortest decimal (`128`, `127.5`)."""
    return str(int(v)) if float(v).is_integer() else repr(float(v))


def index(offset: int) -> str:
    """The index with an offset: `i`, `(i + 64)`, `(i - 3)`."""
    if offset == 0:
        return "i"
    return f"(i + {offset})" if offset > 0 else f"(i - {-offset})"
