"""When what a call of a routine does has changed while the routine itself has not.

The computed ABI and the summary of a routine hold the effects of everything it calls or branches
into. When its own instructions and its own accesses are the same, a changed effect came through
one of those: the stored answer was right about the code it read, and one cheap question with the
exact effects added and removed settles whether it should say something else. It stays a full
re-ask when

- the change is the routine's own: its instructions, ranges, inputs or calls, a store of its own
  that now reaches other cells, a pointer store of its own that now may write anywhere, or no
  callee or branch the effect could have come through;
- the change contradicts the header: a register or a cell it lists under `Preserves` is now
  changed, or an exit it denies (it says it never returns and the facts say it does, or the
  facts say it never returns and the header does not).
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field

from rc64.style import comments as style_comments
from rc64.style import headers

SECTION = "what a call does"
ABI, SUMMARY = SECTIONS = ("computed abi", "listing/summary")
WHY = ("effects that come through the routines it calls or branches into changed; its own "
       "instructions and accesses are the same")  # fmt: skip
EFFECT = re.compile(r"^(\$[0-9A-F]{4}|[A-Z]) (.+)$")
ITEMS = re.compile(r", (?=\$[0-9A-F]{4} |[A-Z] )")
CODE = re.compile(r"^\s+([0-9A-F]{4})  ((?:[0-9A-F]{2} ?){1,3})\s+([a-z]{3})\S*(?: ([^\s\[/]+))?")
CALLS = re.compile(r"(?:\bcalls|\bshared tails) (?!-)\S")
STORES = {"sta", "stx", "sty", "inc", "dec", "asl", "lsr", "rol", "ror"}
CELL = re.compile(r"^;\s+\$([0-9A-F]{4}) ([A-Za-z_]\w*)")
NAME = re.compile(r"\b[a-z]\w*_\w+(?:\+\d+)?|\b[A-Z][A-Z0-9_]{2,}\b(?:\+\d+)?")
TOOL = re.compile(r"_([0-9a-f]{4})(?:\+(\d+))?$")
NEVER = re.compile(r"\b(?:never|does not|doesn't|will not|no) returns?\b", re.I)
ANY_NAME = re.compile(r"\b[a-z][a-z0-9]*_[a-z0-9_]+\b")
CAUSE = re.compile(r"^\$[0-9A-F]{4}(?: in |  )\S")  # (a store site, not a cell)
REGS = {"A", "X", "Y"}


@dataclass
class Effects:
    """What a call does, as one packet states it."""

    at: dict[str, str] = field(default_factory=dict)  # register or cell -> what happens to it
    regs: set[str] = field(default_factory=set)  # the registers a caller cannot rely on
    returns: bool = True
    exits: list[str] = field(default_factory=list)  # (other exits: the routine's own)
    stack: str = ""
    anywhere: bool = False
    causes: list[str] = field(default_factory=list)  # where its writes through pointers are
    requires: str = ""


def read(secs: dict[str, list[str]]) -> Effects:
    e = Effects()
    for ln in secs.get(ABI, []):
        head, _, rest = ln.partition(": ")
        if head.startswith("requires"):
            e.requires = rest
        elif head == "clobbers":
            e.regs |= REGS & set(rest.split(", "))
        elif head in ("exit values", "cells at exit"):
            if rest.startswith("unknown"):
                e.regs |= REGS
            _put(e, ITEMS.split(rest))
        elif ln.startswith("stack min"):
            e.stack, *exits = ln.split("; ")
            e.returns = "never returns" not in exits
            e.exits = [x for x in exits if x not in ("returns", "never returns")]
    for ln in secs.get(SUMMARY, []):
        body = ln.lstrip(";").strip()
        if body.startswith("--- summary"):
            e.anywhere = "may write anywhere" in body
            e.returns = e.returns and "never returns" not in body
        elif EFFECT.match(body) and not CAUSE.match(body):
            _put(e, body.split("  "))
        elif body and not body.startswith("(from ") and body != "writes through pointers:":
            e.causes.append(body)
    e.regs |= {r for r in REGS if e.at.get(r, "preserves") != "preserves"}
    return e


def _put(e: Effects, items: list[str]) -> None:
    for it in items:
        if m := EFFECT.match(it.strip()):
            e.at[m.group(1)] = m.group(2)


@dataclass
class Own:
    """The routine's own instructions, as the listing shows them."""

    sites: set[int] = field(default_factory=set)
    reach: list[int] = field(default_factory=list)  # bases of its indexed stores
    pointer: bool = False  # a store through a pointer
    names: dict[str, int] = field(default_factory=dict)  # operand text -> address


