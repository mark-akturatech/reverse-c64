"""The sound answer's free checks: schema and order, sites, the
converter (standard library only, run isolated) and its file, then the frame-by-frame proof on
rc64's own machine. A finding names its rule; any finding refuses the answer.
"""

from __future__ import annotations

import ast
import subprocess
import sys
import tempfile
from dataclasses import replace
from pathlib import Path
from typing import Any

from rc64.ai.overview import Finding
from rc64.ai.questions import refuse_open
from rc64.facts import Facts
from rc64.load import sid
from rc64.sound import machine, psid, tune
from rc64.sound.packet import GROUPS, MUSIC_GROUPS

KINDS = ("music", "effect")
STATUSES = ("exported", "unused", "open")
PLAYER_KINDS = ("own", "tracker", "recording")
ALLOWED_IMPORTS = frozenset({
    "struct", "sys", "pathlib", "argparse", "json", "hashlib", "math", "itertools", "functools",
    "collections", "dataclasses", "typing", "enum", "textwrap", "re", "os.path", "__future__",
    "array", "binascii", "string",
})  # fmt: skip
FORBIDDEN_CALLS = frozenset({"eval", "exec", "__import__", "compile", "breakpoint", "input"})
CONVERTER_SECONDS = 60
AGAIN = 100  # frames behind a difference that a track is played again for
IMAGE_SIZE = 0x10000


def _f(rule: str, where: str, text: str) -> Finding:
    return Finding(rule, where, text)


def schema(answer: Any) -> list[Finding]:
    """Fields, kinds, groups, statuses, the track list and its order."""
    if not isinstance(answer, dict):
        return [_f("schema", "answer", "the answer is a JSON object")]
    out: list[Finding] = []
    for k, t in (("player", dict), ("sid", dict), ("sounds", list), ("tracks", list)):
        if not isinstance(answer.get(k), t):
            out.append(_f("schema", k, f"`{k}` is missing or not a {t.__name__}"))
    if out:
        return out
    kind = str(answer["player"].get("kind") or "").split(":", 1)[0]
    if kind not in PLAYER_KINDS:
        out.append(_f("schema", "player.kind", f"one of {', '.join(PLAYER_KINDS)}"))
    hd = answer["sid"]
    if hd.get("clock") not in ("PAL", "NTSC") or str(hd.get("model")) not in ("6581", "8580"):
        out.append(_f("schema", "sid", "clock PAL or NTSC, model 6581 or 8580"))
    if not str(hd.get("title") or "").strip():
        out.append(_f("schema", "sid.title", "the title is required"))
    ids: dict[str, dict[str, Any]] = {}
    for i, s in enumerate(answer["sounds"]):
        w = f"sounds[{i}]"
        if not isinstance(s, dict) or not s.get("id") or not s.get("name"):
            out.append(_f("schema", w, "each sound has an id and a name"))
            continue
        if s["id"] in ids:
            out.append(_f("schema", w, f"sound id {s['id']} given twice"))
        ids[s["id"]] = s
        if s.get("kind") not in KINDS:
            out.append(_f("schema", w, f"kind is one of {', '.join(KINDS)}"))
        if s.get("group") not in GROUPS:
            out.append(_f("schema", w, f"group is one of {', '.join(GROUPS)}"))
        elif (s.get("kind") == "music") != (s["group"] in MUSIC_GROUPS):
            out.append(_f("schema", w, "music goes in a music group, an effect in an effect group"))
        if s.get("status") not in STATUSES:
            out.append(_f("schema", w, f"status is one of {', '.join(STATUSES)}"))
        if not isinstance(s.get("sites"), list):
            out.append(_f("schema", w, "sites is a list (empty for an unused sound)"))
        if s.get("status") == "exported" and not (isinstance(s.get("frames"), int)
                                                  and s["frames"] > 0):  # fmt: skip
            out.append(_f("schema", w, "an exported sound gives its length in frames"))
    out += _tracks(answer["tracks"], ids)
    return out


