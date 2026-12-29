"""The guards every proposal passes before it becomes a claim.

`check` returns a `Verdict`: the outcome, a reason code from `commands.REASONS` (none when
accepted), a detail naming the ids or addresses that decided it, and for an accepted proposal
the data of its claim. Guards read evidence (`ins`, `pinned`, accessors, `parked`), and read the
partition only for the subject's class, kind and extent. Those come from the proposal's own
earlier claim when it has one (`prior`): a merge that won must not lapse because the object it
absorbed is gone.
"""

from __future__ import annotations

import bisect
from dataclasses import dataclass, field
from typing import Any, Protocol

from rc64.analyze.resolve_claims import VicReach
from rc64.analyze.util import hx, parse_hex
from rc64.proposals import admissible
from rc64.proposals.commands import COMMANDS, KINDS, REASONS, VIC_KINDS, consumer, subject_key
from rc64.proposals.touch import Span, touches
from rc64.store.records import Record


class View(Protocol):
    def of(self, rtype: str) -> list[Record]: ...
    def get(self, rid: str) -> Record | None: ...
    def artifact(self, name: str, default: Any = None) -> Any: ...


@dataclass
class Verdict:
    outcome: str
    reason: str | None = None
    detail: str = ""
    claim: dict[str, Any] | None = None

    def __post_init__(self) -> None:
        if self.reason is not None:
            assert REASONS[self.reason][0] == self.outcome, (self.outcome, self.reason)


def refuse(reason: str, detail: str = "") -> Verdict:
    return Verdict(REASONS[reason][0], reason, detail)


@dataclass
class World:
    """The store as the guards read it, indexed once per run of the pass."""

    view: View
    mask: bytearray
    live: bool = True  # False for the CLI pre-check: no in-memory artifacts
    ins: dict[int, Record] = field(default_factory=dict)
    proven: dict[int, int] = field(default_factory=dict)  # byte -> start of its proven ins
    objects: list[Record] = field(default_factory=list)
    starts: list[int] = field(default_factory=list)
    routines: dict[int, Record] = field(default_factory=dict)
    blocks: dict[str, Record] = field(default_factory=dict)

    def __post_init__(self) -> None:
        for i in self.view.of("ins"):
            a = parse_hex(i.data["addr"])
            self.ins[a] = i
            if i.authority != "inferred":
                at = parse_hex(i.data["stored_at"]) if i.data.get("stored_at") else a
                for b in range(at, at + int(i.data["len"])):
                    self.proven[b] = at
        self.objects = sorted(self.view.of("object"), key=lambda o: parse_hex(o.data["start"]))
        self.starts = [parse_hex(o.data["start"]) for o in self.objects]
        self.routines = {parse_hex(r.data["entry"]): r for r in self.view.of("routine")}
        self.blocks = {b.data["start"]: b for b in self.view.of("block")}

    @property
    def has_objects(self) -> bool:
        return bool(self.objects)

    def obj_at(self, a: int) -> Record | None:
        i = bisect.bisect_right(self.starts, a) - 1
        if i >= 0 and a < parse_hex(self.objects[i].data["end"]):
            return self.objects[i]
        return None

    def routine_ins(self, entry: int) -> list[Record]:
        r = self.routines.get(entry)
        if r is None:
            return []
        out = []
        for b in r.data["blocks"] + r.data.get("shared", []):
            for a in self.blocks[b].data["ins"] if b in self.blocks else []:
                i = self.ins.get(parse_hex(a))
                if i is not None:
                    out.append(i)
        return out

    def proven_starts(self) -> set[int]:
        """Starts no merge or extent may cross (the arbiter's boundaries, plus proven entries)."""
        out: set[int] = set()
        for r in self.view.of("accessor"):
            if r.authority != "inferred":
                out.add(parse_hex(r.data["start"]))
        for r in self.view.of("copy"):
            out.add(parse_hex(r.data["src"]))
        for r in self.view.of("dispatch_table"):
            keys = ("lo",) if r.data.get("words") else ("lo", "hi")
            out |= {parse_hex(r.data[k]) for k in keys if r.data.get(k)}
        for r in self.view.of("entry"):
            if r.authority != "inferred":
                out.add(parse_hex(r.data["addr"]))
        for r in self.view.of("inline_arg_bytes"):
            out.add(parse_hex(r.data["start"]))
        return out


