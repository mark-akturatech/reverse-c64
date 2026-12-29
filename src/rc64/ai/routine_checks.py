"""The routine checks after an answer: name twice, the blind
naming and the behaviour prediction. Nothing here calls a model.

- *Name twice*: a second, independent `routine-namer` reads the analyst's own packet and names
  the routine; `agreement.compare` grades the two. A `differ` is a ladder failure (the task goes
  up the ladder from the tier its answer was accepted at); a second `differ` for the same routine
  goes to the architect queue instead (`.rc64/ai/architect.jsonl`), the draft stands.
- *Blind naming*: the namer reads the routine's code with every name taken out (no overview,
  brief, terminology, research, callee drafts or pictures; tool names only) and names it again.
- *Behaviour prediction*: the `behaviour-predictor` reads only the names and comments written for
  the routine (and its callees' names and purposes) and predicts which chips and areas it reads
  and writes, whether it calls the ROM, loops and returns; the prediction is compared with the
  facts (the routine's and its callees' accesses, its loops, its exits).

The blind checks are measures: a `differ` is logged in `.rc64/ai/checks.jsonl` and queued for the
architect, never a ladder failure.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from rc64 import show
from rc64.ai import agreement, routine_kbcite, routine_packet, routine_queue
from rc64.ai.answers import now
from rc64.ai.overview import Finding, schema_findings
from rc64.ai.overview_packet import _scrub
from rc64.ai.tiers import Ladder, Tiers, append_jsonl, read_jsonl, state_path, step
from rc64.analyze.util import hx, parse_hex
from rc64.cpu.decode import decode
from rc64.facts import Facts
from rc64.store.workspace import Workspace

SECOND, BLIND, PREDICT = "routine-second", "routine-blind", "routine-predict"
KINDS = {"second": SECOND, "blind": BLIND, "predict": PREDICT}
CHECKS_VERSION = "checks/1"
S = "str"
NAMER: dict[str, Any] = {"routine": S, "label": S, "purpose": S, "why": S}
YES_NO = ("enum", ("yes", "no"))
AREAS = ("vic", "sid", "cia1", "cia2", "colour_ram", "cpu_port", "vectors")
PREDICTION: dict[str, Any] = {
    "routine": S,
    "reads": [("enum", AREAS)],
    "writes": [("enum", AREAS)],
    "rom_calls": YES_NO,
    "loops": YES_NO,
    "returns": YES_NO,
    "note": S,
}
NAMING = "naming:"  # the evidence prefix of a name-twice ladder failure


def checks_path(ws_root: Path) -> Path:
    return ws_root / ".rc64" / "ai" / "checks.jsonl"


def architect_path(ws_root: Path) -> Path:
    """The architect's queue (`/re-integrate` reads it): what the routine pass could not settle."""
    return ws_root / ".rc64" / "ai" / "architect.jsonl"


# ---- packets ------------------------------------------------------------------------------------


def second_packet(ws: Workspace, facts: Facts, rid: str) -> str:
    """The analyst's packet: it never shows the routine's own draft, nor any name an analysis
    took from a draft (`routine_packet.tool_named`), nor the library's leads (the second naming
    stays independent of a lead the analyst may have copied)."""
    from rc64.ai import library  # noqa: PLC0415

    return routine_packet._cut(routine_packet.build(ws, facts, rid), library.START, library.END)


def draft(facts: Facts, rid: str) -> dict[str, Any] | None:
    """The routine's current draft (label and purpose), what a naming is compared with."""
    rec = facts.semantics.get(rid) or {}
    return rec if rec.get("label") else None


BLIND_HEAD = (
    "You see one routine's code and the facts rc64 computed for it, with every name another "
    "agent or a person gave taken out (tool names only: sub_XXXX, dat_..., zp_...). Name it from "
    "the code alone. Cite fact ids as rc64 prints them (ins:$XXXX, xref:$XXXX, kb:<entry>)."
)


