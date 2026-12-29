"""The probe state file and the starting machine it describes, built in layers with an origin
for every byte and register.

The layers, in order: the base (a VICE snapshot, a probe checkpoint, the workspace's own
snapshot input, or the workspace's PRG in the post-boot machine), the analysis fill (a routine
and an `entry_state` context: every value the context holds as one value), then the file's
overrides in file order. Two overrides on one byte or one register are refused, as are a range
outside its space and a file that fails the schema; each refusal names the entries.
"""

from __future__ import annotations

import base64
import binascii
import itertools
import json
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from rc64.analyze.util import hx, parse_hex
from rc64.probe.machine import (
    COLOUR,
    FLAG_BITS,
    IO_PARTS,
    Machine,
    MachineError,
    io_part,
    is_io,
)
from rc64.store import schema
from rc64.trace import sandbox

ORIGINS = ("base", "analysis", "override", "assumed")
MAX_VARIANTS = 64
REG_NAMES = {"a": "A", "x": "X", "y": "Y", "sp": "SP", "pc": "PC", "p": "P"}
PORT = {"dir": "$00", "data": "$01"}


class StateError(ValueError):
    pass


# ---- values -----------------------------------------------------------------------------------


def number(v: Any, what: str, top: int = 0xFF) -> int:
    """`$hex` or an integer, at most `top`."""
    try:
        n = v if isinstance(v, int) else int(str(v).strip().lstrip("$"), 16)
    except ValueError:
        raise StateError(f"{what}: {v!r} is not a value ($hex or an integer)") from None
    if not 0 <= n <= top:
        raise StateError(f"{what}: {v!r} is outside $00-${top:X}")
    return n


def span(text: str) -> tuple[int, int | None]:
    """(first, last) of `$A` or `$A-$B`, inclusive; last None for a bare start."""
    lo, _, hi = text.partition("-")
    return parse_hex(lo), (parse_hex(hi) if hi else None)


def label(entry: dict[str, Any], i: int) -> str:
    body = {k: v for k, v in entry.items() if k not in ("hex", "base64", "comment")}
    for k in ("hex", "base64"):
        if k in entry:
            body[k] = f"<{len(entry[k])} chars>"
    return f"overrides[{i}] {json.dumps(body, sort_keys=True)}"


# ---- the origin map ---------------------------------------------------------------------------

SPACES = {
    "ram": (0, 0x10000),
    "io": (0xD000, 0x1000),
    "colour": COLOUR,
}


@dataclass
class Origins:
    """Every byte and register of a starting machine, with its origin and where it came from."""

    labels: list[tuple[str, str]] = field(default_factory=list)  # (origin, from)
    spaces: dict[str, list[int]] = field(default_factory=dict)
    regs: dict[str, int] = field(default_factory=dict)

    def tag(self, origin: str, source: str) -> int:
        key = (origin, source)
        if key not in self.labels:
            self.labels.append(key)
        return self.labels.index(key)

    def fill(self, origin: str, source: str) -> None:
        t = self.tag(origin, source)
        self.spaces = {s: [t] * size for s, (_lo, size) in SPACES.items()}
        names = ["A", "X", "Y", "SP", "PC", *(f.upper() for f in FLAG_BITS), *PORT.values()]
        self.regs = dict.fromkeys(names, t)

    def mark(self, space: str, addr: int, origin: str, source: str) -> None:
        self.spaces[space][addr - SPACES[space][0]] = self.tag(origin, source)

    def mark_reg(self, name: str, origin: str, source: str) -> None:
        self.regs[name] = self.tag(origin, source)

    def to_json(self) -> dict[str, Any]:
        ranges: list[dict[str, Any]] = []
        for space, (lo, _size) in SPACES.items():
            tags = self.spaces[space]
            # io: only the kept registers
            spans = [(b - lo, n) for b, n, _p in IO_PARTS] if space == "io" else [(0, len(tags))]
            for off, n in spans:
                start = off
                for i in range(off, off + n + 1):
                    if i == off + n or tags[i] != tags[start]:
                        o, src = self.labels[tags[start]]
                        ranges.append(
                            {
                                "space": space,
                                "range": f"{hx(lo + start)}-{hx(lo + i - 1)}",
                                "origin": o,
                                "from": src,
                            }
                        )
                        start = i
        regs = {
            k: {"origin": self.labels[t][0], "from": self.labels[t][1]}
            for k, t in self.regs.items()
        }
        return {"ranges": ranges, "registers": regs}


