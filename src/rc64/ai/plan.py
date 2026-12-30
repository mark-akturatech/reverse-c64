"""`rc64 ai plan`: every AI task scored from facts, with its tier, model and why.

The first task is the program overview (`overview`, subject `program`). Then a
task is one routine (`routine`, for the routine analyst), one profiled cell (`cell`), one data
object that is not a variable (`data`) or one classified dead-code island (`island`). Each kind
has measures computed here from fact records of any authority; `tiers.json` weighs them, so a
threshold or weight changes without code. Nothing here writes: the plan is a function of the
facts, the unknowns list, the tier file and the escalation log.
"""

from __future__ import annotations

import bisect
from collections import Counter
from collections.abc import Callable
from pathlib import Path
from typing import Any

from rc64.ai import tiers as tiers_mod
from rc64.analyze.util import parse_hex as h
from rc64.facts import Facts
from rc64.store.records import Record
from rc64.store.workspace import Workspace

# measures rc64 computes, per task kind (a tier file may weigh only these)
MEASURES: dict[str, set[str]] = {
    # (asked before there are facts: scored by `start_packet`, not listed by the plan)
    "start": {"base", "rests", "handovers", "failed_proof"},
    "overview": {"routines", "irq_handlers", "state_machines", "strings", "no_text"},
    "research": {"searchable", "guess", "alternatives"},
    "brief": {"base", "research_items", "routines"},
    "routine": {
        "instructions", "callees", "scc", "indirect_unresolved", "indirect_guessed", "patched",
        "generated", "unknown_exits", "havoc", "widened", "irq_side", "handler", "open_cells",
        "indexed", "io_registers", "questions", "not_run",
    },
    "cell": {"open_readings", "routines", "webs", "irq_shared", "pointer_half", "unknown_stores"},
    "data": {"bytes", "generic_kind", "guessed_bounds", "readers", "parked", "objects"},
    "island": {"bytes", "unclassified", "unreferenced"},
    "pokes": {"variables", "web_pokes"},
    "architect": {"base", "routines", "named", "items"},
    "docs": {"base", "findings"},
    "rewrite": {"base", "listed"},
    "sound": {"base", "writers", "starts", "tables"},
    "bugs": {"signals", "strongest", "earlier", "instructions"},
    "values": {"base"},
    "publish": {"base"},
}  # fmt: skip
KIND_ORDER = ("overview", "research", "brief", "routine", "cell", "data", "island", "pokes",
              "architect", "rewrite", "bugs", "docs", "sound", "values",
              "publish")  # fmt: skip
# data kinds that say little about what the bytes are for (the labeller reads the accessors)
GENERIC_DATA = {None, "table", "buffer", "copied", "bytes"}
GUESSED_BASIS = {"fallback", "detector"}
# unknowns.json kinds already counted by their own measure
COUNTED_ELSEWHERE = {"context_widening"}
ROUTINE_OPEN = {"shapes", "unknown_store"}


def load_tiers(path: Path | None = None) -> tiers_mod.Tiers:
    return tiers_mod.load(path, MEASURES)