def _tracks(tracks: list[Any], ids: dict[str, dict[str, Any]]) -> list[Finding]:
    out: list[Finding] = []
    seen: dict[str, int] = {}
    last = -1
    for i, t in enumerate(tracks):
        w = f"tracks[{i}]"
        if not isinstance(t, dict) or t.get("song") != i + 1:
            out.append(_f("order", w, f"track {i + 1} must say song {i + 1}"))
            continue
        s = ids.get(str(t.get("sound")))
        if s is None:
            out.append(_f("track_unknown", w, f"no sound {t.get('sound')!r} in `sounds`"))
            continue
        if s.get("status") != "exported":
            out.append(_f("track_unknown", w, f"{s['id']} is {s.get('status')}, not exported"))
        if s["id"] in seen:
            out.append(_f("track_unknown", w, f"{s['id']} already is song {seen[s['id']]}"))
        seen[s["id"]] = i + 1
        g = GROUPS.index(s["group"]) if s.get("group") in GROUPS else last
        if g < last:
            out.append(_f("order", w, f"{s['id']} ({s['group']}) after a later group: the order "
                          "is " + ", ".join(GROUPS)))  # fmt: skip
        last = max(last, g)
        if not isinstance(t.get("frames"), int) or t["frames"] < 1:
            out.append(_f("schema", w, "frames: how many frames the proof plays"))
        ex = t.get("expect")
        if ex is not None and not (isinstance(ex, dict) and ex.get("why")
                                   and isinstance(ex.get("registers"), list)):  # fmt: skip
            out.append(_f("schema", w, "expect is null or {why, registers: [$D4xx, ...]}"))
        if not isinstance(t.get("reference"), dict):
            out.append(_f("schema", w, "reference: the program's own calls for this sound"))
    for sid_, s in ids.items():
        if s.get("status") == "exported" and sid_ not in seen:
            out.append(_f("track_missing", f"sound {sid_}", "an exported sound has no track"))
    return out


def sites(answer: dict[str, Any], facts: Facts) -> list[Finding]:
    """Every cited site and every call is an instruction in the facts, and every cell a recipe
    sets is one the cited instruction stores into."""
    stores = {x.data["site"]: x.data for x in facts.of("xref")
              if x.data.get("kind") in ("write", "modify")}  # fmt: skip
    ins = {r.id.split(":", 1)[1] for r in facts.of("ins")}
    out: list[Finding] = []
    for s in answer.get("sounds") or []:
        for site in (s.get("sites") or []) if isinstance(s, dict) else []:
            if _norm(site) not in ins:
                out.append(_f("site_unknown", f"sound {s.get('id')}", f"{site} is no instruction"))
    for t in answer.get("tracks") or []:
        ref = t.get("reference") if isinstance(t, dict) else None
        for k in ("setup", "start", "play"):
            for c in (ref or {}).get(k) or []:
                if isinstance(c, dict) and "set" in c:
                    why = _set(c, stores)
                    if why:
                        out.append(_f("set_unknown", f"song {t.get('song')}.{k}", why))
                    continue
                a = c.get("call") if isinstance(c, dict) else None
                if a is None or _norm(a) not in ins:
                    out.append(_f("call_unknown", f"song {t.get('song')}.{k}",
                                  f"{a} is no instruction of the program"))  # fmt: skip
    return out


def _set(c: dict[str, Any], stores: dict[str, dict[str, Any]]) -> str | None:
    """Why a `set` step is not something the program does, else None."""
    d = stores.get(_norm(c.get("site")))
    if d is None:
        return f"set {c['set']}: site {c.get('site')} is no store of the program"
    try:
        at = int(_norm(c["set"])[1:], 16)
    except ValueError:
        return f"set {c['set']}: not an address"
    rs = [(int(lo[1:], 16), int(hi[1:], 16)) for lo, hi in d.get("ranges") or []]
    if d.get("bounded") and rs and not any(lo <= at < hi for lo, hi in rs):
        return f"set {c['set']}: the store at {c.get('site')} never reaches it"
    return None


def _norm(a: Any) -> str:
    try:
        v = int(str(a)[1:], 16) if str(a).startswith("$") else int(a)
    except (TypeError, ValueError):
        return str(a)
    return f"${v & 0xFFFF:04X}"


