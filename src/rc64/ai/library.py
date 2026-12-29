"""The routine library : routines named and checked in
finished programs, matched by shape in later ones and offered to their routine pass as leads.

One JSON document outside every workspace, holding shape hashes and names only. `add`
puts a finished workspace's standing routines in and records the votes of its answers on the
leads it was offered; `leads` gives a routine its matches for the packet. Nothing
here calls a model or writes facts.
"""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
from typing import Any

from rc64.ai import agreement
from rc64.ai.library_match import MIN_LENGTH, Index, Lead, Shape, shapes, votes
from rc64.ai.library_text import entry_text, is_tool_label
from rc64.ai.tiers import read_jsonl
from rc64.facts import Facts
from rc64.store.workspace import Workspace

FORMAT = "rc64-routine-library/1"
ENV = "RC64_LIBRARY"
PIN = ("ai", "library.json")
OFF = ("", "off", "none")
HELD = ("names_disagree_twice", "settle_cycle")  # architect items that dispute a name


# ---- where it lives ----------------------------------------------------------------------


def default_path() -> Path:
    base = os.environ.get("XDG_DATA_HOME") or str(Path.home() / ".local" / "share")
    return Path(base) / "rc64" / "routine-library.json"


def pin_path(ws_root: Path) -> Path:
    return ws_root / ".rc64" / PIN[0] / PIN[1]


def resolve(ws_root: Path | None = None, explicit: str | None = None) -> Path | None:
    """The library to use, or None (off, or no such file). `explicit` may name a file that does
    not exist yet (for `add`); the other sources only an existing one."""
    if explicit:
        return None if explicit.lower() in OFF else Path(explicit)
    if ENV in os.environ:
        v = os.environ[ENV].strip()
        return None if v.lower() in OFF else Path(v)
    if ws_root is not None and pin_path(ws_root).is_file():
        v = str(json.loads(pin_path(ws_root).read_text(encoding="utf-8")).get("library") or "")
        return None if v.lower() in OFF else Path(v)
    d = default_path()
    return d if d.is_file() else None


def pin(ws_root: Path, value: str) -> Path:
    p = pin_path(ws_root)
    p.parent.mkdir(parents=True, exist_ok=True)
    v = value if value.lower() in OFF else str(Path(value).resolve())
    p.write_text(json.dumps({"library": v}, indent=1) + "\n", encoding="utf-8")
    return p


# ---- the document -----------------------------------------------------------------------------


def empty() -> dict[str, Any]:
    return {"format": FORMAT, "programs": {}, "entries": []}


def load(path: Path | None) -> dict[str, Any]:
    if path is None or not path.is_file():
        return empty()
    doc = json.loads(path.read_text(encoding="utf-8"))
    if doc.get("format") != FORMAT:
        raise ValueError(f"{path}: not a routine library ({doc.get('format')!r})")
    return dict(doc)


def dumps(doc: dict[str, Any]) -> str:
    doc = {**doc, "entries": sorted(doc["entries"], key=lambda e: e["id"])}
    return json.dumps(doc, indent=1, sort_keys=True, ensure_ascii=False) + "\n"