class Index:
    """The facts the measures read, indexed once."""

    def __init__(self, facts: Facts, unknowns: list[dict[str, Any]]) -> None:
        self.facts = facts
        self.unknowns = unknowns
        self.asked: set[str] = set()
        self.routines = facts.of("routine")
        blocks = {b.data["start"]: b.data for b in facts.of("block")}
        self.own: dict[str, set[int]] = {}
        self.owner: dict[int, set[str]] = {}
        for r in self.routines:
            mine = {h(a) for b in r.data["blocks"] for a in blocks.get(b, {}).get("ins", [])}
            self.own[r.id] = mine
            for a in mine:
                self.owner.setdefault(a, set()).add(r.id)
        self.scc_size = {
            m: len(s.data["members"]) for s in facts.of("scc") for m in s.data["members"]
        }
        self.ind_edges: dict[int, list[Record]] = {}
        for e in facts.of("edge"):
            if e.data["kind"] == "indirect_jump":
                self.ind_edges.setdefault(h(e.data["src"]), []).append(e)
        self.jmp_ind = {
            h(r.data["addr"])
            for r in facts.of("ins")
            if r.data["mn"] == "jmp" and r.data["mode"] == "ind"
        }
        self.summary = {s.data["routine"]: s.data for s in facts.of("summary")}
        self.context = {c.data["routine"]: c.data for c in facts.of("routine_context")}
        self.handlers = {h(r.data["addr"]) for r in facts.of("irq_handler")}
        self.widened = {
            h(u.data["where"])
            for u in facts.of("unknown.state_propagation")
            if u.data.get("kind") == "context_widening"
        }
        # cells whose reading is open (rule 10: which shape holds, a flag but for unknown
        # stores); `may_be_written` is a question about the cell, not its users
        self.open_cells = sorted(
            h(p.data["cell"])
            for p in facts.of("cell_profile")
            if any(q["q"] in ROUTINE_OPEN for q in p.data.get("open", []))
        )
        self.run = {r.data["routine"]: r.data for r in facts.of("run_profile")}
        self.generated = [
            (h(g.data["start"]), h(g.data["end"])) for g in facts.of("generated_region")
        ]
        self.program: dict[str, Any] = {}  # semantics `_program` (the overview), set by `build`
        self.ws_root: Path | None = None  # (the architect queue's workspace), set by `build`

    def by_site(self, rtype: str, key: str) -> dict[str, int]:
        """How many records of `rtype` have their `key` address in each routine."""
        got: Counter[str] = Counter()
        for r in self.facts.of(rtype):
            for rid in self.owner.get(h(r.data[key]), ()):
                got[rid] += 1
        return got


# ---- the program overview ------------------------------------------------------------------


def overview_measures(ix: Index) -> dict[str, dict[str, int]]:
    from rc64.ai.overview_packet import SUBJECT, readable_count  # noqa: PLC0415

    strings = readable_count(ix.facts)
    return {
        SUBJECT: {
            "routines": len(ix.routines),
            "irq_handlers": len(ix.facts.of("irq_handler")),
            "state_machines": len(ix.facts.of("state_machine")),
            "strings": strings,
            "no_text": int(strings == 0),
        }
    }


def research_measures(ix: Index) -> dict[str, dict[str, int]]:
    """One research task once the overview identifies or guesses the program (ai-research)."""
    ov = ix.program.get("overview")
    ident = ov.get("identification") if isinstance(ov, dict) else None
    if not isinstance(ident, dict) or ident.get("status") not in ("identified", "guess"):
        return {}
    return {
        "program": {
            "searchable": 1,
            "guess": int(ident["status"] == "guess"),
            "alternatives": len(ident.get("alternatives") or []),
        }
    }


def brief_measures(ix: Index) -> dict[str, dict[str, int]]:
    """One brief task once there is an overview."""
    if not isinstance(ix.program.get("overview"), dict):
        return {}
    rs = ix.program.get("research")
    items = rs.get("items") or [] if isinstance(rs, dict) and rs.get("status") == "draft" else []
    return {"program": {"base": 1, "research_items": len(items), "routines": len(ix.routines)}}


def architect_measures(ix: Index) -> dict[str, dict[str, int]]:
    """One architect task once there is an overview: its size is the
    program's routines, the names the earlier passes wrote and the architect-queue items."""
    if not isinstance(ix.program.get("overview"), dict):
        return {}
    sem = ix.facts.semantics
    named = sum(1 for k, v in sem.items() if not k.startswith("_") and isinstance(v, dict)
                and v.get("label"))  # fmt: skip
    from rc64.ai import routine_checks  # noqa: PLC0415
    from rc64.ai.tiers import read_jsonl  # noqa: PLC0415

    root = ix.ws_root
    items = len(read_jsonl(routine_checks.architect_path(root))) if root is not None else 0
    return {"program": {"base": 1, "routines": len(ix.routines), "named": named,
                        "items": items}}  # fmt: skip


