"""The route rule of `rc64 load` (load-to-run design L2, L3, L7, L8): how an input gets into
the machine state where its program runs, each choice with its reason and sites, and the
provenance a workspace keeps of it.

In order:

1. `as_is` for a snapshot, cartridge, tune, monitor dump or raw binary: it is analysed as it is.
2. `unpack` for a PRG (or a disk's boot file) with a `packed_input` the load stage writes:
   `derived` (a packer signature), or `inferred` from the payload's shape when the unpack then
   finds the program (rc64's own machine decides; a refusal leaves the input as it is).
3. `boot_run` when a disk is given and the analysis finds a load it cannot follow (`reasons`), or
   the unpack stops at a KERNAL device call: VICE boots the disk with a real drive.
4. otherwise `as_is` (a disk goes the `disk-parts` way: the boot file and the parts it names).

A load static analysis cannot follow: a `part_load` with no name, a `drive_command` (one whose
name is known and runs no drive code, such as `S0:SCORES`, is none), a `serial_bus` store that
pulls a line with a known 1, a transfer into code the input does not load and no load covers
(`rejected_target` `not_loaded`: BASIC that pokes a loader and `SYS`es it, a runtime that loads
through its own tables), and a PRG file opened and read byte by byte (a loader of its own:
where the bytes go is the program's choice).
"""

from __future__ import annotations

import hashlib
import json
import shlex
import shutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from rc64.analyze.util import parse_hex
from rc64.load import p00
from rc64.store.records import Record
from rc64.store.workspace import Workspace

AS_IS_FORMATS = ("vsf", "crt", "cartrom", "sid", "mondump", "raw")
LOADED = "loaded"  # `<workspace>/loaded/`: the program as it runs, beside a disk's workspace
REQUEST = "requests/boot.json"  # under `.rc64/`
EXIT_BOOT_NEEDED = 4


@dataclass
class Reason:
    kind: str
    why: str
    sites: list[str] = field(default_factory=list)
    records: list[str] = field(default_factory=list)
    authority: str = "derived"

    def to_json(self) -> dict[str, Any]:
        return dict(self.__dict__)


def packed(recs: list[Record]) -> Record | None:
    """The `packed_input` that sends a program to the unpack route, if any."""
    for r in recs:
        if r.type == "packed_input" and (r.authority == "derived" or r.data.get("basis")):
            return r
    return None


def reasons(recs: list[Record]) -> list[Reason]:
    """The loads static analysis cannot follow, from a boot file's facts."""
    out: list[Reason] = []
    loads = [r for r in recs if r.type == "part_load"]
    for r in loads:
        if r.data.get("name") is None:
            out.append(Reason(
                "part_name_unknown",
                f"the {r.data['how'].upper()} at {r.data['site']} takes a name static analysis "
                "cannot read", [r.data["site"]], [r.id], r.authority,
            ))  # fmt: skip
    files = {}
    for r in recs:
        if r.type == "disk":
            files = {int(f["index"]): f for f in r.data["files"]}
    for r in loads:
        f = files.get(r.data.get("file_index") or -1)
        if r.data["how"] == "open" and f is not None and f["type"] == "PRG":
            out.append(Reason(
                "byte_load",
                f"the OPEN at {r.data['site']} reads the program file {f['name']!r} byte by "
                "byte: a loader of its own, whose destination static analysis does not follow",
                [r.data["site"]], [r.id], r.authority,
            ))  # fmt: skip
    for r in recs:
        if r.type == "drive_command" and not (r.data.get("command") is None and r.data.get("name")):
            what = r.data.get("command") or "a command"
            at = r.data.get("site") or r.data.get("at")
            out.append(Reason(
                "drive_command", f"{what} to the drive's command channel at {at}"
                + (f" (drive address {r.data['address']})" if r.data.get("address") else ""),
                [str(at)], [r.id], r.authority,
            ))  # fmt: skip
    # a store that only releases the lines (`lda #$03 / sta $dd00` for a VIC bank), or one whose
    # bus bits are unknown (a saved port value restored) sends nothing the analysis can see:
    # the route wants a store that pulls a line with a known 1
    bus = [r for r in recs if r.type == "serial_bus" and r.data.get("sets")]
    if bus:
        out.append(Reason(
            "serial_bus", "stores that drive the serial bus itself (a fast loader) at "
            + ", ".join(r.data["site"] for r in bus[:8]),
            [r.data["site"] for r in bus], [r.id for r in bus],
            "derived" if any(r.authority != "inferred" for r in bus) else "inferred",
        ))  # fmt: skip
    spans = [
        (parse_hex(r.data["range"][0]), parse_hex(r.data["range"][1]))
        for r in loads
        if r.data.get("range")
    ]
    for r in recs:
        if r.type != "rejected_target" or r.data.get("why") != "not_loaded":
            continue
        t = parse_hex(r.data["addr"])
        if any(s <= t < e for s, e in spans):
            continue
        src = r.data.get("from") or "the BASIC SYS"
        out.append(Reason(
            "target_not_loaded",
            f"{src} transfers to {r.data['addr']}, which the input does not load and no load "
            "static analysis follows covers", [r.data["addr"]], [r.id], r.authority,
        ))  # fmt: skip
    return out