def supersession(proposals: list[dict[str, Any]]) -> dict[str, Verdict]:
    """Verdicts fixed by file order alone: retractions (and the retract entries themselves) and
    replacements by a later proposal with the same command and subject."""
    out: dict[str, Verdict] = {}
    by_id = {p["id"]: p for p in proposals}
    seen: dict[tuple[Any, ...], str] = {}
    order = {p["id"]: n for n, p in enumerate(proposals)}
    for p in proposals:
        if p["command"] != "retract":
            continue
        ref = p.get("ref", "")
        tgt = by_id.get(ref)
        why = p.get("args", {}).get("reason")
        if tgt is None or tgt["command"] == "retract" or order[ref] > order[p["id"]]:
            out[p["id"]] = refuse("bad_args", f"{ref} is not an earlier proposal")
        elif why != "gate_failed" and p.get("author") != tgt.get("author"):
            out[p["id"]] = refuse(
                "not_own_proposal", f"{ref} was filed by {tgt.get('author') or 'someone else'}"
            )
        else:
            out[p["id"]] = Verdict("accepted", detail=f"retracts {ref}")
            code = "gate_failed" if why == "gate_failed" else "retracted"
            out[ref] = refuse(code, f"by {p['id']}")
    for p in proposals:
        if p["command"] == "retract" or p["id"] in out:
            continue
        key = subject_key(p)
        if key in seen:
            out[seen[key]] = refuse("replaced", f"by {p['id']}")
        seen[key] = p["id"]
    return out


def subject_spans(p: dict[str, Any], w: World, sub: dict[str, Any] | None) -> list[Span]:
    """The addresses a citation must touch."""
    c, a = p["command"], p.get("args", {})

    def one(x: str) -> Span:
        return (parse_hex(x), parse_hex(x) + 1)

    if c == "code":
        return [one(p["addr"])]
    if c == "format":
        cmds = a.get("grammar", {}).get("commands")
        hs = [v.get("handler") for v in cmds.values()] if isinstance(cmds, dict) else []
        return [one(p["addr"])] + [one(h) for h in hs if isinstance(h, str)]
    if c == "target":
        out = [one(p["site"]), one(p["target"])]
        i = w.ins.get(parse_hex(p["site"]))
        if i is not None and i.data["mode"] == "ind":  # the cell the site jumps through
            out.append((int(i.data["op"]), int(i.data["op"]) + 2))
        return out
    if c == "cell":
        x = parse_hex(p["cell"])
        return [(x, x + 2)]
    if c == "data":
        return [(parse_hex(p["start"]), parse_hex(p["end"]))]
    if c in ("no-return", "inline-args"):
        e = parse_hex(p["routine"])
        ins = w.routine_ins(e)
        return [(e, e + 1)] + [
            (parse_hex(i.data["addr"]), parse_hex(i.data["addr"]) + int(i.data["len"])) for i in ins
        ]
    out = [one(p["addr"])]
    if sub:
        out.append((parse_hex(sub["start"]), parse_hex(sub["end"])))
        if sub.get("other_end"):
            out.append((parse_hex(p["other"]), parse_hex(sub["other_end"])))
    for k in ("end", "at"):
        if a.get(k):
            out.append(one(a[k]))
    if c == "extent" and a.get("end"):
        out.append((parse_hex(p["addr"]), max(parse_hex(a["end"]), parse_hex(p["addr"]) + 1)))
    return out


def _subject(p: dict[str, Any], w: World) -> dict[str, Any] | None:
    """Class, kind and extent of the object(s) a data-shaping command names, from the current
    partition."""
    if p["command"] not in ("kind", "extent", "split", "merge"):
        return None
    o = w.obj_at(parse_hex(p["addr"]))
    if o is None:
        return None
    sub = {k: o.data.get(k) for k in ("class", "kind", "start", "end")}
    if p["command"] == "merge":
        o2 = w.obj_at(parse_hex(p["other"]))
        if o2 is None:
            return None
        sub.update(other_class=o2.data["class"], other_kind=o2.data.get("kind"))
        sub.update(other_start=o2.data["start"], other_end=o2.data["end"])
    return sub


