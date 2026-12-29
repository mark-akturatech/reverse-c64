"""A state's memory that knows which cells it changed since an ancestor it shares with others.

A state holds hundreds of cells, and two states that meet (at a loop head, after a diamond)
come from one state a few instructions back: they differ in a handful. `Cells` is a dict that
notes every key written since it was made or last written wholesale (`dirty`); a copy carries
the note on and names the same ancestor (`base`). Two maps with one base are the same object
in every cell outside both notes, so a join or a comparison looks at those cells alone. The
note may list a cell that did not change, never miss one that did: every way of writing a dict
goes through here.

Nothing else depends on it: a plain dict in a state's `mem` is compared cell by cell as before,
and a pickled `Cells` comes back as a plain dict.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any

from rc64.cpu.domain_abstract import AV


class Cells(dict[int, AV]):
    __slots__ = ("base", "dirty", "own")

    def __init__(self, cells: Mapping[int, AV] | Iterable[tuple[int, AV]] = ()) -> None:
        dict.__init__(self, cells)
        self.base: object = object()
        self.dirty: set[int] = set()
        self.own = True  # (a copy shares `dirty` until one of the two writes)

    def copy(self) -> Cells:
        new = Cells.__new__(Cells)
        dict.__init__(new, self)
        new.base, new.dirty = self.base, self.dirty
        new.own = self.own = False
        return new

    def __reduce__(self) -> tuple[Any, ...]:
        return (dict, (dict(self),))

    def near(self, other: object) -> set[int] | None:
        """The cells in which this map and `other` can differ, when they share a base and
        those cells are few (else None: every cell has to be looked at)."""
        if type(other) is not Cells or other.base is not self.base:
            return None
        mine, theirs = self.dirty, other.dirty
        keys = mine if mine is theirs else mine | theirs
        return keys if len(keys) * 4 < len(self) else None

    def _note(self) -> set[int]:
        if not self.own:
            self.dirty, self.own = set(self.dirty), True
        return self.dirty

    def __setitem__(self, key: int, value: AV) -> None:
        if key not in self.dirty:
            if dict.get(self, key) is value:
                return
            self._note().add(key)
        dict.__setitem__(self, key, value)

    def __delitem__(self, key: int) -> None:
        self._note().add(key)
        dict.__delitem__(self, key)

    def update(self, *args: Any, **kwargs: Any) -> None:
        other = dict(*args, **kwargs)
        if len(other) * 4 < len(self):
            get = self.get
            changed = [key for key, value in other.items() if get(key) is not value]
            if changed:
                self._note().update(changed)
                dict.update(self, other)
            return
        # A write to most of the cells at once (a store to an unknown address, a callee's
        # summary): this map is its own ancestor from here on. The states after it note their
        # few writes since this point; a later visit's meet them once, cell by cell, and the
        # join takes this side's base, so what follows shares it again.
        dict.update(self, other)
        self.base, self.dirty, self.own = object(), set(), True

    def put(self, cells: dict[int, AV]) -> None:
        """Write `cells` (a join's changed cells) with one note, whatever their number."""
        self._note().update(cells)
        dict.update(self, cells)

    def __ior__(self, other: Any) -> Cells:  # type: ignore[override,misc]
        self.update(other)
        return self

    def setdefault(self, key: int, default: Any = None) -> Any:
        if key not in self:
            self[key] = default
        return dict.__getitem__(self, key)

    def pop(self, key: int, *default: Any) -> Any:
        self._note().add(key)
        return dict.pop(self, key, *default)

    def popitem(self) -> tuple[int, AV]:
        key, value = dict.popitem(self)
        self._note().add(key)
        return key, value

    def clear(self) -> None:
        self._note().update(self)
        dict.clear(self)
