"""`rc64 verify --run`: the behaviour comparison of a workspace's runnable build, its saved
result and how the rest of rc64 shows it.

The comparison itself is `rc64.trace.compare` (the machine recorder) and
`rc64.trace.compare_vice` (the emulator). Here: which build is compared (`restore` for a
snapshot, `pruned` for a cartridge, unless `--target` says), the refusal of a build made from
another source than the one on disk, the result in `.rc64/verify_run.json` (schema
`verify_run`) bound to the source digest like the byte gate's, and the lines `rc64 status`
and `docs/VERIFICATION.md` show, which say when the source has changed since.

Exit codes: 0 nothing differs, or only `timing` differences without `--strict`; 1 a
`behaviour` difference, or a `timing` one with `--strict`; 2 the comparison could not be made
or did not cover its frames (no build, a build of another source, a launcher that never
handed over, the original stopping where the machine has no ROM image).

A PRG input is not run: its build is the input byte for byte once the byte gate has passed
for the source on disk, and the command says so. When the gate has not, it says that instead
and exits 1: nothing shows the build is the input.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from rc64.render import manifest
from rc64.store import schema
from rc64.store.workspace import Workspace

FORMAT = 1
NAME = "verify_run.json"
SHOWN = 20  # differences printed by the command (the file keeps `compare.LISTED`)
_KINDS = (
    ("ram", "RAM bytes"),
    ("screen", "screen cells"),
    ("colour", "colour RAM cells"),
    ("register", "chip registers"),
)


def path(ws: Workspace) -> Path:
    return ws.dir / NAME


def _ranges(cells: list[int]) -> list[list[int]]:
    out: list[list[int]] = []
    for a in sorted(cells):
        if out and out[-1][1] == a:
            out[-1][1] = a + 1
        else:
            out.append([a, a + 1])
    return out


def run(
    ws: Workspace,
    target: str | None,
    frames: int,
    script: Any,
    backend: str,
    strict: bool = False,
    rom: dict[str, bytes] | None = None,
    opener: Any = None,
) -> dict[str, Any]:
    """Compare the build of `target` with the input and return the result as it is saved
    (nothing is written). `rom` and `opener` stand in for the installed ROM images and the
    emulator (tests). Raises `compare.CompareError`."""
    from rc64 import verify  # noqa: PLC0415
    from rc64.facts import Facts  # noqa: PLC0415
    from rc64.trace import compare, compare_machine  # noqa: PLC0415

    fmt = ws.program_format
    if fmt not in ("vsf", "crt"):
        raise compare.CompareError(
            "bad_input", f"the comparison runs snapshot and cartridge inputs, not {fmt}"
        )
    target = target or ("restore" if fmt == "vsf" else "pruned")
    if fmt == "crt" and target == "restore":
        raise compare.CompareError(
            "bad_target", "a cartridge has no restore build (its build is the cartridge): pruned"
        )
    b = compare.built(ws, target)
    digest, _changed = manifest.current(ws.root)
    if b.source_digest != digest:
        raise compare.CompareError(
            "stale_build",
            f"build/{b.path.name} was built from another source than the one on disk: "
            f"run `rc64 build --target {target}`",
        )
    rec = json.loads((ws.build_dir / f"{target}.json").read_text())
    if rec.get("sha256") != verify.sha256(b.data):
        raise compare.CompareError(
            "stale_build",
            f"build/{b.path.name} is not the file `rc64 build --target {target}` wrote",
        )
    notes: list[str] = []
    if backend == "vice":
        from rc64.trace import compare_vice  # noqa: PLC0415

        o, s, hand = compare_vice.run_vice(
            ws.input_path, fmt, b.path, frames, script, b.clobbered, opener or compare_vice.session
        )
    else:
        if rom is None:
            from rc64.load import roms  # noqa: PLC0415

            rom = roms.locate().images
            missing = [k for k in roms.KINDS if k not in rom]
            if missing:
                notes.append(
                    f"no {', '.join(missing)} ROM image: a run that enters one stops there"
                )
        data = ws.input_path.read_bytes()
        o, s, hand = compare_machine.run_machine(
            data, fmt, b.data, frames, rom, script, b.clobbered
        )
        notes.append("the build's clock is set to the original's at the handover")
    res = compare.result(
        o,
        s,
        hand,
        b.keep,
        b.clobbered,
        compare.routines(Facts.load(ws)),
        target,
        backend,
        frames,
        script,
        compare.unknown_cells(ws.input_path.read_bytes(), fmt),
    )
    verdict = res.verdict()
    timing, behaviour = res.count("timing"), res.count("behaviour")
    if verdict == "incomplete":
        status = "ERROR"
    elif behaviour or (strict and timing):
        status = "FAIL"
    else:
        status = "PASS"
    return {
        "format": FORMAT,
        "status": status,
        "verdict": verdict,
        "strict": strict,
        "target": target,
        "build": f"build/{b.path.name}",
        "build_sha256": rec["sha256"],
        "input": ws.input_path.name,
        "backend": backend,
        "frames": frames,
        "ran": res.ran,
        "script": res.script,
        "handover": res.handover,
        "stops": res.stops,
        "counts": {"behaviour": behaviour, "timing": timing},
        "compared": res.compared,
        "unrestored": {"cells": len(res.unrestored), "ranges": _ranges(res.unrestored)},
        "differences": [d.to_json() for d in res.diffs[: compare.LISTED]],
        "notes": notes + res.notes,
        "source_digest": digest,
    }


def save(ws: Workspace, result: dict[str, Any]) -> None:
    schema.validate(result, "verify_run")
    path(ws).write_text(json.dumps(result, indent=1) + "\n")


def load(ws: Workspace) -> dict[str, Any] | None:
    """The saved result with `applies` (is it of the source on disk?), or None."""
    p = path(ws)
    if not p.is_file():
        return None
    v: dict[str, Any] = json.loads(p.read_text())
    digest, _changed = manifest.current(ws.root)
    v["applies"] = bool(v.get("source_digest")) and v["source_digest"] == digest
    return v


# ---- showing it ----------------------------------------------------------------------------------


def _script(v: dict[str, Any]) -> str:
    return str(v["script"].get("source", "script")) if v.get("script") else "none"


def _what(v: dict[str, Any]) -> str:
    c = v["counts"]
    if v["verdict"] == "equal":
        return "nothing differs"
    return f"{c['behaviour']} behaviour, {c['timing']} timing differences"


def _writer(w: str | None) -> str:
    return w or "not written"


def report(v: dict[str, Any]) -> str:
    """The command's output: PASS, FAIL or ERROR first, then what was compared and found."""
    out = [
        f"{v['status']}  {v['target']} build against {v['input']}: {v['ran']} of {v['frames']} "
        f"frames on the {v['backend']} recorder, {_what(v)}"
    ]
    cmp_ = v["compared"]
    out.append(
        "  compared "
        + ", ".join(f"{cmp_.get(k, 0)} {label}" for k, label in _KINDS)
        + ", $00/$01, the registers at the handover and the PC's routine"
    )
    hand = v["handover"]
    if "steps" in hand and hand["steps"]:
        out.append(
            f"  handover at {hand['pc']} (SP {hand['sp']}) after {hand['steps']} launcher "
            "instructions"
        )
    un = v["unrestored"]
    if un["cells"]:
        spans = ", ".join(
            f"${s:04X}" + (f"-${e - 1:04X}" if e - s > 1 else "") for s, e in un["ranges"][:4]
        )
        out.append(
            f"  not compared: {un['cells']} cells the launcher cannot restore (its RTI frame "
            f"and trampoline) that neither run touched ({spans}"
            + (", ..." if len(un["ranges"]) > 4 else "")
            + ")"
        )
    for name in ("original", "build"):
        st = v["stops"][name]
        if st["reason"] != "frames":
            out.append(
                f"  the {name} stopped in frame {st['frame']}: {st['reason']} at {st['pc']}"
                + (f" ({st['detail']})" if st.get("detail") else "")
            )
    if v["verdict"] == "incomplete":
        out.append("  the original did not run its frames: the comparison is not complete")
    for d in v["differences"][:SHOWN]:
        line = (
            f"  {d['class']:9} {d['cell']} ({d['kind']}): original {d['original']}, "
            f"build {d['build']}"
        )
        if d["kind"] not in ("cpu", "run", "pc"):
            line += (
                f"; last written by {_writer(d['writer_original'])} / {_writer(d['writer_build'])}"
            )
        out.append(line + (f" ({d['note']})" if d.get("note") else ""))
    total = v["counts"]["behaviour"] + v["counts"]["timing"]
    if total > SHOWN:
        out.append(f"  ... {total - SHOWN} more (the first {len(v['differences'])} are saved)")
    if v["counts"]["timing"] and v["status"] == "PASS":
        out.append("  timing differences do not fail the comparison (--strict makes them)")
    out += [f"  note: {n}" for n in v["notes"]]
    return "\n".join(out)