def check(p: dict[str, Any], w: World, prior: dict[str, Any] | None = None) -> Verdict | None:
    """The verdict on one proposal, or None when it cannot be judged yet (a command about an
    object, before the first partition exists)."""
    c, a = p["command"], p.get("args", {})
    spec = COMMANDS[c]
    # ---- arguments ---------------------------------------------------------------------------
    for f in spec.subject:
        if f not in p:
            return refuse("bad_args", f"missing {f}")
    if c in ("data", "kind") and a.get("kind") not in KINDS:
        return refuse("unknown_kind", str(a.get("kind")))
    bad = _bad_args(p)
    if bad:
        return refuse("bad_args", bad)
    # ---- citations exist ---------------------------------------------------------------------
    cited_ids = list(p.get("evidence", []))
    if not cited_ids:
        return refuse("no_citation")
    cited: list[Record] = []
    checked = set(p.get("checked", []))
    for cid in cited_ids:
        r = w.view.get(cid)
        if r is None:
            return refuse("citation_gone" if cid in checked else "citation_unknown", cid)
        cited.append(r)
    # ---- subject -----------------------------------------------------------------------------
    for f in spec.subject:
        if f == "end":  # exclusive; the range is checked whole below
            continue
        if not w.mask[parse_hex(p[f])] and not (c == "cell" or f == "site"):
            return refuse("outside_image", f"{p[f]} is not loaded")
    if c == "data" and not all(
        w.mask[b] for b in range(parse_hex(p["start"]), parse_hex(p["end"]))
    ):
        return refuse("outside_image", f"{p['start']}-{p['end']} is not all loaded")
    sub = prior if prior is not None else _subject(p, w)
    if c in ("kind", "extent", "split", "merge") and sub is None:
        if not w.has_objects:
            return None  # judged once `resolve` has written a partition
        return refuse(
            "bad_args", f"no object at {p['addr']}" + (f" or {p['other']}" if c == "merge" else "")
        )
    spans = subject_spans(p, w, sub)
    for r in cited:
        if not touches(r, spans):
            return refuse("citation_off_range", r.id)
    sg = _subject_guard(p, w, sub)
    if sg:
        return sg
    why = admissible.check(p, cited, w, sub)
    if why:
        return refuse("citation_inadmissible", why)
    # ---- hard constraints --------------------------------------------------------------------
    for g in (_directive, _proven_code, _shape, _vic):
        v = g(p, w, sub, cited)
        if v is not None and v.reason is not None:
            return v
    note = v.detail if v is not None else ""  # the VIC guard's `bank not checked`
    v = _writer(p, w, cited)
    if v is not None:
        if v.reason is not None:
            return v
        note = "; ".join(x for x in (note, v.detail) if x)
    # ---- deferral ----------------------------------------------------------------------------
    for k in w.view.of("parked"):
        ps, pe = parse_hex(k.data["start"]), parse_hex(k.data["end"])
        if any(s < pe and ps < e for s, e in _effect(p, sub)):
            return refuse("parked_range", k.id)
    if consumer(p) is None:
        return refuse("no_consumer", f"`{c}` waits for the pass that reads it")
    return Verdict("accepted", detail=note, claim=_claim(p, sub))


def _bad_args(p: dict[str, Any]) -> str | None:
    c, a = p["command"], p.get("args", {})
    if c == "data" and parse_hex(p["end"]) <= parse_hex(p["start"]):
        return "the range is empty or out of order"
    if c == "data" and a.get("stride") is not None:
        n = parse_hex(p["end"]) - parse_hex(p["start"])
        if int(a["stride"]) < 1 or n % int(a["stride"]):
            return f"stride {a['stride']} does not divide {n} bytes"
    if c == "extent" and (not a.get("end") or parse_hex(a["end"]) <= parse_hex(p["addr"])):
        return "the end is not after the start"
    if c == "split" and (not a.get("at") or parse_hex(a["at"]) <= parse_hex(p["addr"])):
        return "the cut is not after the start"
    if c == "merge" and parse_hex(p["other"]) <= parse_hex(p["addr"]):
        return "the second object is not after the first"
    if c == "cell" and a.get("role") not in ("vector", "state", "pointer"):
        return f"role {a.get('role')!r}"
    if c == "inline-args" and ("size" in a) == ("terminator" in a):
        return "exactly one of size and terminator"
    if c == "inline-args" and "size" in a and not 1 <= int(a["size"]) <= 255:
        return f"size {a['size']}"
    if c == "inline-args" and "terminator" in a and not 0 <= int(a["terminator"]) <= 255:
        return f"terminator {a['terminator']}"
    if c == "format" and not isinstance(a.get("grammar"), dict):
        return "no grammar"
    return None


