"""The `basic` pass: the BASIC line chain, detokenised, and the SYS entries it holds."""

from __future__ import annotations

import contextlib
import re
from collections.abc import Iterable

from rc64 import kbdata
from rc64.analyze.base import Pass, RunContext, StoreView
from rc64.analyze.util import hx, image, program_mask
from rc64.load.image import Image
from rc64.store.records import Record

SYS_TOKEN = 0x9E

# (addr, line number, body, slack); the end-of-chain marker has None for the last three
BasicLine = tuple[int, int | None, bytes | None, int | None]


def tokens() -> dict[int, str]:
    return {int(k[1:], 16): v for k, v in kbdata.table("basic_tokens")["tokens"].items()}


def detokenise(body: bytes) -> str:
    toks = tokens()
    out, quote = [], False
    for b in body:
        if b == 0x22:
            quote = not quote
        if not quote and b in toks:
            out.append(toks[b])
        elif 0x20 <= b < 0x7F:
            out.append(chr(b))
        else:
            out.append(f"{{${b:02X}}}")
    return "".join(out)


class ExprError(ValueError):
    pass


def evaluate(text: str) -> int:
    """A BASIC numeric expression with + - * / and parentheses (as SYS arguments use them)."""
    toks: list[str] = re.findall(r"\d+\.?\d*|[-+*/()]", text.replace(" ", ""))
    if "".join(toks) != text.replace(" ", ""):
        raise ExprError(f"cannot evaluate {text!r}")
    pos = 0

    def peek() -> str | None:
        return toks[pos] if pos < len(toks) else None

    def take() -> str:
        nonlocal pos
        pos += 1
        return toks[pos - 1]

    def atom() -> float:
        t = peek()
        if t == "(":
            take()
            v = expr()
            if take() != ")":
                raise ExprError("unbalanced parentheses")
            return v
        if t == "-":
            take()
            return -atom()
        if t is None or not t[0].isdigit():
            raise ExprError(f"unexpected {t!r}")
        return float(take())

    def term() -> float:
        v = atom()
        while peek() in ("*", "/"):
            v = v * atom() if take() == "*" else v / atom()
        return v

    def expr() -> float:
        v = term()
        while peek() in ("+", "-"):
            v = v + term() if take() == "+" else v - term()
        return v

    v = expr()
    if pos != len(toks):
        raise ExprError(f"trailing text in {text!r}")
    return int(v)


# Bytes a SYS argument can hold: digits, spaces, parentheses, `$`-free arithmetic tokens
# (+ - * / as tokens $AA-$AD) and letters for variables. The interpreter stops at anything else.
EXPR_BYTES = frozenset(b"0123456789 ().ABCDEFGHIJKLMNOPQRSTUVWXYZ") | {0xAA, 0xAB, 0xAC, 0xAD}


def _operand_end(text: str) -> str:
    """The SYS argument as BASIC evaluates it: a letter after a complete number (`2066 V5.0`,
    a cruncher's version note) ends the expression, as it is no operator; a letter where an
    operand is due is a variable, kept (the argument then cannot be evaluated)."""
    m = re.match(r"[\d\s().+\-*/]*", text)
    head = m.group(0) if m else ""
    rest = text[len(head) :]
    if rest and rest[0].isalpha() and head.strip() and head.strip()[-1] in "0123456789.)":
        return head
    return text


def sys_targets(body: bytes) -> list[tuple[int, str]]:
    """(target, argument text) for every SYS in a line body (outside quotes)."""
    out = []
    i, quote = 0, False
    while i < len(body):
        b = body[i]
        if b == 0x22:
            quote = not quote
        if b == SYS_TOKEN and not quote:
            j = i + 1
            arg = bytearray()
            while j < len(body) and body[j] in EXPR_BYTES:
                arg.append(body[j])
                j += 1
            text = "".join(
                chr(c)
                if 0x20 <= c < 0x7F
                else (
                    "*"
                    if c == 0xAC
                    else "+"
                    if c == 0xAA
                    else "-"
                    if c == 0xAB
                    else "/"
                    if c == 0xAD
                    else "?"
                )
                for c in arg
            )
            with contextlib.suppress(ExprError, ZeroDivisionError):
                arg_text = _operand_end(text).strip()
                out.append((evaluate(arg_text), arg_text))
            i = j
            continue
        i += 1
    return out


