"""How far two namings of one routine agree.

Deterministic and free: the second naming (name twice) and the blind naming are compared with
the analyst's answer by their words, never by a model. Label words are split at `_`, role
prefixes and suffixes dropped, folded to a stem and mapped through a small table of verbs that
mean the same in routine names (`draw`/`render`/`print`, `read`/`get`/`poll`); purposes are
compared by their content words. Three levels:

- `same`: the label words are the same set;
- `close`: at least half of the shorter label's words are in the other, or the purposes share
  at least half their content words (Dice);
- `differ`: neither.
"""

from __future__ import annotations

import re
from typing import Any

LEVELS = ("same", "close", "differ")
PREFIXES = {
    "cnt", "flag", "ptr", "idx", "state", "temp", "param", "data", "smc", "txt", "snd", "fn",
    "ctl", "tbl", "list", "zp", "sub", "dat", "irq",
}  # fmt: skip
STOP = {
    "a", "an", "the", "of", "to", "and", "or", "for", "from", "with", "on", "in", "into", "at",
    "by", "its", "it", "is", "as", "one", "each", "then", "this", "that", "when", "while", "if",
    "be", "are", "was", "which", "so", "but", "not", "no", "all", "any", "until", "after",
    "before", "up", "out", "routine", "code", "value", "values", "byte", "bytes", "current",
}  # fmt: skip
# verbs routine names use for one act (the first word of each group is the canonical form)
SAME_VERB = [
    ("draw", "render", "print", "show", "display", "put", "plot", "paint", "blit"),
    ("read", "get", "fetch", "poll", "scan", "sample", "load"),
    ("write", "store", "save", "set", "put"),
    ("init", "initialise", "initialize", "setup", "prepare", "reset", "start"),
    ("clear", "erase", "wipe", "blank", "fill"),
    ("check", "test", "detect", "find", "is", "has", "look", "search"),
    ("update", "step", "advance", "tick", "move", "animate", "run", "do", "handle", "process"),
    ("wait", "delay", "pause", "sync"),
    ("play", "sound", "music"),
    ("copy", "move", "transfer"),
    ("compute", "calc", "calculate", "work", "make", "build"),
    ("choose", "pick", "select"),
]
CANON: dict[str, str] = {}
for _group in SAME_VERB:
    for _w in _group:
        CANON.setdefault(_w, _group[0])


def stem(w: str) -> str:
    w = w.lower()
    for suf, keep in (("ies", "y"), ("ing", ""), ("ed", ""), ("es", ""), ("s", "")):
        if w.endswith(suf) and len(w) - len(suf) >= 3:
            w = w[: -len(suf)] + keep
            break
    for form in (w, w + "e"):  # store / storing, update / updated
        if form in CANON:
            return CANON[form]
    return w[:-1] if w.endswith("e") and len(w) >= 4 else w  # score / scores / scored


def label_words(label: str) -> set[str]:
    parts = [p for p in re.split(r"_+|(?<=[a-z])(?=[A-Z])", label) if p]
    out = {stem(p) for p in parts if p.lower() not in PREFIXES and not p.isdigit()}
    return out - {stem(s) for s in STOP}


def content_words(text: str) -> set[str]:
    words = re.findall(r"[A-Za-z]+", text)
    return {stem(w) for w in words if len(w) > 2 and w.lower() not in STOP}


def compare(first: dict[str, Any], second: dict[str, Any]) -> dict[str, Any]:
    """`first` and `second` hold `label` and `purpose`; returns the level and its measures."""
    la, lb = label_words(str(first.get("label") or "")), label_words(str(second.get("label") or ""))
    pa = content_words(str(first.get("purpose") or ""))
    pb = content_words(str(second.get("purpose") or ""))
    shared = la & lb
    label_overlap = len(shared) / min(len(la), len(lb)) if la and lb else 0.0
    dice = 2 * len(pa & pb) / (len(pa) + len(pb)) if pa and pb else 0.0
    if la and la == lb:
        level = "same"
    elif label_overlap >= 0.5 or dice >= 0.5:
        level = "close"
    else:
        level = "differ"
    return {
        "level": level,
        "label_overlap": round(label_overlap, 3),
        "purpose_dice": round(dice, 3),
        "shared": sorted(shared),
        "first": first.get("label"),
        "second": second.get("label"),
    }
