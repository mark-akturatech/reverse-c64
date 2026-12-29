"""`rc64 trace`: run the workspace's program and save what it did as a trace file under
`.rc64/trace/` (one run, one file). It never writes `facts.json`: the trace passes read the
files when `rc64 analyze` next runs, and runs add up.

Two recorders, one file format. The `machine` recorder runs the program on rc64's own timed
machine; its traces are marked `simulated` and what is made of them is `inferred`. The `vice`
recorder drives the installed `x64sc` through its binary monitor; its traces are `observed`.
Only this command starts the emulator, and only when asked: `--backend vice`, `--play` (the
user plays, the run ends when the emulator's window is closed) or `--check` (what the
installed emulator can record).
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path
from typing import TYPE_CHECKING

from rc64.store.workspace import Workspace

if TYPE_CHECKING:
    from rc64.trace.inputs import Script
    from rc64.trace.tracefile import Trace

_NAME = re.compile(r"^[A-Za-z0-9_.-]+$")


def _ws(arg: str | None) -> Workspace:
    return Workspace.find(Path(arg) if arg else Path.cwd())


def _path(ws: Workspace, run: str) -> Path:
    from rc64.trace import tracefile  # noqa: PLC0415

    return ws.trace_dir / f"{run}{tracefile.SUFFIX}"


def _free_name(ws: Workspace, backend: str) -> str:
    n = 1
    while _path(ws, f"{backend}-{n}").exists():
        n += 1
    return f"{backend}-{n}"


def cmd_list(ws: Workspace) -> int:
    from rc64.trace import tracefile  # noqa: PLC0415

    paths = tracefile.files(ws.trace_dir)
    if not paths:
        print("no runs (record one with `rc64 trace`)")
        return 0
    sha = ws.project()["sha256"]
    print(f"{'run':<20} {'recorder':<9} {'frames':>11}  {'input':<18} {'stop':<12} date")
    for p in paths:
        name = tracefile.run_name(p)
        try:
            tr = tracefile.load(p)
        except tracefile.TraceError as exc:
            print(f"{name:<20} unreadable: {exc}")
            continue
        script = (tr.script or {}).get("source", "none") if tr.script else "none"
        other = "" if tr.input_sha256 == sha else "  (another input: skipped by analyze)"
        print(
            f"{name:<20} {tr.recorder:<9} {f'{tr.ran}/{tr.frames}':>11}  {script:<18} "
            f"{tr.stop.get('reason', '?'):<12} {tr.date}{other}"
        )
    return 0


def cmd_drop(ws: Workspace, run: str) -> int:
    p = _path(ws, run)
    if not _NAME.match(run) or not p.is_file():
        print(f"rc64 trace: no run called {run!r} (see `rc64 trace --list`)", file=sys.stderr)
        return 1
    p.unlink()
    print(f"dropped {run}; run `rc64 analyze` to retract what only it supported")
    return 0


def cmd_check() -> int:
    from rc64.trace.vice import capture, check  # noqa: PLC0415

    try:
        lines = check.check()
    except capture.CaptureError as exc:
        print(f"rc64 trace: {exc}", file=sys.stderr)
        return 1
    print("\n".join(lines))
    return 0


def _vice(
    ws: Workspace, args: argparse.Namespace, script: Script | None, entry: int | None
) -> Trace | None:
    """Record on the emulator; the trace, or None with the reason printed."""
    from rc64.trace.vice import capture  # noqa: PLC0415

    try:
        return capture.run(
            ws.program_path, ws.program_format, args.frames, script, entry, args.play
        )
    except capture.CaptureError as exc:
        print(f"rc64 trace: {exc} (nothing saved)", file=sys.stderr)
        return None


def cmd_trace(args: argparse.Namespace) -> int:
    if args.check:
        return cmd_check()
    ws = _ws(args.workspace)
    if args.list:
        return cmd_list(ws)
    if args.drop:
        return cmd_drop(ws, args.drop)
    from rc64.load import roms  # noqa: PLC0415
    from rc64.trace import inputs, recorder, tracefile  # noqa: PLC0415

    if args.input and args.random is not None:
        print("rc64 trace: --input and --random are alternatives", file=sys.stderr)
        return 2
    backend = args.backend or ("vice" if args.play else "machine")
    if args.play and backend != "vice":
        print("rc64 trace: --play needs the vice recorder", file=sys.stderr)
        return 2
    if args.play and (args.input or args.random is not None):
        print("rc64 trace: --play takes no script (the user plays)", file=sys.stderr)
        return 2
    name = args.name or _free_name(ws, backend)
    if not _NAME.match(name):
        print("rc64 trace: a run name is letters, digits and `_.-`", file=sys.stderr)
        return 2
    out = _path(ws, name)
    if out.exists():
        print(
            f"rc64 trace: a run called {name!r} exists (drop it or pick another --name)",
            file=sys.stderr,
        )
        return 2
    script = None
    try:
        if args.input:
            script = inputs.load(Path(args.input))
        elif args.random is not None:
            script = inputs.random_script(args.random, args.frames)
    except inputs.ScriptError as exc:
        print(f"rc64 trace: {exc}", file=sys.stderr)
        return 2
    proj = ws.project()
    entries = ws.directives().get("entries") or []
    entry = int(entries[0].lstrip("$"), 16) if entries else None
    if backend == "vice":
        got = _vice(ws, args, script, entry)
        if got is None:
            return 1
        tr = got
    else:
        rs = roms.locate()
        missing = [k for k in roms.KINDS if k not in rs.images]
        if missing:
            print(f"note: no {', '.join(missing)} ROM image: a run that enters one stops there")
        try:
            tr = recorder.record(
                ws.program_path.read_bytes(),
                ws.program_format,
                rs.images,
                args.frames,
                script,
                ws.input_path.name,
                entry=entry,
            )
        except recorder.RecordError as exc:
            print(f"rc64 trace: {exc} (nothing saved)", file=sys.stderr)
            return 1
    if proj.get("container"):
        tr.input_sha256 = proj["sha256"]  # the run is of the boot file; the input is the image
    tracefile.save(tr, out)
    ran = set().union(*(ph.exec for ph in tr.phases)) if tr.phases else set()
    stop = tr.stop["reason"]
    print(
        f"{name}: {tr.ran} of {tr.frames} frames, {tr.steps:,} steps on the {backend} recorder "
        f"({tr.evidence}), {len(ran):,} bytes executed in {len(tr.phases)} phase(s)"
    )
    if stop == "closed":
        print(f"the emulator was closed at {tr.stop['pc']}")
    elif stop != "frames":
        print(f"stopped early: {stop} at {tr.stop['pc']}: {tr.stop.get('detail', '')}")
    if stop in ("frames", "closed") and tr.stop.get("detail"):
        print(f"note: {tr.stop['detail']}")
    print(f"saved {out.relative_to(ws.root)}; run `rc64 analyze` to use it")
    return 0


def add(sub: argparse._SubParsersAction) -> None:  # type: ignore[type-arg]
    p = sub.add_parser(
        "trace",
        help="run the workspace's program on a recorder and save what it did under .rc64/trace/",
        description="Run the program and save a trace file; `rc64 analyze` then turns every "
        "saved run into records. The machine recorder is rc64's own timed machine (no "
        "emulator): its runs are simulated and what is made of them is inferred. The vice "
        "recorder starts x64sc and reads its CPU history through the binary monitor: its runs "
        "are observed.",
    )
    p.add_argument("workspace", nargs="?", help="the workspace (default: the current one)")
    p.add_argument(
        "--backend",
        choices=["machine", "vice"],
        help="the recorder: machine (rc64's timed machine, simulated; the default) or vice "
        "(x64sc through its binary monitor, observed)",
    )
    p.add_argument("--frames", type=int, default=300, help="frames to run (default 300)")
    p.add_argument("--input", metavar="FILE", help="an input script: joystick, keys and phases")
    p.add_argument(
        "--random", type=int, metavar="SEED", help="random fire and directions on port 2"
    )
    p.add_argument(
        "--play",
        action="store_true",
        help="vice only: play the program yourself; the run ends when you close the emulator",
    )
    p.add_argument("--name", help="the run's name (default: <backend>-<n>)")
    p.add_argument("--list", action="store_true", help="list the saved runs")
    p.add_argument("--drop", metavar="RUN", help="delete a saved run")
    p.add_argument(
        "--check",
        action="store_true",
        help="start x64sc with no program and report what it can record: its version, the "
        "CPU history size it accepts, whether memmap is compiled in",
    )
    p.set_defaults(func=cmd_trace)