def origins_text(obj: dict[str, Any]) -> list[str]:
    out = [
        f"  {r['space']:<6} {r['range']:<11} {r['origin']:<8} {r['from']}" for r in obj["ranges"]
    ]
    by: dict[tuple[str, str], list[str]] = {}
    for k, v in obj["registers"].items():
        by.setdefault((v["origin"], v["from"]), []).append(k)
    for (o, src), names in by.items():
        out.append(f"  {'regs':<6} {' '.join(names):<11} {o:<8} {src}")
    return out


# ---- where bytes come from --------------------------------------------------------------------


@dataclass
class Sources:
    """What the state file may name: files beside it, the workspace, checkpoints and facts."""

    base_dir: Path
    input_bytes: Callable[[], tuple[str, bytes]] | None = None  # (format, bytes)
    entries: Callable[[], list[int]] | None = None  # the workspace's entries
    checkpoint: Callable[[str, int], tuple[bytes, str]] | None = None  # -> (snapshot, its name)
    facts: Callable[[], sandbox.Records] | None = None
    power_on: Callable[[], bytes] | None = None  # the machine as the cartridge input starts it

    def file(self, name: str) -> bytes:
        p = Path(name)
        p = p if p.is_absolute() else self.base_dir / p
        try:
            return p.read_bytes()
        except OSError as exc:
            raise StateError(f"{name}: {exc.strerror or exc}") from None

    def machine(self, src: dict[str, Any], what: str) -> tuple[Machine, str]:
        if "snapshot" in src:
            return _read(self.file(src["snapshot"]), what), f"snapshot {src['snapshot']}"
        if "checkpoint" in src:
            if self.checkpoint is None:
                raise StateError(f"{what}: checkpoints need a workspace")
            data, name = self.checkpoint(src["checkpoint"], int(src.get("variant", 0)))
            return _read(data, what), f"checkpoint {name}"
        raise StateError(f"{what}: give a snapshot or a checkpoint")


def _read(data: bytes, what: str) -> Machine:
    try:
        return Machine.from_snapshot(data)
    except MachineError as exc:
        raise StateError(f"{what}: {exc}") from None


def load(path: Path) -> dict[str, Any]:
    """A state file, checked against its schema."""
    try:
        obj = json.loads(path.read_text())
    except OSError as exc:
        raise StateError(f"{path}: {exc.strerror or exc}") from None
    except ValueError as exc:
        raise StateError(f"{path}: not JSON: {exc}") from None
    return check(obj)


def check(obj: Any) -> dict[str, Any]:
    try:
        schema.validate(obj, "probe_state")
    except schema.SchemaError as exc:
        raise StateError(str(exc)) from None
    assert isinstance(obj, dict)
    return obj


# ---- the base ---------------------------------------------------------------------------------


def base_machine(base: dict[str, Any], src: Sources) -> tuple[Machine, Origins]:
    kind = base["kind"]
    org = Origins()
    if kind == "snapshot":
        if "path" not in base:
            raise StateError("base: a snapshot base needs a path")
        m, name = src.machine({"snapshot": base["path"]}, "base")
    elif kind == "checkpoint":
        if "name" not in base:
            raise StateError("base: a checkpoint base needs a name")
        m, name = src.machine(
            {"checkpoint": base["name"], "variant": base.get("variant", 0)}, "base"
        )
    elif kind == "input":
        fmt, data = _input(src)
        if fmt != "vsf":
            raise StateError(
                f"base: the workspace's input is a {fmt}, not a snapshot (use post_boot)"
            )
        m, name = _read(data, "base"), "the workspace's snapshot input"
    elif kind == "cartridge":
        fmt, _data = _input(src)
        if fmt != "crt" or src.power_on is None:
            raise StateError(f"base: the workspace's input is a {fmt}, not a cartridge image")
        m, name = _read(src.power_on(), "base"), "the machine switched on with the cartridge"
        if m.cart() is None:
            raise StateError("base: the probe runs plain 8 KB, 16 KB and Ultimax cartridges only")
    else:
        return _post_boot(base, src)
    org.fill("base", name)
    return m, org


