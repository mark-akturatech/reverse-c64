"""The stretch of a path only a real drive can run: the disk booted in
VICE through the boot run (`rc64.trace.vice.boot_run`, on the hidden display), with the answers
given so far played at its settles. What comes back is the machine at the end of the last
loading, kept beside the path so that the search does not boot the disk again.
"""

from __future__ import annotations

import hashlib
import json
import tempfile
import time
from pathlib import Path
from typing import Any

from rc64.load import vsf
from rc64.trace import inputs

EVERY = 2  # frames between the boot run's checks: how close to the last transfer the machine is


def script(answer: dict[str, Any]) -> inputs.Script:
    """An answer's input, frames counted from its settle; a `wait` is an event with nothing held."""
    from rc64.start.path import WAIT, events_of  # noqa: PLC0415

    if answer["do"] == "press":
        return inputs.Script(events_of(answer, 0), "program-start")
    n = int(answer.get("frames") or WAIT)
    return inputs.Script([inputs.Event(n, keys=())], "program-start")


def leg(disk: bytes, answers: list[dict[str, Any]], out: Path) -> dict[str, Any]:
    """`{machine, frame, settle_frame, why}`: the snapshot, or None with the reason in `why`."""
    given = [[a["do"], a.get("keys"), a.get("frames")] for a in answers]
    key = hashlib.sha256(json.dumps([1, EVERY, given]).encode() + disk).hexdigest()
    snap, note = out / f"vice-{len(answers)}.vsf", out / f"vice-{len(answers)}.json"
    try:
        kept = json.loads(note.read_text())
        if kept.pop("key") == key:
            return {**kept, "machine": snap.read_bytes()}
    except (OSError, ValueError, KeyError):
        pass
    got = _boot(disk, [script(a) for a in answers])
    if got["machine"] is not None:
        out.mkdir(parents=True, exist_ok=True)
        snap.write_bytes(got["machine"])
        body = {k: v for k, v in got.items() if k != "machine"}
        note.write_text(json.dumps({**body, "key": key}, indent=1) + "\n")
    return got


def _boot(disk: bytes, answers: list[inputs.Script]) -> dict[str, Any]:
    from rc64.load import formats  # noqa: PLC0415
    from rc64.trace.vice import boot_run, capture, display  # noqa: PLC0415

    def none(why: str) -> dict[str, Any]:
        return {"machine": None, "frame": None, "settle_frame": None, "why": why}

    if display.missing():
        return none(display.why_missing(display.missing()))
    with tempfile.TemporaryDirectory(prefix="rc64-start-") as tmp:
        p = Path(tmp) / f"disk.{formats.container(disk).format}"
        p.write_bytes(disk)
        try:
            got = boot_run.boot(p, boot_run.Settings(every=EVERY), answers)
        except (boot_run.BootError, display.DisplayError, capture.CaptureError) as exc:
            return none(str(exc))
    if not got.kept or got.loaded is None:
        return none(f"the boot run ended with no machine ({got.reason}: {got.detail})")
    return {"machine": vsf.released(got.loaded), "frame": got.loaded_frame,
            "settle_frame": got.settle_frame,
            "why": "the disk's own loader needs a real drive: booted in VICE"}  # fmt: skip


def pictures(snapshot: bytes, frames: list[int], wall: float = 120.0) -> tuple[list[bytes], str]:
    """VICE's screen at each of `frames` (rising) of a machine run on with no input, or none and
    why. The size and place are those of `rc64.start.lines`."""
    from rc64.load import vsf as snapshots  # noqa: PLC0415
    from rc64.probe.vice_backend import _picture  # noqa: PLC0415
    from rc64.trace.vice import boot_run, capture, display  # noqa: PLC0415
    from rc64.trace.vice.monitor import MonitorError  # noqa: PLC0415

    if not frames:
        return [], "no frame ran"
    if display.missing():
        return [], display.why_missing(display.missing())
    out: list[bytes] = []
    with tempfile.TemporaryDirectory(prefix="rc64-idle-") as tmp:
        src = Path(tmp) / "in.vsf"
        try:
            src.write_bytes(snapshots.released(snapshots.without(snapshot, snapshots.ORIGIN)))
            with display.Display(wall) as d:
                d.start()
                port = capture.free_port()
                mon = d.start_vice(capture.command_line(capture.find(), port), port)
                mon.undump(str(src))
                _colours(mon)
                run = boot_run._Run(mon, Path(tmp), boot_run.Settings(wall=wall), capture.CYCLES,
                                    time.monotonic)  # fmt: skip
                for f in frames:
                    end = run.advance_to(f * capture.CYCLES)
                    if end is not None:
                        return [], f"VICE stopped before frame {f}: {end}"
                    out.append(_picture(mon))
        except (MonitorError, display.DisplayError, capture.CaptureError,
                boot_run.BootError) as exc:  # fmt: skip
            return [], f"VICE failed: {exc}"
    return out, ""


def _colours(mon: Any) -> None:
    """VICE 3.10 draws with its power-on colours after an undump, though the registers read right.
    Writing them again sets what it draws with, one register an instruction: it takes one colour
    write a cycle, and the clock stands while the monitor writes. Each value is read just before:
    the program may have set the register in the instructions between."""
    io = mon.banks_available()["io"]
    for r in range(0x20, 0x2F):
        at = 0xD000 + r
        mon.memory_set(at, mon.memory_get(at, at, io), io, as_cpu=True)
        mon.advance(1)
