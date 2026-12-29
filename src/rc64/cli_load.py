"""`rc64 load <workspace> <input>`: from any input to the analysed program in one unattended
step (load-to-run design L1-L8). It makes the workspace, analyses the input as `rc64 init` and
`rc64 analyze` would, applies the route rule (`boot_route`) and brings the program into memory
by that route, then analyses the result. Every step is printed with its reason. Each
workspace it analyses is profiled first (`rc64 profile`, cached; a disk's separate programs
too, not the parts that need their loader), so the analysis writes `run_profile` records.

- `as_is`: the workspace is the input, analysed.
- `unpack`: a packed PRG's decruncher runs on rc64's own machine (`rc64 unpack`); the unpacked
  snapshot becomes the workspace's input and the PRG is kept under `.rc64/input/original/`.
  A disk keeps its own workspace (the boot file, its parts and the rebuilt-disk gate) and the
  unpacked boot file goes to `loaded/` beside it; a packed separate program on the disk (a
  `program` part) is unpacked into its part's `loaded/`.
- `boot_run`: the disk is booted in VICE with a real drive on the virtual display until its
  loading settles (`trace.vice.boot_run`); the snapshot is analysed in `loaded/`, the disk kept as
  its original. Where the display tools or VICE are missing, or the run ends with no snapshot,
  `.rc64/requests/boot.json` names the run, the disk stays analysed by the static route, the
  open question `boot_run_needed` is written, and the command exits 4. `--boot-run` sends a
  disk's boot file this way instead of `unpack` or `as_is` (the boot run runs the decruncher
  itself, and its snapshot would replace an unpacked `loaded/`); a packed separate
  program on the disk is still unpacked into its part, which the boot run never starts.

Exit codes: 0 analysed, 1 an analysis did not converge or has integrity errors, 2 bad input, 4
the boot run was needed and did not run.
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
import tempfile
from pathlib import Path
from typing import Any

from rc64 import boot_route as br
from rc64.store.workspace import Workspace


def _say(text: str) -> None:
    print(f"rc64 load: {text}", flush=True)


PROFILE_FRAMES = 500  # frames per profile script (`--profile-frames`)
_frames = [PROFILE_FRAMES]  # (this run's: set by `cmd_load`)


def _profile(ws: Workspace) -> None:
    """The workspace's profile (`rc64 profile`, cached) before its analysis; a program that
    cannot run is said and left without one."""
    from rc64 import cli_profile  # noqa: PLC0415

    if _frames[0] < 1:
        return
    try:
        prof, hit = cli_profile.profile_workspace(ws, None, _frames[0])
    except ValueError as exc:
        _say(f"no profile of {ws.root}: {exc}")
        return
    runs = ", ".join(f"{r['script']} {r['ran']} frames" + ("" if r["stop"]["reason"] == "frames"
                     else f" ({r['stop']['reason']})") for r in prof.obj["runs"])  # fmt: skip
    _say(f"profiled {ws.root} ({'read from the cache' if hit else 'ran'}): {runs}")


def _part_profile(pw: Workspace) -> None:
    """Before a disk part's analysis: a separate program (its own `SYS`) runs on its own; a part
    its loader brings in does not, and is not profiled."""
    if (pw.project().get("part_of") or {}).get("role") == "program":
        _profile(pw)


def _analyze(ws: Workspace, packed: bool = False) -> int:
    from rc64 import cli_ws  # noqa: PLC0415

    _profile(ws)
    ns = argparse.Namespace(workspace=str(ws.root), trace=False, contexts=2, visits=30, jobs=1,
                            cache=False, packed=packed, before=_part_profile)  # fmt: skip
    _say(f"analysing {ws.root}")
    return cli_ws.cmd_analyze(ns)


def _unpack(prg: bytes, name: str) -> tuple[Any, bytes]:
    """Run the decruncher as `rc64 unpack` does: (its result, the snapshot)."""
    from rc64.analyze.load import packer  # noqa: PLC0415
    from rc64.trace import unpack as up  # noqa: PLC0415

    table, _warnings = packer.packer_signatures(None)
    img, _seed, start = up.post_boot(prg, None)
    sig = packer.signature_at(table, bytes(img.data), start)
    res = up.unpack(prg, None, None, None, up.MAX_STEPS, False,
                    sig.get("exit_stage") if sig else None, sig["name"] if sig else None,
                    name)  # fmt: skip
    return res, up.snapshot(res)


def _unpacked(res: Any, rec: Any) -> dict[str, Any]:
    rep = res.report()
    return {
        "route": "unpack",
        "why": f"packed ({rec.authority} {rec.id}: {rec.data.get('packer') or 'unknown packer'}, "
        f"basis {rec.data.get('basis')})",
        "tool": "rc64 unpack",
        "reasons": [br.Reason("packed_input", "a decruncher in front of the program",
                              [str(rec.data.get("entry"))], [rec.id], rec.authority).to_json()],
        "unpack": {k: rep.get(k) for k in ("packer", "rule", "entry", "written", "steps")},
    }  # fmt: skip


def _try_unpack(prg: bytes, name: str, rec: Any) -> tuple[Any, bytes] | Any:
    """The unpack, or the `UnpackError` that refused it (printed)."""
    from rc64.trace import unpack as up  # noqa: PLC0415

    _say(f"route unpack: {name} is packed ({rec.authority} {rec.id})")
    try:
        res, snap = _unpack(prg, name)
    except up.UnpackError as exc:
        _say(f"unpack refused: {exc.reason} at ${exc.pc:04X}: {exc.detail}")
        return exc
    _say(f"unpacked: {res.packer or 'unknown packer'}, entry ${res.chosen.dst:04X} "
         f"(chosen by {res.rule}), {res.steps} steps")  # fmt: skip
    return res, snap


def _boot_settings(args: argparse.Namespace) -> Any:
    from rc64.trace.vice import boot_run  # noqa: PLC0415

    return boot_run.Settings(args.settle, args.every, args.confirm, args.max_frames, args.wall)


def _emulator() -> bool:
    from rc64.trace.vice import capture  # noqa: PLC0415

    return shutil.which(capture.EMULATOR) is not None


def _missing() -> list[str]:
    """The boot run's tools missing here (the display's, and VICE)."""
    from rc64.trace.vice import capture, display  # noqa: PLC0415

    return display.missing() + ([] if _emulator() else [capture.EMULATOR])


def _fallback(
    root: Workspace, src: Path, rs: list[br.Reason], why: str, settings: Any, rc: int
) -> int:
    """No boot run: the request file, the open question, the static route's result, exit 4."""
    missing = _missing()
    req = br.request(root, src.resolve(), why, settings.to_json(), missing)
    q = br.needed(why, rs, missing)
    prov = br.provenance(root) or {}
    prov.update(route="boot_run", why="a load static analysis cannot follow; the boot run "
                "did not run, so the disk is analysed by the static route", ran=False,
                reasons=[r.to_json() for r in rs],
                open=[o for o in prov.get("open") or [] if o["id"] != q["id"]] + [q])  # fmt: skip
    br.set_provenance(root, prov)
    root.write_unknowns([u for u in root.read_unknowns() if u["id"] != q["id"]] + [q])
    _say(f"no boot run: {why}")
    _say(f"wrote {req} ({q['settle']})")
    _say("open question boot_run_needed; the disk is analysed by the static route")
    return br.EXIT_BOOT_NEEDED if rc in (0, 1) else rc


