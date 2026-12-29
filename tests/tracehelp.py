"""Hand-made and recorded trace files beside a test program's workspace.

`hand_trace` builds a trace that says the instructions at the given labels executed (their
lengths are decoded from the program), as a VICE run (`observed`) or a machine run
(`simulated`) would; `with_traces` analyses a copy of the workspace with the trace files in
place; `with_profile` does the same with a profile (`rc64 profile`). No emulator is involved.
"""

from __future__ import annotations

import atexit
import hashlib
import shutil
import tempfile
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Any

from programs import Ran, rerun
from rc64.cpu.decode import decode
from rc64.trace import inputs, recorder, tracefile
from rc64.trace.tracefile import Phase, Trace, Values


def addr(base: Ran, label: str | int) -> int:
    """`label`, `label+N` or an address."""
    if isinstance(label, int):
        return label
    name, _, off = label.partition("+")
    return base.sym(name) + int(off or "0", 0)


def empty_trace(base: Ran, rec: str) -> Trace:
    tr = Trace(rec, hashlib.sha256(base.prg).hexdigest(), f"{base.name}.prg", 1, 1, 10)
    tr.stop = {"reason": "frames"}
    tr.phases = [Phase("run")]
    return tr


def hand_trace(
    base: Ran,
    rec: str,
    labels: Iterable[str | int],
    values: dict[str, dict[str, list[int]]] | None = None,
) -> Trace:
    """A trace in which the instructions at `labels` executed; `values` gives, per label, the
    register values seen there (`a`, `x`, `y`, `sp`, `port`)."""
    load = base.prg[0] | base.prg[1] << 8
    body = base.prg[2:]
    tr = empty_trace(base, rec)
    ph = tr.phases[0]
    for label in labels:
        a = addr(base, label)
        n = decode(lambda x: body[x - load], a).length
        ph.starts.add(a)
        ph.exec.update(range(a, a + n))
        ph.values[a] = {"port": Values([0x37])}
    for label, regs in (values or {}).items():
        ph.values[addr(base, label)] = {r: Values(v) for r, v in regs.items()}
    return tr


def machine_trace(base: Ran, frames: int, events: list[dict[str, object]] | None = None,
                  rom: dict[str, bytes] | None = None) -> Trace:  # fmt: skip
    """What the machine recorder sees of the program (a simulated run)."""
    sc = inputs.from_json({"events": events}) if events else None
    return recorder.record(base.prg, "prg", rom or {}, frames, sc, f"{base.name}.prg", "d")


def save_traces(base: Ran, traces: dict[str, Trace]) -> Path:
    """A copy of the workspace (under the returned root, as `ws`) with the trace files."""
    tmp = Path(tempfile.mkdtemp(prefix="rc64-tr-"))
    atexit.register(shutil.rmtree, tmp, True)
    shutil.copytree(base.ws.root, tmp / "ws")
    for name, tr in traces.items():
        tracefile.save(tr, tmp / "ws" / ".rc64" / "trace" / f"{name}{tracefile.SUFFIX}")
    return tmp


def with_traces(base: Ran, traces: dict[str, Trace], use_cache: bool = False) -> Ran:
    return rerun(base, root=save_traces(base, traces), use_cache=use_cache)


def with_profile(
    base: Ran,
    frames: int,
    scripts: tuple[str, ...] = ("idle", "joystick", "fire"),
    edit: Callable[[dict[str, Any]], None] | None = None,
    sha: str | None = None,
) -> Ran:
    """`base` analysed again with a profile (`rc64.trace.profile_store`, no ROM image) of the
    scripts; `edit` may change the profile first, `sha` names another input."""
    from rc64.trace import profile_store  # noqa: PLC0415

    prof, _hit = profile_store.profile(
        base.prg, "prg", None, {}, sha or base.ws.project()["sha256"], list(scripts), frames
    )
    if edit is not None:
        edit(prof.obj)
    tmp = Path(tempfile.mkdtemp(prefix=f"rc64-prof-{base.name}-"))
    atexit.register(shutil.rmtree, tmp, True)
    shutil.copytree(base.ws.root, tmp / "ws")
    profile_store.save(prof, tmp / "ws" / ".rc64" / "profile")
    return rerun(base, root=tmp)