def _input(src: Sources) -> tuple[str, bytes]:
    if src.input_bytes is None:
        raise StateError("base: this base needs a workspace")
    return src.input_bytes()


def _post_boot(base: dict[str, Any], src: Sources) -> tuple[Machine, Origins]:
    from rc64.trace import unpack  # noqa: PLC0415

    fmt, prg = _input(src)
    if fmt != "prg":
        raise StateError(f"base: post_boot loads a PRG; the workspace's input is a {fmt}")
    if "entry" in base:
        entry: int | None = parse_hex(base["entry"])
    else:
        ents = src.entries() if src.entries is not None else []
        entry = ents[0] if ents else None
    try:
        img, seed, start = unpack.post_boot(prg, entry)
    except unpack.UnpackError as exc:
        raise StateError(f"base: post_boot: {exc.detail}") from None
    m = Machine()
    m.ram[:] = img.data
    m.port_dir, m.port_data = m.ram[0], m.ram[1]
    m.cpu = {"a": 0, "x": 0, "y": 0, "sp": unpack.START_SP, "pc": start, "p": 0x20}
    for a, v in seed.items():
        if is_io(a):
            m.io_set(a, v)
        elif COLOUR[0] <= a < COLOUR[0] + COLOUR[1]:
            m.colour[a - COLOUR[0]] = v & 0x0F
    org = Origins()
    org.fill("base", "post_boot: the KB post-boot machine")
    for lo, hi in img.regions():
        for a in range(lo, hi):
            org.mark("ram", a, "base", "post_boot: the PRG as LOAD leaves it")
    return m, org


# ---- the analysis fill ------------------------------------------------------------------------


@dataclass
class Variant:
    machine: Machine
    origins: Origins
    label: str = ""
    each: dict[str, str] = field(default_factory=dict)
    choices: list[dict[str, Any]] = field(default_factory=list)
    context: str = ""


def _target(name: str) -> tuple[str, Any]:
    """Where a context name goes on the machine."""
    if not name.startswith("$"):
        return ("flag", name.lower()) if name.lower() in FLAG_BITS else ("reg", name.lower())
    a = parse_hex(name)
    if a in (0, 1):
        return "port", "dir" if a == 0 else "data"
    if is_io(a):
        return "io", a
    if COLOUR[0] <= a < COLOUR[0] + COLOUR[1]:
        return "colour", a
    return "ram", a


def _set(m: Machine, org: Origins, target: tuple[str, Any], v: int, origin: str, src: str) -> None:
    kind, key = target
    if kind == "reg":
        m.cpu[key] = v & (0xFFFF if key == "pc" else 0xFF)
        org.mark_reg(REG_NAMES[key], origin, src) if key != "p" else _mark_p(org, origin, src)
    elif kind == "flag":
        m.set_flag(key, v)
        org.mark_reg(key.upper(), origin, src)
    elif kind == "port":
        setattr(m, f"port_{key}", v & 0xFF)
        org.mark_reg(PORT[key], origin, src)
    elif kind == "io":
        m.io_set(key, v)
        org.mark("io", key, origin, src)
    elif kind == "colour":
        m.colour[key - COLOUR[0]] = v & 0x0F
        org.mark("colour", key, origin, src)
    else:
        if not m.cart_set(key, v):  # (a cartridge's byte: the RAM below it is not what runs)
            m.ram[key] = v & 0xFF
        org.mark("ram", key, origin, src)


def _mark_p(org: Origins, origin: str, src: str) -> None:
    for f in FLAG_BITS:
        org.mark_reg(f.upper(), origin, src)


def _context(view: sandbox.Records, routine: int, want: str | None) -> Any:
    ctxs = sandbox.contexts(view, routine)
    if routine not in {parse_hex(r.data["entry"]) for r in view.of("routine")}:
        raise StateError(f"routine: {hx(routine)} is not a routine entry")
    if want is None:
        if not ctxs:
            raise StateError(f"routine: {hx(routine)} has no entry_state context")
        return ctxs[0]
    for e in ctxs:
        if want in (e.id, e.id.split(":", 2)[-1], e.id.removeprefix("entry_state:")):
            return e
    have = ", ".join(e.id.removeprefix("entry_state:") for e in ctxs) or "none"
    raise StateError(f"context: {hx(routine)} has no context {want}; its contexts: {have}")