def imports(source: str) -> list[Finding]:
    """The converter's imports and calls: listed standard-library modules only."""
    try:
        tree = ast.parse(source)
    except SyntaxError as exc:
        return [_f("converter_import", "converter", f"not Python: {exc.msg} at line {exc.lineno}")]
    out = []
    for node in ast.walk(tree):
        names: list[str] = []
        if isinstance(node, ast.Import):
            names = [a.name for a in node.names]
        elif isinstance(node, ast.ImportFrom):
            names = [f"{node.module}.{a.name}" if node.module == "os" else str(node.module)
                     for a in node.names] if node.level == 0 else ["(relative)"]  # fmt: skip
        elif (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
              and node.func.id in FORBIDDEN_CALLS):  # fmt: skip
            out.append(_f("converter_import", "converter", f"calls {node.func.id}()"))
        for n in names:
            if n not in ALLOWED_IMPORTS:
                out.append(
                    _f(
                        "converter_import",
                        "converter",
                        f"imports {n}: allowed are {', '.join(sorted(ALLOWED_IMPORTS))}",
                    )
                )
    return out


def run_converter(source: str, image: bytes) -> tuple[bytes | None, str]:
    """Run the converter isolated: `python -I -S converter.py image.bin out.sid` in a temporary
    directory with a time limit. (the file's bytes or None, what went wrong)."""
    with tempfile.TemporaryDirectory(prefix="rc64-sound-") as tmp:
        d = Path(tmp)
        (d / "converter.py").write_text(source, encoding="utf-8")
        (d / "image.bin").write_bytes(image)
        try:
            p = subprocess.run(
                [sys.executable, "-I", "-S", "converter.py", "image.bin", "out.sid"],
                cwd=d, capture_output=True, text=True, timeout=CONVERTER_SECONDS, check=False,
                env={"PATH": "/usr/bin:/bin"},
            )  # fmt: skip
        except subprocess.TimeoutExpired:
            return None, f"did not finish in {CONVERTER_SECONDS} s"
        out = d / "out.sid"
        if p.returncode != 0 or not out.exists():
            tail = (p.stderr or p.stdout).strip().splitlines()[-6:]
            return None, f"exit {p.returncode}: " + " / ".join(tail)
        return out.read_bytes(), ""


def sid_file(answer: dict[str, Any], data: bytes) -> list[Finding]:
    """The converter's file against the answer: format, songs, flags, title."""
    try:
        head, _load, _body = sid.parse(data)
    except sid.SidError as exc:
        return [_f("sid_invalid", "converter output", str(exc))]
    out = []
    if head["version"] < 2:
        out.append(_f("sid_invalid", "converter output", "PSID/RSID version 2 or later"))
    n = len(answer.get("tracks") or [])
    if head["songs"] != n:
        out.append(_f("song_count", "converter output", f"{head['songs']} songs, {n} tracks"))
    hd = answer.get("sid") or {}
    fl = psid.flags(head)
    if fl["clock"] != hd.get("clock") or fl["model"] != str(hd.get("model")):
        out.append(_f("sid_flags", "converter output", f"flags say {fl}, the answer "
                      f"{hd.get('clock')} {hd.get('model')}"))  # fmt: skip
    if (head["kind"] == "rsid") != bool(hd.get("rsid")):
        out.append(_f("sid_flags", "converter output", f"the file is {head['kind'].upper()}"))
    if head["name"] != str(hd.get("title") or "")[:32]:
        out.append(_f("sid_header", "converter output", f"title {head['name']!r}"))
    return out


def image_bytes(facts: Facts) -> bytes:
    """The 64 KB image the converter reads: the program as rc64 loaded it, zero elsewhere."""
    img = facts.image
    return bytes(img.data[a] if img.mask[a] else 0 for a in range(IMAGE_SIZE))


