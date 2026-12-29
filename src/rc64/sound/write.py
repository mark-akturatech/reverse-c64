"""The sound export's files: the `.sid`, the track list, the song
lengths, the converter and `docs/SOUND.md`, and `_program.sound` in the semantics.
"""

from __future__ import annotations

import copy
import hashlib
import json
import re
from typing import Any

from rc64.ai.answers import now
from rc64.facts import Facts
from rc64.semantics import rewritten, setter
from rc64.store.workspace import Workspace

RESOURCES = "resources"
DOC = "docs/SOUND.md"
PAL_FPS, NTSC_FPS = 50.125, 59.826
PROOF = "ai/sound/proof.json"  # under .rc64/
LIVE = "ai/sound/live.json"
TAIL_S = 1.0  # a one-shot's release after its last frame, in the song lengths
LOOP_S = 4.0  # a looping effect plays whole passes for at least this long


def current(sem: dict[str, Any]) -> dict[str, Any] | None:
    rec = (sem.get("_program") or {}).get("sound")
    return rec if isinstance(rec, dict) else None


def program_name(ws: Workspace, sem: dict[str, Any]) -> str:
    """`<program>` in the file names: the identified title in snake case, else the
    workspace's directory name."""
    ov = (sem.get("_program") or {}).get("overview")
    title = ((ov or {}).get("identification") or {}).get("title") if isinstance(ov, dict) else None
    slug = re.sub(r"[^a-z0-9]+", "_", str(title or "").lower()).strip("_")
    return slug or re.sub(r"[^a-z0-9]+", "_", ws.root.name.lower()).strip("_") or "program"


def seconds(frames: int, clock: str) -> float:
    return frames / (NTSC_FPS if clock == "NTSC" else PAL_FPS)


def mmss(frames: int, clock: str, millis: bool = False) -> str:
    s = seconds(frames, clock)
    m, r = divmod(s, 60)
    return f"{int(m)}:{r:06.3f}" if millis else f"{int(m)}:{r:04.1f}"


def track_rows(answer: dict[str, Any]) -> list[dict[str, Any]]:
    by = {s["id"]: s for s in answer["sounds"]}
    clock = answer["sid"]["clock"]
    out = []
    for t in answer["tracks"]:
        s = by[t["sound"]]
        out.append({
            "song": t["song"], "name": s["name"], "kind": s["kind"], "group": s["group"],
            "trigger": s.get("trigger") or "", "sites": s.get("sites") or [],
            "voices": s.get("voices") or [], "loops": bool(s.get("loops")),
            "frames": s["frames"], "length": mmss(int(s["frames"]), clock),
            "phase": s.get("phase") or "", "sound": s["id"],
        })  # fmt: skip
    return out


def tracks_md(answer: dict[str, Any], name: str, proof: list[str]) -> str:
    hd = answer["sid"]
    rows = track_rows(answer)
    lines = [
        f"# {hd['title']}: track list",
        "",
        f"`{name}.sid` ({'RSID' if hd.get('rsid') else 'PSID'}, {hd['clock']}, SID {hd['model']}"
        f"): {len(rows)} songs. The format has no names per song, so this list is the index. "
        "Lengths are one pass (a looping sound repeats after it). The `.songlengths` file adds a "
        f"second for a one-shot's release and gives a loop at least {LOOP_S:g} seconds.",
        "",
        "| # | name | group | trigger | length | loops | voices |",
        "|---|---|---|---|---|---|---|",
    ]
    for r in rows:
        lines.append(f"| {r['song']} | {r['name']} | {r['group']} | {r['trigger']} | "
                     f"{r['length']} ({r['frames']} frames) | {'yes' if r['loops'] else 'no'} | "
                     f"{', '.join(str(v) for v in r['voices']) or '-'} |")  # fmt: skip
    rest = [s for s in answer["sounds"] if s.get("status") != "exported"]
    if rest:
        lines += ["", "## Not in the file", ""]
        for s in rest:
            lines.append(f"- {s['name']} ({s['status']}): {s.get('why') or s.get('trigger') or ''}")
    if answer.get("notes"):
        lines += ["", "## Notes", "", *(f"- {n}" for n in answer["notes"])]
    lines += ["", "## Proof", "", *proof]
    return "\n".join(lines) + "\n"