def blind_packet(ws: Workspace, facts: Facts, rid: str) -> str:
    """The routine's code with no names but the tool's and the KB's."""
    # no semantics, and the tools' names where an analysis took names from drafts
    named, back = routine_packet.tool_named(facts)
    bare = named.with_semantics({})
    listing = show.routine(ws, parse_hex(rid[2:]), "all", facts=bare)
    rts = {r.id: r.data for r in facts.of("routine")}
    labels = bare.labels()
    cs = [c for c in routine_queue.callees(rts[rid], set(rts)) if c != rid]
    lines = [
        f"# rc64 blind naming packet ({CHECKS_VERSION}): {rid}",
        BLIND_HEAD,
        "",
        *routine_packet.id_lines(facts, rid),
        "",
        *routine_packet.abi_lines(facts, rid),
        "",
        *[routine_packet.rename(x, back) for x in routine_packet.kb_lines(bare, rid)],
        "",
        *routine_packet.technique_lines(bare, rid),
        "",
        "## callees (tool names only)",
        *([f"{labels.get(parse_hex(c[2:]), c)} {c}" for c in cs] or ["none"]),
        "",
        "## listing and context (rc64 show routine from facts, no names)",
        routine_packet.rename(
            routine_packet.trim_state(listing, routine_packet._reads(facts, rid)), back
        ),
    ]
    return _scrub("\n".join(lines) + "\n", ws)


PREDICT_HEAD = (
    "You see only the names and comments another agent wrote for one routine, never its code. "
    "Predict what the code does: which chips and memory areas it reads and writes (its callees' "
    "accesses count), whether it calls the ROM, whether it loops and whether it returns."
)


def predict_packet(facts: Facts, rid: str) -> str:
    """Names and comments only: the routine's label, header, inline comments and
    block descriptions in code order, and its callees' names and purposes."""
    sem = facts.semantics
    rec = sem.get(rid) or {}
    if not rec.get("label") and not rec.get("header"):
        raise KeyError(f"{rid} has no name or header yet: run /re-routines first")
    recs = {r.id: r.data for r in facts.of("routine")}
    labels = facts.labels()
    out = [
        f"# rc64 behaviour prediction packet ({CHECKS_VERSION}): {rid}",
        PREDICT_HEAD,
        "",
        f"## the routine: {rec.get('label') or '(no name)'}",
        *(str(rec.get("header") or rec.get("purpose") or "").splitlines()),
        "",
        "## block descriptions (in code order)",
        *([f"- {t}" for _a, t in sorted((rec.get("blocks") or {}).items())] or ["none"]),
        "",
        "## inline comments (in code order)",
        *([f"- {t}" for _a, t in sorted((rec.get("comments") or {}).items())] or ["none"]),
        "",
        "## callees (names and purposes only)",
    ]
    cs = [c for c in routine_queue.callees(recs[rid], set(recs)) if c != rid]
    for c in cs:
        cr = sem.get(c) or {}
        name = cr.get("label") or labels.get(parse_hex(c[2:]), c)
        out.append(f"- {name}: {cr.get('purpose') or '(no purpose written)'}")
    if not cs:
        out.append("none")
    return "\n".join(out) + "\n"


# ---- what the facts say ------------------------------------------------------------------------


def area_of(a: int) -> str | None:
    if a in (0, 1):
        return "cpu_port"
    if 0x0300 <= a <= 0x0333 or 0xFFFA <= a <= 0xFFFF:
        return "vectors"
    if 0xD000 <= a <= 0xD3FF:
        return "vic"
    if 0xD400 <= a <= 0xD7FF:
        return "sid"
    if 0xD800 <= a <= 0xDBFF:
        return "colour_ram"
    if 0xDC00 <= a <= 0xDCFF:
        return "cia1"
    if 0xDD00 <= a <= 0xDDFF:
        return "cia2"
    return None


def reach(facts: Facts, rid: str) -> list[str]:
    """The routine, its direct callees, and every routine reached from them through callees
    outside the routine's own SCC: a deeper callee's access is what a
    callee's name stands for, while a state machine's SCC (in Archon most of the program) is not
    expanded, which no reading of one routine's names could predict."""
    recs = {r.id: r.data for r in facts.of("routine")}
    ids = set(recs)
    own = recs[rid].get("scc")
    out = [rid]
    seen = {rid}
    todo = [c for c in routine_queue.callees(recs[rid], ids) if c != rid]
    while todo:
        c = todo.pop(0)
        if c in seen:
            continue
        seen.add(c)
        out.append(c)
        if own is None or recs[c].get("scc") != own:
            todo += [x for x in routine_queue.callees(recs[c], ids) if x not in seen]
    return out


