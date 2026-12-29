"""What a stage shows and waits for when it rests: the display's mode
and picture, the text of the screen matrix, the texts the stage read (a scroller's message) and
what its code polls, with the keys it compares.

Text is decoded from codes, not from glyphs: a program's own character set usually keeps the
letters where the ROM has them, and the picture shows it when it does not.
"""

from __future__ import annotations

import re
from typing import Any

from rc64.analyze.util import hx
from rc64.cpu.opcodes import info
from rc64.render.png import Pixels
from rc64.start import lines
from rc64.start.beam import Lit
from rc64.start.scout import GETIN_WAIT, LINE_WAIT, Scout
from rc64.trace import keyscan
from rc64.trace.inputs import DIRECTIONS

# words of a release's added parts; they send a program to the model and decide nothing
WORDS = re.compile(
    r"\b(crack(?:ed|ers?|ing|tro)?|train(?:er|ed)|cheats?|greet(?:s|ings?|z)|"
    r"(?:unlimited|infinite|endless|unltd)\s+(?:\w+\s+)?(?:lives|life|men|energy|time|ammo|fuel|"
    r"bombs|credits|shots|weapons|power|money|everything)|"
    r"invincib\w+|immortal\w*|unprotected|broken by|fixed by|packed by|"
    r"crunched by|spread(?:ed)? by|import(?:ed)? by|swap(?:pers?|ping)|\+\+?\d?\s*(?:trainer|doc)|"
    r"docs? by|presents?)\b",
    re.I,
)
WEAK = re.compile(r"^presents?$", re.I)  # (publishers present too: never enough alone)
TEXT_MIN = 16  # characters of a text read from memory
WALK = 12  # instructions after a poll read for its bit tests
STICK = {v: k for k, v in DIRECTIONS.items()}


SPLITS = 16  # changes of the display's set-up in a frame this machine places well enough
MIDDLE = 150  # a raster line in the middle of the display


def picture(m: Scout) -> Pixels:
    """The last whole frame, line by line."""
    return lines.draw(m.frame_lines(), m.ram, m.colour, m.rom.get("chargen"))


def modes(m: Scout) -> str:
    """The display's mode; a split screen's, from the top down."""
    from rc64.trace.profile import mode  # noqa: PLC0415

    got = [mode(lit.regs.ljust(0x40, b"\0")) for lit in m.frame_lines()[51:251]]
    return ", then ".join(k for i, k in enumerate(got) if i == 0 or got[i - 1] != k)


def doubt(m: Scout) -> str | None:
    """Why the picture drawn from the lines may be wrong: a display whose mode, scroll or memory
    changes on many lines hangs on the cycle each change lands on, which this machine lacks."""
    got = [(x.regs[0x11] & 0x7F, x.regs[0x16], x.regs[0x18], x.bank)
           for x in m.frame_lines()[51:251]]  # fmt: skip
    n = sum(a != b for a, b in zip(got, got[1:], strict=False))
    return f"the display's set-up changes on {n} lines" if n > SPLITS else None


def char(code: int) -> str:
    """A screen code as text, reverse video as plain."""
    c = code & 0x7F
    if c == 0:
        return "@"
    if c <= 26:
        return chr(0x40 + c)
    if 0x20 <= c <= 0x3F:
        return chr(c)
    if 0x41 <= c <= 0x5A:
        return chr(c)
    return " " if c in (0x60, 0x20) else "."


def _matrix(lit: Lit) -> int:
    return lit.bank + (lit.regs[0x18] >> 4) * 0x400


def matrix(m: Scout) -> int:
    return _matrix(m.frame_lines()[MIDDLE])


def rows(m: Scout) -> list[str]:
    """The 25 rows of the screen matrix as text, each from the matrix in force on its lines (a
    row of a bitmap, or with the display off, is empty; none when all are)."""
    out = []
    shown = m.frame_lines()
    for r in range(25):
        lit = shown[51 + 8 * r]
        at = _matrix(lit) + 40 * r
        text = not lit.regs[0x11] & 0x20 and lit.regs[0x11] & 0x10
        out.append("".join(char(b) for b in m.ram[at : at + 40]) if text else "")
    return out if any(out) else []


def readable(text: str) -> bool:
    words = [w for w in re.findall(r"[A-Za-z]{2,}", text) if re.search(r"[AEIOUYaeiouy]", w)]
    letters = sum(c.isalpha() or c == " " for c in text)
    return len(words) >= 2 and letters >= 0.7 * len(text)


def text(m: Scout) -> list[str]:
    """The rows that hold something, without the filler of a graphics screen."""
    out = []
    for r in rows(m):
        t = re.sub(r"([^A-Za-z0-9])\1{4,}", lambda g: g.group(1) * 3, r).strip()
        if len(t.strip(". @")) > 1:
            out.append(t)
    return out


def _petscii(b: int) -> str:
    if 0xC1 <= b <= 0xDA:
        return chr(b - 0x80)
    return chr(b) if 0x20 <= b <= 0x5F else "."