def _boot(root: Workspace, src: Path, rs: list[br.Reason], args: argparse.Namespace,
          rc: int) -> int:  # fmt: skip
    from rc64.load import vsf  # noqa: PLC0415
    from rc64.trace.vice import boot_run, capture, display  # noqa: PLC0415

    settings = _boot_settings(args)
    for r in rs:
        _say(f"route boot_run: {r.kind} ({r.authority}): {r.why}")
    gone = display.missing()
    if gone:
        return _fallback(root, src, rs, display.why_missing(gone), settings, rc)
    if not _emulator():
        return _fallback(root, src, rs, f"{capture.EMULATOR} (VICE) is not installed", settings,
                         rc)  # fmt: skip
    _say(f"booting {src.name} in VICE (true drive emulation, virtual display)")
    try:
        got = boot_run.boot(src, settings)
    except (boot_run.BootError, display.DisplayError, capture.CaptureError) as exc:
        return _fallback(root, src, rs, str(exc), settings, rc)
    if not got.kept:
        return _fallback(root, src, rs, f"the boot run ended with no snapshot ({got.reason}: "
                         f"{got.detail})", settings, rc)  # fmt: skip
    assert got.snapshot is not None
    data = src.read_bytes()
    origin = {"tool": "rc64 load", "route": "boot_run", "input": src.name,
              "input_sha256": br.sha256(data), "settle_frame": got.settle_frame,
              "evidence": got.evidence}  # fmt: skip
    snap = got.snapshot + vsf.module(vsf.ORIGIN, 1, 0, json.dumps(origin, sort_keys=True).encode())
    prov = {"route": "boot_run", "why": "booted in VICE with a real drive until loading settled",
            "tool": "rc64 load (VICE boot run)", "reasons": [r.to_json() for r in rs],
            "boot_run": got.to_json(), "settings": settings.to_json(),
            "picture": "input/boot.png" if got.picture else None}  # fmt: skip
    lw = br.make_loaded(root, snap, f"{src.stem}.vsf", (src.name, data), prov)
    if got.picture:
        (lw.dir / "input" / "boot.png").write_bytes(got.picture)
    for typed in got.runs:
        span = "-".join(typed["program"])
        _say(f"typed RUN at frame {typed['frame']}: {typed['why']} ({span})")
    _say(f"settled at frame {got.settle_frame} of {got.frames}: {lw.root}")
    br.set_provenance(root, {**prov, "loaded": br.LOADED, "loaded_route": "boot_run"})
    return max(rc, _analyze(lw))


