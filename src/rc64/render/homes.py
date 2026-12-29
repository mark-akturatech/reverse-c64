"""Where each name is defined, and how another file writes it.

With more than one code module, each module file opens `.filenamespace <module>`; a name defined
in one module is written `<module>.<name>` from any other file. Zero-page names, chip registers,
ROM entries and the labels of `src/resources.asm`, the data files and `unprocessed/` are global
and never qualified. Homes are predicted from the placement plan before any text is written (a
run address maps to its storage address); the renderer records where each label was really
defined, and `check` fails naming any label whose prediction was wrong.
"""

from __future__ import annotations

import bisect
from typing import Any

from rc64.analyze.util import hx, parse_hex
from rc64.render import tree

SYSTEM = ("io", "const", "variables", "resources")


def module_of_file(file: str) -> str | None:
    """The namespace a file opens: a code module file `src/<m>.asm`, else None (global)."""
    if not file.startswith("src/") or file.count("/") != 1 or not file.endswith(".asm"):
        return None
    stem = file.removeprefix("src/").removesuffix(".asm")
    return None if stem in SYSTEM else stem


def item_home(it: tree.Item) -> str:
    """The file an item's labels are defined in."""
    return it.file if it.form in ("sprites", "text", "music") else it.container


class Homes:
    def __init__(
        self,
        items: list[tree.Item],
        named: dict[int, str],
        ins: dict[int, dict[str, Any]],
        overrides: dict[int, str] | None = None,
        taken: set[str] | None = None,
    ) -> None:
        """`taken`: every other name the source defines. A module named like one of them keeps
        its file and gets the namespace `<module>_module`: KickAssembler finds the label first."""
        mods = {m for it in items if (m := module_of_file(it.container))}
        self.multi = len(mods) > 1
        used = set(named.values()) | (taken or set())
        self.space: dict[str, str] = {}  # module -> its namespace
        for m in sorted(mods):
            space = m
            while space in used or (space != m and space in mods):
                space += "_module"
            self.space[m] = space
        self.named = named
        self.home: dict[int, str | None] = {}
        if not self.multi:
            return
        store: dict[int, int] = {}  # run address -> storage address, for relocated code
        for a, d in ins.items():
            if d.get("stored_at"):
                st = parse_hex(d["stored_at"])
                for k in range(int(d.get("len") or 1)):
                    store[(a + k) & 0xFFFF] = st + k
        starts = [it.start for it in items]
        for a in named:
            if a <= 0xFF:
                continue  # (a `.label` in src/variables.asm)
            s = store.get(a, a)
            i = bisect.bisect_right(starts, s) - 1
            if i >= 0 and items[i].start <= s < items[i].end:
                self.home[a] = module_of_file(item_home(items[i]))
        for a, f in (overrides or {}).items():
            self.home[a] = module_of_file(f)
        self._cache: dict[str | None, dict[int, str]] = {}

    def name(self, a: int, cur: str | None) -> str:
        """The label at `a` as the file of module `cur` (None: a global file) writes it."""
        n = self.named[a]
        if not self.multi:
            return n
        h = self.home.get(a)
        return n if h is None or h == cur else f"{self.space[h]}.{n}"

    def names(self, cur: str | None) -> dict[int, str]:
        """Every label as the file of module `cur` writes it."""
        if not self.multi:
            return self.named
        got = self._cache.get(cur)
        if got is None:
            got = self._cache[cur] = {a: self.name(a, cur) for a in self.named}
        return got

    def check(self, defined: dict[int, str]) -> None:
        """Every label defined where its home said."""
        if not self.multi:
            return
        for a, f in defined.items():
            if a > 0xFF and a in self.named and self.home.get(a) != module_of_file(f):
                raise tree.PlanError(
                    f"internal: label {self.named[a]} ({hx(a)}) was placed in module "
                    f"{self.home.get(a)} but defined in {f}"
                )


def of(r: Any, items: list[tree.Item], stub_file: str | None) -> Homes:
    """The homes of a renderer's plan. `stub_file`: the file a `BasicUpstart2` call goes to, which
    defines the label at `$080D`."""
    gap = {0x080D: stub_file} if stub_file is not None and 0x080D in r.named else None
    constants = r.f.semantics.get("_constants") or {}
    return Homes(items, r.named, r.ins, gap, {*r.labels.values(), *r.aliases.defs, *constants})