def _ins(facts: Facts, rid: str) -> list[Any]:
    recs = {r.id: r.data for r in facts.of("routine")}
    blocks = {b.data["start"]: b.data for b in facts.of("block")}
    d = recs[rid]
    return [decode(facts.image.read, parse_hex(a))
            for b in [*d["blocks"], *d.get("shared", [])] if b in blocks
            for a in blocks[b]["ins"]]  # fmt: skip


def returns_to_caller(facts: Facts, rid: str) -> bool:
    """The routine gives control back to its caller with `RTS`: its own, or one in a routine it
    jumps to at its end (a tail call), never an `RTI` (an interrupt handler, or a jump to one)."""
    recs = {r.id: r.data for r in facts.of("routine")}
    seen: set[str] = set()
    todo = [rid]
    while todo:
        r = todo.pop()
        if r in seen or r not in recs or recs[r].get("no_return"):
            continue
        seen.add(r)
        if any(i.mnemonic == "rts" for i in _ins(facts, r)):
            return True
        todo += [f"r:{hx(parse_hex(t))}" for t in recs[r].get("tail_calls", [])]
    return False


def unresolved_jumps(facts: Facts, rids: list[str]) -> bool:
    """A `JMP (ind)` in one of the routines whose targets the facts do not all know (no edge, or
    an edge only maybe taken): where it goes, the ROM or a return, the facts cannot see."""
    edges: dict[str, list[dict[str, Any]]] = {}
    for e in facts.of("edge"):
        if e.data["kind"] == "indirect_jump":
            edges.setdefault(e.data["src"], []).append(e.data)
    for r in rids:
        for i in _ins(facts, r):
            if i.mnemonic == "jmp" and i.mode == "ind":
                es = edges.get(f"${i.addr:04X}", [])
                if not es or any(e.get("maybe") for e in es):
                    return True
    return False


def actual(facts: Facts, rid: str) -> dict[str, Any]:
    """The behaviour the facts show: areas read and written by the routine and its direct
    callees (xrefs), ROM calls (a JSR/JMP into BASIC or KERNAL ROM the program keeps nothing
    at), loops of its own and whether it returns to its caller. What the deeper reach (below the
    routine's SCC) touches is kept apart: predicting it is allowed, missing it is not counted."""
    recs = {r.id: r.data for r in facts.of("routine")}
    deep = reach(facts, rid)
    out = _areas(facts, recs, direct(facts, rid))
    below = _areas(facts, recs, deep)
    loops = any(lp.data["routine"] == rid for lp in facts.of("loop"))
    return {
        **out,
        "loops": loops,
        "returns": returns_to_caller(facts, rid),
        # areas a callee's callee (below the routine's SCC) touches: predicting one is no extra
        "deep_reads": sorted(set(below["reads"]) - set(out["reads"])),
        "deep_writes": sorted(set(below["writes"]) - set(out["writes"])),
        "deep_rom": below["rom_calls"] and not out["rom_calls"],
        # where the routine or a direct callee jumps through a vector the facts do not resolve,
        # a ROM call or a return may be behind it: neither answer is counted
        "open_jumps": unresolved_jumps(facts, direct(facts, rid)),
    }


def direct(facts: Facts, rid: str) -> list[str]:
    """The routine and the routines it calls or tail-calls directly (the predict packet's)."""
    recs = {r.id: r.data for r in facts.of("routine")}
    return [rid, *(c for c in routine_queue.callees(recs[rid], set(recs)) if c != rid)]


