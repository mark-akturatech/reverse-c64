"""The concrete domain: values are plain integers."""

from __future__ import annotations

from rc64.cpu.value import IntFn


class ConcreteDomain:
    def const(self, n: int, width: int = 8) -> int:
        return n

    def lift(self, fn: IntFn, args: tuple[int, ...], widths: tuple[int, ...]) -> tuple[int, ...]:
        return fn(*args)

    def truth(self, flag: int) -> frozenset[bool]:
        return frozenset({bool(flag)})

    def refine(self, flag: int, value: bool) -> int:
        return int(value)


CONCRETE = ConcreteDomain()