def docs_measures(ix: Index) -> dict[str, dict[str, int]]:
    """One task per doc the doc-writer writes once there is an overview: its
    size is the findings of the doc's kinds."""
    if not isinstance(ix.program.get("overview"), dict) or ix.ws_root is None:
        return {}
    from rc64.ai import docs_packet, findings  # noqa: PLC0415

    rows = findings.current(ix.ws_root, ix.facts, today=False)
    return {f"doc:{d}": {"base": 1, "findings": sum(1 for r in rows
                                                   if r["kind"] in docs_packet.KINDS[d])}
            for d in docs_packet.DOCS}  # fmt: skip


def sound_measures(ix: Index) -> dict[str, dict[str, int]]:
    """One sound task for a program that writes the SID."""
    from rc64.sound import packet  # noqa: PLC0415

    w = packet.writers(ix.facts)
    if not w:
        return {}
    ids, level = packet.sound_routines(ix.facts)
    starts = sum(1 for r in ids if level[r] > 0)
    tables = packet.tables(ix.facts)
    return {"program": {"base": 1, "writers": len(w), "starts": starts, "tables": tables}}


def bugs_measures(ix: Index) -> dict[str, dict[str, int]]:
    """One task per routine the bug hunt asks about, once there is an overview."""
    if not isinstance(ix.program.get("overview"), dict) or ix.ws_root is None:
        return {}
    from rc64.ai import bug_packet  # noqa: PLC0415

    ws = Workspace(ix.ws_root)
    blocks = {b.data["start"]: len(b.data["ins"]) for b in ix.facts.of("block")}
    size = {r.id: sum(blocks.get(b, 0) for b in r.data["blocks"]) for r in ix.routines}
    old = bug_packet.earlier(ws, ix.facts, today=False)
    return {rid: {"signals": len(sigs), "strongest": max((s.strength for s in sigs), default=0),
                  "earlier": len(old.get(rid, [])), "instructions": size.get(rid, 0)}
            for rid, sigs in bug_packet.routines(ws, ix.facts, also=ix.asked).items()}  # fmt: skip


def rewrite_measures(ix: Index) -> dict[str, dict[str, int]]:
    """One task per context of the final rewrite once there is an architecture, the pages last:
    its size is the subjects it has to settle."""
    if not isinstance(ix.program.get("architecture"), dict) or ix.ws_root is None:
        return {}
    from rc64.ai import rewrite_select, rewrite_write  # noqa: PLC0415
    from rc64.semantics import rewritten  # noqa: PLC0415

    s = rewrite_select.Scene.of(Workspace(ix.ws_root), rewritten.base_facts(ix.facts))
    out = {f"rewrite:{r['context']}": {"base": 1, "listed": r["listed"]}
           for r in rewrite_write.counts(s)}  # fmt: skip
    if rewritten.before_it(*(ix.program.get("docs") or {}).values()):
        out[f"rewrite:{rewrite_select.DOCS}"] = {"base": 1, "listed": 0}
    return out


# ---- routine ------------------------------------------------------------------------------


def publish_measures(ix: Index) -> dict[str, dict[str, int]]:
    """The release editor's one call, once the docs' opening is written."""
    docs = ix.program.get("docs")
    return {"program": {"base": 1}} if isinstance(docs, dict) and docs.get("readme") else {}


def values_measures(ix: Index) -> dict[str, dict[str, int]]:
    """The one call that says what a finished program's numbers stand for."""
    docs = ix.program.get("docs")
    return {"program": {"base": 1}} if isinstance(docs, dict) and docs.get("readme") else {}


def _cells_in(cells: list[int], ranges: list[list[str]]) -> set[int]:
    got: set[int] = set()
    for lo, hi in ranges:
        a, b = h(lo), h(hi)
        got.update(cells[bisect.bisect_left(cells, a) : bisect.bisect_left(cells, b)])
    return got


