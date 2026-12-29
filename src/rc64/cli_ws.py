"""Workspace commands: init, analyze, graph, status, show, xrefs, why (build and verify in a
workspace: `cli_build`)."""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
from collections import Counter
from pathlib import Path
from typing import Any

from rc64 import cli_build
from rc64.cli_build import verify_workspace as verify_workspace  # (`rc64 verify`)
from rc64.store.workspace import Workspace, WorkspaceError


def _ws(arg: str | None) -> Workspace:
    return Workspace.find(Path(arg) if arg else Path.cwd())


def _addr(text: str) -> int:
    t = text.strip()
    if t.startswith(("r:", "d:", "c:", "u:")):
        t = t[2:]
    t = t.lstrip("$")
    return int(t[2:], 16) if t.lower().startswith("0x") else int(t, 16)


def cmd_init(args: argparse.Namespace) -> int:
    from rc64.load import formats, zipped  # noqa: PLC0415

    if zipped.is_zip(Path(args.input)):
        try:
            return zipped.init(args, cmd_init)
        except (formats.FormatError, WorkspaceError) as exc:
            print(f"rc64 init: {exc}", file=sys.stderr)
            return 2
    if getattr(args, "member", None):  # (`rc64 load` calls this without one)
        print("rc64 init: --member applies to a zip", file=sys.stderr)
        return 2

    src = Path(args.input)
    load = _addr(args.load) if args.load else None
    try:
        img = formats.load(src, load=load, boot=args.boot)
        if formats.detect(src, src.read_bytes(), load) == "p00":
            return _init_p00(args, src, img.raw)
    except formats.FormatError as exc:
        print(f"rc64 init: {exc}", file=sys.stderr)
        return 2
    if img.format == "mondump" and not args.entry:
        print(
            "rc64 init: a monitor dump has no program counter: give the entry with --entry",
            file=sys.stderr,
        )
        return 2
    if args.boot and img.container is None:
        print("rc64 init: --boot applies to a disk or tape image", file=sys.stderr)
        return 2
    ws = Workspace(Path(args.workspace))
    box = img.container
    try:
        ws.init(
            src,
            box["format"] if box else img.format,
            img.load_address,
            [_addr(e) for e in args.entry or []],
            args.force,
            box,
            img.raw if box else None,
        )
    except WorkspaceError as exc:
        print(f"rc64 init: {exc}", file=sys.stderr)
        return 2
    regions = ", ".join(f"${s:04X}-${e - 1:04X}" for s, e in img.regions()[:4])
    if box is not None:
        print("\n".join(formats.listing(src.read_bytes(), int(box["boot_index"]))))
        print(f"boot file {box['boot']!r} (the others are parts; none is decoded at init)")
    print(f"workspace {ws.root}: {img.format} {regions}")
    if (
        not args.entry
        and img.format == "prg"
        and img.load_address != 0x0801
        and img.load_address != 0x0800
    ):
        print(
            "note: no --entry given; if the program is started with SYS to its load address, "
            f"rerun with --entry ${img.load_address:04X} --force"
        )
    return 0


def _init_p00(args: argparse.Namespace, src: Path, prg: bytes) -> int:
    """A P00 file: the workspace's input is the program inside, the file kept beside it."""
    from rc64 import boot_route  # noqa: PLC0415

    with tempfile.TemporaryDirectory(prefix="rc64-p00-") as tmp:
        inner = Path(tmp) / f"{src.stem}.prg"
        inner.write_bytes(prg)
        given = {**vars(args), "input": str(inner), "load": None}
        rc = cmd_init(argparse.Namespace(**given))
    if rc == 0:
        ws = Workspace(Path(args.workspace))
        name = boot_route.take_p00(ws, src.name, src.read_bytes())
        print(f"from the P00 file {src.name}, named {name!r} on the C64")
    return rc


def _unpack_command(ws: Workspace) -> str:
    """The `rc64 unpack` command for a packed input: a disk or tape image's with its boot file
    named and the image's path in the workspace, so it runs as printed."""
    import shlex  # noqa: PLC0415

    box = ws.project().get("container")
    if not box:
        inp = ws.input_path.name
        return f"rc64 unpack {inp} -o {Path(inp).stem}.vsf"
    boot = str(box["boot"])
    out = shlex.quote(boot.replace(" ", "_") + ".vsf")
    return f"rc64 unpack {shlex.quote(str(ws.input_path))} --boot {shlex.quote(boot)} -o {out}"


