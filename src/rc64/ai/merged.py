"""The cites of a stored answer after objects were merged.

A better analysis may join two data objects into one, such as a sprite sheet cut in two before:
the id of the second (`d:$XXXX`) is then no fact, though its bytes are the same and lie in the
object that took it in. A write reads such a cite as that object. The answer store keeps what was
said; a fresh answer's `check` still refuses an id no fact has."""

from __future__ import annotations

from typing import Any

from rc64.analyze.util import parse_hex
from rc64.facts import Facts

CITING = ("cites", "evidence")


def _objects(facts: Facts) -> list[tuple[int, int, str]]:
    if "object_spans" not in facts.memo:
        facts.memo["object_spans"] = sorted(
            (parse_hex(o.data["start"]), parse_hex(o.data["end"]), o.id) for o in facts.of("object")
        )
    out: list[tuple[int, int, str]] = facts.memo["object_spans"]
    return out


def _today(cite: Any, facts: Facts) -> Any:
    if not isinstance(cite, str) or not cite.startswith("d:$") or cite in facts.by_id():
        return cite
    try:
        a = parse_hex(cite[2:])
    except ValueError:
        return cite
    return next((i for s, e, i in _objects(facts) if s <= a < e), cite)


def cites(answer: Any, facts: Facts, key: str = "") -> Any:
    """`answer` with the cites of merged objects read as the objects that hold them today."""
    if isinstance(answer, dict):
        return {k: cites(v, facts, k) for k, v in answer.items()}
    if isinstance(answer, list):
        if key in CITING and all(isinstance(c, str) for c in answer):
            return list(dict.fromkeys(_today(c, facts) for c in answer))
        return [cites(v, facts) for v in answer]
    return answer