def routine_measures(ix: Index) -> dict[str, dict[str, int]]:
    patched = ix.by_site("patched_ins", "ins")
    assumes: Counter[str] = Counter()
    for c in ix.facts.of("call_arg"):
        if c.data.get("assumes"):
            for rid in ix.owner.get(h(c.data["site"]), ()):
                assumes[rid] += 1
    indexed: Counter[str] = Counter()
    touched: dict[str, set[int]] = {}  # open cells the routine's own accesses reach
    io: dict[str, set[int]] = {}  # chip registers its own accesses name
    for x in ix.facts.of("xref"):
        xd = x.data
        owners = ix.owner.get(h(xd["site"]), ())
        if xd.get("index"):
            for rid in owners:
                indexed[rid] += 1
        base = h(xd["base"]) if xd.get("base") and xd["mode"] not in ("imm", "rel") else -1
        if 0xD000 <= base < 0xE000:
            for rid in owners:
                io.setdefault(rid, set()).add(base)
        if (
            owners
            and not xd.get("index")
            and xd.get("bounded")
            and xd["mode"] not in ("imm", "rel")
        ):
            got = _cells_in(ix.open_cells, xd["ranges"])
            for rid in owners if got else ():
                touched.setdefault(rid, set()).update(got)
    rts_dispatch: Counter[str] = Counter()
    for t in ix.facts.of("dispatch_table"):
        if h(t.data["site"]) not in ix.jmp_ind:
            for rid in ix.owner.get(h(t.data["site"]), ()):
                rts_dispatch[rid] += 1
    algos = Counter(a.data["routine"] for a in ix.facts.of("algorithm_match"))
    out: dict[str, dict[str, int]] = {}
    for r in ix.routines:
        d, rid, mine = r.data, r.id, ix.own[r.id]
        entry = h(d["entry"])
        unresolved = guessed = 0
        for a in mine & ix.jmp_ind:
            es = ix.ind_edges.get(a, [])
            if not es:
                unresolved += 1
            elif any(e.authority == "inferred" for e in es):
                guessed += 1
        ctx = ix.context.get(rid, {})
        qs = [
            q
            for q in ix.unknowns
            if q.get("kind") not in COUNTED_ELSEWHERE
            and (
                q.get("where", "").split(":")[0] == d["entry"]
                or q.get("where") in d["blocks"]
                or rid in q.get("id", "")
            )
        ]
        run = ix.run.get(rid)
        out[rid] = {
            "instructions": len(mine),
            "callees": len(set(d["calls"]) | set(d["tail_calls"])),
            "scc": ix.scc_size.get(rid, 1),
            "indirect_unresolved": unresolved,
            "indirect_guessed": guessed + rts_dispatch[rid],
            "patched": patched[rid],
            "generated": sum(1 for s, e in ix.generated if any(s <= a < e for a in mine)),
            "unknown_exits": sum(1 for x in d.get("exits", []) if x.get("kind") == "unknown"),
            "havoc": int(bool(ix.summary.get(rid, {}).get("havoc"))),
            "widened": int(entry in ix.widened),
            "irq_side": int(ctx.get("side") == "irq"),
            "handler": int(entry in ix.handlers),
            "open_cells": len(touched.get(rid, ())),
            "indexed": indexed[rid],
            "io_registers": len(io.get(rid, ())),
            "questions": len(qs) + assumes[rid] + algos[rid],
            "not_run": int(
                run is not None and not any(s.get("ran") for s in run["scripts"].values())
            ),
        }
    return out


# ---- cells, data, islands -----------------------------------------------------------------


