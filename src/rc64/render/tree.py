"""The placement plan: every loaded byte to one object, every object to one file.

The renderer builds this before it writes a line. Code goes to the module file of its routine
(`src/<module>.asm`, `module` on the routine's `r:` record); a code object holding routines of
different modules is cut at their entries into pieces, one per module run. Inline data goes to
the module of the routines that access it. While no record names a module everything is in
`program`; once one does, what no single module claims is in `common`.
Graphics, text and known-player music go to a data file under `src/data/` (included from
`src/resources.asm`),
`unknown` objects and snapshot RAM no object covers to one file each under `unprocessed/`, a few
such bytes to the file around them. Consecutive objects of
one file form a run, and every run starts with `*=`. `check` proves the runs tile the loaded
bytes with no gap and no overlap, so a placement bug is an error naming the object and never a
silent zero fill.
"""

from __future__ import annotations

import bisect
import re
from dataclasses import dataclass, field
from typing import Any

from rc64.analyze.util import hx, parse_hex
from rc64.facts import Facts
from rc64.render import forms, graphics, language_names, settled, splits
from rc64.render.forms import INLINE_MAX

DEFAULT_MODULE = "program"
FALLBACK = "common"  # once modules are assigned: shared data, islands, code no routine claims
RESERVED = ("io", "const", "variables", "resources", "main")
RESOURCES = "src/resources.asm"
UNKNOWN = "unprocessed/unknown.asm"
RAM = "unprocessed/ram.asm"  # snapshot RAM no object covers
FILED = ("sprites", "drawn", "text", "music")  # the forms that have a file of source
_IDENT = re.compile(r"^[a-z_][a-z0-9_]*$")


class PlanError(ValueError):
    pass


@dataclass
class Item:
    """One object (or a run of snapshot RAM no object covers) and where it is rendered."""

    start: int
    end: int
    id: str
    cls: str  # code | data | unknown | ram
    file: str  # the file that holds its bytes or source
    container: str  # the file whose `*=` run it belongs to
    form: str = "inline"  # inline | binary | sprites | drawn | text | music | own
    obj: Any = None
    pin: str | None = None  # pin | page: it keeps its address, or begins a page (`layout.cut`)
    why: str = ""
    free: bool = False  # bytes nobody uses
    spare: bool = False  # bytes of a snapshot nothing explains and nothing touched

    @property
    def whole(self) -> bool:
        """The item is all of its object, not a piece of it."""
        return self.obj is not None and (self.start, self.end) == (
            parse_hex(self.obj.data["start"]), parse_hex(self.obj.data["end"]))  # fmt: skip


@dataclass
class Run:
    container: str
    items: list[Item] = field(default_factory=list)
    goes_on: bool = False  # the run before is the same file's and ends here (cut at a pin)

    @property
    def start(self) -> int:
        return self.items[0].start

    @property
    def end(self) -> int:
        return self.items[-1].end


def _block_owner(facts: Facts) -> dict[str, str]:
    """Block -> the first routine that runs it: code only a jump table reaches, and an ending
    several routines share, name no routine of their own."""
    got: dict[str, str] | None = facts.memo.get("block_owner")
    if got is None:
        got = facts.memo["block_owner"] = {}
        for r in facts.of("routine"):
            for b in [*r.data["blocks"], *(r.data.get("shared") or [])]:
                got.setdefault(b, r.id)
    return got


def _usable(name: str, key: str) -> str:
    if not _IDENT.match(name) or name in RESERVED:
        raise PlanError(
            f"module {name!r} of {key} is not a usable file name (lower-case "
            f"identifier, not one of {', '.join(RESERVED)})"
        )
    return name


def _own(facts: Facts, key: str | None) -> str | None:
    entry = facts.semantics.get(key) if key else None
    if isinstance(entry, dict) and entry.get("module"):
        return _usable(str(entry["module"]), str(key))
    return None


def fallback(facts: Facts) -> str:
    """`program` while no record names a module, else `common`."""
    for key, entry in facts.semantics.items():
        if key[:2] in ("r:", "d:", "c:") and isinstance(entry, dict) and entry.get("module"):
            return FALLBACK
    return DEFAULT_MODULE