def _cell_name(text: str) -> str:
    t = text.strip()
    return hx(parse_hex(t)) if t.startswith("$") else t.upper()


def members(state: dict[str, str], name: str) -> list[int]:
    if name not in state:
        raise StateError(f"--each {name}: the context holds no value for it")
    kind, v = sandbox.parse_value(state[name])
    if kind == "const":
        return [int(v)]
    if kind == "set":
        return [int(x) for x in v]
    raise StateError(f"--each {name}: {state[name]} is not one value or a set of values")


def fill(
    m: Machine, org: Origins, state: dict[str, str], ctx_id: str, pinned: dict[str, int]
) -> list[dict[str, Any]]:
    """Set what the context holds; `pinned` are the `--each` members of this variant."""
    choices: list[dict[str, Any]] = []
    src = f"context {ctx_id}"
    for name in sorted(state):
        try:
            target = _target(name)
        except MachineError:
            continue
        if target == ("reg", "p") or target[0] == "reg" and target[1] not in REG_NAMES:
            continue
        if name in pinned:
            v, reason = pinned[name], "--each member"
        else:
            got, reason = sandbox.concretise(state[name])
            if got is None:
                if target[0] == "reg":
                    org.mark_reg(REG_NAMES[target[1]], "assumed", f"{src}: {name} unknown")
                elif target[0] == "flag":
                    org.mark_reg(target[1].upper(), "assumed", f"{src}: {name} unknown")
                elif target[0] == "port":
                    org.mark_reg(PORT[target[1]], "assumed", f"{src}: {name} unknown")
                else:
                    org.mark(target[0], target[1], "assumed", f"{src}: {name} unknown")
                choices.append(
                    {
                        "what": name,
                        "abstract": state[name],
                        "value": None,
                        "reason": "unknown: the base's byte kept",
                    }
                )
                continue
            v = got
        if reason != "constant":
            choices.append(
                {"what": name, "abstract": state[name], "value": f"${v:02X}", "reason": reason}
            )
        _set(m, org, target, v, "analysis", src)
    return choices


# ---- the overrides ----------------------------------------------------------------------------

_KINDS = ("reg", "flag", "port", "io", "colour", "cell", "range", "fill", "region")


def _bytes(entry: dict[str, Any], what: str, src: Sources) -> bytes | None:
    forms = [k for k in ("hex", "base64", "file") if k in entry]
    if len(forms) > 1:
        raise StateError(f"{what}: give one of hex, base64 or file, not {', '.join(forms)}")
    if not forms:
        return None
    try:
        if forms[0] == "hex":
            return bytes.fromhex("".join(entry["hex"].split()))
        if forms[0] == "base64":
            return base64.b64decode(entry["base64"], validate=True)
    except (ValueError, binascii.Error) as exc:
        raise StateError(f"{what}: bad {forms[0]}: {exc}") from None
    return src.file(entry["file"])


def _writes(entry: dict[str, Any], what: str, src: Sources) -> tuple[list[tuple[Any, int]], str]:
    """The (target, value) pairs one override makes, and where its bytes come from."""
    kinds = [k for k in _KINDS if k in entry]
    if len(kinds) != 1:
        raise StateError(f"{what}: name exactly one target ({', '.join(_KINDS)})")
    kind = kinds[0]
    if kind in ("reg", "flag", "port"):
        if "value" not in entry:
            raise StateError(f"{what}: needs a value")
        key = entry[kind]
        top = 0xFFFF if key == "pc" else 1 if kind == "flag" else 0xFF
        return [((kind, key), number(entry["value"], what, top))], ""
    space = {"io": "io", "colour": "colour"}.get(kind, "ram")
    lo, hi = span(entry[kind])
    if kind == "region":
        assert hi is not None
        mach, name = src.machine(entry.get("from") or {}, what)
        _bounds(space, lo, hi, what)
        return [((space, a), mach.ram[a]) for a in range(lo, hi + 1)], name
    data = _bytes(entry, what, src)
    if kind == "fill" or data is None:
        if "value" not in entry:
            raise StateError(f"{what}: needs a value or bytes (hex, base64 or file)")
        v = number(entry["value"], what)
        last = lo if hi is None else hi
        _bounds(space, lo, last, what)
        return [((space, a), v) for a in range(lo, last + 1)], ""
    if "value" in entry:
        raise StateError(f"{what}: give a value or bytes, not both")
    if kind == "cell":
        raise StateError(f"{what}: a cell takes a value; use range for bytes")
    if hi is not None and hi - lo + 1 != len(data):
        raise StateError(f"{what}: {hx(lo)}-{hx(hi)} is {hi - lo + 1} bytes, the data {len(data)}")
    last = lo + len(data) - 1
    _bounds(space, lo, last, what)
    return [((space, lo + i), b) for i, b in enumerate(data)], ""