def _areas(facts: Facts, recs: dict[str, Any], rids: list[str]) -> dict[str, Any]:
    owned: set[int] = set()
    for r in rids:
        for lo, hi in recs[r].get("ranges") or []:
            owned.update(range(parse_hex(lo), parse_hex(hi)))
    own = routine_kbcite.owned(facts)  # the program's own objects: RAM under ROM included
    reads: set[str] = set()
    writes: set[str] = set()
    open_reads = open_writes = rom = False
    for x in facts.of("xref"):
        d = x.data
        if parse_hex(d["site"]) not in owned:
            continue
        base = parse_hex(d["base"]) if d.get("base") else None
        if base is None:
            continue
        if d.get("mn") in ("jsr", "jmp"):
            rom |= routine_kbcite.hardware(base, own) and not 0xD000 <= base <= 0xDFFF
            continue
        through = d.get("mode") in ("izy", "izx", "ind")  # base is the pointer, not the target
        areas = {area_of(parse_hex(lo)) for lo, _hi in d.get("ranges") or []}
        if not through:
            areas.add(area_of(base))
        unbounded = not d.get("bounded", True) or (through and not d.get("ranges"))
        if d["kind"] in ("read", "modify"):
            reads |= {a for a in areas if a}
            open_reads |= unbounded
        if d["kind"] in ("write", "modify"):
            writes |= {a for a in areas if a}
            open_writes |= unbounded
    for pi in facts.of("patched_ins"):  # an operand the program rewrites: any target
        pd = pi.data
        if parse_hex(pd["ins"]) in owned and str(pd.get("role", "")).startswith("operand"):
            store = pd.get("mn") in ("sta", "stx", "sty", "inc", "dec", "asl", "lsr", "rol", "ror")
            open_writes |= store
            open_reads |= not store or pd.get("mn") in ("inc", "dec", "asl", "lsr", "rol", "ror")
    return {
        "reads": sorted(reads),
        "writes": sorted(writes),
        "rom_calls": rom,
        # a pointer the facts cannot bound, or an operand the program rewrites, may reach any
        # area: an area predicted for it is no mismatch
        "open_reads": open_reads,
        "open_writes": open_writes,
    }


def compare_prediction(pred: dict[str, Any], got: dict[str, Any]) -> dict[str, Any]:
    """`agree` with no mismatch, `close` with one, `differ` with more. A mismatch is an area
    predicted that the facts never touch (`extra`), one touched but not predicted (`missing`),
    or a yes/no that the facts contradict. An area predicted for a read or write the facts cannot
    bound (a pointer of unknown range) is not counted as extra."""
    pa = set(pred["reads"]) | set(pred["writes"])
    ga = set(got["reads"]) | set(got["writes"])
    maybe = {a for a in pred["reads"] if got.get("open_reads")}
    maybe |= {a for a in pred["writes"] if got.get("open_writes")}
    maybe |= set(pred["reads"]) & set(got.get("deep_reads", []))
    maybe |= set(pred["writes"]) & set(got.get("deep_writes", []))
    extra, missing = sorted(pa - ga - maybe), sorted(ga - pa)
    unseen = ("rom_calls", "returns") if got.get("open_jumps") else ()
    if pred["rom_calls"] == "yes" and got.get("deep_rom"):
        unseen = (*unseen, "rom_calls")
    wrong = [k for k in ("rom_calls", "loops", "returns")
             if (pred[k] == "yes") != got[k] and k not in unseen]  # fmt: skip
    n = len(extra) + len(missing) + len(wrong)
    level = "agree" if n == 0 else "close" if n == 1 else "differ"
    return {
        "level": level,
        "extra": extra,
        "missing": missing,
        "wrong": wrong,
        "not_counted": sorted(set(unseen)),
        "predicted": sorted(pa),
        "facts": sorted(ga),
    }


# ---- answers ----------------------------------------------------------------------------------


def check(kind: str, answer: Any, rid: str) -> list[Finding]:
    out: list[Finding] = []
    schema_findings(answer, PREDICTION if kind == "predict" else NAMER, "", out)
    if not out and answer["routine"] != rid:
        out.append(Finding("wrong_routine", "routine", f"the answer is for {answer['routine']}"))
    if not out and kind != "predict":
        lab = str(answer["label"])
        if not lab.replace("_", "").isalnum() or lab != lab.lower():
            out.append(Finding("bad_casing", "label", "lower snake case"))
    return out


def grade(
    kind: str, answer: dict[str, Any], facts: Facts, rid: str, first: dict[str, Any] | None
) -> dict[str, Any]:
    """The check's result: namings against `first` (the analyst's answer), a prediction against
    the facts."""
    if kind == "predict":
        return compare_prediction(answer, actual(facts, rid))
    if first is None:
        raise KeyError(f"no analyst answer for {rid} to compare with")
    return agreement.compare(first, answer)


