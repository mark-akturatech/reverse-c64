"""`rc64 hook <event>`: Claude Code hooks for the AI layer."""

from __future__ import annotations

import argparse
import sys


def cmd_hook(args: argparse.Namespace) -> int:
    from rc64 import hooks  # noqa: PLC0415

    text = "" if args.event == "settings" else sys.stdin.read()
    try:
        code, out = hooks.run(args.event, text)
    except Exception as exc:  # noqa: BLE001  (a hook must never break the session)
        print(f"rc64 hook {args.event}: {exc}", file=sys.stderr)
        return 0
    if out:
        print(out)
    return code


def add(sub: argparse._SubParsersAction) -> None:  # type: ignore[type-arg]
    p = sub.add_parser(
        "hook",
        help="Claude Code hooks: answer checks on write, gate on stop, status on start, guards",
        description="Reads the hook's JSON on stdin. `settings` prints the snippet that installs "
        "the hooks (rc64 never writes a settings file).",
    )
    p.add_argument("event", choices=["session-start", "pre-tool", "post-tool", "stop", "settings"])
    p.set_defaults(func=cmd_hook)
