"""`rc64 profile`: run the workspace's program on rc64's timed machine under seeded input scripts
and save what each routine-to-be did as the workspace's profile (`.rc64/profile/`,
run-profile spec). No emulator is started and `facts.json` is not written: the finish pass
`run_profile` reads the profile when `rc64 analyze` next runs. A profile is kept in a cache per
program, ROM set, scripts, frames and machine source, so a second run reads it.
"""

from __future__ import annotations

import argparse
import shutil
import sys
from pathlib import Path
from typing import Any

from rc64.store.workspace import Workspace


def profile_dir(ws: Workspace) -> Path:
    return ws.dir / "profile"


def profile_workspace(
    ws: Workspace, scripts: list[str] | None = None, frames: int = 500
) -> tuple[Any, bool]:
    """Profile the workspace's program and save it under `.rc64/profile/`: (the profile, whether
    the cache answered). A SID tune runs `idle` only. `ValueError` (a `RecordError` among them)
    when the program cannot run; nothing is saved then."""
    from rc64.load import roms  # noqa: PLC0415
    from rc64.trace import profile, profile_store  # noqa: PLC0415

    scripts = list(scripts or profile.SCRIPTS)
    fmt = ws.program_format
    if fmt == "sid":
        scripts = ["idle"]  # (a tune reads no input)
    entries = ws.directives().get("entries") or []
    entry = int(entries[0].lstrip("$"), 16) if entries else None
    prof, hit = profile_store.profile(
        ws.program_path.read_bytes(), fmt, entry, roms.locate().images, ws.project()["sha256"],
        scripts, frames,
    )  # fmt: skip
    profile_store.save(prof, profile_dir(ws))
    return prof, hit


def cmd_profile(args: argparse.Namespace) -> int:
    from rc64.trace import profile  # noqa: PLC0415

    ws = Workspace.find(Path(args.workspace) if args.workspace else Path.cwd())
    out = profile_dir(ws)
    if args.drop:
        if out.exists():
            shutil.rmtree(out)
            print("dropped the profile; run `rc64 analyze` to retract its records")
        else:
            print("no profile")
        return 0
    scripts = list(dict.fromkeys(args.script or profile.SCRIPTS))
    bad = [s for s in scripts if s not in profile.SCRIPTS]
    if bad:
        print(f"rc64 profile: no script {', '.join(bad)} ({', '.join(profile.SCRIPTS)})",
              file=sys.stderr)  # fmt: skip
        return 2
    if args.frames < 1:
        print("rc64 profile: a run is at least one frame", file=sys.stderr)
        return 2
    try:
        prof, hit = profile_workspace(ws, scripts, args.frames)
    except ValueError as exc:
        print(f"rc64 profile: {exc} (nothing saved)", file=sys.stderr)
        return 1
    for r in prof.obj["runs"]:
        stop = r["stop"]
        why = "" if stop["reason"] == "frames" else f", stopped: {stop['reason']} at {stop['pc']}"
        print(
            f"{r['script']}: {r['ran']} of {r['frames']} frames{why}, {len(r['starts']):,} "
            f"starts, {len(r['pictures'])} pictures ({r['equal']} equal skipped)"
        )
    print(
        f"{'read from the cache' if hit else 'ran'}; saved {out.relative_to(ws.root)}; "
        "run `rc64 analyze` to use it"
    )
    return 0


def add(sub: argparse._SubParsersAction) -> None:  # type: ignore[type-arg]
    p = sub.add_parser(
        "profile",
        help="run the program on rc64's timed machine under input scripts and save a profile "
        "under .rc64/profile/ (what ran, when, what it drew; pictures)",
        description="Run the program on rc64's own timed machine (no emulator) once per input "
        "script: idle (no input), joystick (random port 2, a fixed seed), fire (fire held "
        "on port 2) and keys (the keys the program's own input code tests, read from its "
        "memory at frame 40, each pressed once in turn, 40 frames apart, then nothing, the run "
        "going on up to eight times the frames while new code runs; with none found SPACE, "
        "RETURN, F1, Y and fire in turn, one every 40 frames). The profile keeps per "
        "instruction start its count and frames, per transfer its count, per writing site "
        "the screen, colour RAM, bitmap, sprite and SID cells it wrote, and screen pictures. "
        "`rc64 analyze` maps it onto the routines (`run_profile`, `profile_run`, "
        "`run_picture` records, all inferred). A SID tune runs idle only.",
    )
    p.add_argument("workspace", nargs="?", help="the workspace (default: the current one)")
    p.add_argument(
        "--script",
        action="append",
        metavar="NAME",
        help="a script to run: idle, joystick, fire or keys (repeatable; default all four)",
    )
    p.add_argument("--frames", type=int, default=500, help="frames per script (default 500)")
    p.add_argument("--drop", action="store_true", help="delete the workspace's profile")
    p.set_defaults(func=cmd_profile)