def _entry_storage(facts: Facts) -> list[tuple[int, int]]:
    """(storage address, entry) of every routine, by storage address."""
    got: list[tuple[int, int]] | None = facts.memo.get("entry_storage")
    if got is None:
        ins = facts.ins()
        out = []
        for r in facts.of("routine"):
            a = parse_hex(r.data["entry"])
            d = ins.get(a) or {}
            out.append((parse_hex(d["stored_at"]) if d.get("stored_at") else a, a))
        got = facts.memo["entry_storage"] = sorted(out)
    return got


def pieces(facts: Facts, o: Any, fall: str) -> list[tuple[int, int, str]]:
    """A code object as (start, end, module) pieces: cut at each routine entry inside it whose
    module differs from the piece before (storage addresses). Bytes before the first entry go
    with the routine that runs them, else with the first entry's piece. A `module` on the
    object's own record keeps it whole."""
    s, e = parse_hex(o.data["start"]), parse_hex(o.data["end"])
    own = _own(facts, o.id)
    if own:
        return [(s, e, own)]
    first = o.data.get("routine") or _block_owner(facts).get(o.data["start"])
    cur = _own(facts, first)
    out: list[tuple[int, int, str]] = []
    at = s
    for st, entry in _entry_storage(facts):
        if not s <= st < e:
            continue
        m = _own(facts, f"r:{hx(entry)}")
        if st == s or cur is None:
            cur = m or cur
        elif m and m != cur:
            out.append((at, st, cur))
            at, cur = st, m
    out.append((at, e, cur or fall))
    return out


def accessor_modules(facts: Facts) -> dict[int, set[str]]:
    """Address -> the modules of the routines whose code reaches it: xrefs other than immediates
    and branches (`ai.data_groups.direct_spans`: pointer reads included), and the targets of
    address loads (`imm_link`)."""
    held = facts.memo.get("accessor_modules")  # (the semantics it was made from, the answer)
    if held is not None and held[0] is facts.semantics:
        done: dict[int, set[str]] = held[1]
        return done
    from rc64.ai.data_groups import direct_spans  # noqa: PLC0415

    owner = _block_owner(facts)
    site_mod: dict[int, str] = {}
    for b in facts.of("block"):
        m = _own(facts, owner.get(b.data["start"]))
        if m:
            for a in b.data["ins"]:
                site_mod[parse_hex(a)] = m
    got: dict[int, set[str]] = {}
    for x in facts.of("xref"):
        m = site_mod.get(parse_hex(x.data["site"]))
        if m is None or x.data["mode"] in ("imm", "rel"):
            continue
        for lo, hi in direct_spans(facts, x):
            for a in range(lo, min(hi, 0x10000)):
                got.setdefault(a, set()).add(m)
    for r in facts.of("imm_link"):
        m = site_mod.get(parse_hex(r.data["site"]))
        if m is not None:
            got.setdefault(parse_hex(r.data["target"]), set()).add(m)
    facts.memo["accessor_modules"] = (facts.semantics, got)
    return got


def data_module(facts: Facts, o: Any, fall: str) -> str:
    """An inline data object's module: its own record's, else the one module whose routines
    access it, else the fallback."""
    own = _own(facts, o.id)
    if own or fall == DEFAULT_MODULE:
        return own or fall
    idx = accessor_modules(facts)
    mods: set[str] = set()
    for a in range(parse_hex(o.data["start"]), parse_hex(o.data["end"])):
        mods |= idx.get(a, set())
    return mods.pop() if len(mods) == 1 else fall


def _languages(facts: Facts) -> list[tuple[int, int, str]]:
    """The stretches a small language explains, as (start, end, module of the routine that reads
    them, "" when it has none): data stands with its player."""
    out: list[tuple[int, int, str]] = []
    for g in language_names.usable(facts):
        site = g.data["table"].split(":")[1]
        block = next((b.data["start"] for b in facts.of("block") if site in b.data["ins"]), "")
        m = _own(facts, _block_owner(facts).get(block)) or ""
        out += [(s, e, m) for s, e in g.spans()]
    return sorted(out)