def _subject_guard(p: dict[str, Any], w: World, sub: dict[str, Any] | None) -> Verdict | None:
    c, a = p["command"], p.get("args", {})
    if c in ("kind", "extent", "split") and sub is not None and sub["class"] != "data":
        return refuse("not_data", f"{p['addr']} is {sub['class']}")
    inside = sub is not None and (
        parse_hex(sub["start"]) < parse_hex(a.get("at") or "$0000") < parse_hex(sub["end"])
    )
    if c == "split" and sub is not None and not inside:
        return refuse("bad_args", f"{a['at']} is not inside {sub['start']}-{sub['end']}")
    if c == "code":
        x = parse_hex(p["addr"])
        outer = w.proven.get(x)
        if outer is not None and outer != x:
            o = next((i for i in w.ins.values() if _at(i) == outer), None)
            skip = o is not None and o.data["mn"] in ("bit", "nop") and int(o.data["len"]) > 1
            if not skip:
                return refuse("not_instruction_start", f"inside ins:{hx(outer)}")
    if c in ("no-return", "inline-args") and parse_hex(p["routine"]) not in w.routines:
        return refuse("not_a_routine", p["routine"])
    if c == "target":
        i = w.ins.get(parse_hex(p["site"]))
        indirect = i is not None and (
            (i.data["mn"] == "jmp" and i.data["mode"] == "ind")
            or i.data["mn"] in ("rts", "rti")
            or any(
                x.data.get("vector") and parse_hex(x.data["ins"]) == parse_hex(p["site"])
                for x in w.view.of("patched_ins")
            )
        )
        if not indirect:
            return refuse("not_an_indirect_site", p["site"])
    return None


def _effect(p: dict[str, Any], sub: dict[str, Any] | None) -> list[Span]:
    """The bytes whose class, kind or extent the proposal would set."""
    c, a = p["command"], p.get("args", {})
    if c == "data":
        return [(parse_hex(p["start"]), parse_hex(p["end"]))]
    if c == "code":
        return [(parse_hex(p["addr"]), parse_hex(p["addr"]) + 1)]
    if c == "extent":
        return [(parse_hex(p["addr"]), parse_hex(a["end"]))]
    if c in ("kind", "split") and sub:
        return [(parse_hex(sub["start"]), parse_hex(sub["end"]))]
    if c == "merge" and sub:
        return [(parse_hex(sub["start"]), parse_hex(sub["other_end"]))]
    return []


def _directive(
    p: dict[str, Any], w: World, sub: dict[str, Any] | None, cited: list[Record]
) -> Verdict | None:
    c = p["command"]
    eff = _effect(p, sub)
    for d in w.view.of("pinned"):
        k = d.data["kind"]
        if k in ("force_data", "ignore"):
            ps, pe = parse_hex(d.data["start"]), parse_hex(d.data["end"])
            if any(s < pe and ps < e for s, e in eff):
                return refuse("directive_conflict", d.id)
        elif k in ("entry", "force_code") and c != "code":
            x = parse_hex(d.data["addr"])
            if any(s <= x < e for s, e in eff):
                return refuse("directive_conflict", d.id)
    return None


def _proven_code(
    p: dict[str, Any], w: World, sub: dict[str, Any] | None, cited: list[Record]
) -> Verdict | None:
    c = p["command"]
    if c in ("data", "extent", "merge"):
        spans = _effect(p, sub)
        if c == "merge" and sub is not None:
            # the two objects are judged by `merges_code`; here only what lies between them
            spans = [(parse_hex(sub["end"]), parse_hex(sub["other_start"]))]
        for s, e in spans:
            hit = next((b for b in range(s, e) if b in w.proven), None)
            if hit is not None:
                return refuse("proven_code", f"ins:{hx(w.proven[hit])}")
    return None


def _at(i: Record) -> int:
    return parse_hex(i.data["stored_at"] if i.data.get("stored_at") else i.data["addr"])


def _own_accessor(w: World, start: int) -> bool:
    return any(parse_hex(r.data["start"]) == start for r in w.view.of("accessor"))


def _shape(
    p: dict[str, Any], w: World, sub: dict[str, Any] | None, cited: list[Record]
) -> Verdict | None:
    c, a = p["command"], p.get("args", {})
    if c == "merge" and sub is not None:
        if "code" in (sub["class"], sub["other_class"]):
            return refuse("merges_code", f"{p['addr']} or {p['other']} is code")
        if sub["kind"] != sub["other_kind"]:
            return refuse("kind_mismatch", f"{sub['kind']} and {sub['other_kind']}")
    if c in ("merge", "extent"):
        (s, e), *_ = _effect(p, sub)
        crossed = sorted(x for x in w.proven_starts() if s < x < e)
        if c == "merge" and sub is not None:
            crossed = [x for x in crossed if x != parse_hex(sub["other_start"])]
        if crossed:
            return refuse("crosses_proven_start", hx(crossed[0]))
    pieces: list[Span] = []
    if c == "split" and sub is not None:
        s, e, x = parse_hex(sub["start"]), parse_hex(sub["end"]), parse_hex(a["at"])
        pieces = [(s, x), (x, e)]
    if c == "extent" and sub is not None:
        s, e, x = parse_hex(sub["start"]), parse_hex(sub["end"]), parse_hex(a["end"])
        pieces = [(s, x)] + ([(x, e)] if x < e else [])
    for s, e in pieces:
        if e - s < 2 and not _own_accessor(w, s):
            return refuse("piece_too_small", f"{hx(s)}-{hx(e)}")
    return None