def cell_measures(ix: Index) -> dict[str, dict[str, int]]:
    """One task per variable group, each measure summed over its cells."""
    from rc64.ai import var_groups  # noqa: PLC0415

    cls = {c.data["cell"]: c.data["class"] for c in ix.facts.of("cell_class")}
    prof = var_groups.profiles(ix.facts)
    out: dict[str, dict[str, int]] = {}
    for g in var_groups.groups(ix.facts):
        m = dict.fromkeys(
            ("open_readings", "routines", "webs", "irq_shared", "pointer_half", "unknown_stores"),
            0,
        )
        for c in g.cells:
            d = prof[c].data
            part = d.get("partner") or {}
            m["open_readings"] += len(d.get("open", []))
            m["routines"] += len(var_groups.accessors(d))
            m["webs"] += int(d.get("web_count", 1))
            m["irq_shared"] += int(cls.get(d["cell"]) == "shared")
            m["pointer_half"] += int(part.get("basis") == "pointer")
            m["unknown_stores"] += len(d.get("unknown_stores", []))
        out[g.gid] = m
    return out


def pokes_measures(ix: Index) -> dict[str, dict[str, int]]:
    """One `pokes` task when the program has a game variable or a research poke (ai-pokes)."""
    from rc64.ai import poke_candidates  # noqa: PLC0415

    gv = poke_candidates.game_variables(ix.facts.semantics)
    web = poke_candidates.web_pokes(ix.facts.semantics)
    if not gv and not web:
        return {}
    return {"program": {"variables": len(gv), "web_pokes": len(web)}}


def data_measures(ix: Index) -> dict[str, dict[str, int]]:
    """One task per data group: bytes and parked regions summed, a generic kind or
    a guessed bound in any member, the group's accessor routines, its object count."""
    from rc64.ai import data_groups  # noqa: PLC0415

    objs = {o.id: o for o in ix.facts.of("object")}
    parked = [(h(p.data["start"]), h(p.data["end"])) for p in ix.facts.of("parked")]
    out = {}
    for g in data_groups.groups(ix.facts):
        users: set[str] = set()
        m = dict.fromkeys(("bytes", "generic_kind", "guessed_bounds", "readers", "parked"), 0)
        for ob in g.objects:
            o = objs[ob.oid]
            b = o.data.get("bounds", {})
            basis = {b.get("start", {}).get("basis"), b.get("end", {}).get("basis")}
            m["bytes"] += ob.end - ob.start
            m["generic_kind"] |= int(o.data.get("kind") in GENERIC_DATA)
            m["guessed_bounds"] |= int(bool(basis & GUESSED_BASIS))
            m["parked"] += sum(1 for s, e in parked if s < ob.end and ob.start < e)
            users |= ob.users
        m["readers"] = len(users)
        m["objects"] = len(g.objects)
        out[g.gid] = m
    return out


def island_measures(ix: Index) -> dict[str, dict[str, int]]:
    islands = {i.id: i.data for i in ix.facts.of("island")}
    out = {}
    for c in ix.facts.of("dead_code_class"):
        isl = islands.get(c.data["island"], {})
        size = h(isl["end"]) - h(isl["start"]) if isl else 0
        out[c.data["island"]] = {
            "bytes": size,
            "unclassified": int(c.data["class"] == "unknown"),
            "unreferenced": int(not isl.get("referenced", False)),
        }
    return out


MEASURE_FNS: dict[str, Callable[[Index], dict[str, dict[str, int]]]] = {
    "overview": overview_measures,
    "research": research_measures,
    "brief": brief_measures,
    "routine": routine_measures,
    "cell": cell_measures,
    "data": data_measures,
    "island": island_measures,
    "pokes": pokes_measures,
    "architect": architect_measures,
    "docs": docs_measures,
    "sound": sound_measures,
    "bugs": bugs_measures,
    "rewrite": rewrite_measures,
    "values": values_measures,
    "publish": publish_measures,
}


# ---- the plan -------------------------------------------------------------------------------


def score(cfg: tiers_mod.Tiers, kind: str, m: dict[str, int]) -> tuple[int, list[dict[str, Any]]]:
    weights = cfg.kinds[kind].get("weights", {})
    total, reasons = 0, []
    for name in sorted(weights):
        pts = tiers_mod.points(weights[name], m.get(name, 0))
        if pts:
            total += pts
            reasons.append({"measure": name, "value": m.get(name, 0), "points": pts})
    return total, reasons


