"""`rc64 ai look`: run the program and look at it.

    rc64 ai look WORKSPACE --script NAME --at 100,300 [--sprite 3] [--watch C000 | D000-D010]
                 [--force 0085=02@200] [--until 99B2] [--quick]
    rc64 ai look WORKSPACE --input FILE.json --at 400     an input script of your own
    rc64 ai look WORKSPACE --list                         the scripts there are, the looks made

Prints per moment what stopped it, which routines ran, what the watched cells held, the sprites
that are on, and the picture files to read. Addresses and values are hex, `$` left out or not. The
printed id (`look:...`) is what an answer cites. VICE runs behind the hidden display; no model
calls.
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path
from typing import Any

from rc64.store.workspace import Workspace, WorkspaceError

REPLAY_MISS = 11
FORCE = re.compile(r"^\$?([0-9A-Fa-f]{1,4})=\$?([0-9A-Fa-f]{1,2})(?:@(\d+))?$")


def _list(ws: Workspace, store: Any) -> int:
    from rc64.ai import docs_packet, look  # noqa: PLC0415

    print("\n".join(docs_packet.script_lines(ws)))
    print("## looks made")
    for lid, got in look.known(ws, store).items():
        frames = ", ".join(str(x["frame"]) for x in got["looks"] if x["asked"])
        forced = ", forced" if any(x["forced"] for x in got["looks"]) else ""
        print(f"{lid}: frames {frames}{forced}; {look.directory(ws, lid)}")
    return 0


def cmd_look(args: argparse.Namespace) -> int:
    from rc64.ai import answers, docs_packet, look, poke_tests  # noqa: PLC0415
    from rc64.semantics import tables  # noqa: PLC0415
    from rc64.trace import inputs  # noqa: PLC0415

    try:
        ws = Workspace.find(Path(args.workspace) if args.workspace else Path.cwd())
        store = answers.Store(answers.store_path(ws.root, args.store))
        if args.list:
            return _list(ws, store)
        at = [int(x) for x in ",".join(args.at or []).split(",") if x]
        sprites = list(range(8)) if "all" in (args.sprite or []) else [
            int(x) for x in args.sprite or []]  # fmt: skip
        if any(not 0 <= n < 8 for n in sprites):
            raise look.LookError("--sprite: 0 to 7, or all")
        if args.input:
            script = inputs.load(Path(args.input)).to_json()
        elif args.script in docs_packet.scripts(ws):
            script = poke_tests.script(ws, args.script, max(at, default=1))
        else:
            raise look.LookError(
                f"no script {args.script!r}: one of "
                f"{', '.join(sorted(docs_packet.scripts(ws)))}, or --input FILE"
            )
        force = []
        for f in args.force or []:
            m = FORCE.match(f)
            if m is None:
                raise look.LookError(f"--force {f}: CELL=VALUE@FRAME in hex, the frame decimal")
            force.append((int(m.group(3) or 0), m.group(1), m.group(2)))
        req = look.request(ws, script, at, args.watch, force, args.until,
                           look.QUICK if args.quick else look.PROOF, sprites)  # fmt: skip
        got, source = look.run(ws, store, req)
    except poke_tests.TestMiss as exc:
        print(f"rc64 ai look: {exc}", file=sys.stderr)
        return REPLAY_MISS
    except (WorkspaceError, look.LookError, inputs.ScriptError, answers.AnswerError, ValueError,
            OSError) as exc:  # fmt: skip
        print(f"rc64 ai look: {exc}", file=sys.stderr)
        return 2
    print("\n".join(look.lines(tables.load(ws), got, sprites)) + f"\n({source})")
    for p in look.pictures(ws, got, sprites):
        print(f"picture {p}")
    return 0


def add(s: argparse._SubParsersAction) -> None:  # type: ignore[type-arg]
    p = s.add_parser("look", help="run the program to a moment and look: picture, sprites, cells, "
                     "code (answer-questions)")  # fmt: skip
    p.add_argument("workspace", nargs="?")
    p.add_argument("--script", default="idle", help="a recorded input (see --list; default idle)")
    p.add_argument("--input", metavar="FILE", help="an input script of your own (JSON)")
    p.add_argument("--at", action="append", metavar="FRAMES", help="the frames to look at: 100,300")
    p.add_argument("--sprite", action="append", metavar="N", help="also a picture of this hardware "
                   "sprite (0 to 7, or all); repeatable")  # fmt: skip
    p.add_argument("--watch", action="append", metavar="CELL[-CELL]", help="what these cells hold, "
                   "change by change (chip registers too); repeatable")  # fmt: skip
    p.add_argument("--force", action="append", metavar="CELL=VALUE@FRAME", help="put a value in a "
                   "cell at a frame and go on; repeatable")  # fmt: skip
    p.add_argument("--until", metavar="ADDR", help="stop the last stretch when this address runs")
    p.add_argument("--quick", action="store_true", help="rc64's own machine: fast, to find the "
                   "moment; proves nothing")  # fmt: skip
    p.add_argument("--list", action="store_true", help="the input scripts and the looks made")
    p.add_argument("--store")
    p.set_defaults(func=cmd_look)