def _vic(
    p: dict[str, Any], w: World, sub: dict[str, Any] | None, cited: list[Record]
) -> Verdict | None:
    c, a = p["command"], p.get("args", {})
    kind = a.get("kind")
    if c not in ("data", "kind") or kind not in VIC_KINDS:
        return None
    (s, e), *_ = _effect(p, sub) or [(parse_hex(p["addr"]), parse_hex(p["addr"]) + 1)]
    # a cited copy that moves the bytes: the VIC reads them at the destination, not here
    moved = any(
        r.type == "copy" and parse_hex(r.data["src"]) <= s < parse_hex(r.data["src_end"])
        for r in cited
    )
    if not moved and s % VIC_KINDS[kind]:
        return refuse(
            "vic_alignment", f"{kind} at {hx(s)} is off its {VIC_KINDS[kind]}-byte boundary"
        )
    reach = VicReach.of(w.view)
    if not moved and kind != "screen" and not any(ms <= s < me for ms, me in reach.mapped):
        for zs, ze, reason in reach.zones:
            if zs <= s < ze:
                return refuse("rom_shadow", f"{hx(s)} is {reason} for the VIC")
    if not reach.banks:
        return Verdict("accepted", detail="bank not checked")
    if moved or any(ms <= s < me for ms, me in reach.mapped):
        return None
    if (s & 0xC000) not in reach.banks:
        return refuse("vic_bank", f"{hx(s)} is outside the selected banks")
    return None


def _writer(p: dict[str, Any], w: World, cited: list[Record]) -> Verdict | None:
    """`target`: a cited writer whose stored word is known and is not the target."""
    if p["command"] != "target":
        return None
    if not w.live:
        return Verdict("accepted", detail="writer not checked before analysis")
    site = w.ins.get(parse_hex(p["site"]))
    if site is None or site.data["mode"] != "ind":
        return None
    from rc64.analyze.vectors import VectorTracking  # noqa: PLC0415
    from rc64.cpu.state import Env  # noqa: PLC0415

    cell = int(site.data["op"])
    hi = (cell & 0xFF00) | ((cell + 1) & 0xFF)
    stores = w.view.artifact("stores") or {}
    env = w.view.artifact("oracle_env") or Env()
    want = parse_hex(p["target"])
    seen: list[tuple[int, int]] = []
    for r in cited:
        if r.type != "xref" or r.data["kind"] == "read":
            continue
        ws = parse_hex(r.data["site"])
        for _addr, _v, post in stores.get(ws, []):
            if cell not in post.mem or hi not in post.mem:
                continue
            words = VectorTracking._words(post, cell, hi, env)
            if words is None:
                continue
            if want in words:
                return None
            seen += [(ws, x) for x in words]
    if seen:
        ws, x = seen[0]
        return refuse("writer_contradicts", f"the writer at {hx(ws)} stores {hx(x)}")
    return None


def _claim(p: dict[str, Any], sub: dict[str, Any] | None) -> dict[str, Any]:
    c, a = p["command"], p.get("args", {})
    out: dict[str, Any] = {"command": c, "basis": "proposal", "proposal": p["id"]}
    if c == "code":
        out["start"] = p["addr"]
    elif c == "target":
        out.update(site=p["site"], target=p["target"])
    elif c == "cell":
        out.update(cell=p["cell"], role=a["role"])
    elif c == "data":
        out.update(start=p["start"], end=p["end"], kind=a["kind"])
        if a.get("stride"):
            out["stride"] = int(a["stride"])
    elif c == "kind" and sub:
        out.update(start=sub["start"], kind=a["kind"])
    elif c == "extent" and sub:
        out.update(start=sub["start"], end=a["end"], kind=sub.get("kind"))
    elif c == "split" and sub:
        out.update(start=sub["start"], at=a["at"])
    elif c == "merge" and sub:
        out.update(start=sub["start"], end=sub["other_end"], kind=sub.get("kind"))
    elif c in ("no-return", "inline-args"):
        out["start"] = p["routine"]
        out.update({k: int(a[k]) for k in ("size", "terminator") if k in a})
    elif c == "format":
        out.update(start=p["addr"], grammar=a["grammar"])
    if sub:
        out["subject"] = sub
    return out