def _parts(root: Workspace) -> int:
    """Each packed separate program on the disk, unpacked into its part's `loaded/`."""
    from rc64 import parts, parts_gate  # noqa: PLC0415
    from rc64.trace import unpack as up  # noqa: PLC0415

    rc = 0
    for p in parts_gate.load_plan(root):
        if p.dir is None or p.role != "program":
            continue
        pw = parts.part_workspace(root, p)
        if not pw.exists() or parts_gate.stopped(pw) is None:
            continue
        recs, _meta = pw.read_facts()
        rec = br.packed(recs)
        if rec is None:
            continue
        prg = pw.input_path.read_bytes()
        got = _try_unpack(prg, p.file, rec)
        if isinstance(got, up.UnpackError):
            continue
        res, snap = got
        lw = br.make_loaded(pw, snap, f"{p.dir}.vsf", (pw.input_path.name, prg),
                            _unpacked(res, rec))  # fmt: skip
        br.set_provenance(pw, {**_unpacked(res, rec), "loaded": br.LOADED,
                               "loaded_route": "unpack"})  # fmt: skip
        rc = max(rc, _analyze(lw))
    return rc


def _prg_unpacked(
    root: Workspace, src: Path, data: bytes, snap: bytes, prov: dict[str, Any]
) -> int:
    """A PRG's unpacked snapshot becomes the workspace's input; the PRG its original."""
    name = (br.provenance(root) or {}).get("c64_name")
    prov = {**({"c64_name": name} if name else {}), **prov}
    with tempfile.TemporaryDirectory(prefix="rc64-load-") as tmp:
        s = Path(tmp) / f"{src.stem}.vsf"
        s.write_bytes(snap)
        root.init(s, "vsf", None, [], force=True)
    br.set_provenance(root, {**prov, "original": br.keep_original(root, src.name, data)})
    _say(f"the workspace's input is the unpacked snapshot {root.input_path.name}")
    return _analyze(root)


