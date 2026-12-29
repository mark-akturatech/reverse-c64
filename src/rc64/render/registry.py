"""Ordered registries in the shape of the pass registry: every entry declares what it needs
and what it produces, and the order is checked before anything runs."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any


class RegistryError(ValueError):
    pass


@dataclass(frozen=True)
class Entry:
    name: str
    version: int
    needs: frozenset[str]
    produces: frozenset[str]
    run: Callable[[dict[str, Any]], None]


def check(entries: list[Entry], given: frozenset[str]) -> None:
    """Every `needs` is in `given` (what the caller supplies: the stores) or produced by an
    earlier entry. A need produced only later is an error naming both entries."""
    have = set(given)
    for i, e in enumerate(entries):
        for n in sorted(e.needs - have):
            later = next((x.name for x in entries[i + 1 :] if n in x.produces), None)
            if later is not None:
                raise RegistryError(
                    f"{e.name} needs {n!r}, which {later} produces, but {later} runs after it"
                )
            raise RegistryError(f"{e.name} needs {n!r}, which nothing produces")
        have |= e.produces


def run(entries: list[Entry], ctx: dict[str, Any], given: frozenset[str]) -> dict[str, Any]:
    check(entries, given)
    for e in entries:
        e.run(ctx)
    return ctx