def _explained(told: list[tuple[int, int, str]], s: int, e: int) -> list[tuple[int, int, Any]]:
    """[s, e) cut into stretches a language explains (with the module) and the rest (None)."""
    out: list[tuple[int, int, Any]] = []
    at = s
    for a, b, m in [*((max(a, s), min(b, e), m) for a, b, m in told if a < e and s < b),
                    (e, e, None)]:  # fmt: skip
        if at < a:
            out.append((at, a, None))
        if a < b and out and out[-1][1] == a and out[-1][2] == m:
            out[-1] = (out[-1][0], b, m)
        elif a < b:
            out.append((a, b, m))
        at = max(at, b)
    return out


def plan(facts: Facts, names: dict[int, str], share: bool = True, seen: bool = True) -> list[Item]:
    """Items in address order. `names` gives the label at an address (file names come from the
    label of an object's first byte). With `share` adjacent text objects are one strings file
    and adjacent music objects one sound file (a pruned build, which drops objects one by one,
    keeps a file per object). `seen`: pictures have files of their own
    (`graphics`; a text asked about shows them where the module has them)."""
    layouts = splits.read(facts).layouts
    objects = sorted(facts.of("object"), key=lambda r: parse_hex(r.data["start"]))
    fall = fallback(facts)
    told = _languages(facts)
    unknown = "src/resources.asm" if facts.meta.get("clean") else UNKNOWN  # (what uses it is said)
    items: list[Item] = []
    for o in objects:
        s, e = parse_hex(o.data["start"]), parse_hex(o.data["end"])
        cls = o.data["class"]
        if cls not in ("code", "data") and settled.view(facts.semantics, o.id):
            cls = "data"  # (the data pass has said what it is)
        if cls not in ("code", "data"):
            for a, b, m in _explained(told, s, e):
                f = f"src/{m or fall}.asm" if m is not None else unknown
                pid = o.id if a == s else f"{o.id}@{hx(a)}"
                items.append(Item(a, b, pid, "data" if m is not None else "unknown", f, f,
                                  "inline" if m is not None else "own", o))  # fmt: skip
            continue
        form = forms.form(o, layouts, facts.semantics)
        if form == "inline" and cls == "code":
            for ps, pe, m in pieces(facts, o, fall):
                f = f"src/{m}.asm"
                pid = o.id if ps == s else f"{o.id}@{hx(ps)}"
                items.append(Item(ps, pe, pid, cls, f, f, form, o))
            continue
        if form == "inline":
            whole = _explained(told, s, e) if told and _own(facts, o.id) is None else []
            m = whole[0][2] if len(whole) == 1 else None
            f = f"src/{m or data_module(facts, o, fall)}.asm"
            items.append(Item(s, e, o.id, cls, f, f, form, o))
            continue
        label = names.get(s) or f"d_{s:04x}"
        ext = "bin" if form == "binary" else "asm"
        stem = {"text": f"{label}_strings", "music": f"sound_{label}"}.get(form, label)
        items.append(Item(s, e, o.id, cls, f"src/data/{stem}.{ext}", RESOURCES, form, o))
    if facts.image.whole_memory:
        covered = bytearray(0x10000)
        for it in items:
            covered[it.start : it.end] = b"\x01" * (it.end - it.start)
        a = 0
        while a < 0x10000:
            if covered[a] or not facts.image.loaded(a):  # a dump's gaps stay out
                a += 1
                continue
            b = a
            while b < 0x10000 and not covered[b] and facts.image.loaded(b):
                b += 1
            f = RAM
            items.append(Item(a, b, "machine", "ram", f, f, "own"))
            a = b
        items.sort(key=lambda it: it.start)
    _place_leftovers(items, forms.finished(facts))
    _place_settled(facts, items, fall)
    if seen:
        graphics.own_files(facts, items, names, RESOURCES)
    # adjacent text objects share a strings file, adjacent music objects a sound file
    for prev, it in zip(items, items[1:] if share else [], strict=False):
        if it.form in ("text", "music") and prev.form == it.form and prev.end == it.start:
            it.file = prev.file
    return items