def proof(answer: dict[str, Any], facts: Facts, data: bytes, rom: dict[str, bytes],
          runner: Any = None, again: Any = None) -> list[dict[str, Any]]:  # fmt: skip
    """Per track the export against the reference; `runner` plays a list of tunes
    (default rc64's machine, one tune at a time), and `again` those of a track that differs."""
    img = facts.image
    pairs: list[tuple[int, tune.Tune, tune.Tune]] = []
    rows: list[dict[str, Any]] = []
    for t in answer.get("tracks") or []:
        song, frames = int(t["song"]), int(t["frames"])
        try:
            exp = tune.export_tune(data, song, frames)
            ref = tune.reference_tune(bytes(img.data), bytes(img.mask), t["reference"], frames,
                                         f"song {song} reference")  # fmt: skip
        except tune.SoundError as exc:
            rows.append({"song": song, "match": False, "error": str(exc)})
            continue
        pairs.append((song, exp, ref))
    tunes = [x for _s, e, r in pairs for x in (e, r)]
    runs = runner(tunes) if runner is not None else [machine.run(x, rom) for x in tunes]
    for i, (song, _e, _r) in enumerate(pairs):
        cmp = machine.compare(runs[2 * i], runs[2 * i + 1], _e.frames)
        if again is not None and not cmp["match"]:
            cmp = _again(_e, _r, cmp, again)
        rows.append({"song": song, **cmp})
    return sorted(rows, key=lambda r: int(r["song"]))


def _again(e: tune.Tune, r: tune.Tune, cmp: dict[str, Any], play: Any) -> dict[str, Any]:
    """A track that differs, played again the slow way: as far as a little behind the difference
    first. When it differs there too, that is the verdict, and the rest need not be played."""
    at = [int(d["frame"]) for d in cmp.get("differences") or []]
    upto = min(e.frames, (min(at) if at else int(cmp["ran"])) + AGAIN)
    a, b = play([replace(e, frames=upto), replace(r, frames=upto)])
    if upto < e.frames and not machine.compare(a, b, upto)["match"]:
        return cmp
    if upto < e.frames:
        a, b = play([e, r])
    return machine.compare(a, b, e.frames)


def excused(row: dict[str, Any], expect: Any) -> bool:
    """The track says why these registers differ, and no other does."""
    named = set(expect.get("registers") or []) if isinstance(expect, dict) else set()
    ok = bool(named) and bool(str(expect.get("why") or "").strip())
    return ok and set(row.get("registers") or {}) <= named and not (
        row.get("error") or row.get("export_stop") or row.get("reference_stop"))  # fmt: skip


def proof_findings(answer: dict[str, Any], rows: list[dict[str, Any]]) -> list[Finding]:
    expect = {int(t["song"]): t.get("expect") for t in answer.get("tracks") or []}
    out = []
    for r in rows:
        w = f"song {r['song']}"
        if r.get("silent"):
            out.append(_f("silent_track", w, "no voice's gate is ever opened"))
        if r.get("match") or excused(r, expect.get(int(r["song"]))):
            continue
        if r.get("error"):
            out.append(_f("proof", w, r["error"]))
            continue
        d = (r.get("differences") or [{}])[0]
        why = (
            r.get("export_stop")
            or r.get("reference_stop")
            or (
                f"frame {d.get('frame')}: export {d.get('export')} / reference {d.get('reference')}"
            )
        )
        out.append(_f("proof", w, f"{r['matched']} of {r['frames']} frames match (init "
                      f"{'same' if r['init_same'] else 'differs'}; registers "
                      f"{', '.join(r['registers']) or '-'}); {why}"))  # fmt: skip
    return out


def check(
    answer: Any, facts: Facts, source: str | None, rom: dict[str, bytes], prove: bool = True
) -> tuple[list[Finding], bytes | None, list[dict[str, Any]]]:
    """Every free check: (findings, the converter's file, the proof rows)."""
    found = schema(answer)
    if found:
        return found, None, []
    found = sites(answer, facts) + refuse_open(
        facts.semantics, answer.get("open_questions"), "open_questions")  # fmt: skip
    if source is None:
        return [*found, _f("converter_failed", "converter", "no converter source")], None, []
    bad = imports(source)
    if bad:
        return found + bad, None, []
    data, why = run_converter(source, image_bytes(facts))
    if data is None:
        return [*found, _f("converter_failed", "converter", why)], None, []
    found += sid_file(answer, data)
    if found or not prove:
        return found, data, []
    rows = proof(answer, facts, data, rom)
    return proof_findings(answer, rows), data, rows
