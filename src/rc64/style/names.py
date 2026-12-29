"""House-style name rules, from archon-c64's README conventions.

A name is checked for its kind: `variable` (a cell or a data object: needs a role prefix),
`code` (a routine, code object or label inside a routine: no role prefix), `operand` (a
self-modified operand: `smc__` and nothing else) and `constant` (upper snake case). Each
finding is `(rule, detail)`; nothing is rewritten.
"""

from __future__ import annotations

import re

# role prefixes and what each means (archon-c64 README "Variable Labels"; `state__` from the
# cell profiles)
PREFIXES: dict[str, str] = {
    "data__": "a calculated or derived value kept for later (only where no prefix below fits)",
    "flag__": "a value tested to choose a path (two or more states)",
    "ptr__": "a pointer to a memory location (a low/high pair, or a table of addresses)",
    "idx__": "an index into a block of memory or a table",
    "cnt__": "a value stepped in a loop to do something a number of times",
    "temp__": "a value kept across a few instructions inside one routine",
    "txt__": "the start of a string of text",
    "snd__": "the start of a sound pattern (notes and sound commands)",
    "param__": "a cell a routine reads as an argument set by its caller",
    "state__": "an enumerated state a state machine steps through",
    "smc__": "the operand of an instruction the program rewrites (an argument label)",
}
VARIABLE_PREFIXES = tuple(p for p in PREFIXES if p != "smc__")
# a pointer to text or to a sound pattern reads correctly with both prefixes
COMPOSED = ("ptr__txt__", "ptr__snd__")
SUFFIXES: dict[str, str] = {
    "_list": "two or more related items follow (a table)",
    "_fn": "a pointer to code (with `ptr__`)",
    "_ctl": "a flag or parameter whose value selects how code runs (with `flag__` or `param__`)",
    "_curr": "the current value of a calculation or loop",
    "_lo": "the low byte of a split pointer table or pair",
    "_hi": "the high byte of a split pointer table or pair",
}
SUFFIX_NEEDS: dict[str, tuple[str, ...]] = {
    "_fn": ("ptr__",),
    "_ctl": ("flag__", "param__"),
}
MULTI_LABELS = ("skip", "loop", "next", "return")
LOWER = re.compile(r"^[a-z_][a-z0-9_]*$")
UPPER = re.compile(r"^[A-Z_][A-Z0-9_]*$")
PREFIX = re.compile(r"^([a-z]+)__")
KINDS = ("variable", "code", "operand", "constant")


def prefixes_of(name: str) -> list[str]:
    """The leading `word__` groups of a name, in order (`ptr__txt__game` -> ptr__, txt__)."""
    out: list[str] = []
    rest = name.lower()
    while m := PREFIX.match(rest):
        out.append(m.group(0))
        rest = rest[m.end() :]
    return out


def words(name: str) -> list[str]:
    """The words of a name, prefixes and suffix markers included (`ptr__txt__game_list` ->
    ptr, txt, game, list)."""
    return [w for w in re.split(r"_+", name.lower()) if w]


def findings(name: str, kind: str) -> list[tuple[str, str]]:
    """Every house-style rule `name` breaks as a `kind` name."""
    if kind not in KINDS:
        raise ValueError(f"kind {kind!r} (kinds: {', '.join(KINDS)})")
    out: list[tuple[str, str]] = []
    if kind == "constant":
        if not UPPER.match(name):
            out.append(("bad_casing", f"{name!r}: a constant is upper snake case"))
        return out
    if not LOWER.match(name):
        out.append(("bad_casing", f"{name!r}: a {kind} name is lower snake case"))
    low = name.lower()
    pre = prefixes_of(low)
    unknown = [p for p in pre if p not in PREFIXES]
    if unknown:
        out.append(("unknown_prefix", f"{unknown[0]} is not a house prefix"))
    known = [p for p in pre if p in PREFIXES]
    if kind == "operand":
        if known != ["smc__"]:
            out.append(("smc_prefix", "a rewritten operand is named `smc__...`"))
        return out
    if "smc__" in known:
        out.append(("smc_prefix", "`smc__` names only a rewritten operand (an `l:` operand key)"))
    if kind == "code":
        role = [p for p in known if p != "smc__"]
        if role:
            out.append(("code_prefix", f"a code label takes no role prefix ({role[0]})"))
        return out
    if not known and not unknown:
        out.append(("missing_prefix", "a variable takes a role prefix (" + _list() + ")"))
    if len(known) > 1 and not low.startswith(COMPOSED):
        out.append(("double_prefix", f"one role prefix only ({''.join(known)})"))
    for suffix, need in SUFFIX_NEEDS.items():
        if low.endswith(suffix) and not any(p in need for p in known):
            out.append(("suffix_needs_prefix", f"{suffix} goes with {' or '.join(need)}"))
    return out


def _list() -> str:
    return ", ".join(VARIABLE_PREFIXES)


def multi_label(name: str) -> list[tuple[str, str]]:
    """A KickAssembler multi-label (`!loop`): lower snake case after the `!`."""
    bare = name.lstrip("!")
    if not LOWER.match(bare):
        return [("bad_casing", f"{name!r}: a multi-label is lower snake case")]
    return []