def _place_leftovers(items: list[Item], finished: bool) -> None:
    """A few bytes nobody explains (at most `INLINE_MAX`; in a finished program any number of an
    object's) go to the file of the bytes beside them: the module before, the module after, else
    `src/resources.asm`. The rest of a finished program's memory is a data file."""
    left = 0
    for i, it in enumerate(items):
        if it.file not in (UNKNOWN, RAM):
            continue
        if it.end - it.start > INLINE_MAX and (it.cls == "ram" or not finished):
            if finished:
                left += 1
                name = "unused_memory" + (f"_{left}" if left > 1 else "")
                it.file, it.container, it.form = f"src/data/{name}.bin", RESOURCES, "binary"
            continue
        near = [items[i - 1].container] if i and items[i - 1].end == it.start else []
        if i + 1 < len(items) and items[i + 1].start == it.end:
            near.append(items[i + 1].container)
        near = [f for f in near if f.startswith("src/")]
        if near or finished:
            it.file = it.container = min(near or [RESOURCES], key=lambda f: f == RESOURCES)


def _place_settled(facts: Facts, items: list[Item], fall: str) -> None:
    """Once an answer says what unexplained bytes are, the run of objects around them that no
    module's code reaches belongs to the module on both sides of it."""
    idx = accessor_modules(facts)
    home = f"src/{fall}.asm"

    def loose(it: Item) -> bool:
        return (it.container == home and it.form == "inline" and it.obj is not None
                and not _own(facts, it.id)
                and not any(idx.get(a) for a in range(it.start, it.end)))  # fmt: skip

    i = 0
    while i < len(items):
        j = i
        while j < len(items) and loose(items[j]) and (j == i or items[j - 1].end == items[j].start):
            j += 1
        run = items[i:j]
        if (
            i
            and run
            and j < len(items)
            and any(it.obj.data["class"] not in ("code", "data") for it in run)
        ):
            a, b = items[i - 1], items[j]
            if a.container == b.container != RESOURCES and a.container.startswith("src/") \
                    and a.end == run[0].start and run[-1].end == b.start:  # fmt: skip
                for it in run:
                    it.file = it.container = a.container
        i = max(j, i + 1)


def after_stub(it: Item) -> bool:
    """The byte `BasicUpstart2` leaves at $080D: a run of its own, so the macro can write it."""
    return (it.start, it.end, it.cls) == (0x080D, 0x080E, "unknown")


def after(items: list[Item], it: Item) -> int | None:
    """The start of the item that goes on in the same file right behind `it`, else None."""
    i = bisect.bisect_right([x.start for x in items], it.start)
    if after_stub(it) or i == len(items) or after_stub(items[i]):
        return None
    n = items[i]
    return n.start if n.start == it.end and n.container == it.container else None


def _stays_with(it: Item, prev: Item) -> bool:
    """Both keep their address, or both may move together."""
    if it.free or prev.free or it.spare or prev.spare:
        return False
    return (it.pin == "pin") == (prev.pin == "pin") and it.pin != "page"


def runs(items: list[Item]) -> list[Run]:
    out: list[Run] = []
    for it in items:
        alone = after_stub(it) or (bool(out) and after_stub(out[-1].items[-1]))
        if alone or not out or out[-1].container != it.container or out[-1].end != it.start:
            out.append(Run(it.container, [it]))
        elif _stays_with(it, out[-1].items[-1]):
            out[-1].items.append(it)
        else:
            out.append(Run(it.container, [it], goes_on=True))
    return out


def check(facts: Facts, items: list[Item]) -> None:
    """Every loaded byte in exactly one item, no item on a byte that is not loaded."""
    img = facts.image
    at: int | None = None
    prev: Item | None = None
    seen = bytearray(0x10000)
    for it in items:
        if it.end <= it.start:
            raise PlanError(f"{it.id} is empty ({hx(it.start)}-{hx(it.end)})")
        if prev is not None and at is not None and it.start < at:
            raise PlanError(f"{it.id} at {hx(it.start)} overlaps {prev.id}, which ends at {hx(at)}")
        for a in range(it.start, it.end):
            if not img.loaded(a):
                raise PlanError(f"{it.id} covers {hx(a)}, which the input does not load")
            seen[a] = 1
        at, prev = it.end, it
    for a in range(0x10000):
        if img.loaded(a) and not seen[a]:
            raise PlanError(f"loaded byte {hx(a)} is in no object")
