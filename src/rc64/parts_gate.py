"""Build, verify and status over a disk or tape image's parts (disk-parts design P7, re-check
R9): `rc64 build` and `rc64 verify` at the container workspace's root act on the boot file and
on every part workspace (`parts/<NAME>/`), one line per file; the container gate writes each
built file back over its own bytes in a copy of the image (`disk.rebuild`) and compares the
whole image's SHA-256 with the input's. Inside a part workspace the commands act on it alone.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from rc64 import parts
from rc64.load import disk
from rc64.store.workspace import Workspace

SUMMARY = "parts.json"  # `.rc64/parts.json`: the last container run (tools only)


def part_workspaces(ws: Workspace) -> list[tuple[parts.Part, Workspace]]:
    """The analysed files of the last container run, with their workspaces (not those whose
    analysis stopped at a packer signature: they stay raw bytes until unpacked)."""
    out = []
    for p in load_plan(ws):
        if p.dir is not None:
            pw = parts.part_workspace(ws, p)
            if pw.exists() and stopped(pw) is None:
                out.append((p, pw))
    return out


def stopped(pw: Workspace) -> str | None:
    """Why the part's last analysis stopped after the load stage (a packed file), if it did."""
    if not pw.facts_path.is_file():
        return None
    _recs, meta = pw.read_facts()
    got = meta.get("stopped")
    return str(got) if got else None


def save(ws: Workspace, cr: parts.ContainerRun) -> None:
    obj = {
        "rounds": cr.rounds,
        "still_changing": cr.still_changing,
        "log": cr.log,
        "files": [p.__dict__ for p in cr.parts],
    }
    (ws.dir / SUMMARY).write_text(json.dumps(obj, indent=1) + "\n")


def load_summary(ws: Workspace) -> dict[str, Any] | None:
    p = ws.dir / SUMMARY
    return json.loads(p.read_text()) if p.is_file() else None


def load_plan(ws: Workspace) -> list[parts.Part]:
    s = load_summary(ws)
    return [parts.Part(**f) for f in s["files"]] if s is not None else []


def where(p: parts.Part) -> str:
    return f"${p.load:04X}" if p.load is not None else "-"


@dataclass
class ContainerVerify:
    lines: list[str] = field(default_factory=list)
    ok: bool = True
    rebuilt: Path | None = None


def verify(ws: Workspace, boot_status: str) -> ContainerVerify:
    """Every part's gate, then the container rebuilt from the built files (the boot file's gate
    has run: `boot_status`)."""
    from rc64 import pipeline  # noqa: PLC0415

    out = ContainerVerify(ok=boot_status == "PASS")
    proj = ws.project()
    box = proj["container"]
    out.lines.append(f"{box['boot']}  boot  {boot_status}")
    built: dict[int, bytes] = {}
    if boot_status == "PASS":
        built[int(box["boot_index"])] = (ws.build_dir / "main.prg").read_bytes()
    for p in load_plan(ws):
        why = stopped(parts.part_workspace(ws, p)) if p.dir is not None else None
        if why is not None:
            out.lines.append(f"{p.file}  {where(p)}  {p.role}  kept as raw bytes ({why})")
    for p, pw in part_workspaces(ws):
        if pw.facts_stale() or not pw.main_asm.is_file():
            out.lines.append(f"{p.file}  {where(p)}  {p.role}  not built")
            out.ok = False
            continue
        wv = pipeline.verify_workspace(pw)
        status = wv.result.status.name
        out.lines.append(f"{p.file}  {where(p)}  {p.role}  {status}")
        if status == "PASS":
            built[p.index] = (pw.build_dir / "main.prg").read_bytes()
        else:
            out.ok = False
    if not out.ok:
        out.lines.append(f"{proj['format']}: not rebuilt (a file above did not pass)")
        return out
    data = ws.input_path.read_bytes()
    try:
        image = disk.rebuild(data, built)
    except disk.DiskError as exc:
        out.ok = False
        out.lines.append(f"{proj['format']}: not rebuilt ({exc})")
        return out
    sha = hashlib.sha256(image).hexdigest()
    out.rebuilt = ws.build_dir / f"container.{proj['format']}"
    out.rebuilt.write_bytes(image)
    same = sha == proj["sha256"]
    out.ok = same
    out.lines.append(
        f"{proj['format']}: rebuilt from {len(built)} built files, "
        + ("identical" if same else "DIFFERS")
        + f" (SHA-256 {sha})"
    )
    return out


def status_lines(ws: Workspace) -> list[str]:
    """The parts of a container workspace (`rc64 status`)."""
    s = load_summary(ws)
    if s is None:
        return ["parts: none yet (`rc64 analyze` makes them)"]
    lines = [
        f"parts: {s['rounds']} outer rounds"
        + (f", still changing: {', '.join(s['still_changing'])}" if s["still_changing"] else "")
    ]
    for f in s["files"]:
        p = parts.Part(**f)
        if p.dir is None:
            why = p.note or p.why
            lines.append(f"  {p.file:18} {p.role:11} {why}")
            continue
        pw = parts.part_workspace(ws, p)
        vj = pw.build_dir / "verify.json"
        gate = json.loads(vj.read_text())["status"] if vj.is_file() else "not run"
        held = stopped(pw)
        if held is not None:
            gate = f"none ({held}: kept as raw bytes until `rc64 unpack`)"
        by = (
            f"loaded by {pw.project()['part_of'].get('loaded_by')}"
            if p.sites
            else "nothing loads it"
        )
        sites = ", ".join(p.sites) or "-"
        lines.append(
            f"  {p.file:18} {p.role:11} {where(p)}  {by} at {sites} ({p.authority}), "
            f"gate {gate}: parts/{p.dir}/"
        )
    return lines