def cmd_analyze(args: argparse.Namespace) -> int:
    from rc64 import pipeline  # noqa: PLC0415
    from rc64.analyze.runner import PassError  # noqa: PLC0415

    ws = _ws(args.workspace)
    trace = print if args.trace else None
    cr = None
    settings = {
        "contexts": args.contexts,
        "visits": args.visits,
        "jobs": args.jobs,
        "packed": args.packed,
    }
    try:
        if ws.boot is not None:  # a disk or tape image: the boot file, its parts, the rounds
            before = getattr(args, "before", None)  # (`rc64 load`: a part's profile)
            res, cr = pipeline.analyze_container(ws, trace, settings, args.cache, before)
        else:
            res = pipeline.analyze(ws, trace=trace, settings=settings, use_cache=args.cache)
    except PassError as exc:
        print(f"rc64 analyze: {exc}", file=sys.stderr)
        return 2
    if res.stopped is not None:
        for line in res.log:
            print(line)
        for u in res.view.all():
            if u.type == "unknown.packer_probe" and u.data["kind"] == "signature_table":
                print(f"warning: {u.data['why']}", file=sys.stderr)
        print(f"{res.stopped}: run {_unpack_command(ws)}", file=sys.stderr)
        print("(or `rc64 load`, which unpacks and analyses in one step)")
        print("(the load-stage facts are written; --packed analyses the packed bytes)")
        return 3
    for line in res.log:
        print(line)
    errs = res.view.of("integrity_error")
    for e in errs:
        print(f"integrity: {e.data['message']}", file=sys.stderr)
    unknowns = sum(1 for r in res.view.all() if r.type.startswith("unknown."))
    print(
        f"{len(res.view.of('routine'))} routines, {len(res.view.of('ins'))} instructions, "
        f"{len(res.view.of('object'))} objects, {unknowns} open questions, "
        f"{len(res.parked)} parked ({res.seconds:.1f}s)"
    )
    if args.trace:
        top = sorted(res.pass_seconds.items(), key=lambda kv: -kv[1])[:3]
        print(
            f"cpu {res.cpu_seconds:.1f}s; slowest passes: "
            + ", ".join(f"{n} {v:.1f}s" for n, v in top)
        )
    if res.converged:
        print(f"converged after {res.rounds} rounds")
    else:
        print(f"not converged: still changing {', '.join(res.still_changing)}")
        for q in res.unsettled[:3]:
            print(f"  {q['why']}")
        if res.unsettled:
            print(f"  ({len(res.unsettled)} `not_converged` questions in unknowns.json)")
    bad = bool(errs) or not res.converged
    if cr is not None:
        from rc64 import parts_gate  # noqa: PLC0415

        parts_gate.save(ws, cr)
        bad |= bool(cr.still_changing)
        for line in cr.log:
            print(line)
        for p in cr.parts:
            got = cr.results.get(p.dir or "")
            done = "analysed" if got is not None else "unchanged" if p.dir else p.note or "kept"
            if p.role == "boot":
                done = "the boot file (above)"
            elif got is not None and got.stopped is not None:
                done = f"stopped: {got.stopped} (its own `rc64 unpack`)"
            elif got is not None and (got.view.of("integrity_error") or not got.converged):
                done, bad = "integrity errors or not converged", True
            print(f"  {p.file:18} {p.role:11} {parts_gate.where(p):5}  {done}")
        print(f"container: {cr.rounds} outer rounds" + (
            f", still changing {', '.join(cr.still_changing)}" if cr.still_changing else ""
        ))  # fmt: skip
    return 1 if bad else 0


def _require_facts(ws: Workspace) -> str | None:
    why = ws.facts_stale()
    if why:
        print(f"rc64: {why}", file=sys.stderr)
    return why


