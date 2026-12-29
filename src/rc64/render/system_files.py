"""`src/io.asm`, `src/const.asm` and `src/variables.asm`: every name the program uses that is
not a byte position in a module (source-render), with the web names of shared cells as `.label`
aliases and the headers of zero-page and outside variables above their `.label`.
With several modules the variables are grouped under the module whose routines access
them, then `shared`."""

from __future__ import annotations

import re
from typing import Any

from rc64 import kbdata
from rc64.analyze.util import hx
from rc64.render import aliases, fills, prose, tree

HEADER = "#importonce"
WORD = re.compile(r"\b[A-Za-z_][A-Za-z0-9_]*\b")


def spoken(r: Any, out: Any) -> set[int]:
    """Cells of a clean source that only its comments name: their first value went and with it the
    place that gave them their name. The name stays as long as somebody uses it."""
    if not r.f.meta.get("clean"):
        return set()
    have = r.used_external | r.zero_page
    left = {n: a for a, n in r.labels.items() if a not in have and a not in r.internal}
    rows = [row for got in out.rows.values() for row in got]
    texts = [f"{(row.text or '').partition('//')[2]} {row.said or ''}" for row in rows]
    texts += ["\n".join(aliases.header_lines(r.prose.headers, a)) for a in have]
    got: set[int] = set()
    while texts:
        new = {left.pop(w) for t in texts for w in WORD.findall(t) if w in left}
        got |= new
        texts = ["\n".join(aliases.header_lines(r.prose.headers, a)) for a in new]
    return got


def emit(r: Any, out: Any, title: str) -> None:
    names = _kb_names()
    r.used_external |= spoken(r, out)

    def label(a: int) -> str:
        return f".label {r.labels[a]} = {hx(a) if a > 0xFF else f'${a:02X}'}"

    io = [f"{HEADER}", f"// {title}: chip registers and ROM entries the program uses"]
    var = [f"{HEADER}", f"// {title}: cells outside the program, and every zero-page name"]
    labelled: dict[int, tuple[int, str]] = {}  # line index in `var` -> the label it defines
    groups: dict[str, list[int]] = {}
    acc = tree.accessor_modules(r.f) if r.homes.multi else {}
    for a in sorted(r.used_external | r.zero_page):
        if a in r.zero_page or r.tiers.get(a) != "kb":
            mods = acc.get(a, set())
            groups.setdefault(next(iter(mods)) if len(mods) == 1 else "shared", []).append(a)
        else:
            note = names.get(a)
            io.append(f"{label(a) + ' ':<{prose.CODE_COL}}// {note}" if note else label(a))
    for g in sorted(groups, key=lambda g: (g == "shared", g)):
        if r.homes.multi:
            var.append("// shared by several modules" if g == "shared" else f"// module {g}")
        for a in groups[g]:
            var += aliases.header_lines(r.prose.headers, a)
            labelled[len(var)] = (a, r.labels[a])
            var.append(label(a))
    webs = aliases.definitions(r.aliases, r.labels, r.internal, lambda a: r.homes.name(a, None))
    if webs:
        var += ["// names for one use of a cell whose other uses never share its value", *webs]
    var += aliases.describe(r.aliases)
    const = [f"{HEADER}", f"// {title}: named constants"]
    consts = r.f.semantics.get("_constants") or {}
    fns = {**fills.functions(r.f), **r.functions}
    tied = r.constants.lines() if r.constants is not None else []
    if not consts and not fns and not tied and not out.languages:
        const.append("// (no value of this program has a name)")
    for name, value in sorted(consts.items() if isinstance(consts, dict) else []):
        if isinstance(value, dict) and "set" in value:
            continue  # (names an entry of an index set: with its block below)
        v = value.get("value") if isinstance(value, dict) else value
        const.append(f".const {name} = {v}")
    taken = {*r.named.values(), *r.labels.values(), *(consts if isinstance(consts, dict) else ())}
    taken |= set(r.constants.values) - set(r.named.values()) if r.constants is not None else set()
    for name, fn in sorted(fns.items()):
        if name in taken:
            raise fills.FormulaError(f"function {name} has the name of a label or constant")
        const.append(fn.source())
    const += tied
    const += out.languages.definitions() if out.languages else []
    for file, lines in (
        ("src/io.asm", io),
        ("src/const.asm", const),
        ("src/variables.asm", var),
    ):
        for i, ln in enumerate(lines):
            out.emit(file, ln, label=labelled.get(i) if file == "src/variables.asm" else None)


def _kb_names() -> dict[int, str]:
    """Address -> the KB's short name of a single-address record (for `io.asm` comments)."""
    out: dict[int, str] = {}
    for r in kbdata.records():
        lo, _, hi = str(r["key"]).partition("-")
        if r.get("name") and (not hi or hi == lo):
            out.setdefault(int(lo, 16), " ".join(str(r["name"]).split()))
    return out