def own(secs: dict[str, list[str]]) -> Own:
    o = Own()
    for ln in secs.get("listing/code", []):
        m = CODE.match(ln)
        if m is None:
            continue
        raw, op, arg = m.group(2).split(), m.group(3), m.group(4) or ""
        o.sites.add(int(m.group(1), 16))
        if len(raw) < 2 or arg.startswith("#") or op[0] == "b" and op != "bit":
            continue
        at = int("".join(reversed(raw[1:])), 16)
        if arg.startswith("("):
            o.pointer |= op in STORES
            continue
        o.names[arg.split(",")[0]] = at
        if op in STORES and "," in arg:
            o.reach.append(at)
    for name in ("listing/cells", "listing/chip registers others use"):
        for ln in secs.get(name, []):
            if m := CELL.match(ln):
                o.names.setdefault(m.group(2), int(m.group(1), 16))
    return o


def same_code(old: dict[str, list[str]], new: dict[str, list[str]]) -> bool:
    def core(secs: dict[str, list[str]]) -> list[tuple[str, str]]:
        got = (CODE.match(ln) for ln in secs.get("listing/code", []))
        return [(m.group(1), m.group(2).strip()) for m in got if m]

    return core(old) == core(new)


def _own_change(a: Effects, b: Effects, mine: Own) -> str | None:
    """Why the change is the routine's own, or None."""
    if a.requires != b.requires:
        return "what it reads before writing changed"
    if a.exits != b.exits:
        return "its own exits changed"
    fresh = [int(c[1:], 16) for c in b.at if c[0] == "$" and c not in a.at]
    for c in fresh if a.returns else []:  # (never returned: no cell was listed)
        if mine.pointer or any(base <= c <= base + 0xFF for base in mine.reach):
            return f"a store of its own may now reach ${c:04X}"
    for ln in b.causes:
        m = re.match(r"^\$([0-9A-F]{4})\b", ln)
        if m and int(m.group(1), 16) in mine.sites and _bare(ln) not in map(_bare, a.causes):
            return f"what its own store at ${m.group(1)} may write changed"
    return None


def _bare(ln: str) -> str:
    return ANY_NAME.sub("_", ln)


def contradicts(header: str, a: Effects, b: Effects, mine: Own) -> str | None:
    """What the header states and the facts now deny, or None."""
    says = bool(NEVER.search(header))
    if a.returns != b.returns and says == b.returns:
        return ("the header says it does not return and it now does" if says
                else "it now never returns and the header does not say so")  # fmt: skip
    keeps = style_comments.sections(header.splitlines()).get("Preserves", [])
    lost = sorted(headers.regs_named(keeps) & (b.regs - a.regs))
    if lost:
        return f"the header says it preserves {', '.join(lost)}, now changed"
    kept = {c for c in b.at if a.at.get(c, "preserves") == "preserves"}
    moved = {c for c in kept if c[0] == "$" and b.at[c] != "preserves"}
    if b.anywhere and not a.anywhere and _places(keeps, mine)[0]:
        return "the header lists a cell as preserved and a call may now write anywhere"
    cells, unknown = _places(keeps, mine)
    hit = sorted(cells & moved)
    if hit:
        return f"the header says it preserves {', '.join(hit)}, now changed"
    if unknown and moved:
        return f"the header says it preserves {unknown[0]}, which the packet does not place"
    return None