def cmd_load(args: argparse.Namespace) -> int:
    from rc64 import cli_ws  # noqa: PLC0415
    from rc64.load import formats  # noqa: PLC0415
    from rc64.trace import unpack as up  # noqa: PLC0415

    if args.check:
        return _check()
    if not args.workspace or not args.input:
        print("rc64 load: give a workspace and an input (or --check)", file=sys.stderr)
        return 2
    _frames[0] = PROFILE_FRAMES if args.profile_frames is None else args.profile_frames
    src = Path(args.input)
    try:
        data = src.read_bytes()
        fmt = formats.detect(src, data)
    except (OSError, formats.FormatError) as exc:
        print(f"rc64 load: {src}: {exc}", file=sys.stderr)
        return 2
    root = Workspace(Path(args.workspace))
    if root.exists() and not args.force:
        print(f"rc64 load: {root.root} is already a workspace (use --force)", file=sys.stderr)
        return 2
    if args.force and (root.root / br.LOADED).is_dir():
        shutil.rmtree(root.root / br.LOADED)
    ns = argparse.Namespace(workspace=args.workspace, input=args.input, entry=args.entry,
                            load=args.load, boot=args.boot, force=args.force)  # fmt: skip
    rc = cli_ws.cmd_init(ns)
    if rc:
        return rc
    if fmt in br.AS_IS_FORMATS:
        _say(f"route as_is: a {fmt} input is analysed as it is")
        br.set_provenance(root, {"route": "as_is", "why": f"a {fmt} input is analysed as it is",
                                 "tool": None, "reasons": []})  # fmt: skip
        return _analyze(root)
    container = fmt in formats.CONTAINERS
    rc = _analyze(root)
    if rc == 2:
        return rc
    recs, _meta = root.read_facts()
    rs = br.reasons(recs) if container else []
    rec = br.packed(recs)
    if rec is not None and container and args.boot_run:  # (instead of the unpack)
        _say(
            f"route boot_run: --boot-run takes the boot file's route instead of unpack "
            f"({rec.authority} {rec.id}); the boot run runs its decruncher on the machine"
        )
        rec = None
    if rec is not None:
        prg = root.program_path.read_bytes()
        name = str(root.project()["container"]["boot"]) if container else src.name
        got = _try_unpack(prg, name, rec)
        if isinstance(got, up.UnpackError):
            if got.reason == "device_read" and container:
                rs.append(br.Reason("unpack_device_read", f"the unpack stopped at a KERNAL "
                                    f"device call at ${got.pc:04X}: {got.detail}",
                                    [f"${got.pc:04X}"], [rec.id], "derived"))  # fmt: skip
            elif rec.authority == "derived":
                q = {"id": "unknown.load:unpack_refused:input", "kind": "unpack_refused",
                     "where": f"${got.pc:04X}", "why": f"the unpack refused: {got.reason}: "
                     f"{got.detail}", "settle": "run `rc64 unpack` with --entry, --stage or "
                     "--allow-device-reads", "by": "rc64 load", "authority": "derived"}  # fmt: skip
                br.set_provenance(root, {"route": "as_is", "why": "the unpack refused: the "
                                         "packed bytes are analysed as they are", "tool": None,
                                         "reasons": [], "open": [q]})  # fmt: skip
                rc = _analyze(root, packed=True)
                rs = br.reasons(root.read_facts()[0]) if container else []
        elif not container:
            res, snap = got
            return _prg_unpacked(root, src, data, snap, _unpacked(res, rec))
        else:
            res, snap = got
            prov = _unpacked(res, rec)
            lw = br.make_loaded(root, snap, f"{src.stem}.vsf", (f"{name}.prg", prg), prov)
            br.set_provenance(root, {**prov, "loaded": br.LOADED, "loaded_route": "unpack"})
            rc = max(0 if rc == 3 else rc, _analyze(lw))  # (3: the boot file's packed stop)
            lrecs, _m = lw.read_facts()
            rs = br.reasons(lrecs)
    rc = 0 if rc == 3 else rc  # (the packed boot file's stop: the route goes on past it)
    if container:
        rc = max(rc, _parts(root))
    if container and (rs or args.boot_run):
        if not rs:
            rs = [br.Reason("asked", "--boot-run was given")]
        return _boot(root, src, rs, args, rc)
    if (br.provenance(root) or {"tool": br.FROM_P00})["tool"] == br.FROM_P00:
        why = "no load static analysis cannot follow" if container else "nothing to unpack"
        if rec is not None and rec.authority != "derived":
            why += f" (the unpack of the {rec.authority} {rec.id} refused: not taken as packed)"
        _say(f"route as_is: {why}")
        br.set_provenance(root, {"route": "as_is", "why": why, "tool": None, "reasons": []})
    return rc


