"""Command-line entry point for rc64.

`rc64 --help` lists the subcommands; docs/REFERENCE.md describes them.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any

from rc64 import __version__


def cmd_doctor(args: argparse.Namespace) -> int:
    """Report each external tool; fail when a required one is missing."""
    from rc64 import toolchain  # noqa: PLC0415

    tools = toolchain.inventory()
    if args.json:
        print(json.dumps({t.name: t.as_json() for t in tools}, indent=2))
    else:
        for t in tools:
            kind = "required" if t.required else "optional"
            if t.present:
                print(f"{t.name:8} {kind:8} {t.path}  {t.version or '(no version reported)'}")
            else:
                hint = toolchain.HINTS.get(t.name)
                print(f"{t.name:8} {kind:8} missing" + (f"  ({hint})" if hint else ""))
    return 1 if any(t.required and not t.present for t in tools) else 0


def _main_source(path: Path) -> Path:
    """A source file as given, or `main.asm` inside a source directory."""
    return path / "main.asm" if path.is_dir() else path


def cmd_verify(args: argparse.Namespace) -> int:
    """The byte-identical gate."""
    from rc64 import verify  # noqa: PLC0415

    if not args.raw and args.against is None:
        from rc64 import cli_ws  # noqa: PLC0415
        from rc64.store.workspace import Workspace, WorkspaceError  # noqa: PLC0415

        try:
            ws = Workspace.find(Path(args.source) if args.source else Path.cwd())
        except WorkspaceError as exc:
            print(
                f"rc64 verify: {exc}; or give <source> --against <prg>, or --raw <prg>",
                file=sys.stderr,
            )
            return verify.Status.ERROR.exit_code
        if args.run:
            from rc64 import verify_run  # noqa: PLC0415

            if cli_ws._require_facts(ws):
                return verify.Status.ERROR.exit_code
            return verify_run.command(ws, args)
        return cli_ws.verify_workspace(ws)
    if args.raw:
        if args.source is not None or args.against is not None:
            print("rc64 verify: --raw takes only a PRG", file=sys.stderr)
            return verify.Status.ERROR.exit_code
        result = verify.verify_raw(Path(args.raw))
    else:
        if args.source is None or args.against is None:
            print("rc64 verify: give <source> --against <prg>, or --raw <prg>", file=sys.stderr)
            return verify.Status.ERROR.exit_code
        result = verify.verify(_main_source(Path(args.source)), Path(args.against))
    print(verify.report(result))
    return result.status.exit_code


def _find_kb(arg: str | None) -> Path:
    """--kb, else $RC64_KB, else the nearest kb/index.json at or above the current directory."""
    if arg:
        return Path(arg)
    if os.environ.get("RC64_KB"):
        return Path(os.environ["RC64_KB"])
    here = Path.cwd().resolve()
    for d in (here, *here.parents):
        if (d / "kb" / "index.json").is_file():
            return d / "kb"
    return here / "kb"


def cmd_kb_decode(args: argparse.Namespace) -> int:
    """Decode a constant write to a chip register, as the annotate pass does."""
    import os  # noqa: PLC0415

    from rc64 import kbdata  # noqa: PLC0415
    from rc64.analyze.finish.decode import decode  # noqa: PLC0415

    if args.kb:
        os.environ["RC64_KB"] = str(Path(args.kb).resolve())
    try:
        reg = int(args.register.removeprefix("$").removeprefix("0x"), 16)
        value = int(args.value.removeprefix("$").removeprefix("0x"), 16)
    except ValueError:
        print("rc64 kb decode: register and value are hex ($D016 18)", file=sys.stderr)
        return 2
    if not 0 <= value <= 0xFF:
        print(f"rc64 kb decode: value ${value:X} is outside 0-255", file=sys.stderr)
        return 2
    try:
        r = kbdata.register(reg)
    except kbdata.KBMissing as e:
        print(f"rc64 kb decode: {e}", file=sys.stderr)
        return 2
    if r is None:
        print(f"rc64 kb decode: ${reg:04X} has no write mode in the KB", file=sys.stderr)
        return 1
    got = decode(r, value)
    print(got.text if got else f"{r.symbol or f'${reg:04X}'} = ${value:02X}")
    return 0


def cmd_kb_core(kb: Any, args: argparse.Namespace) -> int:
    """Print the core sheet, its manifest, or check it against a fresh generation."""
    import difflib  # noqa: PLC0415

    from rc64.kb import core  # noqa: PLC0415

    sheet, manifest = core.paths(kb.root)
    if args.manifest:
        sys.stdout.write(manifest.read_text())
        return 0
    if not args.check:
        sys.stdout.write(sheet.read_text())
        return 0
    ok, old, new = core.check(kb)
    if ok:
        man = core.manifest(kb.root)
        print(f"core sheet up to date ({man['bytes']} bytes, sha256 {man['sha256']})")
        return 0
    diff = difflib.unified_diff(
        old.splitlines(), new.splitlines(), str(sheet), "regenerated", lineterm=""
    )
    print("\n".join(diff) or f"{manifest} differs from a fresh generation")
    print("core sheet is stale: it does not match the knowledge base", file=sys.stderr)
    return 1


def cmd_kb(args: argparse.Namespace) -> int:
    """Query the knowledge base."""
    if args.kb_cmd == "decode":
        return cmd_kb_decode(args)
    from rc64.kb import (  # noqa: PLC0415  (keeps `rc64 doctor` import-light)
        KB,
        AmbiguousTopic,
        KBError,
        render,  # noqa: PLC0415
    )

    try:
        kb = KB(_find_kb(args.kb))
        if args.kb_cmd == "build":
            counts = kb.build()
            print(
                f"indexed {counts['records']} address records, {counts['topics']} topics, "
                f"{counts['snippets']} snippets -> {kb.cache}"
            )
            return 0
        if args.kb_cmd == "core":
            return cmd_kb_core(kb, args)
        if args.kb_cmd == "context":
            from rc64 import cli_ctx  # noqa: PLC0415

            return cli_ctx.run(kb, args)
        if args.kb_cmd == "digest":
            from rc64 import cli_ctx  # noqa: PLC0415

            return cli_ctx.run_digest(kb, args)
        if args.kb_cmd == "addr":
            views, missing = [], 0
            for a in args.address:
                try:
                    hits = kb.lookup(a, space=args.space)
                except KBError as e:
                    if len(args.address) == 1:
                        raise
                    print(f"rc64 kb: {e}", file=sys.stderr)
                    missing += 1
                    continue
                if not hits:
                    print(f"no record contains {a} in space {args.space}", file=sys.stderr)
                    missing += 1
                views += [render.address_view(kb, h, args.full, args.snippets) for h in hits]
            if not views:
                return 1
            if args.json:
                print(render.to_json(views if len(views) > 1 else views[0]))
            else:
                print("\n\n".join(render.address_text(v) for v in views))
            return 1 if missing else 0
        if args.kb_cmd == "topics":
            rows = kb.topics(" ".join(args.filter) or None)
            if args.json:
                print(
                    render.to_json(
                        [{"group": g, "id": t, "title": ti, "about": a} for g, t, ti, a in rows]
                    )
                )
                return 0 if rows else 1
            last = None
            for g, t, ti, _a in rows:
                if g != last:
                    print(f"{g}:")
                    last = g
                print(f"  {t:28} {ti}")
            if not rows:
                print("no topics match", file=sys.stderr)
            return 0 if rows else 1
        if args.kb_cmd == "topic":
            rec, alias = kb.topic(" ".join(args.id))
            view = render.topic_view(kb, rec, alias, args.full, args.snippets)
            print(render.to_json(view) if args.json else render.topic_text(view))
            return 0
        if args.kb_cmd == "snippet":
            s = kb.snippet(args.ref)
            print(render.to_json(s) if args.json else render.snippet_text(s))
            return 0
        if args.kb_cmd == "search":
            found = kb.search_grouped(
                " ".join(args.text), kind=args.kind, space=args.space, limit=args.limit
            )
            if args.json:
                print(
                    render.to_json(
                        [{"kind": k, "ref": r, "space": sp, "title": t} for k, r, sp, t in found]
                    )
                )
                return 0 if found else 1
            for kind, ref, sp, title in found:
                cmd = {
                    "addr": f"rc64 kb addr {sp}:{ref}",
                    "topic": f"rc64 kb topic {ref}",
                    "snippet": f"rc64 kb snippet {ref}",
                }[kind]
                print(f"{kind:7} {(sp + ':' if sp else '') + ref:44} {title[:60]:60}  {cmd}")
            if not found:
                print("no matches", file=sys.stderr)
            return 0 if found else 1
    except AmbiguousTopic as e:
        print(f"rc64 kb: {e}; pick one:", file=sys.stderr)
        for t, ti in e.candidates:
            print(f"  {t:28} {ti:50}  rc64 kb topic {t}")
        return 1
    except KBError as e:
        print(f"rc64 kb: {e}", file=sys.stderr)
        return 2
    return 2


def _add_kb(sub: argparse._SubParsersAction) -> None:  # type: ignore[type-arg]
    kb = sub.add_parser("kb", help="query the knowledge base (addresses, topics, snippets)")
    kb.add_argument("--kb", help="knowledge base directory (default: ./kb or $RC64_KB)")
    kbs = kb.add_subparsers(dest="kb_cmd", required=True)
    kbs.add_parser("build", help="rebuild the search cache (done automatically when stale)")

    def view_opts(p: argparse.ArgumentParser) -> None:
        p.add_argument("--full", action="store_true", help="every field of the record")
        p.add_argument(
            "--snippets",
            nargs="?",
            type=int,
            const=0,
            default=-1,
            metavar="N",
            help="inline the code of the listed snippets (all, or the first N)",
        )
        p.add_argument("--json", action="store_true", help="JSON instead of compact text")

    a = kbs.add_parser("addr", help="look up an address, range or symbol")
    a.add_argument(
        "address", nargs="+", help="$D012, D012, 0xD012, 53266, D000-D02E, CHROUT, 1541:$1C00"
    )
    a.add_argument(
        "--space", default="c64", help="c64 (default), c64-ram, c64-charrom, c64-cart, 1541, or all"
    )
    view_opts(a)
    ts = kbs.add_parser("topics", help="list every topic (id and title) by group")
    ts.add_argument("filter", nargs="*", help="only topics whose words match these")
    ts.add_argument("--json", action="store_true")
    t = kbs.add_parser("topic", help="show a topic (exact id, or words that match one)")
    t.add_argument("id", nargs="+", help="raster-irq, or loosely: raster interrupt")
    view_opts(t)
    s = kbs.add_parser("snippet", help="show one snippet's code")
    s.add_argument("ref", help="<topic>/<id>, as listed by addr and topic")
    s.add_argument("--json", action="store_true")
    q = kbs.add_parser(
        "search", help="free-text search: topics first, then addresses, then snippets"
    )
    q.add_argument("text", nargs="+")
    q.add_argument("--kind", choices=["addr", "topic", "snippet"])
    q.add_argument("--space", default=None, help="limit address hits to one space")
    q.add_argument("--limit", type=int, default=8, help="hits per group (default 8)")
    q.add_argument("--json", action="store_true")
    co = kbs.add_parser("core", help="print the core sheet (the reference every AI call carries)")
    co.add_argument("--check", action="store_true", help="compare with a fresh generation")
    co.add_argument("--manifest", action="store_true", help="print the list of covered entries")
    cx = kbs.add_parser(
        "context", help="the KB block a model would be sent for a routine or object"
    )
    cx.add_argument("target", help="$XXXX, r:$XXXX, d:$XXXX or `program`")
    cx.add_argument("--profile", default="routine_purpose")
    cx.add_argument("-w", "--workspace", help="workspace directory (default: found from here)")
    cx.add_argument("--why", action="store_true", help="add each entry's triggers and depth")
    cx.add_argument("--json", action="store_true", help="the whole context as JSON")
    dg = kbs.add_parser(
        "digest",
        help="the compact KB layer: decoded lines per register access and value, topic "
        "concepts and leads, for a routine or a JSON list of accesses",
    )
    dg.add_argument("--routine", help="r:$XXXX (with -w)")
    dg.add_argument("--accesses", help='JSON file (- for stdin): [{"address","values","access"}]')
    dg.add_argument("-w", "--workspace", help="workspace directory (default: found from here)")
    dg.add_argument("--json", action="store_true", help="structured output for skills")
    dc = kbs.add_parser("decode", help="decode a constant written to a chip register (DD0D 7F)")
    dc.add_argument("register", help="the base register, hex: D016, $DD0D")
    dc.add_argument("value", help="the byte written, hex: 18, $7F")
    kb.set_defaults(func=cmd_kb)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="rc64", description=__doc__.splitlines()[0])
    parser.add_argument("--version", action="version", version=f"rc64 {__version__}")
    sub = parser.add_subparsers(dest="command")
    doctor = sub.add_parser("doctor", help="check that the external toolchain is installed")
    doctor.add_argument("--json", action="store_true", help="JSON keyed by tool name")
    doctor.set_defaults(func=cmd_doctor)
    v = sub.add_parser(
        "verify",
        help="assemble a source and compare it byte for byte with a reference PRG",
        description="Exit codes: 0 PASS, 1 FAIL (bytes differ), 2 ERROR (could not assemble).",
    )
    v.add_argument(
        "source",
        nargs="?",
        help="main .asm file, a directory with main.asm, or a "
        "workspace (the default: the workspace at or above the current directory)",
    )
    v.add_argument("--against", metavar="PRG", help="the reference PRG")
    v.add_argument("--raw", metavar="PRG", help="round-trip a PRG through the raw renderer")
    v.add_argument(
        "--run",
        action="store_true",
        help="workspace only: run the input and a runnable build side by side and compare "
        "RAM, screen, colour RAM, chip registers and the PC's routine (exit 1 on a behaviour "
        "difference)",
    )
    v.add_argument(
        "--target",
        choices=("restore", "pruned"),
        help="--run: the build (default: restore for a snapshot, pruned for a cartridge)",
    )
    v.add_argument("--frames", type=int, default=300, help="--run: frames to compare (300)")
    v.add_argument("--input", metavar="FILE", help="--run: an input script for both sides")
    v.add_argument(
        "--backend",
        choices=("machine", "vice"),
        default="machine",
        help="--run: machine (rc64's timed machine, no emulator; the default) or vice (x64sc)",
    )
    v.add_argument("--strict", action="store_true", help="--run: timing differences fail it too")
    v.set_defaults(func=cmd_verify)
    _add_kb(sub)
    from rc64 import cli_ws  # noqa: PLC0415

    cli_ws.add(sub)
    from rc64 import cli_explain  # noqa: PLC0415

    cli_explain.add(sub)
    from rc64 import cli_out  # noqa: PLC0415

    cli_out.add(sub)
    from rc64 import cli_sem  # noqa: PLC0415

    cli_sem.add(sub)
    from rc64 import cli_run  # noqa: PLC0415

    cli_run.add(sub)
    from rc64 import cli_unpack  # noqa: PLC0415

    cli_unpack.add(sub)
    from rc64 import cli_load  # noqa: PLC0415

    cli_load.add(sub)
    from rc64 import cli_start  # noqa: PLC0415

    cli_start.add(sub)
    from rc64 import cli_trace  # noqa: PLC0415

    cli_trace.add(sub)
    from rc64 import cli_profile  # noqa: PLC0415

    cli_profile.add(sub)
    from rc64 import cli_smoke  # noqa: PLC0415

    cli_smoke.add(sub)
    from rc64 import cli_relocate  # noqa: PLC0415

    cli_relocate.add(sub)
    from rc64 import cli_probe  # noqa: PLC0415

    cli_probe.add(sub)
    from rc64 import cli_ai  # noqa: PLC0415

    cli_ai.add(sub)
    from rc64 import cli_style  # noqa: PLC0415

    cli_style.add(sub)
    from rc64 import cli_lint  # noqa: PLC0415

    cli_lint.add(sub)
    from rc64 import cli_hooks  # noqa: PLC0415

    cli_hooks.add(sub)
    from rc64 import cli_pipeline  # noqa: PLC0415

    cli_pipeline.add(sub)
    from rc64 import cli_clean, cli_workspace  # noqa: PLC0415

    cli_clean.add(sub)
    cli_workspace.add(sub)
    from rc64 import cli_publish  # noqa: PLC0415

    cli_publish.add(sub)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not hasattr(args, "func"):
        parser.print_help()
        return 0
    from rc64.fullrun import turn  # noqa: PLC0415
    from rc64.store.workspace import WorkspaceError  # noqa: PLC0415

    turn.take(args.command)  # (under `rc64 pipeline run` only: one heavy analysis at a time)
    try:
        return int(args.func(args))
    except WorkspaceError as exc:  # a command given no workspace: one line, not a traceback
        print(f"rc64 {sys.argv[1] if argv is None else argv[0]}: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
