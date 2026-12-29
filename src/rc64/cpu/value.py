"""The value protocol the shared instruction semantics are written against.

A domain supplies constants and `lift`: apply a pure integer function to domain values. The
concrete domain applies it directly; the abstract domain applies it pointwise over small value
sets (so its results agree with the concrete semantics by construction) and falls back to
known-bits rules or unknown otherwise.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Protocol, TypeVar

V = TypeVar("V")
IntFn = Callable[..., tuple[int, ...]]


class Domain(Protocol[V]):
    def const(self, n: int, width: int = 8) -> V: ...

    def lift(self, fn: IntFn, args: tuple[V, ...], widths: tuple[int, ...]) -> tuple[V, ...]: ...

    def truth(self, flag: V) -> frozenset[bool]:
        """The possible values of a one-bit flag."""
        ...

    def refine(self, flag: V, value: bool) -> V:
        """The flag known to equal `value` (on one arm of a branch)."""
        ...


class Machine(Protocol[V]):
    """Registers, flags and memory as the semantics see them."""

    a: V
    x: V
    y: V
    sp: V

    # Read-only in the protocol: the semantics never rebind them, and a read-only member lets a
    # machine narrow `dom` to its own domain class and expose `flags` as a property.
    @property
    def dom(self) -> Domain[V]: ...

    @property
    def flags(self) -> dict[str, V]:
        """n v d i z c, each one bit."""
        ...

    def decimal(self) -> V:
        """D as `ADC`, `SBC` and `PHP` take it: the flag, or what else the machine knows of it."""
        ...

    def read(self, addr: V) -> V: ...

    def write(self, addr: V, value: V) -> None: ...

    def push(self, value: V) -> None: ...

    def pull(self) -> V: ...

    def operand(self, addr: int, length: int, raw: int) -> V:
        """The instruction's operand (raw unless the program patches it)."""
        ...