def cmd_graph(args: argparse.Namespace) -> int:
    from rc64 import pipeline  # noqa: PLC0415
    from rc64.clean import view  # noqa: PLC0415
    from rc64.facts import Facts  # noqa: PLC0415
    from rc64.graph import model, render  # noqa: PLC0415

    ws = _ws(args.workspace)
    if _require_facts(ws):
        return 2
    ws = view.shown(ws)
    facts = Facts.load(ws)
    if args.routine:
        rid = f"r:${_addr(args.routine):04X}"
        g = model.routine_view(facts, rid)
        if not g.nodes:
            print(f"rc64 graph: no routine {rid}", file=sys.stderr)
            return 1
        text = render.mermaid(g)
        out = ws.docs_dir / f"graph_{rid[2:].lstrip('$').lower()}.md"
        ws.docs_dir.mkdir(exist_ok=True)
        out.write_text(f"# {rid}\n\n```mermaid\n{text}\n```\n")
        print(text)
        print(f"wrote {out}")
        return 0
    g = pipeline.graph(ws, facts)
    kinds = Counter(n.cls for n in g.nodes.values())
    print(
        f"{kinds.get('routine', 0)} routines, {kinds.get('data', 0)} data objects, "
        f"{kinds.get('external', 0)} ROM entries, {kinds.get('open', 0)} open sites, "
        f"{len(g.edges)} edges -> {ws.docs_dir / 'DEPENDENCY_GRAPH.md'}"
    )
    return 0


def status_lines(ws: Workspace) -> list[str]:
    from rc64.analyze.util import parse_hex  # noqa: PLC0415
    from rc64.facts import Facts  # noqa: PLC0415

    facts = Facts.load(ws)
    by: Counter[str] = Counter()
    total = 0
    for o in facts.of("object"):
        n = parse_hex(o.data["end"]) - parse_hex(o.data["start"])
        total += n
        cls = o.data["class"]
        if cls == "code":
            by["code (inferred)" if o.authority == "inferred" else "code (proven)"] += n
        elif cls == "data":
            by[f"data: {o.data.get('kind') or 'bytes'}"] += n
        else:
            by["unknown"] += n
    # parked: decisions the runner froze, and claims the arbiter set aside
    parked = {p["where"] for p in ws.read_unknowns() if p["kind"] == "parked"}
    parked |= {p.data["claim"] for p in facts.of("parked")}
    from rc64 import boot_route  # noqa: PLC0415

    lines = [f"{ws.input_path.name}: {total} bytes owned", *boot_route.status_lines(ws)]
    for k in sorted(by, key=lambda k: (-by[k], k)):
        lines.append(f"  {k:28} {by[k]:6} bytes  {100 * by[k] / max(total, 1):5.1f}%")
    resolved = {
        e.data["src"]
        for e in facts.of("edge")
        if e.data["kind"] in ("indirect_jump", "rts_dispatch")
    }
    open_ind = [
        d
        for a, d in facts.ins().items()
        if d["mn"] == "jmp" and d["mode"] == "ind" and d["addr"] not in resolved
    ]
    islands = facts.of("island")
    unref = list(facts.of("dead_code_class"))
    classes = Counter(c.data["class"] for c in unref)
    unknowns = [r for r in facts.records if r.type.startswith("unknown.")]
    auth = Counter(r.authority for r in facts.records)
    lines += [
        f"routines {len(facts.of('routine'))}, blocks {len(facts.of('block'))}, data objects "
        f"{sum(1 for o in facts.of('object') if o.data['class'] == 'data')}",
        f"unresolved indirect sites {len(open_ind)}, islands {len(islands)} "
        f"(unreferenced {len(unref)}"
        + "".join(f", {k} {n}" for k, n in sorted(classes.items()))
        + f"), open questions {len(unknowns)}, parked {len(parked)}",
        "authority: " + ", ".join(f"{k} {auth[k]}" for k in ("observed", "derived", "inferred")),
    ]
    ext = facts.of("extent")
    if ext:
        per: Counter[str] = Counter()
        for x in ext:
            per[x.data["class"]] += parse_hex(x.data["end"]) - parse_hex(x.data["start"])
        ks = facts.of("keep_set")
        kept = ks[0].data["bytes"] if ks else 0
        lines.append(
            "extent: "
            + ", ".join(f"{k} {per[k]}" for k in sorted(per, key=lambda k: (-per[k], k)))
            + f"; keep set {kept} bytes (unexplained bytes are kept: nothing proves them unused)"
        )
    rs = facts.of("rom_set")
    if rs:
        lines.append("ROM set: " + ", ".join(f"{k} {v}" for k, v in rs[0].data["parts"].items()))
    else:
        lines.append(
            "ROM set: none found (ROM-copy detection is off; install VICE or set RC64_ROM_DIR)"
        )
    from rc64 import review, show_data  # noqa: PLC0415

    lines += show_data.status_line(facts)
    lines += review.status_lines(ws, facts)
    from rc64 import coverage  # noqa: PLC0415

    lines += coverage.status_lines(ws, facts)
    if facts.meta.get("stopped"):
        lines.append(f"analysis: stopped after the load stage ({facts.meta['stopped']})")
    else:
        lines.append(
            f"analysis: {facts.meta.get('rounds')} rounds, "
            f"{'converged' if facts.meta.get('converged') else 'NOT converged'}"
        )
    from rc64 import audit  # noqa: PLC0415

    lines.append(audit.totals_line(audit.ledger(ws)["totals"]))
    vj = ws.build_dir / "verify.json"
    if vj.is_file():
        v = json.loads(vj.read_text())
        from rc64 import pipeline  # noqa: PLC0415

        since = pipeline.source_state(ws)
        lines.append(
            f"verify: {v['status']} {v.get('sha256') or ''}".rstrip()
            + (f" ({since})" if since else "")
        )
    else:
        lines.append("verify: not run")
    from rc64 import verify_run  # noqa: PLC0415

    lines += verify_run.status_lines(ws)
    if ws.boot is not None:
        from rc64 import parts_gate  # noqa: PLC0415

        lines += parts_gate.status_lines(ws)
    from rc64 import quality  # noqa: PLC0415

    return lines + quality.status_lines(ws, facts)