def texts_read(m: Scout, since: int) -> list[dict[str, Any]]:
    """The readable texts in memory whose bytes were read after step `since`: a message being
    scrolled or printed. A text is taken whole, read so far or not."""
    out: list[dict[str, Any]] = []
    shown = matrix(m)
    ram, seen = m.ram, m.seen
    for how, dec in (("screen codes", char), ("PETSCII", _petscii)):
        a = 0x0200
        while a < 0x10000:
            b = a
            while (
                b < 0x10000 and b != shown and not shown < b < shown + 1000 and ram[b]
                and dec(ram[b]) != "." and (how != "PETSCII" or ram[b] < 0xE0)
            ):  # fmt: skip
                b += 1
            if b - a >= TEXT_MIN and not shown <= a < shown + 1000:
                t = "".join(dec(x) for x in ram[a:b])
                t = re.sub(r" {3,}", "  ", t).strip()
                read = sum(1 for i in range(a, b) if seen[i] >= since)
                if read >= 4 and readable(t):
                    out.append({"at": hx(a), "end": hx(b), "as": how, "text": t})
            a = max(b, a + 1)
    done: list[dict[str, Any]] = []
    for row in sorted(out, key=lambda d: (d["at"], -len(d["text"]))):
        if not any(d["at"] <= row["at"] < d["end"] for d in done):
            done.append(row)
    return done


# ---- what the code waits for --------------------------------------------------------------------


def _masks(m: Scout, site: int) -> set[int]:
    """The bit masks and compared values close after a poll of a port."""
    pc = site + info(m.ram[site]).length
    out: set[int] = set()
    for _ in range(WALK):
        op = info(m.ram[pc & 0xFFFF])
        if op.jam or op.mnemonic in ("jsr", "jmp", "rts", "rti", "brk"):
            break
        if op.mode == "imm" and op.mnemonic in ("and", "cmp", "cpx", "cpy"):
            v = m.ram[pc + 1 & 0xFFFF]
            out.add(v if op.mnemonic == "and" else ~v & 0xFF)
        if op.mnemonic in ("lda", "ldx", "ldy", "lax"):
            break
        pc += op.length
    return out


def _stick(m: Scout, site: int, port: int) -> list[str]:
    bits = {b for v in _masks(m, site) if v & 0x1F and bin(v & 0x1F).count("1") <= 2
            for b in STICK if v & b}  # fmt: skip
    return [f"joy{port}:{STICK[b]}" for b in sorted(bits, reverse=True)]


def polls(m: Scout, frames: int) -> list[dict[str, Any]]:
    """What the code looked at in the last `frames` frames, a row per site: where, what, and the
    inputs it compares with (`wants`, empty when any or unclear)."""
    got: dict[tuple[int, int], set[int]] = {}
    for (site, a, driven), f in m.polls.items():
        if f >= m.frame - frames:
            got.setdefault((site, a), set()).add(driven)
    out: list[dict[str, Any]] = []
    for (site, a), cols in sorted(got.items()):
        want: list[str] = []
        if a == 0xDC00:
            what, want = "joystick port 2 ($DC00)", _stick(m, site, 2)
        elif a == 0xDC01:
            what = "keyboard rows or joystick port 1 ($DC01)"
            for c in sorted(cols):
                low = [i for i in range(8) if not c >> i & 1]
                if len(low) == 1:
                    at = site + info(m.ram[site]).length
                    want += keyscan._walk(m.ram, at, {"a", "x", "y"}, "row", low[0])
            if not want and cols <= {0xFF, 0x7F}:
                want = _stick(m, site, 1)
            if not want and 0 in cols:
                what += ", every column driven: any key"
        elif site == GETIN_WAIT:
            what = "the keyboard buffer (GETIN, BASIC's GET)"
        elif LINE_WAIT[0] <= site <= LINE_WAIT[1]:
            what = "a typed line (BASIC's INPUT, or READY.)"
        else:
            what = f"the KERNAL's key cell {hx(a)}"
            kind = "petscii" if a == 0x0277 else "code"
            if a in (0xC5, 0xCB, 0x0277):
                at = site + info(m.ram[site]).length
                want = keyscan._walk(m.ram, at, {"a", "x", "y"}, kind, 0)
        rom = m.in_rom(site)
        if not rom and not m.first[site]:
            continue  # (the code that polled is gone)
        out.append({"site": hx(site), "rom": rom, "what": what, "wants": list(dict.fromkeys(want))})
    return out


def getin_keys(m: Scout) -> list[str]:
    """The characters the program compares after a `JSR GETIN` that ran."""
    out: list[str] = []
    for site, start, regs, kind, col in keyscan._sites(m.ram):
        if kind == "petscii" and m.first[site]:
            out += keyscan._walk(m.ram, start, regs, kind, col)
    return list(dict.fromkeys(out))


def wanted(m: Scout, ps: list[dict[str, Any]]) -> list[str]:
    """Every input the polling code compares with, in the order found."""
    out = [w for p in ps for w in p["wants"]]
    if any(p["site"] == hx(GETIN_WAIT) for p in ps):
        out += getin_keys(m)
    return list(dict.fromkeys(out))


def words(texts: list[str]) -> list[str]:
    """The words of cracks and cheats in the texts, lower case; none when only weak ones are."""
    got = {w.group(0).lower() for t in texts for w in WORDS.finditer(t)}
    return sorted(got) if any(not WEAK.match(w) for w in got) else []