def build(
    ws: Workspace,
    cfg: tiers_mod.Tiers,
    kinds: list[str] | None = None,
    facts: Facts | None = None,
    keys: dict[tuple[str, str], str] | None = None,
    earned: dict[tuple[str, str], str] | None = None,
) -> list[dict[str, Any]]:
    """One row per task, in kind order then address order, with its escalation state. `keys`
    gives the current packet key of a task (kind, subject): its ladder is that key's series.
    `earned` gives the tier a task's last accepted answer was accepted at: a new series (a moved
    packet asked again) starts there when that is above the scored tier,
    so an answer the ladder had to climb for is not asked again below it."""
    facts = facts if facts is not None else Facts.load(ws)
    ix = Index(facts, ws.read_unknowns())
    ix.program = ws.semantics().get("_program", {})
    ix.ws_root = ws.root
    ix.asked = {s for k, s in keys or {} if k == "bugs"}  # (routines named by hand)
    events = tiers_mod.read_jsonl(tiers_mod.state_path(ws.root))
    keys = keys or {}
    rows = []
    for kind in KIND_ORDER:
        if kinds and kind not in kinds:
            continue
        measures = MEASURE_FNS[kind](ix)
        for subject in sorted(measures, key=_addr_key):
            total, reasons = score(cfg, kind, measures[subject])
            base = cfg.for_score(total)
            won = (earned or {}).get((kind, subject))
            if won in cfg.by_name and tiers_mod.TIER_NAMES.index(won) > tiers_mod.TIER_NAMES.index(
                    base.name):  # fmt: skip
                base = cfg.by_name[won]
            row: dict[str, Any] = {
                "kind": kind,
                "subject": subject,
                "agent": cfg.agent(kind),
                "score": total,
                "base_tier": base.name,
                "reasons": reasons,
            }
            mine = tiers_mod.series(events, kind, subject, keys.get((kind, subject)))
            lad = tiers_mod.fold(cfg, base.name, mine)
            now = cfg.by_name[lad.tier]
            row.update(now.brief())
            row["attempts_left"] = 0 if lad.state != "open" else now.attempts - lad.failures
            row["state"] = lad.state
            row["attempts_made"] = len(lad.attempts)
            rows.append(row)
    return rows


def _addr_key(subject: str) -> tuple[int, str]:
    tail = subject.rsplit("$", 1)[-1]
    try:
        return int(tail, 16), subject
    except ValueError:
        return 1 << 20, subject


def distribution(rows: list[dict[str, Any]]) -> dict[str, dict[str, int]]:
    """Tasks per kind and current tier, every tier listed."""
    out: dict[str, dict[str, int]] = {}
    for r in rows:
        out.setdefault(r["kind"], {t: 0 for t in tiers_mod.TIER_NAMES})[r["tier"]] += 1
    return out


def reason_text(reasons: list[dict[str, Any]]) -> str:
    return ", ".join(f"{r['measure']} {r['value']} (+{r['points']})" for r in reasons) or "-"


def lines(rows: list[dict[str, Any]], summary: bool = False) -> list[str]:
    out: list[str] = []
    if not summary:
        for r in rows:
            st = "" if r["state"] == "open" else f"  [{r['state'].replace('_', ' ')}]"
            esc = f" (scored {r['base_tier']})" if r["tier"] != r["base_tier"] else ""
            out.append(
                f"{r['kind']:7} {r['subject']:18} {r['score']:3}  {r['tier']}{esc}  "
                f"{r['model']} {r['effort']}  left {r['attempts_left']}{st}  "
                f"{reason_text(r['reasons'])}"
            )
    for kind, per in distribution(rows).items():
        n = sum(per.values())
        out.append(f"{kind}: {n} tasks  " + "  ".join(f"{t} {c}" for t, c in per.items()))
    if not rows:
        out.append("no AI tasks: the workspace has no routines, cells, data or islands")
    return out