def cmd_status(args: argparse.Namespace) -> int:
    ws = _ws(args.workspace)
    if _require_facts(ws):
        return 2
    print("\n".join(status_lines(ws)))
    return 0


def cmd_show(args: argparse.Namespace) -> int:
    from rc64 import show  # noqa: PLC0415

    ws = _ws(args.workspace)
    if _require_facts(ws):
        return 2
    if args.what == "program":
        from rc64 import show_program  # noqa: PLC0415

        try:
            print(show_program.program(ws, args.section, args.lines, args.json))
        except KeyError as exc:
            print(f"rc64 show program: {exc.args[0]}", file=sys.stderr)
            return 2
        return 0
    if args.what in ("loads", "pictures"):
        from rc64 import show_loads, show_profile  # noqa: PLC0415

        print(show_loads.loads(ws) if args.what == "loads" else show_profile.pictures(ws))
        return 0
    if args.target is None:
        print(f"rc64 show {args.what}: give an address", file=sys.stderr)
        return 2
    try:
        if args.what == "data":
            from rc64 import show_data  # noqa: PLC0415

            print(show_data.data(ws, args.target))
        else:
            print(show.routine(ws, _addr(args.target), args.part))
    except KeyError as exc:
        print(f"rc64 show: {exc.args[0]}", file=sys.stderr)
        return 1
    return 0


def cmd_xrefs(args: argparse.Namespace) -> int:
    from rc64.analyze.util import parse_hex  # noqa: PLC0415
    from rc64.facts import Facts  # noqa: PLC0415

    ws = _ws(args.workspace)
    if _require_facts(ws):
        return 2
    a = _addr(args.addr)
    facts = Facts.load(ws)
    hits: list[dict[str, Any]] = []
    for x in facts.of("xref"):
        if args.reads and x.data["kind"] != "read" or args.writes and x.data["kind"] != "write":
            continue
        for lo, hi in x.data.get("ranges", []):
            if parse_hex(lo) <= a < parse_hex(hi):
                hits.append(x.data)
                break
    byid = facts.by_id()
    for r in facts.of("pointer_read"):
        # a read through a pointer loaded from a table (the xref has no single value)
        rs = r.data["ranges"]
        if not args.writes and any(parse_hex(lo) <= a < parse_hex(hi) for lo, hi in rs):
            xr = byid.get(f"xref:{r.data['site']}")
            if xr is not None:
                hits.append({**xr.data, "ranges": rs})
    for h in sorted(hits, key=lambda h: h["site"]):
        via = f" via {h['index']}" if h.get("index") else ""
        print(
            f"{h['site']}  {h['kind']:6} {h['mn']} {h['mode']}{via}  "
            f"{', '.join(f'{lo}-{hi}' for lo, hi in h['ranges'][:3])}"
        )
    if not hits:
        print(f"no access touches ${a:04X}")
    return 0 if hits else 1


