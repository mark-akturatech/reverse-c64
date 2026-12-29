"""What a sound run plays: a `Tune` and the 6502 stubs that play it.

A `Tune` is byte segments at their addresses, the steps that start the sound (`init`), the steps
made once a frame (`play`), the `$01` value they run with and the frames to run. A step is a call
with its A, X and Y, or a store of a value into a cell (`Set`: what one of the program's own
stores, cited in the answer, puts there). A call returns by `RTS`, by `RTI` (an interrupt handler:
the stub pushes the return address and the flags) or as the KERNAL's `$0314` handlers do (`irq`:
A, X and Y pushed as well).

The export run of song N is the `.sid`'s data with one init call (A = N - 1) and its play address;
the reference run is the program's own image with a track's `setup`, `start` and `play` steps.
Both machines (rc64's, `machine.py`, and VICE, `vice.py`) run the same stub bytes.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from rc64.load import sid


class SoundError(ValueError):
    pass


RETURNS = ("rts", "rti", "irq")


@dataclass(frozen=True)
class Call:
    addr: int
    a: int = 0
    x: int = 0
    y: int = 0
    returns: str = "rts"


@dataclass(frozen=True)
class Set:
    addr: int
    value: int


Step = Call | Set


@dataclass
class Tune:
    segments: list[tuple[int, bytes]]
    init: list[Step]
    play: list[Step]
    frames: int
    port: int | None = None  # None: as the machine has it after the boot
    name: str = ""
    harness: int | None = None  # a free address for the driver (None: the first of HARNESS_AT)


def steps_code(steps: list[Step], at: int) -> bytes:
    """The steps as 6502 code at `at`."""
    out = b""
    for s in steps:
        if isinstance(s, Set):
            out += bytes([0xA9, s.value, 0x8D, s.addr & 0xFF, s.addr >> 8])
            continue
        if s.returns != "rts":  # push the address after this step and the flags, then jump
            tail = 7 + (6 if s.returns == "irq" else 0) + 9
            back = at + len(out) + tail
            out += bytes([0xA9, back >> 8, 0x48, 0xA9, back & 0xFF, 0x48, 0x08])
            if s.returns == "irq":  # (the KERNAL's entry: A, X and Y above the flags)
                out += bytes([0x48, 0x8A, 0x48, 0x98, 0x48, 0xEA])
        out += bytes([0xA9, s.a, 0xA2, s.x, 0xA0, s.y])
        out += bytes([0x20 if s.returns == "rts" else 0x4C, s.addr & 0xFF, s.addr >> 8])
    return out


HARNESS_AT = (0x0334, 0xC000, 0xCF00, 0x02A7, 0x9F00, 0x7F00)
DRIVER_EXTRA = 48  # bytes of the VICE driver beside the steps


def harness_size(tune: Tune) -> int:
    return len(steps_code(tune.init, 0)) + len(steps_code(tune.play, 0)) + DRIVER_EXTRA


def harness_of(tune: Tune) -> int:
    """Where the driver goes: the tune's own choice, else the first candidate no segment uses.
    It must be RAM the CPU sees with the boot's banking (below `$A000` or `$C000-$CFFF`)."""
    size = harness_size(tune)
    if tune.harness is not None:
        at = tune.harness
        if not (at + size <= 0xA000 or 0xC000 <= at <= 0xD000 - size):
            raise SoundError(
                f"harness ${at:04X}: {size} bytes must lie below $A000 or in $C000-$CFFF"
            )
        return at
    used = bytearray(0x10000)
    for a, b in tune.segments:
        used[a : a + len(b)] = b"\x01" * len(b)
    for at in HARNESS_AT:
        if not any(used[at : at + size]):
            return at
    raise SoundError("the image leaves no free place for the driver: name a harness address")


def psid_port(load: int, size: int) -> int | None:
    """The `$01` a PSID's calls run with: ROMs out where the data lies under them."""
    end = load + size
    if load < 0xC000 and end > 0xA000 or end > 0xE000:
        return 0x35
    return None


def _num(v: Any, what: str) -> int:
    if isinstance(v, bool):
        raise SoundError(f"{what}: {v!r} is not a number")
    if isinstance(v, int):
        return v
    if isinstance(v, str):
        t = v.strip()
        try:
            return int(t[1:], 16) if t.startswith("$") else int(t, 0)
        except ValueError:
            pass
    raise SoundError(f"{what}: {v!r} is not a number or $hex")


def step_of(d: Any, what: str) -> Step:
    """A step of a recipe: a call, or `set` (a cell and the value the cited store gives it)."""
    if isinstance(d, dict) and "set" in d:
        at, v = _num(d["set"], what), _num(d.get("value"), f"{what}.value")
        if not 2 <= at <= 0xFFFF or not 0 <= v <= 0xFF:
            raise SoundError(f"{what}: cell or value out of range")
        return Set(at, v)
    if not isinstance(d, dict) or "call" not in d:
        raise SoundError(f"{what}: a step is a call {{call, a, x, y, returns}} or "
                         "{set, value, site}")  # fmt: skip
    addr = _num(d["call"], what)
    regs = [_num(d.get(r, 0), f"{what}.{r}") for r in ("a", "x", "y")]
    if not 0 <= addr <= 0xFFFF or any(not 0 <= v <= 0xFF for v in regs):
        raise SoundError(f"{what}: address or register out of range")
    if d.get("returns", "rts") not in RETURNS:
        raise SoundError(f"{what}: returns is one of {', '.join(RETURNS)}")
    return Call(addr, regs[0], regs[1], regs[2], str(d.get("returns", "rts")))


def export_tune(data: bytes, song: int, frames: int) -> Tune:
    """Song `song` (from 1) of a PSID file as a run."""
    try:
        tune, load, body = sid.parse(data)
    except sid.SidError as exc:
        raise SoundError(str(exc)) from exc
    play = int(tune["play"])
    if not play:
        raise SoundError("the file has no play address (an RSID installs its own interrupt)")
    return Tune([(load, body)], [Call(int(tune["init"]), song - 1)], [Call(play)], frames,
                psid_port(load, len(body)), f"song {song}")  # fmt: skip


def segments_of(data: bytes, mask: bytes) -> list[tuple[int, bytes]]:
    """The loaded runs of a 64 KB image, but the CPU port at `$00-$01`."""
    out: list[tuple[int, bytes]] = []
    a = 2
    while a < 0x10000:
        if not mask[a]:
            a += 1
            continue
        b = a
        while b < 0x10000 and mask[b]:
            b += 1
        out.append((a, bytes(data[a:b])))
        a = b
    return out


def reference_tune(data: bytes, mask: bytes, ref: dict[str, Any], frames: int, name: str) -> Tune:
    """A track's reference recipe on the program's own image."""
    if not isinstance(ref, dict):
        raise SoundError(f"{name}: the reference is an object")
    steps = [step_of(c, f"{name}.{k}[{i}]") for k in ("setup", "start")
             for i, c in enumerate(ref.get(k) or [])]  # fmt: skip
    play = [step_of(c, f"{name}.play[{i}]") for i, c in enumerate(ref.get("play") or [])]
    if not any(isinstance(c, Call) for c in play):
        raise SoundError(f"{name}: the reference has no play call")
    port = _num(ref["port"], f"{name}.port") if ref.get("port") is not None else None
    at = _num(ref["harness"], f"{name}.harness") if ref.get("harness") is not None else None
    return Tune(segments_of(data, mask), steps, play, frames, port, name, at)
