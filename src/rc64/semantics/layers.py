"""The overlays over the records of the first passes, and the order they stand in.

`rewrite` is the final rewrite, `answers` the answers to the open questions,
`deep` the deep rewrite. Answers written over a deep rewrite that was there already say so
(`over: deep`): they stand on it, and the deep rewrite's second session (`again`) on them. The order
is told by the semantics, or by one record of them alone.
"""

from __future__ import annotations

from typing import Any

REWRITE, ANSWERS, DEEP, AGAIN = "rewrite", "answers", "deep", "again"
ORDER = (REWRITE, ANSWERS, DEEP)  # the first written first
OVER_DEEP = (REWRITE, DEEP, ANSWERS, AGAIN)
ALL = (REWRITE, ANSWERS, DEEP, AGAIN)


def _over(got: Any) -> bool:
    return isinstance(got, dict) and got.get("over") == DEEP


def order(sem: dict[str, Any]) -> tuple[str, ...]:
    """The layers of a program, the lowest first."""
    return OVER_DEEP if _over((sem.get("_program") or {}).get(ANSWERS)) else ORDER


def of_record(rec: dict[str, Any]) -> tuple[str, ...]:
    ai = rec.get("ai")
    late = isinstance(ai, dict) and (AGAIN in ai or _over(ai.get(ANSWERS)))
    return OVER_DEEP if late else ORDER


def from_up(sem: dict[str, Any], layer: str) -> tuple[str, ...]:
    """`layer` and what stands on it, the last written first."""
    o = order(sem)
    return tuple(reversed(o[o.index(layer) :])) if layer in o else ()


def over(sem: dict[str, Any], layer: str) -> tuple[str, ...]:
    """What stands on `layer`, the last written first."""
    return from_up(sem, layer)[:-1]


def answered(sem: dict[str, Any]) -> bool:
    """The questions of the program have been answered: nothing shown may leave one open."""
    return isinstance((sem.get("_program") or {}).get(ANSWERS), dict)


def deep_layer(sem: dict[str, Any]) -> str:
    """The layer a deep rewrite's session writes now."""
    return AGAIN if order(sem) is OVER_DEEP else DEEP
