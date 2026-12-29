"""The triage of a routine key's `library leads` section.

Each line is one lead: `[lib:<id>] <grade>: ... names <hash>`. A lead id that is new, or one whose
grade or names changed, is new evidence the answer never saw: `cited` (the cheap question). Only
leads gone is `context`: what the answer said never rested on them being offered.
"""

from __future__ import annotations

from typing import Any


def _ids(lines: list[str]) -> dict[str, str]:
    return {ln.split("]", 1)[0]: ln for ln in lines if ln.startswith("[lib:")}


def classify(old: list[str], new: list[str]) -> list[Any]:
    from rc64.ai.triage import Change, changed  # noqa: PLC0415

    a, b = changed(old, new)
    if not a and not b:
        return []
    o, n = _ids(old), _ids(new)
    fresh = [i for i, ln in n.items() if o.get(i) != ln]
    if fresh:
        return [Change("library leads", "cited", "a library lead from another program is new or "
                       "changed: " + ", ".join(i.strip("[") for i in fresh), a, b)]  # fmt: skip
    return [Change("library leads", "context", "library leads were withdrawn", a, b)]