def _summary(v: dict[str, Any]) -> str:
    return (
        f"{v['status']} {v['target']} build on the {v['backend']} recorder, {v['ran']} of "
        f"{v['frames']} frames, {_what(v)}"
    )


def status_lines(ws: Workspace) -> list[str]:
    """The `rc64 status` line; nothing when no comparison was run."""
    v = load(ws)
    if v is None:
        return []
    return [f"run: {_summary(v)}" + ("" if v["applies"] else " (stale: source changed since)")]


def markdown(ws: Workspace) -> list[str]:
    """The `VERIFICATION.md` section; nothing when no comparison was run."""
    v = load(ws)
    if v is None:
        return []
    c, cmp_, un = v["counts"], v["compared"], v["unrestored"]
    out = [
        "",
        "## Behaviour comparison",
        "",
        f"- result: {v['status']} ({_what(v)})",
        f"- build: `{v['build']}` ({v['target']}) against `{v['input']}`",
        f"- recorder: {v['backend']}; frames: {v['ran']} of {v['frames']}; "
        f"input script: {_script(v)}",
        "- compared: " + ", ".join(f"{cmp_.get(k, 0)} {label}" for k, label in _KINDS),
        f"- differences: behaviour {c['behaviour']}, timing {c['timing']}"
        + (" (timing differences fail it: --strict)" if v["strict"] else ""),
        f"- launcher cells neither run touched, not compared: {un['cells']}",
        f"- source digest it was made from: {v['source_digest'] or 'not recorded'}",
    ]
    if v["applies"]:
        out.append("- the rendered source is unchanged since: the result applies")
    else:
        out.append("- stale: the source has changed since, the result does not apply to it")
    for name in ("original", "build"):
        st = v["stops"][name]
        if st["reason"] != "frames":
            out.append(f"- the {name} stopped in frame {st['frame']}: {st['reason']} at {st['pc']}")
    out += [f"- note: {n}" for n in v["notes"]]
    if v["differences"]:
        out += [
            "",
            "| cell | kind | class | original | build | last writer (original) | "
            "last writer (build) |",
            "|---|---|---|---|---|---|---|",
        ]
        for d in v["differences"]:
            cells = [
                d["cell"],
                d["kind"],
                d["class"],
                d["original"],
                d["build"],
                _writer(d["writer_original"]),
                _writer(d["writer_build"]),
            ]
            out.append("| " + " | ".join(str(x).replace("|", "/") for x in cells) + " |")
        total = c["behaviour"] + c["timing"]
        if total > len(v["differences"]):
            out += ["", f"The first {len(v['differences'])} of {total} differences."]
    return out


