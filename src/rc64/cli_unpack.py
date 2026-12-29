"""`rc64 unpack`: run a packed program's decruncher on the sandbox machine and save the
unpacked machine as a VICE snapshot that `rc64 init` takes. No emulator is started."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path


def _addr(text: str) -> int:
    return int(text.strip().lstrip("$"), 16)


def _boot_file(src: Path, data: bytes, boot: str | None) -> bytes:
    """The PRG to unpack: the input, or a disk or tape image's boot file (or `boot`)."""
    from rc64.load import formats, p00  # noqa: PLC0415

    try:
        fmt = formats.detect(src, data)
    except formats.FormatError:
        fmt = "prg"
    if fmt == "p00" and not boot:
        return p00.read(src.name, data).prg
    if fmt not in formats.CONTAINERS:
        if boot:
            raise ValueError("--boot applies to a disk or tape image")
        return data
    img = formats.load_container(data, boot)  # (a FormatError is a ValueError)
    print(f"boot file {img.container['boot']!r} of the {fmt} image" if img.container else "")
    return img.raw


def cmd_unpack(args: argparse.Namespace) -> int:
    from rc64.analyze.load import packer  # noqa: PLC0415
    from rc64.analyze.util import hx  # noqa: PLC0415
    from rc64.trace import unpack as up  # noqa: PLC0415

    src = Path(args.input)
    try:
        prg = src.read_bytes()
    except OSError as exc:
        print(f"rc64 unpack: {src}: {exc.strerror or exc}", file=sys.stderr)
        return 2
    try:
        prg = _boot_file(src, prg, args.boot)
    except ValueError as exc:
        print(f"rc64 unpack: {exc}", file=sys.stderr)
        return 2
    try:
        entry = _addr(args.entry) if args.entry else None
        stop_at = _addr(args.stop_at) if args.stop_at else None
    except ValueError:
        print("rc64 unpack: an address is hex, such as $080D", file=sys.stderr)
        return 2
    table, warnings = packer.packer_signatures(None)
    for w in warnings:
        print(f"warning: {w}", file=sys.stderr)
    try:
        img, _seed, start = up.post_boot(prg, entry)
        sig = packer.signature_at(table, bytes(img.data), start)
        res = up.unpack(
            prg,
            entry,
            args.stage,
            stop_at,
            args.max_steps,
            args.allow_device_reads,
            sig.get("exit_stage") if sig else None,
            sig["name"] if sig else None,
            src.name,
        )
    except up.UnpackError as exc:
        for st in exc.stages:
            print(f"stage {st.number}: {hx(st.src)} -> {hx(st.dst)} at step {st.step}")
        print(f"rc64 unpack: {exc.reason} at {hx(exc.pc)}: {exc.detail}", file=sys.stderr)
        print("(nothing written)", file=sys.stderr)
        return 1
    rep = res.report()
    print(f"packer: {res.packer or 'unknown'}")
    for st in res.stages:
        mark = "  <- the program" if st is res.chosen else ""
        print(
            f"stage {st.number}: {hx(st.src)} -> {hx(st.dst)} at step {st.step}, "
            f"{st.written} bytes written, run {hx(st.run[0])}-{hx(st.run[1])}{mark}"
        )
    print(f"written: {rep['written'][0]}-{rep['written'][1]}, {res.steps} steps")
    print(f"entry {rep['entry']} (chosen by: {res.rule})")
    for n in res.notes:
        print(f"note: {n}")
    out = Path(args.output)
    out.write_bytes(up.snapshot(res))
    print(f"wrote {out}")
    if args.report:
        Path(args.report).write_text(json.dumps(rep, indent=1, sort_keys=True) + "\n")
    return 0


def add(sub: argparse._SubParsersAction) -> None:  # type: ignore[type-arg]
    p = sub.add_parser(
        "unpack",
        help="run a packed PRG's decruncher on the sandbox (no emulator) and save the "
        "unpacked machine as a snapshot",
    )
    p.add_argument("input", help="the packed PRG, or a disk or tape image (its boot file)")
    p.add_argument("--boot", metavar="NAME", help="a disk or tape image: the file to unpack")
    p.add_argument("-o", "--output", required=True, help="the snapshot to write (.vsf)")
    p.add_argument("--entry", help="start here instead of the BASIC SYS address ($080D)")
    p.add_argument("--stage", type=int, help="take the machine at this stage (1 = the first)")
    p.add_argument("--stop-at", metavar="ADDR", help="take the machine when a stage starts here")
    p.add_argument(
        "--max-steps", type=int, default=50_000_000, help="step budget (default 50,000,000)"
    )
    p.add_argument(
        "--allow-device-reads",
        action="store_true",
        help="answer keyboard and joystick reads and KERNAL device calls instead of stopping",
    )
    p.add_argument("--report", metavar="PATH", help="also write the report as JSON")
    p.set_defaults(func=cmd_unpack)
