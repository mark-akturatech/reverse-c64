"""The program file of a release that runs when it is opened.

`plan` says how: `plain` (the exact PRG loads at `$0801`, starts with a BASIC `SYS` line and ends
below `$D000`, so `LOAD` and `RUN` work), `packed` (`run.asm` packs what `main.asm` gives behind a
small loader, all in KickAssembler's own script; for a program taken from a running machine it
also sets what the program needs, `start_state`) or `cartridge`. `write` puts the files into the
release directory; `check_packed` runs a packed PRG on the concrete core as `LOAD` and `RUN` would
and lists what differs from the program.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from rc64 import toolchain
from rc64.analyze.util import parse_hex
from rc64.cpu.core import Core
from rc64.publish import start_state
from rc64.trace import unpack

LOAD = 0x0801
IO = 0xD000
MEM = 0x10000
START = 0x080E  # (the code behind `BasicUpstart2`'s line)
SYS_REGISTERS = 0x030C  # A, X, Y, P as SYS takes them
STACK_USED = 0x01C0  # BASIC's SYS leaves the stack above this
# where the unpacker can run: (first, end, why), the first one the program leaves free
HOMES = (
    (0x033C, 0x03FC, ": the tape buffer"),
    (0x0100, 0x01B0, ": the free end of the stack page"),
    (0x0400, 0x04C0, ": the first lines of the screen"),
    (0xCF00, 0xD000, ": RAM the program does not use"),
)
TEMPLATE = Path(__file__).with_name("run.asm.in")


class RunnableError(RuntimeError):
    """No PRG can be made that runs when it is opened."""


@dataclass
class Plan:
    kind: str  # plain, packed, restore, cartridge
    entry: int
    load: int
    end: int  # exclusive
    why: str  # why the exact file does not run by itself ("" when it does)
    state: dict[str, Any] | None = None  # a snapshot's: what the program needs at its start

    @property
    def two(self) -> bool:
        """Two program files: the exact one and the one that is opened."""
        return self.kind == "packed"


def _sys(prg: bytes) -> int | None:
    try:
        return unpack.sys_address(prg)
    except unpack.UnpackError:
        return None


def plan(fmt: str, data: bytes, state: dict[str, Any] | None = None) -> Plan:
    """How the program is started. `data`: the program file; `state`: for one taken from a running
    machine, `entry`, `first` and `last` of its bytes and what it needs (`rc64.clean`)."""
    if fmt in ("crt", "cartrom"):
        return Plan("cartridge", 0, 0x8000, 0xA000, "")
    if fmt == "vsf":
        if state is None:
            raise RunnableError("nobody has looked what the program needs when it starts")
        return Plan("packed", state["entry"], state["first"], state["last"],
                    "It was taken from the memory of a running machine, so nothing in it sets the "
                    "machine up.", state["start"])  # fmt: skip
    if len(data) < 3:
        raise RunnableError("the program file holds no bytes")
    load = data[0] | data[1] << 8
    end = load + len(data) - 2
    entry = _sys(data)
    if entry is None:
        return Plan("packed", load, load, end, "It has no BASIC line to start it with RUN.")
    if end > IO:
        why = (f"It reaches ${end - 1:04X}, and LOAD would write what lies from $D000 on into "
               "the chips.")  # fmt: skip
        return Plan("packed", entry, load, end, why)
    return Plan("plain", entry, load, end, "")


def home(p: Plan) -> tuple[int, int, str]:
    held = {parse_hex(a) for a in (p.state or {}).get("cells", {})}
    for lo, hi, why in HOMES:
        if (p.end <= lo or p.load >= hi) and not any(lo <= a < hi for a in held):
            return lo, hi, why
    raise RunnableError(
        f"the program covers ${p.load:04X}-${p.end - 1:04X} and leaves no place for an unpacker"
    )


def source(p: Plan, title: str, exact: str, runs: str, entry: str,
           named: dict[int, str] | None = None) -> str:  # fmt: skip
    """`run.asm` for a packed program. `entry`: the label it starts at; `named`: the names the
    source has for places outside itself."""
    lo, _hi, why = home(p)
    text = TEMPLATE.read_text(encoding="utf-8")
    first = start_state.before(p.state, named or {}) if p.state else []
    more = 0x200 + (3 * len(first) + 0xFF & ~0xFF if first else 0)
    how = "sets up the machine as the program found it, " if first else ""
    for k, v in {
        "TITLE": title, "WHY": p.why, "EXACT": exact, "RUNS": runs,
        "ENTRY": entry if entry.startswith("$") else f"@{entry}",
        "HOW": how, "END": "and jumps into it" if p.state else
        f"and starts the program as SYS {p.entry} would",
        "HOME": f"{lo:04X}", "HOMEWHY": why, "LOADER": f"${more:x}",
        "FIRST": f"${p.load:04x}" if p.state else "FILE",
        "LAST": f"${p.end:04x}" if p.state and p.end < MEM else
        "(FILE + program.getSize() - 2)",
        "STATE": "".join(f"{ln}\n" for ln in first),
        "DONE": "".join(f"{ln}\n" for ln in start_state.last(p.state)),
    }.items():  # fmt: skip
        text = text.replace(f"%{k}%", v)
    return _wrapped(text)


def _wrapped(text: str) -> str:
    """The template's comments wrapped at the source's width once the values are in."""
    from rc64.render import prose  # noqa: PLC0415

    out = []
    for ln in text.split("\n"):
        out += prose.wrap(ln[3:]) if ln.startswith("// ") and len(ln) > 120 else [ln]
    return "\n".join(out)


def assemble(root: Path, name: str, workdir: Path) -> bytes:
    """`root/<name>` assembled in a copy of the directory; its PRG."""
    r = toolchain.assemble(root / name, workdir, skip=("docs", "resources"))
    if not r.ok or r.prg is None:
        raise RunnableError(f"KickAssembler refused {name}: " + "; ".join(r.errors))
    if r.warnings:
        raise RunnableError(f"KickAssembler warns about {name}: " + "; ".join(r.warnings[:3]))
    return r.prg.read_bytes()


def packed(root: Path, program: bytes, workdir: Path) -> bytes:
    """What `run.asm` gives once `main.asm` was built; the program file does not stay."""
    built = root / "main.prg"
    built.write_bytes(program)
    try:
        return assemble(root, "run.asm", workdir)
    finally:
        built.unlink()


def execute(prg: bytes, entry: int, garbage: int = 0xA5, max_steps: int = 20_000_000) -> Core:
    """Run a packed PRG as `LOAD` and `RUN` would until it reaches the program's entry with the
    ROMs back. The core has flat RAM: with `$01` = `$34` that is what the machine has too."""
    load = prg[0] | prg[1] << 8
    mem = bytearray([garbage]) * MEM
    mem[load : load + len(prg) - 2] = prg[2:]
    mem[0], mem[1] = 0x2F, 0x37
    mem[SYS_REGISTERS : SYS_REGISTERS + 4] = bytes((0x11, 0x22, 0x33, 0x00))
    core = Core(mem[:MEM])
    core.pc, core.sp = _sys(prg) or START, 0xF6
    state = {"out": False}

    def done(c: Core) -> bool:
        if c.mem[1] == 0x34:
            state["out"] = True
        return state["out"] and c.mem[1] != 0x34 and c.pc == entry

    if not core.run_until(done, max_steps):
        raise RunnableError(f"the packed program does not start: PC ${core.pc:04X} after "
                            f"{core.steps:,} instructions")  # fmt: skip
    return core


def check_packed(prg: bytes, exact: bytes, p: Plan) -> list[str]:
    """What differs from the program once the loader has run (empty: nothing)."""
    out = []
    for garbage in (0xA5, 0x5A):
        core = execute(prg, p.entry, garbage)
        got = bytes(core.mem[p.load : p.end])
        base = p.load - (exact[0] | exact[1] << 8) + 2
        want = exact[base : base + p.end - p.load]
        bad = [p.load + i for i, (a, b) in enumerate(zip(got, want, strict=True)) if a != b]
        if bad:
            out.append(f"{len(bad)} bytes of the program differ, first at ${bad[0]:04X}")
        if p.state is None and core.sp != 0xF6:
            out.append(f"the stack pointer is ${core.sp:02X}, not $F6")
        if p.state is None and (core.a, core.x, core.y) != (0x11, 0x22, 0x33):
            out.append("the registers are not the ones SYS gives")
        if out:
            break
    return out
