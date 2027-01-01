"""The workspace made from the start, and the record of the search.

`apply` makes the machine at the hand-over the workspace's input: a snapshot whose PC is the
program's first instruction. The original file stays under `.rc64/input/original/`, and the
answer store, the logs and the run's own files are left alone. Facts of the earlier input go,
because they describe another program. `record` writes `_program.start` and `docs/start.md`.
"""

from __future__ import annotations

import hashlib
import shutil
from pathlib import Path
from typing import Any

from rc64 import boot_route as br
from rc64.ai.answers import now
from rc64.analyze.util import hx
from rc64.semantics.lock import locked
from rc64.semantics.lock import write as write_semantics
from rc64.start import idle, proof
from rc64.start.path import safe
from rc64.start.search import Search
from rc64.store.workspace import Workspace

ROUTE = "program_start"
CARTRIDGE = "cartridge"  # the file was a copy of one
CANNOT_TELL = (
    "changes made to the program before it was packed: only the earlier stages' own writes can be "
    "seen, and there is no unchanged original to compare with"
)


class WriteError(RuntimeError):
    pass


def named(ws: Workspace) -> bool:
    """The workspace holds names a person or a model gave (another input would orphan them)."""
    return bool(ws.semantics_records())


def spans(left: list[tuple[int, int]]) -> list[list[str]]:
    return [[hx(a), hx(b)] for a, b in left]


def provenance(s: Search, by: str, why: str, got: dict[str, Any], start: str,
               answer: dict[str, Any] | None) -> dict[str, Any]:  # fmt: skip
    path = s.path()
    said = {x["id"]: x for x in (answer or {}).get("stages") or []}
    stages = []
    for h in path["handovers"]:
        if h["step"] > got["step"]:
            break
        stages.append({k: h[k] for k in ("id", "from", "to", "how", "kind", "frame", "written")}
                      | _said(said, h["id"]))  # fmt: skip
    screens = [
        {"id": r["id"], "frame": r["frame"], "text": r["text"], "picture": _picture(r),
         "before_start": r["step"] <= got["step"], **_said(said, r["id"])}
        for r in path["rests"]
    ]  # fmt: skip
    others = _other_files(s, path["files"])
    after = [f for f in path["files"][_files_at(path, got["step"]) :]]
    return {
        "route": ROUTE, "tool": "rc64 start", "why": why, "chosen_by": by,
        "entry": hx(got["pc"]), "start": start, "frame": got["frame"], "step": got["step"],
        "stages": stages, "screens": screens, "answers": s.answers, "script": path["script"],
        "proof": got["proof"], "left_behind": spans(got["left_seen"]),
        "not_loaded": spans(got["left"]),
        "changes": {"pokes": got["pokes"], "opposite_answers": got["opposite"],
                    "cannot_tell": CANNOT_TELL},
        **({"loads_after_start": after} if after else {}),
        **({"other_files": others} if others else {}),
    }  # fmt: skip


def _picture(r: dict[str, Any]) -> str | None:
    """A screen's picture; none where only one that may be wrong could be drawn."""
    return None if r.get("doubt") and not r["picture_by"] else f"start/{r['picture']}"


def _other_files(s: Search, loaded: list[str]) -> list[str]:
    """The disk's files the path never loaded: a separate program, a page of notes, or a part
    the program loads later. A path with a stretch in VICE cannot tell which files that read."""
    if s.box is None or s.legs:
        return []
    boot = (s.ws.project().get("container") or {}).get("boot")
    first = s.box.box.boot(boot or (s.ws.project().get("provenance") or {}).get("boot"))
    return [e.text for e in s.box.box.entries if e is not first and e.text not in loaded]


def _said(said: dict[str, Any], i: str) -> dict[str, Any]:
    return {"what": said[i]["what"], "note": said[i]["why"]} if i in said else {}


def _files_at(path: dict[str, Any], step: int) -> int:
    got = [h["files_before"] for h in path["handovers"] if h["step"] <= step]
    return int(got[-1]) if got else 0