def proof_lines(proof: dict[str, Any]) -> list[str]:
    out = [f"Frame-by-frame SID writes, export against the program's own code on "
           f"{proof.get('backend')} ({proof.get('date')}):", ""]  # fmt: skip
    for r in proof.get("rows") or []:
        if r.get("error"):
            out.append(f"- song {r['song']}: not run: {r['error']}")
            continue
        verdict = "match" if r.get("match") else "DIFFERS"
        out.append(f"- song {r['song']}: {verdict}, {r['matched']} of {r['frames']} frames, "
                   f"init {'same' if r['init_same'] else 'differs'}"
                   + (f"; expected ({', '.join(r['expect']['registers'])}): "
                      f"{r['expect']['why']}" if r.get("expect") else ""))  # fmt: skip
        for d in (r.get("differences") or [])[:3]:
            out.append(f"  - frame {d['frame']}: export `{d['export']}`, reference "
                       f"`{d['reference']}`")  # fmt: skip
        if r.get("export_stop") or r.get("reference_stop"):
            out.append(f"  - stopped: {r.get('export_stop') or r.get('reference_stop')}")
    return out


def play_frames(row: dict[str, Any], clock: str) -> int:
    """How long a player should play the song: its length and a release tail, or whole passes
    of a loop."""
    fps = NTSC_FPS if clock == "NTSC" else PAL_FPS
    n = int(row["frames"])
    if not row["loops"]:
        return n + round(TAIL_S * fps)
    return n * max(1, -(-round(LOOP_S * fps) // n))


def live_lines(runs: list[dict[str, Any]]) -> list[str]:
    """What the program was heard playing on its own: the runs, then per song every run that
    played it whole, else the one that played the most of it."""
    out = ["", "The program running on its own, no recipe:", ""]
    for run in runs:
        stop = f"; stopped: {run['stop']}" if run["stop"] else ""
        out.append(f"- {run['script']} on {run['backend']}, {run['frames']} frames{stop}")
    out.append("")
    heard: dict[int, list[tuple[dict[str, Any], str]]] = {}
    for run in runs:
        for r in run["rows"]:
            heard.setdefault(int(r["song"]), []).append((r, f"{run['script']}, {run['backend']}"))
    for song, got in sorted(heard.items()):
        whole = [f"{where}, frame {r['at_frame']}" for r, where in got if r["heard"]]
        r, where = max(got, key=lambda x: int(x[0]["matched"]))
        if whole:
            text = f"heard whole ({'; '.join(whole)})"
        elif r["matched"]:
            text = (f"heard in part ({where}, frame {r['at_frame']}): {r['matched']} of "
                    f"{r['frames']} frames alike")  # fmt: skip
            if r.get("then"):
                text += f"; then the program writes `{r['then']['program']}`"
        else:
            text = "not heard"
        out.append(f"- song {song}: {text}")
    return out


def songlengths(answer: dict[str, Any], data: bytes, name: str) -> str:
    clock = answer["sid"]["clock"]
    lens = " ".join(mmss(play_frames(r, clock), clock, millis=True) for r in track_rows(answer))
    return f"; /{name}.sid\n{hashlib.md5(data).hexdigest()}={lens}\n"  # noqa: S324 (HVSC's key)


def converter_text(source: str, name: str) -> str:
    head = (
        f"# Rebuilds {name}.sid from the program's 64 KB memory image (rc64 sound export).\n"
        f"#     python {name}_sid.py IMAGE.bin {name}.sid\n"
        "# IMAGE.bin: the program as loaded, 65,536 bytes (`rc64 ai sound image`).\n"
    )
    return head + source if not source.startswith(head) else source


def sound_md(answer: dict[str, Any], name: str, proof: list[str]) -> str:
    pl = answer["player"]
    lines = [
        f"# Sound: {answer['sid']['title']}",
        "",
        f"Exported as `{RESOURCES}/{name}.sid`, track list `{RESOURCES}/{name}.tracks.md`, song "
        f"lengths `{RESOURCES}/{name}.songlengths`, rebuilt by `{RESOURCES}/{name}_sid.py`.",
        "",
        "## The player",
        "",
        f"Kind: {pl.get('kind')}; init {pl.get('init') or '-'}, play {pl.get('play') or '-'}, "
        f"rate {pl.get('rate') or '-'}.",
        "",
        str(pl.get("about") or ""),
        "",
        "## Data format",
        "",
        str(pl.get("format") or ""),
        "",
        "## Sounds",
        "",
        "| sound | kind | group | trigger | sites | voices | loops | length | status |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    clock = answer["sid"]["clock"]
    for s in answer["sounds"]:
        ln = mmss(int(s["frames"]), clock) if isinstance(s.get("frames"), int) else "-"
        lines.append(f"| {s['name']} | {s['kind']} | {s['group']} | {s.get('trigger') or ''} | "
                     f"{', '.join(s.get('sites') or []) or '-'} | "
                     f"{', '.join(str(v) for v in s.get('voices') or []) or '-'} | "
                     f"{'yes' if s.get('loops') else 'no'} | {ln} | {s['status']} |")  # fmt: skip
    if answer.get("notes"):
        lines += ["", "## Notes", "", *(f"- {n}" for n in answer["notes"])]
    if answer.get("open_questions"):
        lines += ["", "## Open questions", "", *(f"- {q}" for q in answer["open_questions"])]
    lines += ["", "## Proof", ""]
    lines += proof
    return "\n".join(lines) + "\n"


def _same(ws: Workspace, rel: str, md5: str) -> dict[str, Any] | None:
    p = ws.dir / rel
    got = json.loads(p.read_text(encoding="utf-8")) if p.exists() else None
    return got if got is not None and got.get("sid_md5") == md5 else None


def proof_of(ws: Workspace, md5: str) -> list[str]:
    """The Proof section for the file `md5`: the frame-by-frame proof and the live runs."""
    proof, live = _same(ws, PROOF, md5), _same(ws, LIVE, md5)
    out = proof_lines(proof) if proof else ["Not run yet: `rc64 ai sound prove`."]
    return out + (live_lines(live["runs"]) if live else [])


def save_live(ws: Workspace, run: dict[str, Any]) -> None:
    """Keep the run, in place of an earlier one of the same script and machine."""
    was = _same(ws, LIVE, run["sid_md5"])
    runs = [r for r in (was or {}).get("runs") or []
            if (r["script"], r["backend"]) != (run["script"], run["backend"])]  # fmt: skip
    p = ws.dir / LIVE
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps({"sid_md5": run["sid_md5"], "runs": [*runs, run]}, indent=1) + "\n",
                 encoding="utf-8")  # fmt: skip


def refresh(ws: Workspace, answer: dict[str, Any], sem: dict[str, Any], md5: str) -> None:
    """The track list and `docs/SOUND.md` again, with the proofs of the file as written; nothing
    when the file `md5` that was just checked is not the written one."""
    cur = current(sem)
    if (
        cur is None
        or cur["sid_md5"] != md5
        or not (ws.root / RESOURCES / f"{cur['name']}.sid").exists()
    ):
        return
    proof = proof_of(ws, md5)
    for rel, text in ((f"{RESOURCES}/{cur['name']}.tracks.md",
                       tracks_md(answer, cur["name"], proof)),
                      (DOC, sound_md(answer, cur["name"], proof))):  # fmt: skip
        (ws.root / rel).write_text(text, encoding="utf-8")


def write(ws: Workspace, answer: dict[str, Any], data: bytes, key: str, facts: Facts,
          rows: list[dict[str, Any]] | None = None) -> dict[str, Any]:  # fmt: skip
    """Write the files and `_program.sound`; the record."""
    sem0 = facts.semantics
    name = program_name(ws, sem0)
    proof = proof_of(ws, hashlib.md5(data).hexdigest())  # noqa: S324
    res = ws.root / RESOURCES
    res.mkdir(parents=True, exist_ok=True)
    files = {
        f"{RESOURCES}/{name}.sid": data,
        f"{RESOURCES}/{name}.tracks.json": json.dumps(
            {"title": answer["sid"]["title"], "file": f"{name}.sid", "tracks": track_rows(answer),
             "not_exported": [s for s in answer["sounds"] if s.get("status") != "exported"]},
            indent=1, ensure_ascii=False).encode() + b"\n",
        f"{RESOURCES}/{name}.tracks.md": tracks_md(answer, name, proof).encode(),
        f"{RESOURCES}/{name}.songlengths": songlengths(answer, data, name).encode(),
        f"{RESOURCES}/{name}_sid.py": converter_text(answer["converter_source"], name).encode(),
        DOC: sound_md(answer, name, proof).encode(),
    }  # fmt: skip
    for rel, b in files.items():
        p = ws.root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b)
    rec: dict[str, Any] = {}

    def extra(sem: dict[str, Any]) -> None:
        program = dict(sem.get("_program") or {})
        was = program.get("sound") if isinstance(program.get("sound"), dict) else {}
        rec.update({
            "version": int((was or {}).get("version", 0)) + 1, "status": "draft",
            "answer_key": key, "written": now(), "name": name, **rewritten.on_final(facts),
            "files": sorted(files), "tracks": len(answer["tracks"]),
            "sounds": len(answer["sounds"]), "sid_md5": hashlib.md5(data).hexdigest(),  # noqa: S324
        })  # fmt: skip
        program["sound"] = copy.deepcopy(rec)
        sem["_program"] = program

    setter.apply_many(ws, [], facts, extra)
    return rec