def log(ws_root: Path, row: dict[str, Any]) -> None:
    append_jsonl(checks_path(ws_root), {**row, "at": now()})


def to_architect(ws_root: Path, row: dict[str, Any]) -> None:
    append_jsonl(architect_path(ws_root), {**row, "at": now()})


def regrade_same_tier(
    ws_root: Path, store: Any, facts: Facts, rid: str, key: str, answer: dict[str, Any]
) -> dict[str, Any] | None:
    """A name-twice reopen at the top of the ladder asks the analyst again at the same tier,
    so the second naming's key (packet and tier) does not move and its stored answer is reused:
    the new analyst answer is graded against it when written (live and in a replay alike), and a
    second `differ` goes to the architect queue as it would on any other tier. Returns the row
    queued, or None."""
    fails = [e for e in naming_failures(ws_root, rid) if e.get("key") == key]
    rec = store.get(key)
    if not fails or rec is None or fails[-1].get("tier") != rec.get("tier"):
        return None
    answered = [r for r in store.records() if r["key"] == key and r["outcome"] == "accepted"]
    if len(answered) < 2:  # (the disputed answer itself: not asked again yet)
        return None
    graded = [r for r in read_jsonl(checks_path(ws_root))
              if r.get("kind") == "second" and r.get("subject") == rid
              and r.get("answer_key") == key and r.get("tier") == rec.get("tier")]  # fmt: skip
    queued = any(r.get("subject") == rid and r.get("reason") == "names_disagree_twice"
                 and r.get("answer_key") == key
                 for r in read_jsonl(architect_path(ws_root)))  # fmt: skip
    namer = store.get(graded[-1]["key"]) if graded else None
    if queued or namer is None or namer.get("outcome") != "accepted":
        return None
    result = grade("second", namer["answer"], facts, rid, dict(answer))
    row = {"kind": "second", "subject": rid, "key": graded[-1]["key"], "answer_key": key,
           "tier": rec.get("tier"), **result}  # fmt: skip
    log(ws_root, row)
    if result["level"] != "differ":
        return None
    evidence = (
        f"{NAMING} {result['first']} vs {result['second']} "
        f"(label overlap {result['label_overlap']}, purpose {result['purpose_dice']})"
    )
    row = {**row, "reason": "names_disagree_twice", "evidence": evidence}
    to_architect(ws_root, row)
    return row


def naming_failures(ws_root: Path, rid: str) -> list[dict[str, Any]]:
    """Earlier name-twice ladder failures of the routine (any series)."""
    return [
        e
        for e in read_jsonl(state_path(ws_root))
        if e.get("subject") == rid and str(e.get("evidence") or "").startswith(NAMING)
    ]


def reopen_up(
    cfg: Tiers,
    ws_root: Path,
    task: dict[str, Any],
    done_tier: str,
    key: str,
    evidence: str,
    run: str | None,
) -> Ladder:
    """A name-twice disagreement on an accepted answer: a new series for the same packet, started
    at the tier the answer was accepted at with one failure there (so it goes up the ladder)."""
    lad = Ladder(done_tier)
    t = cfg.by_name[done_tier]
    ev = {
        "kind": task["kind"],
        "subject": task["subject"],
        "tier": t.name,
        "model": t.model_id,
        "effort": t.effort,
        "outcome": "disagree",
        "evidence": evidence,
        "run": run,
        "at": now(),
        "key": key,
        "reopen": True,
    }
    step(cfg, lad, "disagree")
    lad.attempts.append(ev)
    append_jsonl(state_path(ws_root), ev)
    return lad


def summary(ws_root: Path) -> dict[str, dict[str, int]]:
    """Per check kind, the latest result per routine counted by level."""
    last: dict[tuple[str, str], str] = {}
    for r in read_jsonl(checks_path(ws_root)):
        last[(r["kind"], r["subject"])] = r["level"]
    out: dict[str, dict[str, int]] = {}
    for (kind, _s), level in last.items():
        out.setdefault(kind, {})
        out[kind][level] = out[kind].get(level, 0) + 1
    return out


def rid_of(text: str) -> str:
    return text if text.startswith("r:") else f"r:{hx(parse_hex(text))}"
