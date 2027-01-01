"""Lines of the program's own source in a page: a trick is told with the code that does it.

A claim names the first and the last instruction (`code`: `{"from": "$XXXX", "to": "$XXXX"}`); the
lines are copied from the finished source, with its names and comments, never written by a model.
They are found by the label before them and proven by their instructions: the same ones, in the same
order, as the program has there. A marker stays above the block in the workspace's page, so that
the release shows the lines as its own source has them (`refresh`).
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from rc64.analyze.util import hx, parse_hex
from rc64.facts import Facts

MAX = 32  # instructions of one excerpt: a page shows the heart of a trick, not a routine
LEAST, SMALL = 3, 10  # excerpts on the page about what is interesting, in all but a tiny program
MARK = re.compile(r"^<!-- code (\$[0-9A-F]{4})-(\$[0-9A-F]{4}) -->$")
LABEL = re.compile(r"^(!?\w+):")
INS = re.compile(r"^\s*(?:!?\w*:\s*)?([a-z]{3})(?:\.\w+)?(?=\s|$)")


def instructions(facts: Facts, lo: int, hi: int) -> list[str] | None:
    """The mnemonics from `lo` to `hi`, both an instruction and only code between; else None."""
    ins, out, a = facts.ins(), [], lo
    while a in ins and a <= hi:
        out.append(str(ins[a]["mn"]))
        if a == hi:
            return out
        a += int(ins[a]["len"])
    return None


def _code(line: str) -> str:
    return line.split("//", 1)[0].rstrip()


def _after(lines: list[str], at: int, want: list[str]) -> list[int] | None:
    """The lines of the instructions `want` that follow the label at line `at`, or None when the
    source has something else there."""
    out: list[int] = []
    for i in range(at, len(lines)):
        code = _code(lines[i])
        if not code or LABEL.match(code) and not code.split(":", 1)[1].strip():
            continue
        m = INS.match(code)
        if m is None or m.group(1) != want[len(out)]:
            return None
        out.append(i)
        if len(out) == len(want):
            return out
    return None


def excerpt(files: Mapping[str, str], facts: Facts, lo: int, hi: int) -> list[str] | None:
    """The source lines of the instructions `lo` to `hi`; None when the source does not have them
    as the program does (a loop that writes them out, bytes that were removed)."""
    names = facts.labels()
    for a in sorted((a for a in names if a <= lo), reverse=True):
        want = instructions(facts, a, hi)
        if want is None:
            if instructions(facts, a, lo) is None:
                return None  # (data or a gap lies between: no label before it leads here)
            continue
        skip = len(instructions(facts, a, lo) or []) - 1
        for text in files.values():
            lines = text.split("\n")
            for at, ln in enumerate(lines):
                if not ln.startswith(f"{names[a]}:"):
                    continue
                got = _after(lines, at, want)
                if got is not None:
                    first = at if not skip else got[skip - 1] + 1
                    return _trim(lines[first : got[-1] + 1])
    return None


def _trim(lines: list[str]) -> list[str]:
    while lines and not lines[0].strip():
        lines = lines[1:]
    return [ln.rstrip() for ln in lines]


def source(root: Path) -> dict[str, str]:
    return {p.name: p.read_text(encoding="utf-8") for p in sorted((root / "src").rglob("*.asm"))}


def place(c: dict[str, Any]) -> tuple[int, int] | None:
    """The first and last instruction a claim shows, None when it names none as it should."""
    try:
        return parse_hex(str(c["code"]["from"])), parse_hex(str(c["code"]["to"]))
    except (KeyError, TypeError, ValueError):
        return None


def problem(c: dict[str, Any], facts: Facts, files: Mapping[str, str]) -> str | None:
    """Why the lines a claim asks for cannot be shown."""
    at = place(c)
    if at is None:
        return '`{from: "$XXXX", to: "$XXXX"}`: the first and the last instruction'
    got = instructions(facts, *at)
    if got is None:
        return f"{hx(at[0])}-{hx(at[1])} are not two instructions with only code between them"
    if len(got) > MAX:
        return f"{len(got)} instructions: show the {MAX} or fewer that do the trick"
    if files and excerpt(files, facts, *at) is None:
        return (f"the source does not have {hx(at[0])}-{hx(at[1])} line by line (a loop writes "
                "them out): show other lines")  # fmt: skip
    return None


def block(c: dict[str, Any], facts: Facts, files: Mapping[str, str]) -> list[str]:
    at = place(c)
    return _block(files, facts, *at) if at else []


def _block(files: Mapping[str, str], facts: Facts, lo: int, hi: int) -> list[str]:
    got = excerpt(files, facts, lo, hi)
    if not got:
        return []
    return ["", f"<!-- code {hx(lo)}-{hx(hi)} -->", "```asm", *got, "```"]


def refresh(text: str, facts: Facts, files: Mapping[str, str]) -> str:
    """The page with each marked block as `files` have those lines now, without its marker; one
    they do not have goes."""
    out: list[str] = []
    lines = iter(text.split("\n"))
    for ln in lines:
        m = MARK.match(ln)
        if m is None:
            out.append(ln)
            continue
        opened = next(lines, "")
        if not opened.startswith("```"):
            out.append(opened)
            continue
        for inner in lines:
            if inner.startswith("```"):
                break
        out += _block(files, facts, parse_hex(m.group(1)), parse_hex(m.group(2)))[2:]
    return "\n".join(out)