def _places(items: list[str], mine: Own) -> tuple[set[str], list[str]]:
    """The cells an item list names before each colon, and the names no address is known for."""
    cells: set[str] = set()
    unknown = []
    for it in items:
        lead = it.split(":", 1)[0]
        cells |= {f"${x.upper()}" for x in re.findall(r"\$([0-9A-Fa-f]{4})\b", lead)}
        for name in NAME.findall(lead):
            base, _, off = name.partition("+")
            t = TOOL.search(name)
            if name in mine.names:
                cells.add(f"${mine.names[name]:04X}")
            elif base in mine.names:
                cells.add(f"${mine.names[base] + int(off or 0):04X}")
            elif t:
                cells.add(f"${int(t.group(1), 16) + int(t.group(2) or 0):04X}")
            else:
                unknown.append(name)
    return cells, unknown


def lines(a: Effects, b: Effects, mine: Own) -> tuple[list[str], list[str]]:
    """The effects only `a` has and those only `b` has: each in full, cells with the same effect
    on one line, neighbours as a range."""
    out = []
    for x, y in ((a, b), (b, a)):
        rows = [] if x.returns == y.returns else ["returns" if x.returns else "never returns"]
        if x.stack != y.stack:
            rows.append(x.stack)
        if x.anywhere and not y.anywhere:
            rows.append("may write anywhere (through a pointer no run settles)")
        if x.regs - y.regs:
            rows.append(f"changes {', '.join(sorted(x.regs - y.regs))}")
        by: dict[str, list[str]] = {}
        for c, how in sorted(x.at.items()):
            if y.at.get(c) != how:
                by.setdefault(how, []).append(c)
        rows += [f"{_cells(cs, mine)}: {how}" for how, cs in by.items()]
        rows += _only(x.causes, y.causes)
        out.append(rows)
    return out[0], out[1]


def _only(x: list[str], y: list[str]) -> list[str]:
    """The lines of `x` that `y` does not have, a line that only shows another name left out."""
    left, right = Counter(x) - Counter(y), Counter(y) - Counter(x)
    renamed = Counter(map(_bare, left.elements())) & Counter(map(_bare, right.elements()))
    out = []
    for ln in left.elements():
        if renamed[_bare(ln)]:
            renamed[_bare(ln)] -= 1
        else:
            out.append(ln)
    return list(dict.fromkeys(out))


def _cells(cs: list[str], mine: Own) -> str:
    """`$BD0D dat_x, $C3F9-$C3FF`: a cell the listing names alone, the others as ranges."""
    names = {f"${v:04X}": k for k, v in reversed(mine.names.items())}
    out: list[str] = []
    run: list[str] = []
    for c in cs:
        if c in names or c[0] != "$":
            out += _span(run)
            run = []
            out.append(f"{c} {names[c]}" if c in names else c)
        elif run and int(c[1:], 16) == int(run[-1][1:], 16) + 1:
            run.append(c)
        else:
            out += _span(run)
            run = [c]
    return ", ".join(out + _span(run))


def _span(run: list[str]) -> list[str]:
    return [run[0] if len(run) == 1 else f"{run[0]}-{run[-1]}"] if run else []


@dataclass
class Verdict:
    question: bool
    why: str
    old: list[str]
    new: list[str]


def judge(old: dict[str, list[str]], new: dict[str, list[str]], header: str) -> Verdict | None:
    """The verdict on a changed ABI or summary (`triage.sections` of both packets), or None when
    the change is the routine's own (asked again as it was)."""
    if not same_code(old, new) or not CALLS.search("\n".join(new.get("listing/head", []))):
        return None
    if old.get("listing/registers written") != new.get("listing/registers written"):
        return None
    a, b, mine = read(old), read(new), own(new)
    if _own_change(a, b, mine) is not None:
        return None
    gone, come = lines(a, b, mine)
    if not gone and not come:
        return None
    no = contradicts(header, a, b, mine)
    return Verdict(no is None, no or WHY, gone, come)