# ---- the command ---------------------------------------------------------------------------------


def command(ws: Workspace, args: argparse.Namespace) -> int:
    from rc64.trace import compare, inputs  # noqa: PLC0415

    if ws.program_format == "prg":
        from rc64.render import verification  # noqa: PLC0415

        g = verification.gate(ws)
        if g["status"] == "PASS" and g["applies"]:
            print(
                "the build is the input byte for byte (the byte gate passed for this source): "
                "nothing to run"
            )
            return 0
        print(
            "a PRG's build is the input once the byte gate passes, and it has not passed for "
            "the source on disk: run `rc64 verify`",
            file=sys.stderr,
        )
        return 1
    if args.frames < 1:
        print("rc64 verify: a comparison is at least one frame", file=sys.stderr)
        return 2
    script = None
    if args.input:
        try:
            script = inputs.load(Path(args.input))
        except inputs.ScriptError as exc:
            print(f"rc64 verify: {exc}", file=sys.stderr)
            return 2
    try:
        result = run(ws, args.target, args.frames, script, args.backend, args.strict)
    except compare.CompareError as exc:
        print(f"rc64 verify: {exc}", file=sys.stderr)
        return 2
    save(ws, result)
    print(report(result))
    return {"PASS": 0, "FAIL": 1, "ERROR": 2}[result["status"]]
