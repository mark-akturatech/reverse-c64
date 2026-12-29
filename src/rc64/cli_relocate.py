"""`rc64 relocate`: find the addresses the source must write as labels, and prove the source can
be put elsewhere (relocate change)."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from rc64.store.workspace import Workspace
from rc64.trace.inputs import Script

SCRIPTS = ("idle", "joystick", "fire", "keys")


def _scripts(names: list[str] | None, frames: int) -> list[tuple[str, Script]]:
    from rc64.trace import inputs, profile  # noqa: PLC0415

    out: list[tuple[str, Script]] = []
    for n in names or SCRIPTS:
        if n.endswith(".json"):
            out.append((Path(n).stem, inputs.load(Path(n))))
        else:
            out.append((n, profile.script(n, frames)))
    return out


def cmd_find(args: argparse.Namespace) -> int:
    from rc64.load import formats, roms  # noqa: PLC0415
    from rc64.relocate import evidence  # noqa: PLC0415

    ws = Workspace.find(Path(args.workspace) if args.workspace else Path.cwd())
    img = formats.load(ws.input_path, boot=ws.boot)
    got = evidence.run(
        ws.input_path.read_bytes(),
        ws.program_format,
        roms.locate().images,
        _scripts(args.script, args.frames),
        args.frames,
        lambda a: a >= 0x200 and img.loaded(a),
        img.read,
        lambda s: print(s, file=sys.stderr),
    )
    evidence.save(ws.dir / evidence.NAME, got, ws.project()["sha256"])
    print(f"{len(got['pairs'])} addresses from bytes of the image, "
          f"{len(got['ends'])} ends compared, "
          f"{len(got['unresolved'])} uses unresolved: .rc64/{evidence.NAME}; "
          "run `rc64 analyze`")  # fmt: skip
    return 0


def cmd_prove(args: argparse.Namespace) -> int:
    from rc64.relocate import move, prove  # noqa: PLC0415
    from rc64.trace.compare import CompareError  # noqa: PLC0415

    ws = Workspace.find(Path(args.workspace) if args.workspace else Path.cwd())
    why = ws.facts_stale()
    if why:
        print(f"rc64: {why}", file=sys.stderr)
        return 2
    try:
        by = tuple(int(n.lstrip("$"), 16) if n.startswith("$") else int(n) for n in args.by or [])
        got = prove.prove(
            ws,
            _scripts(args.script, args.frames),
            args.frames,
            by or prove.DISTANCES,
            args.vice,
            lambda s: print(s, file=sys.stderr),
        )
    except (ValueError, prove.ProofError, move.MoveError, CompareError) as exc:
        print(f"rc64 relocate prove: {exc}", file=sys.stderr)
        return 2
    print("\n".join(prove.report(got)))
    print(f"{prove.verdict(got)}: build/{prove.NAME}")
    return {True: 0, False: 1, None: 2}[got["ok"]]


def add(sub: argparse._SubParsersAction) -> None:  # type: ignore[type-arg]
    p = sub.add_parser("relocate", help="find the program's addresses; prove the source can move")
    s = p.add_subparsers(dest="what", required=True)
    f = s.add_parser("find", help="run the program and note which image bytes its addresses are "
                     "made of (no emulator); `rc64 analyze` reads the result")  # fmt: skip
    f.add_argument("workspace", nargs="?")
    f.add_argument("--script", action="append", metavar="NAME",
                   help="idle, joystick, fire, keys or a script file (repeatable; default all "
                   "four)")  # fmt: skip
    f.add_argument("--frames", type=int, default=1500, help="frames per script (default 1500)")
    f.set_defaults(func=cmd_find)
    q = s.add_parser("prove", help="assemble the source with its pieces elsewhere and run it in "
                     "step with the original; says what moved, what did not and why")  # fmt: skip
    q.add_argument("workspace", nargs="?")
    q.add_argument("--script", action="append", metavar="NAME", help="as for find")
    q.add_argument("--frames", type=int, default=1500, help="frames per script (default 1500)")
    q.add_argument("--by", action="append", metavar="N",
                   help="how far, in bytes ($XX or decimal, repeatable; default $100, whole "
                   "pages, and $25, which breaks them)")  # fmt: skip
    q.add_argument("--vice", action="store_true",
                   help="also run both on VICE, on a hidden display")  # fmt: skip
    q.set_defaults(func=cmd_prove)