def apply(s: Search, prov: dict[str, Any], got: dict[str, Any]) -> None:
    """Swap the workspace's input for the machine at the start, or for the cartridge the file
    was a copy of (`got["crt"]`)."""
    ws = s.ws
    proj = ws.project()
    old = proj.get("provenance") or {}
    if old.get("original"):
        prov["original"] = old["original"]
        boot = old.get("boot")
    else:
        prov["original"] = br.keep_original(ws, s.name, s.data)
        boot = (proj.get("container") or {}).get("boot")
    if boot:
        prov["boot"] = boot
    if old.get("c64_name"):
        prov["c64_name"] = old["c64_name"]
    origin = {"tool": "rc64 start", "route": ROUTE, "input": s.name, "entry": prov["entry"],
              "input_sha256": hashlib.sha256(s.data).hexdigest(),
              **({"changes": got["pokes"]} if got["pokes"] else {})}  # fmt: skip
    fmt = "crt" if "crt" in got else "vsf"
    snap = got.get("crt") or proof.snapshot(got["machine"], got["left"], False, origin)
    name = f"{safe(Path(s.name).stem)}.{fmt}"
    (ws.dir / "input" / name).write_bytes(snap)
    for k in ("container", "load_address"):
        proj.pop(k, None)
    proj.update(input=f"input/{name}", format=fmt, sha256=hashlib.sha256(snap).hexdigest(),
                size=len(snap), provenance=prov,
                load_address="$8000" if fmt == "crt" else None)  # fmt: skip
    ws.write_json(ws.project_path, proj, "project")
    for p in (ws.dir / "input").iterdir():
        if p.is_file() and p.name != name:
            p.unlink()  # (the original is under `input/original/`)
    ws.write_json(ws.directives_path, {"entries": []}, "directives")
    for p in (ws.facts_path, ws.journal_path, ws.unknowns_path):
        p.unlink(missing_ok=True)
    for d in (ws.parts_dir, ws.dir / "profile", ws.root / br.LOADED):
        if d.is_dir():
            shutil.rmtree(d)


def record(ws: Workspace, body: dict[str, Any]) -> dict[str, Any]:
    """`_program.start`: the search's result, with the versions before it."""
    with locked(ws):
        sem = ws.semantics()
        program = dict(sem.get("_program", {}))
        old = program.get("start")
        hist = [*old.get("history", []), {k: old[k] for k in ("version", "status", "written")}
                ] if old else []  # fmt: skip
        rec = {"version": len(hist) + 1, "written": now(), **body, "history": hist}
        program["start"] = rec
        sem["_program"] = program
        write_semantics(ws, sem)
    if body["status"] != "clean":
        p = ws.docs_dir / "start.md"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(start_md(rec, ws.project().get("provenance") or {}), encoding="utf-8")
    return rec


def body(status: str, by: str, why: str, **more: Any) -> dict[str, Any]:
    """`status`: `clean` (nothing in front), `started` (the workspace starts at the hand-over) or
    `fallback` (no proven start: the workspace is as the load left it, or as the free rule has
    it)."""
    return {"status": status, "chosen_by": by, "why": why, **more}


def _runs(differs: list[dict[str, str]]) -> list[tuple[str, str, str, str]]:
    """Neighbouring bytes as one: (first, last, the bytes as given, with the other answer)."""
    out: list[list[str]] = []
    for d in differs:
        at, given, other = d["addr"], d["given"][1:], d["opposite"][1:]
        if out and int(out[-1][1][1:], 16) + 1 == int(at[1:], 16):
            out[-1] = [out[-1][0], at, f"{out[-1][2]} {given}", f"{out[-1][3]} {other}"]
        else:
            out.append([at, at, given, other])
    return [(a, b, g, o) for a, b, g, o in out]


def _cartridge_md(rec: dict[str, Any], prov: dict[str, Any]) -> str:
    c = prov["cartridge"]
    out = ["# Where the program starts", "", f"{rec['why']}.", "",
           f"The original file is `.rc64/{prov['original']['path']}` "
           f"(SHA-256 `{prov['original']['sha256']}`).", ""]  # fmt: skip
    if c["cold_start"]["found"] != c["cold_start"]["set"]:
        out += [f"The cartridge's cold-start word at `$8000` held `{c['cold_start']['found']}`, "
                f"where nothing starts; it is `{c['cold_start']['set']}` again, the first "
                "instruction the file enters.", ""]  # fmt: skip
    out += ["## The proof", "", "The cartridge was run from power-on. It showed:", ""]
    return "\n".join([*out, *_shown(prov["proof"]), ""])


def _shown(pr: dict[str, Any]) -> list[str]:
    return [f"- {r['rest']} after {r['frame']} frames: {r['picture']:.1%} of the picture "
            f"and {r['text']:.1%} of the text are the same" for r in pr["rests"]]  # fmt: skip