# ---- provenance ---------------------------------------------------------------------------------


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def keep_original(ws: Workspace, name: str, data: bytes) -> dict[str, Any]:
    """Keep the original file under `.rc64/input/original/`; its entry for `provenance`."""
    d = ws.dir / "input" / "original"
    d.mkdir(parents=True, exist_ok=True)
    (d / name).write_bytes(data)
    return {"file": name, "path": f"input/original/{name}", "sha256": sha256(data)}


FROM_P00 = "rc64 init"  # the tool of the provenance `take_p00` writes


def take_p00(ws: Workspace, name: str, data: bytes) -> str:
    """The workspace's input was the program in a P00 file: keep that file and its C64 name."""
    got = p00.read(name, data)
    set_provenance(ws, {"route": "as_is", "tool": FROM_P00, "reasons": [], "c64_name": got.name,
                        "why": "the program in a P00 file, without its header",
                        "original": keep_original(ws, name, data)})  # fmt: skip
    return got.name


def set_provenance(ws: Workspace, prov: dict[str, Any]) -> None:
    proj = ws.project()
    old = proj.get("provenance") or {}
    if "c64_name" in old:  # (a P00 file's: the workspace still comes from that file)
        prov = {"c64_name": old["c64_name"], "original": old["original"], **prov}
    proj["provenance"] = prov
    ws.write_json(ws.project_path, proj, "project")


def provenance(ws: Workspace) -> dict[str, Any] | None:
    got: dict[str, Any] | None = ws.project().get("provenance")
    return got


def settle_text(missing: list[str]) -> str:
    """What settles `boot_run_needed`: the tools missing here, or (all found: the run itself
    ran and ended with no snapshot, or failed) a rerun with more room or a snapshot by hand."""
    if missing:
        return f"run the boot run in `.rc64/{REQUEST}` on a machine with {', '.join(missing)}"
    return (f"the tools are here and the boot run ran: rerun `.rc64/{REQUEST}`'s command with a "
            "larger --max-frames or --wall, or analyse a snapshot taken by hand")  # fmt: skip


def request(
    ws: Workspace, original: Path, why: str, settings: dict[str, Any], missing: list[str]
) -> Path:
    """`.rc64/requests/boot.json`: the boot run a person can start where the tools are;
    `needs`: the tools missing here (none when the run ran and gave no snapshot)."""
    out = ws.dir / REQUEST
    out.parent.mkdir(parents=True, exist_ok=True)
    cmd = f"rc64 load {shlex.quote(str(ws.root))} {shlex.quote(str(original))} --boot-run --force"
    body = {
        "kind": "boot_run",
        "why": why,
        "command": cmd,
        "input": str(original),
        "needs": missing,
        "settle": settle_text(missing),
        "settings": settings,
    }
    out.write_text(json.dumps(body, indent=1) + "\n")
    return out


def needed(why: str, reasons_: list[Reason], missing: list[str]) -> dict[str, Any]:
    """The `boot_run_needed` open question, kept in `provenance` so every analysis lists it."""
    return {
        "id": "unknown.load:boot_run_needed:input",
        "kind": "boot_run_needed",
        "where": "input",
        "why": f"the loading needs a boot run with a real drive, which did not run: {why}",
        "settle": settle_text(missing),
        "by": "rc64 load",
        "authority": "derived",
        "detail": {"reasons": [r.to_json() for r in reasons_]},
    }


def open_questions(ws: Workspace) -> list[dict[str, Any]]:
    """The open questions `rc64 load` left in `provenance` (`pipeline` adds them to
    `unknowns.json` after every analysis)."""
    prov = provenance(ws) or {}
    return list(prov.get("open") or [])


def make_loaded(
    root: Workspace, snap: bytes, name: str, original: tuple[str, bytes], prov: dict[str, Any]
) -> Workspace:
    """The workspace of the program as it runs (`<root>/loaded/`): the snapshot as its input,
    the original kept, the provenance recorded."""
    lw = Workspace(root.root / LOADED)
    if lw.root.exists():
        shutil.rmtree(lw.root)
    lw.root.mkdir(parents=True)
    src = lw.root / name
    src.write_bytes(snap)
    lw.init(src, "vsf", None, [], force=True)
    src.unlink()
    prov = {**prov, "original": keep_original(lw, *original)}
    set_provenance(lw, prov)
    return lw


def status_lines(ws: Workspace) -> list[str]:
    """Where the input came from (`rc64 status`)."""
    prov = provenance(ws)
    if prov is None:
        return []
    lines = [f"route {prov['route']}: {prov.get('why') or ''}".rstrip(": ")]
    for r in prov.get("reasons") or []:
        lines.append(f"  reason {r['kind']} ({r['authority']}): {r['why']}")
    if prov.get("c64_name"):
        lines.append(f"  C64 file name {prov['c64_name']}")
    orig = prov.get("original")
    if orig:
        lines.append(f"  original {orig['file']} sha256 {orig['sha256']} ({orig['path']})")
    run = prov.get("boot_run")
    if run and run.get("kept"):
        lines.append(
            f"  boot run: {run['frames']} frames, settled at frame {run['settle_frame']}, "
            f"picture {prov.get('picture')}"
        )
    if prov.get("loaded"):
        lines.append(f"  the program as it runs: {prov['loaded']}/ ({prov.get('loaded_route')})")
    for q in prov.get("open") or []:
        lines.append(f"  open question {q['kind']}: {q['why']}")
        lines.append(f"    settle: {q['settle']}")
    return lines