class Basic(Pass):
    name = "basic"
    needs = frozenset({"image", "seed_state"})
    produces = frozenset({"basic_program", "basic_line", "sys_entry"})

    def run(self, view: StoreView, ctx: RunContext) -> Iterable[Record]:
        img = image(view)
        mask = program_mask(view)
        starts = [0x0801]
        if img.format == "vsf":
            # the machine's own start of BASIC text (TXTTAB); a pointer outside BASIC's RAM
            # means the snapshot is not of a BASIC machine, and then there is no program text
            txttab = img.read(0x2B) | img.read(0x2C) << 8
            if not 0x0400 <= txttab < 0xA000:
                return
            starts = [txttab]
        elif img.load_address is not None and img.load_address != 0x0801:
            starts.append(img.load_address)
        for start in starts:
            lines = self._chain(img, mask, start)
            if lines:
                yield from self._records(img, start, lines)
                return
        # No valid chain. RUN still executes the first line up to its 0 byte whatever the link
        # says (size-coded intros link into their own line), so a SYS there is still the entry.
        start = starts[0]
        if mask[start] and mask[start + 1] and mask[start + 4]:
            end = start + 4
            while end < start + 256 and mask[end] and img.read(end) != 0:
                end += 1
            body = bytes(img.read(a) for a in range(start + 4, end))
            number = img.read(start + 2) | img.read(start + 3) << 8
            for target, arg in sys_targets(body):
                yield self.rec(
                    "sys_entry",
                    f"sys_entry:{hx(target)}",
                    "derived",
                    {"addr": hx(target), "line": number, "argument": arg, "broken_chain": True},
                )

    def _chain(self, img: Image, mask: bytearray, start: int) -> list[BasicLine]:
        lines: list[BasicLine] = []
        addr, last_no = start, -1
        for _ in range(1000):
            if not (mask[addr] and mask[addr + 1]):
                return []
            link = img.read(addr) | img.read(addr + 1) << 8
            if link == 0:
                return [*lines, (addr, None, None, None)] if lines else []
            if link <= addr + 4 or link > 0xFFFF or not mask[link - 1]:
                return []
            number = img.read(addr + 2) | img.read(addr + 3) << 8
            if number <= last_no or number > 63999:
                return []
            term = addr + 4
            while term < link and img.read(term) != 0:
                term += 1
            if term > link or term == link and img.read(term) != 0:
                return []
            # term == link: the link points at this line's own $00 (an off-by-one some tools
            # write). LOAD relinks BASIC lines, so the C64 runs it; the next link is read from
            # the terminator byte onwards, as the interpreter would.
            lines.append(
                (addr, number, bytes(img.read(a) for a in range(addr + 4, term)), link - (term + 1))
            )
            last_no, addr = number, link
        return []

    def _records(self, img: Image, start: int, lines: list[BasicLine]) -> Iterable[Record]:
        end_link = lines[-1][0]
        end = end_link + 2
        real = [ln for ln in lines if ln[1] is not None]
        sub = "basic_stub" if len(real) == 1 else "basic_program"
        ids = []
        for addr, number, body, slack in real:
            assert body is not None  # real lines (number set) always carry a body
            rid = f"basic_line:{hx(addr)}"
            ids.append(rid)
            yield self.rec(
                "basic_line",
                rid,
                "derived",
                {"addr": hx(addr), "number": number, "text": detokenise(body), "slack": slack},
            )
            for target, arg in sys_targets(body):
                yield self.rec(
                    "sys_entry",
                    f"sys_entry:{hx(target)}",
                    "derived",
                    {"addr": hx(target), "line": number, "argument": arg},
                    [rid],
                )
        yield self.rec(
            "basic_program",
            f"basic_program:{hx(start)}",
            "derived",
            {"start": hx(start), "end": hx(end), "kind": sub, "lines": len(real)},
            ids,
        )