def start_md(rec: dict[str, Any], prov: dict[str, Any]) -> str:
    """The search for people: where the program starts and what ran before it."""
    out = ["# Where the program starts", ""]
    if prov.get("route") == CARTRIDGE:
        return _cartridge_md(rec, prov)
    if prov.get("route") != ROUTE:
        return "\n".join([*out, f"No start was set: {rec['why']}.", ""])
    out += [
        f"The program is taken from the machine at `{prov['entry']}`, before its first "
        f"instruction ran. Chosen by {rec['chosen_by']}: {rec['why']}", "",
        f"The original file is `.rc64/{prov['original']['path']}` "
        f"(SHA-256 `{prov['original']['sha256']}`)"
        + (f", named `{prov['c64_name']}` on the C64." if prov.get("c64_name") else "."),
        "", "## What ran before it", "",
    ]  # fmt: skip
    rows = [(h["frame"], 0, f"`{h['from']}` hands over to `{h['to']}` at frame {h['frame']}", h)
            for h in prov["stages"]]  # fmt: skip
    rows += [(r["frame"], 1, f"a screen at frame {r['frame']} ({'; '.join(r['text'][:3])})", r)
             for r in prov["screens"] if r["before_start"]]  # fmt: skip
    for _f, _k, text, x in sorted(rows, key=lambda t: t[:2]):
        note = f": {x['what']}. {x['note']}" if x.get("what") else ""
        out.append(f"- {x['id']}: {text}{note}")
    if prov["answers"]:
        out += ["", "## The answers given", ""]
        for a in prov["answers"]:
            did = "pressed " + ", ".join(a["keys"]) if a["do"] == "press" else "waited"
            said = [t if t[-1] in ".?!" else t + "." for t in (a.get("asks"), a.get("why")) if t]
            out.append(" ".join([f"- {a['rest']}: {did}.", *said]))
    ch = prov["changes"]
    out += ["", "## What the earlier stages changed", ""]
    out += [f"- `{p['addr']}`: `{p['before']}` became `{p['after']}`, written by the code at "
            f"`{p['by']}`" for p in ch["pokes"]]  # fmt: skip
    if ch["pokes"]:
        out.append("- The source marks these places with what it held, and marks a "
                   "routine that only they lead to as added code.")  # fmt: skip
    for o in ch["opposite_answers"]:
        keys = ", ".join(o["keys"])
        if not o["reached"]:
            out.append(f"- Answering {o['rest']} with {keys} did not reach the program.")
        for a, b, given, other in _runs(o["differs"]):
            where = f"`{a}`" if a == b else f"`{a}`-`{b}`"
            out.append(f"- {where}: `{given}`; with {o['rest']} answered {keys}: `{other}`")
    if not ch["pokes"] and not any(o["differs"] for o in ch["opposite_answers"]):
        out.append("- No change was seen.")
    out.append(f"- Cannot tell: {ch['cannot_tell']}.")
    if prov["not_loaded"]:
        out += ["", "## Memory the earlier stages left", "",
                "Not part of the program and left out of the source: "
                + ", ".join(f"`{a}`-`{b}`" for a, b in prov["not_loaded"]) + " (ends "
                "exclusive)."]  # fmt: skip
    if prov.get("loads_after_start"):
        out += ["", "The program loads more files after its start: "
                + ", ".join(prov["loads_after_start"]) + ". They are on the original disk and "
                "not in this workspace."]  # fmt: skip
    if prov.get("other_files"):
        names = ", ".join(f"`{f}`" for f in prov["other_files"])
        out += ["", "Never loaded on the way to the program or in the time looked at, so no part "
                f"of this workspace: {names}."]  # fmt: skip
    if prov.get("idle"):
        out += ["", "## On its own", ""]
        said = prov["idle"].get("says")
        if said:
            out += [f"The program {idle.WHAT[said['what']]}. {said['says']}", ""]
        out += [*idle.lines(prov["idle"]), "", f"Pictures ({prov['idle']['pictures_by']}):", ""]
        out += [f"- frame {r['frame']}: `.rc64/start/{r['picture']}`"
                for r in prov["idle"]["screens"]]  # fmt: skip
    out += [
        "",
        "## The proof",
        "",
        "The saved machine was run on its own with the same input. It showed:",
        "",
    ]
    out += [*_shown(prov["proof"]), ""]
    return "\n".join(out)
