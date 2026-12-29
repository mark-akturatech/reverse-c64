"""`rc64 probe`: sessions that start the program from any machine state and step it.

    rc64 probe start [WORKSPACE] --state FILE [--backend B] [--name N] [--each CELL ...]
    rc64 probe step SESSION [--frames N] [--input FILE | --hold KEY ... --joy PORT:DIRS ...]
                    [--watch NAME=$A[-$B] ...] [--until COND ...] [--exact NAME ...]
                    [--max-steps N] [--time-limit S] [--json]
    rc64 probe checkpoint SESSION NAME
    rc64 probe branch CHECKPOINT [--backend B] [--name N]
    rc64 probe list | show SESSION | drop SESSION
    rc64 probe --check

Sessions live under `.rc64/probes/`; no probe command writes the stores. `sandbox` and
`machine` are rc64's own machines (results `inferred`); `vice` is VICE on a virtual display
(Xvfb and xdotool; results `observed`). Where a backend cannot run, `step` saves the step as a
request under the session and says where. `rc64 analyze` turns the step results into
`probe_result` records.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from rc64.store.workspace import Workspace


def _ws(args: argparse.Namespace) -> Workspace:
    where = getattr(args, "workspace", None) or getattr(args, "where", None)
    return Workspace.find(Path(where) if where else Path.cwd())


def _fail(exc: Exception) -> int:
    print(f"rc64 probe: {exc}", file=sys.stderr)
    return 1


def _errors() -> tuple[type[Exception], ...]:
    from rc64.probe import session, state  # noqa: PLC0415

    return session.ProbeError, state.StateError


def cmd_probe(args: argparse.Namespace) -> int:
    if args.check:
        return cmd_check()
    if not getattr(args, "probe_func", None):
        args.probe_parser.print_help()
        return 0
    try:
        return int(args.probe_func(args))
    except _errors() as exc:
        return _fail(exc)


def cmd_check() -> int:
    from rc64.probe import backends  # noqa: PLC0415

    for name, ok, why in backends.status():
        print(f"{name:<8} {'yes' if ok else 'no':<4} {why}")
    return 0


def cmd_start(args: argparse.Namespace) -> int:
    from rc64.probe import session  # noqa: PLC0415

    ws = _ws(args)
    s = session.start(ws, Path(args.state), args.backend, args.name, args.each)
    print(s.name)
    for v in s.variants():
        if v["label"]:
            print(f"  variant {v['label']}")
    return 0


def cmd_step(args: argparse.Namespace) -> int:
    from rc64.probe import backends, session  # noqa: PLC0415

    ws = _ws(args)
    s = session.get(ws, args.session)
    script = None
    if args.input:
        try:
            script = json.loads(Path(args.input).read_text())
        except (OSError, ValueError) as exc:
            print(f"rc64 probe step: {args.input}: {exc}", file=sys.stderr)
            return 2
    if args.hold or args.joy:
        if script is not None:
            print("rc64 probe step: give --input or --hold/--joy, not both", file=sys.stderr)
            return 2
        try:
            script = held_script(args.hold or [], args.joy or [])
        except ValueError as exc:
            print(f"rc64 probe step: {exc}", file=sys.stderr)
            return 2
    options: dict[str, Any] = {}
    if args.watch:
        options["watch"] = list(args.watch)
    if args.until:
        options["until"] = list(args.until)
    if args.exact:
        options["exact"] = list(args.exact)
    req = backends.StepRequest(args.frames, script, args.max_steps, args.time_limit, options)
    res = session.step(s, req)
    if args.json:
        print(json.dumps(res, indent=1, sort_keys=True))
        return 0
    from rc64.probe import watch  # noqa: PLC0415

    print(f"step {res['step']} of {s.name} on {res['backend']} ({res['authority']})")
    for v in res["variants"]:
        print("\n".join(watch.text(res, v)))
    return 0


def held_script(hold: list[str], joy: list[str]) -> dict[str, Any]:
    """One constant input for the whole step: `--hold KEY` and `--joy PORT:DIR+DIR`."""
    from rc64.trace import inputs  # noqa: PLC0415

    event: dict[str, Any] = {"frame": 0}
    bad = [k for k in hold if k not in inputs.KEYS]
    if bad:
        raise ValueError(f"--hold: unknown key {', '.join(bad)}")
    if hold:
        event["keys"] = list(hold)
    for j in joy:
        port, _, dirs = j.partition(":")
        names = [d for d in dirs.split("+") if d]
        if port not in ("1", "2") or any(d not in inputs.DIRECTIONS for d in names):
            raise ValueError(
                f"--joy {j!r}: PORT:DIRS, port 1 or 2, directions up, down, left, right, fire "
                "joined by +"
            )
        event[f"joy{port}"] = names
    return {"format": inputs.FORMAT, "source": "cli", "events": [event]}


def cmd_checkpoint(args: argparse.Namespace) -> int:
    from rc64.probe import session  # noqa: PLC0415

    s = session.get(_ws(args), args.session)
    d = session.checkpoint(s, args.name)
    print(f"{s.name}/{args.name}: {d}")
    return 0


def cmd_branch(args: argparse.Namespace) -> int:
    from rc64.probe import session  # noqa: PLC0415

    s = session.branch(_ws(args), args.checkpoint, args.backend, args.name)
    print(s.name)
    return 0


def cmd_list(args: argparse.Namespace) -> int:
    from rc64.probe import session  # noqa: PLC0415

    found = session.sessions(_ws(args))
    if not found:
        print("no probe sessions")
    for s in found:
        m = s.meta
        cks = s.checkpoints()
        extra = f", checkpoints: {', '.join(cks)}" if cks else ""
        print(
            f"{s.name:<12} {m['backend']:<8} {m['steps']} steps, "
            f"{len(m['variants'])} variant(s){extra}"
        )
    return 0


def _base(base: dict[str, Any]) -> str:
    detail = base.get("path") or base.get("name") or base.get("entry") or ""
    return f"{base['kind']} {detail}".strip()


def cmd_show(args: argparse.Namespace) -> int:
    from rc64.probe import session, state  # noqa: PLC0415

    s = session.get(_ws(args), args.session)
    m = s.meta
    if args.json:
        obj = {
            **m,
            "origins": s.origins(),
            "checkpoints": s.checkpoints(),
            "step_files": [p.name for p in s.steps()],
        }
        print(json.dumps(obj, indent=1, sort_keys=True))
        return 0
    print(f"session {s.name}: backend {m['backend']}, base {_base(m['base'])}, {m['steps']} steps")
    if m.get("routine"):
        print(f"routine {m['routine']}" + (f", context {m['context']}" if m.get("context") else ""))
    if m.get("parent"):
        print(f"branched from {m['parent']}")
    for o in s.origins():
        cur = s.machine(o["variant"])
        tag = f" [{o['label']}]" if o["label"] else ""
        pc, sp = cur.cpu["pc"], cur.cpu["sp"]
        print(f"variant {o['variant']}{tag}: now PC ${pc:04X} SP ${sp:02X}")
        print("origins:")
        print("\n".join(state.origins_text(o)))
        for c in o["choices"]:
            print(f"  chose {c['what']}: {c['abstract']} -> {c['value']} ({c['reason']})")
    if s.checkpoints():
        print(f"checkpoints: {', '.join(s.checkpoints())}")
    return 0


def cmd_drop(args: argparse.Namespace) -> int:
    from rc64.probe import session  # noqa: PLC0415

    session.drop(_ws(args), args.session)
    print(f"dropped {args.session}")
    return 0


def add(sub: argparse._SubParsersAction) -> None:  # type: ignore[type-arg]
    from rc64.probe.backends import NAMES  # noqa: PLC0415

    p = sub.add_parser(
        "probe",
        help="probe sessions: start the program from any machine state, step it, checkpoint it",
    )
    p.add_argument("--check", action="store_true", help="say which backends can run here")
    p.set_defaults(func=cmd_probe, probe_parser=p)
    ps = p.add_subparsers(dest="probe_cmd")

    def cmd(name: str, func: Any, help: str) -> argparse.ArgumentParser:
        q: argparse.ArgumentParser = ps.add_parser(name, help=help)
        q.add_argument("-w", "--workspace")
        q.set_defaults(probe_func=func)
        return q

    q = cmd("start", cmd_start, "make a session from a state file (runs nothing)")
    q.add_argument("where", nargs="?", metavar="WORKSPACE", help="the workspace (default: here)")
    q.add_argument("--state", required=True, metavar="FILE", help="the state file (JSON)")
    q.add_argument("--backend", choices=NAMES, default="machine", help="default: machine")
    q.add_argument("--name", help="the session's name (default: p1, p2, ...)")
    q.add_argument(
        "--each",
        action="append",
        metavar="CELL",
        help="one starting machine per member of this cell's value in the context; repeatable",
    )
    q = cmd("step", cmd_step, "run a session on from where it stopped")
    q.add_argument("session")
    q.add_argument(
        "--frames", type=int, help="frames to run (machine, vice; default 1 with no --until)"
    )
    q.add_argument(
        "--input",
        metavar="FILE",
        help="an input script (JSON): joy1, joy2, keys, keys_down, keys_up by frame",
    )
    q.add_argument(
        "--hold", action="append", metavar="KEY", help="hold this key the whole step; repeatable"
    )
    q.add_argument(
        "--joy",
        action="append",
        metavar="PORT:DIRS",
        help="hold a joystick the whole step, e.g. 2:right+fire; repeatable",
    )
    q.add_argument(
        "--watch",
        action="append",
        metavar="NAME=$A[-$B]",
        help="a named watch over a cell or range; repeatable",
    )
    q.add_argument(
        "--until",
        action="append",
        metavar="COND",
        help="stop at: NAME (the watch changes), NAME=$VV (it becomes), pc=$ADDR, return (not on "
        "vice); repeatable, the first met stops",
    )
    q.add_argument(
        "--exact",
        action="append",
        metavar="NAME",
        help="vice: stop at each write to this watch (a store checkpoint) instead of reading it "
        "at frame ends; repeatable",
    )
    q.add_argument(
        "--max-steps",
        type=int,
        help="the step budget in instructions (sandbox default 1,000,000)",
    )
    q.add_argument("--time-limit", type=float, metavar="S", help="wall-clock seconds (default 60)")
    q.add_argument("--json", action="store_true", help="print the result as JSON")
    q = cmd("checkpoint", cmd_checkpoint, "save a session's current machine under a name")
    q.add_argument("session")
    q.add_argument("name")
    q = cmd("branch", cmd_branch, "start a new session from a checkpoint")
    q.add_argument("checkpoint", help="NAME or SESSION/NAME")
    q.add_argument("--backend", choices=NAMES, help="default: the checkpoint's session's")
    q.add_argument("--name", help="the new session's name")
    cmd("list", cmd_list, "list the sessions")
    q = cmd("show", cmd_show, "print a session: base, origins, choices, checkpoints")
    q.add_argument("session")
    q.add_argument("--json", action="store_true", help="print it as JSON")
    q = cmd("drop", cmd_drop, "remove a session")
    q.add_argument("session")