def save(path: Path, doc: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(dumps(doc), encoding="utf-8")


_CACHE: dict[tuple[str, float], tuple[dict[str, Any], Index]] = {}


def _indexed(path: Path) -> tuple[dict[str, Any], Index]:
    k = (str(path), path.stat().st_mtime)
    if k not in _CACHE:
        doc = load(path)
        _CACHE.clear()
        _CACHE[k] = (doc, Index(doc["entries"]))
    return _CACHE[k]


# ---- programs and leads -----------------------------------------------------------------------


def program_of(ws: Workspace, sem: dict[str, Any]) -> tuple[str, str]:
    """(the input's sha256 prefix, the identified title or `unidentified`)."""
    try:
        sha = str(ws.project().get("sha256") or "")
    except Exception:  # noqa: BLE001 (a workspace without a project file)
        sha = ""
    sha = sha[:16] or hashlib.sha256(str(ws.root.name).encode()).hexdigest()[:16]
    ident = ((sem.get("_program") or {}).get("overview") or {}).get("identification") or {}
    title = str(ident.get("title") or "unidentified")
    return sha, title + (" (guess)" if ident.get("status") == "guess" else "")


def leads(ws: Workspace, facts: Facts, rid: str) -> list[Lead]:
    """The routine's leads from the workspace's library (empty with no library)."""
    path = resolve(ws.root)
    if path is None or not path.is_file():
        return []
    _doc, index = _indexed(path)
    s = shapes(facts).get(rid)
    if s is None:
        return []
    return index.match(s, program_of(ws, facts.semantics)[0])


def names_hash(entry: dict[str, Any]) -> str:
    blob = json.dumps([entry.get(k) for k in ("label", "purpose", "header")], ensure_ascii=False)
    return hashlib.sha256(blob.encode()).hexdigest()[:12]


# ---- what enters -------------------------------------------------------------------------


def _last(rows: list[dict[str, Any]], kind: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for r in rows:
        if r.get("kind") == kind:
            out[str(r.get("subject"))] = str(r.get("level"))
    return out


def standing(ws: Workspace, facts: Facts) -> tuple[dict[str, dict[str, Any]], dict[str, str]]:
    """(rid -> its basis for routines that may enter, rid -> why one may not)."""
    sem = facts.semantics
    checks = read_jsonl(ws.root / ".rc64" / "ai" / "checks.jsonl")
    held = {str(r.get("subject")) for r in read_jsonl(ws.root / ".rc64" / "ai" / "architect.jsonl")
            if r.get("reason") in HELD}  # fmt: skip
    last = {k: _last(checks, k) for k in ("second", "blind", "predict")}
    sh = shapes(facts)
    ok: dict[str, dict[str, Any]] = {}
    out: dict[str, str] = {}
    for rid in sorted(sh):
        rec = sem.get(rid) or {}
        ai = rec.get("ai") or {}
        why = (
            "no label" if not rec.get("label")
            else "label is a tool's name" if is_tool_label(facts, str(rec["label"]))
            else "partial answer" if ai.get("partial")
            else "second naming differs" if last["second"].get(rid) == "differ"
            else "names disputed (architect queue)" if rid in held
            else "verifier disagrees" if ai.get("verdict") == "disagree"
            else f"shorter than {MIN_LENGTH} instructions" if sh[rid].length < MIN_LENGTH
            else None
        )  # fmt: skip
        if why:
            out[rid] = why
            continue
        ok[rid] = {"status": rec.get("status") or "draft", "verifier": ai.get("verdict"),
                   **{k: last[k].get(rid) for k in last}}  # fmt: skip
    return ok, out


def _entry(facts: Facts, sha: str, title: str, s: Shape, basis: dict[str, Any]) -> dict[str, Any]:
    rid = s.routine
    rec = facts.semantics[rid]
    return {
        "id": f"lib:{sha[:8]}:{rid[3:]}", "shape": s.hash, "loose": s.loose, "length": s.length,
        "windows": sorted(s.windows), "callees": list(s.callees),
        "label": rec.get("label"), **entry_text(facts, rec),  # (no tool's name)
        "status": "active", "authority": "inferred", "basis": basis,
        "source": {"program": sha, "title": title, "routine": rid}, "votes": [], "history": [],
    }  # fmt: skip


def _cited(rec: dict[str, Any], lid: str) -> bool:
    return any(lid in (c.get("cites") or []) for c in (rec.get("ai") or {}).get("claims") or [])


def add(doc: dict[str, Any], ws: Workspace, facts: Facts) -> dict[str, Any]:
    """Put the workspace's standing routines in `doc` (in place) and record its votes; returns
    the report (entries added, changed, kept, retired, left out by reason, votes)."""
    sem = facts.semantics
    sha, title = program_of(ws, sem)
    ok, out = standing(ws, facts)
    sh = shapes(facts)
    rep: dict[str, Any] = {"program": sha, "title": title, "added": [], "changed": [],
                           "kept": [], "retired": [], "left_out": out, "votes": []}  # fmt: skip
    # votes first, on the leads this program was offered (the entries of other programs)
    index = Index(doc["entries"])
    for rid in sorted(ok):
        rec = sem[rid]
        for lead in index.match(sh[rid], sha):
            g = agreement.compare(lead.entry, rec)["level"]
            v = {
                "program": sha,
                "routine": rid,
                "label": rec.get("label"),
                "vote": "dispute" if g == "differ" else "agree",
                "cited": _cited(rec, lead.id),
            }
            lead.entry["votes"] = sorted(
                [x for x in lead.entry.get("votes", [])
                 if (x["program"], x["routine"]) != (sha, rid)] + [v],
                key=lambda x: (x["program"], x["routine"]))  # fmt: skip
            rep["votes"].append({"entry": lead.id, **v})
    mine = {e["id"]: e for e in doc["entries"] if e["source"]["program"] == sha}
    seen: set[str] = set()
    for rid in sorted(ok):
        new = _entry(facts, sha, title, sh[rid], ok[rid])
        seen.add(new["id"])
        old = mine.get(new["id"])
        if old is None:
            doc["entries"].append(new)
            rep["added"].append(new["id"])
            continue
        if names_hash(old) == names_hash(new):
            new["history"] = old.get("history", [])
            rep["kept"].append(new["id"])
        elif old.get("label") == new["label"]:  # (reworded: the name stands)
            new["history"] = old.get("history", [])
            rep["changed"].append(new["id"])
        else:
            new["history"] = [
                *old.get("history", []),
                {
                    "label": old.get("label"),
                    "purpose": old.get("purpose"),
                    "why": "renamed at the source",
                },
            ]
            rep["changed"].append(new["id"])
        new["votes"] = old.get("votes", [])
        if old.get("status") == "retired" and (old.get("retired") or {}).get("by") == "hand":
            new["status"], new["retired"] = "retired", old["retired"]
        doc["entries"][doc["entries"].index(old)] = new
    for lid, e in mine.items():
        if lid not in seen and e.get("status") == "active":
            rid = e["source"]["routine"]
            e["status"] = "retired"
            e["retired"] = {"why": out.get(rid, "no longer a routine"), "by": "add"}
            rep["retired"].append(lid)
    rep["text_left_out"] = {
        k: sum(e["left_out"][k] for e in doc["entries"] if e["id"] in seen)
        for k in ("purpose", "header", "claims")
    }
    n = sum(e["source"]["program"] == sha and e["status"] == "active" for e in doc["entries"])
    doc["programs"][sha] = {"title": title, "routines": len(sh), "entries": n}
    return rep


def retire(doc: dict[str, Any], lid: str, why: str) -> dict[str, Any]:
    e: dict[str, Any] | None = next((x for x in doc["entries"] if x["id"] == lid), None)
    if e is None:
        raise KeyError(f"no library entry {lid}")
    e["status"], e["retired"] = "retired", {"why": why, "by": "hand"}
    return e


# ---- the packet and the key --------------------------------------------------------------

START = "## routine library (leads from other programs"
END = "## end of library leads"
KEY_HEAD = "## library leads"
WHAT = {
    "exact": "the same code and the same callees",
    "shape": "the same code, other callees",
    "near": "nearly the same code",
}


def _checked(b: dict[str, Any]) -> str:
    bits = [f"{b.get('status') or 'draft'} there"]
    for k, name in (("second", "second naming"), ("verifier", "verifier"),
                    ("blind", "blind naming"), ("predict", "prediction")):  # fmt: skip
        if b.get(k):
            bits.append(f"{name} {b[k]}")
    return ", ".join(bits)


def packet_lines(found: list[Lead]) -> list[str]:
    """The packet section, between markers `keyed()` cuts (empty with no lead)."""
    if not found:
        return []
    out = [f"{START}, matched by shape; hypotheses, never facts: check each against this "
           "routine's listing and facts, and where you use one cite lib:<id> beside the fact "
           "ids that confirm it)"]  # fmt: skip
    for x in found:
        e = x.entry
        share = f", {x.share:.2f} of its windows shared" if x.grade == "near" else ""
        agree, dispute = votes(e)
        mark = " DISPUTED" if dispute > agree else ""
        out.append(f"[{x.id}] {x.grade}{mark}: {WHAT[x.grade]}{share}, in another program")
        out.append(f"    label: {e.get('label')} ({_checked(e.get('basis') or {})})")
        if x.also:
            out.append(f"    the same code there is also: {', '.join(x.also)}")
        out.append(f"    purpose: {e.get('purpose') or '-'}")
        head = str(e.get("header") or "").splitlines()
        out += ["    header:", *[f"      {ln}" for ln in head]] if head else []
        gone = (e.get("left_out") or {}).get("header", 0)
        if gone:
            out.append(f"    ({gone} header lines left out: they named cells nobody named there)")
        if e.get("votes"):
            names = ", ".join(f"{v['label']} ({v['vote']})" for v in e["votes"])
            out.append(f"    later programs: {agree} agree, {dispute} dispute: {names}")
    return [*out, END, ""]


def key_lines(full: str) -> list[str]:
    """The key section, read from the packet's library section: per lead its id, grade and share
    and a hash of its label, purpose and header lines (votes left out: a vote never moves a key).
    Empty with no lead."""
    a = full.find(START)
    if a < 0:
        return []
    body = full[a : full.find(END, a)].splitlines()[1:]
    out: list[str] = []
    cur: list[str] = []
    for ln in [*body, "[end]"]:
        if ln.startswith("["):
            if cur:
                names = hashlib.sha256("\n".join(cur[1:]).encode()).hexdigest()[:12]
                out.append(f"{cur[0]} names {names}")
            head = ln.split(" in another program")[0]
            cur = [head.replace(" DISPUTED", "")]
        elif not ln.startswith("    later programs:"):
            cur.append(ln)
    return [KEY_HEAD, *out]


def lead_ids(ws: Workspace, facts: Facts, rid: str) -> set[str]:
    return {x.id for x in leads(ws, facts, rid)}