def _bounds(space: str, lo: int, hi: int, what: str) -> None:
    base, size = SPACES[space]
    if hi < lo:
        raise StateError(f"{what}: the range ends before it starts")
    if lo < base or hi >= base + size:
        raise StateError(
            f"{what}: {hx(lo)}-{hx(hi)} is outside {space} ({hx(base)}-{hx(base + size - 1)})"
        )
    if space == "io":
        for a in range(lo, hi + 1):
            try:
                io_part(a)
            except MachineError as exc:
                raise StateError(f"{what}: {exc}") from None


def _key(target: tuple[str, Any]) -> tuple[str, Any]:
    kind, key = target
    if kind == "reg" and key == "p":
        return "reg", "p"
    return target


def overrides(
    entries: list[dict[str, Any]], src: Sources
) -> list[tuple[str, list[tuple[Any, int]], str]]:
    """Each override as (label, writes, source), overlaps refused naming both entries."""
    out = []
    owner: dict[tuple[str, Any], int] = {}
    for i, e in enumerate(entries):
        what = label(e, i)
        writes, source = _writes(e, what, src)
        keys = {_key(t) for t, _v in writes}
        # P and a flag overlap too
        if ("reg", "p") in keys:
            keys |= {("flag", f) for f in FLAG_BITS}
        for k in sorted(keys, key=str):
            if k in owner and owner[k] != i:
                j = owner[k]
                raise StateError(
                    f"overrides overlap at {k[0]} {hx(k[1]) if isinstance(k[1], int) else k[1]}: "
                    f"{label(entries[j], j)} and {what}"
                )
            owner[k] = i
        out.append((what, writes, source))
    return out


# ---- building ---------------------------------------------------------------------------------


def build(state: dict[str, Any], src: Sources, each: list[str] | None = None) -> list[Variant]:
    """The starting machines a state file describes: one, or one per `--each` combination."""
    state = check(state)
    base, base_org = base_machine(state["base"], src)
    ctx: Any = None
    if "routine" in state:
        if src.facts is None:
            raise StateError("routine: the analysis fill needs an analysed workspace")
        ctx = _context(
            src.facts(), parse_hex(state["routine"].removeprefix("r:")), state.get("context")
        )
    elif "context" in state:
        raise StateError("context: name the routine too")
    if each and ctx is None:
        raise StateError("--each: the state file names no routine, so there is no context")
    ctx_state: dict[str, str] = dict(ctx.data["state"]) if ctx is not None else {}
    names = [_cell_name(c) for c in each or []]
    combos = list(itertools.product(*(members(ctx_state, n) for n in names)))
    if len(combos) > MAX_VARIANTS:
        raise StateError(f"--each: {len(combos)} combinations, more than {MAX_VARIANTS}")
    ovr = overrides(list(state.get("overrides", [])), src)
    out: list[Variant] = []
    for combo in combos:
        m, org = base.copy(), _copy(base_org)
        pinned = dict(zip(names, combo, strict=True))
        v = Variant(m, org, " ".join(f"{n}=${x:02X}" for n, x in pinned.items()))
        v.each = {n: f"${x:02X}" for n, x in pinned.items()}
        if ctx is not None:
            v.context = ctx.id.removeprefix("entry_state:")
            v.choices = fill(m, org, ctx_state, v.context, pinned)
            _set(
                m,
                org,
                ("reg", "pc"),
                parse_hex(state["routine"].removeprefix("r:")),
                "analysis",
                f"routine {state['routine']}",
            )
        for what, writes, source in ovr:
            tag = f"{what}{': ' + source if source else ''}"
            for target, value in writes:
                _set(m, org, target, value, "override", tag)
        out.append(v)
    return out


def _copy(org: Origins) -> Origins:
    return Origins(list(org.labels), {k: list(v) for k, v in org.spaces.items()}, dict(org.regs))