def _check() -> int:
    from rc64.trace.vice import boot_run, capture, display  # noqa: PLC0415

    try:
        gone = boot_run.check()
    except (display.DisplayError, capture.CaptureError, boot_run.BootError) as exc:
        gone = [str(exc)]
    for name, value in boot_run.RESOURCES:
        print(f"resource {name} = {value}")
    if gone:
        for g in gone:
            print(f"missing: {g}")
        return 1
    print("the boot run can run here: every tool and drive resource found")
    return 0


def add(sub: argparse._SubParsersAction) -> None:  # type: ignore[type-arg]
    p = sub.add_parser(
        "load",
        help="one step from an input to the analysed program: unpack a packed PRG, boot a disk "
        "whose loading static analysis cannot follow in VICE (true drive emulation), analyse",
        description="Exit codes: 0 analysed, 1 not converged or integrity errors, 2 bad input, "
        "4 a boot run was needed and could not run here (.rc64/requests/boot.json).",
    )
    p.add_argument("workspace", nargs="?", default="", help="directory, usually work/<app>")
    p.add_argument("input", nargs="?", default="", help="any input `rc64 init` takes")
    p.add_argument("--force", action="store_true", help="replace an existing workspace")
    p.add_argument("--boot", metavar="NAME", help="a disk or tape image: the boot file")
    p.add_argument("--entry", action="append", metavar="ADDR", help="as for `rc64 init`")
    p.add_argument("--load", metavar="ADDR", help="load address for raw binary input")
    p.add_argument("--profile-frames", type=int, metavar="N", help="frames per profile script "
                   f"before each analysis ({PROFILE_FRAMES}; 0: no profile)")  # fmt: skip
    for flag, help_ in (
        (
            "--boot-run",
            "a disk: boot it in VICE even when static analysis follows its loads; "
            "the boot file takes the boot_run route instead of unpack or as_is (a separate packed "
            "program on the disk is still unpacked into its part)",
        ),
        ("--check", "say whether a boot run can run here (tools, VICE drive resources)"),
    ):
        p.add_argument(flag, action="store_true", help=help_)
    for flag, kind, default, help_ in (
        ("--settle", int, 100, "quiet frames (drive idle, no new code run) that make a settle"),
        ("--every", int, 5, "frames between checks"),
        ("--confirm", int, 500, "idle frames after a settle before its snapshot is kept"),
        ("--max-frames", int, 60_000, "emulated frames before the run gives up (20 min PAL)"),
        ("--wall", float, 600.0, "wall-clock seconds before the run gives up"),
    ):
        p.add_argument(flag, type=kind, default=default, help=f"{help_} ({default})")
    p.set_defaults(func=cmd_load)