def add(sub: argparse._SubParsersAction) -> None:  # type: ignore[type-arg]
    p = sub.add_parser("init", help="create a workspace for a program")
    p.add_argument("workspace", help="directory, usually work/<app>")
    p.add_argument(
        "input",
        help=(
            "a .prg, .vsf snapshot, .crt or raw cartridge dump, PSID/RSID tune, monitor "
            "dump (64 KB binary or the m command's text), or a D64, D71, D81 or T64 image "
            "(its boot file is analysed), or a .zip holding one of these"
        ),
    )
    p.add_argument(
        "--entry",
        action="append",
        metavar="ADDR",
        help="a program entry (for programs started with SYS); repeatable",
    )
    p.add_argument("--load", metavar="ADDR", help="load address for raw binary input")
    p.add_argument(
        "--boot",
        metavar="NAME",
        help="a disk or tape image: the file to analyse (default: the first PRG, as "
        'LOAD"*",8,1 takes it)',
    )
    p.add_argument("--member", metavar="NAME", help="a zip: the member to take (default: a "
                   "fixed rule; the list is printed)")  # fmt: skip
    p.add_argument("--force", action="store_true", help="replace an existing workspace")
    p.set_defaults(func=cmd_init)
    p = sub.add_parser("analyze", help="run the mechanical analysis to convergence")
    p.add_argument("workspace", nargs="?")
    p.add_argument("--trace", action="store_true", help="print each pass's changes per round")
    p.add_argument("--contexts", type=int, default=2, help="call-site context depth (default 2)")
    p.add_argument(
        "--visits",
        type=int,
        default=30,
        help="visits of one instruction before a loop's changing values are given up as "
        "unknown (default 30; higher finds more in slow loops and takes longer)",
    )
    p.add_argument(
        "--jobs",
        type=int,
        default=1,
        help="worker processes for state propagation (default 1; the serial loop is usually "
        "faster)",
    )
    p.add_argument(
        "--cache",
        action="store_true",
        help="read and write .rc64/cache/ so a rerun after a small change starts warm",
    )
    p.add_argument(
        "--packed",
        action="store_true",
        help="analyse a packed program as it stands (by default a packer signature match "
        "stops after the load stage: unpack it first)",
    )
    p.set_defaults(func=cmd_analyze)
    cli_build.add(sub)
    p = sub.add_parser("graph", help="write docs/DEPENDENCY_GRAPH.md, graph.json and graph.dot")
    p.add_argument("workspace", nargs="?")
    p.add_argument("--routine", metavar="ADDR", help="one routine's blocks and neighbours")
    p.set_defaults(func=cmd_graph)
    p = sub.add_parser("status", help="what is known about the program so far")
    p.add_argument("workspace", nargs="?")
    p.set_defaults(func=cmd_status)
    p = sub.add_parser(
        "show",
        help="show a routine with its state banner, a data object with its layout, the "
        "files the program loads (and a disk's files), the profile's pictures, or the "
        "program digest (what the whole program is, capped for a prompt)",
    )
    p.add_argument("what", choices=["routine", "data", "loads", "pictures", "program"])
    p.add_argument("target", nargs="?", help="address, r:$XXXX or d:$XXXX (routine and data only)")
    p.add_argument("-w", "--workspace")
    p.add_argument(
        "--part",
        type=lambda v: v if v == "all" else int(v),
        help="one chunk of a large routine (0, 1, ...), or `all` for every chunk",
    )
    p.add_argument("--section", help="program: one digest section, every row")
    p.add_argument("--lines", type=int, default=120, help="program: the line cap (120)")
    p.add_argument("--json", action="store_true", help="program: the digest records as JSON")
    p.set_defaults(func=cmd_show)
    p = sub.add_parser("xrefs", help="every access that can touch an address")
    p.add_argument("addr")
    p.add_argument("-w", "--workspace")
    p.add_argument("--reads", action="store_true")
    p.add_argument("--writes", action="store_true")
    p.set_defaults(func=cmd_xrefs)
