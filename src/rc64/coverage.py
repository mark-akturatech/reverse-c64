"""What the recorded runs reached, read back from the facts for `rc64 status`, `rc64 show` and
the docs (dynamic-coverage, group 6). Reads the store and the trace directory only.

Shares are of code bytes (the `object` records of class code): a byte is `observed` when a
VICE run executed it, `simulated` when only machine-recorder runs did (a `trace_exec` record's
evidence is `observed` as soon as one observed run supports it, so the two never overlap).
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from typing import Any

from rc64.analyze.util import hx, parse_hex, runs
from rc64.facts import Facts
from rc64.store.workspace import Workspace
from rc64.trace import tracefile

UNREACHED = 10  # the largest code regions no run reached, listed


@dataclass
class Run:
    name: str
    recorder: str = "?"
    evidence: str = "?"
    frames: int = 0
    ran: int = 0
    stop: str = "?"
    script: str = "none"
    phases: list[str] = field(default_factory=list)
    other_input: bool = False
    error: str = ""


@dataclass
class Coverage:
    runs: list[Run]
    code: int = 0  # code bytes
    observed: int = 0  # code bytes an observed run executed
    simulated: int = 0  # code bytes only simulated runs executed
    phases: dict[str, int] = field(default_factory=dict)  # phase -> code bytes executed in it
    unreached: list[tuple[int, int]] = field(default_factory=list)  # (start, end exclusive)
    unreached_bytes: int = 0
    unreached_regions: int = 0
    conflicts: int = 0
    contradictions: int = 0
    skipped: list[str] = field(default_factory=list)  # files analyze skipped (another input)
    executed: dict[int, str] = field(default_factory=dict)  # byte -> observed | simulated

    @property
    def any(self) -> bool:
        return bool(self.runs) or bool(self.executed)


def saved_runs(ws: Workspace) -> list[Run]:
    """The runs saved under `.rc64/trace/`, as `rc64 trace --list` reads them."""
    sha = ws.project()["sha256"]
    out = []
    for p in tracefile.files(ws.trace_dir):
        run = Run(tracefile.run_name(p))
        try:
            tr = tracefile.load(p)
        except tracefile.TraceError as exc:
            run.error = str(exc)
            out.append(run)
            continue
        run.recorder, run.evidence = tr.recorder, tr.evidence
        run.frames, run.ran = tr.frames, tr.ran
        run.stop = str(tr.stop.get("reason", "?"))
        run.script = str((tr.script or {}).get("source", "none")) if tr.script else "none"
        run.phases = [ph.name for ph in tr.phases]
        run.other_input = tr.input_sha256 != sha
        out.append(run)
    return out


def code_bytes(facts: Facts) -> set[int]:
    out: set[int] = set()
    for o in facts.of("object"):
        if o.data["class"] == "code":
            out.update(range(parse_hex(o.data["start"]), parse_hex(o.data["end"])))
    return out


def executed(facts: Facts) -> dict[int, str]:
    """Every executed byte -> the evidence of the strongest run that executed it."""
    out: dict[int, str] = {}
    for r in facts.of("trace_exec"):
        ev = str(r.data.get("evidence", "simulated"))
        for a in range(parse_hex(r.data["start"]), parse_hex(r.data["end"])):
            if out.get(a) != "observed":
                out[a] = ev
    return out


def build(ws: Workspace, facts: Facts) -> Coverage:
    cov = Coverage(saved_runs(ws))
    cov.executed = executed(facts)
    if not cov.any:
        return cov
    code = code_bytes(facts)
    cov.code = len(code)
    ev = Counter(cov.executed[a] for a in code if a in cov.executed)
    cov.observed, cov.simulated = ev["observed"], ev["simulated"]
    per: Counter[str] = Counter()
    for r in facts.of("trace_exec"):
        span = range(parse_hex(r.data["start"]), parse_hex(r.data["end"]))
        n = sum(1 for a in span if a in code)
        for ph in r.data.get("phases", []):
            per[ph] += n
    for run in cov.runs:
        for ph in run.phases:
            per.setdefault(ph, 0)
    cov.phases = dict(sorted(per.items()))
    # cut at object boundaries, so that each region is inside one routine's or block's object
    gaps = [
        g
        for o in facts.of("object")
        if o.data["class"] == "code"
        for g in runs(
            a
            for a in range(parse_hex(o.data["start"]), parse_hex(o.data["end"]))
            if a not in cov.executed
        )
    ]
    cov.unreached_bytes = sum(e - s for s, e in gaps)
    cov.unreached_regions = len(gaps)
    cov.unreached = sorted(gaps, key=lambda g: (g[0] - g[1], g[0]))[:UNREACHED]
    kinds = Counter(u.data.get("kind") for u in facts.records if u.type.startswith("unknown."))
    cov.conflicts, cov.contradictions = kinds["trace_conflict"], kinds["contradiction"]
    cov.skipped = sorted(
        str(u.data["where"])
        for u in facts.records
        if u.type.startswith("unknown.") and u.data.get("kind") in ("trace_input", "trace_file")
    )
    return cov


def plural(n: int, word: str) -> str:
    return f"{n} {word}" + ("" if n == 1 else "s")


def pct(n: int, total: int) -> str:
    return f"{100 * n / total:.1f}%" if total else "0.0%"


def where(facts: Facts, a: int, labels: dict[int, str] | None = None) -> str:
    """`label` or `label+$N` of the code object holding `a` (the address when none)."""
    names = facts.labels() if labels is None else labels
    for o in facts.of("object"):
        s, e = parse_hex(o.data["start"]), parse_hex(o.data["end"])
        if s <= a < e and s in names:
            return names[s] + (f"+${a - s:X}" if a > s else "")
    return names.get(a, hx(a))


def status_lines(ws: Workspace, facts: Facts) -> list[str]:
    """The run lines of `rc64 status`: one line when there is no trace."""
    cov = build(ws, facts)
    if not cov.any:
        return ["runs: none (record one with `rc64 trace`, then `rc64 analyze`)"]
    by = Counter(r.evidence for r in cov.runs)
    out = [
        f"runs: {len(cov.runs)} ("
        + ", ".join(f"{k} {by[k]}" for k in sorted(by))
        + ")"
        + (f"; skipped by analyze: {', '.join(cov.skipped)}" if cov.skipped else "")
    ]
    done = cov.observed + cov.simulated
    out.append(
        f"executed in a run: {pct(done, cov.code)} of {cov.code} code bytes "
        f"(observed {cov.observed} bytes {pct(cov.observed, cov.code)}, "
        f"simulated only {cov.simulated} bytes {pct(cov.simulated, cov.code)})"
    )
    if cov.phases:
        out.append(
            "per phase: " + ", ".join(f"{p} {pct(n, cov.code)}" for p, n in cov.phases.items())
        )
    out.append(
        f"trace conflicts {cov.conflicts}, contradictions {cov.contradictions}"
        + (" (see unknowns.json)" if cov.conflicts or cov.contradictions else "")
    )
    if cov.unreached:
        labels = facts.labels()
        out.append(
            f"unreached code: {cov.unreached_bytes} bytes in "
            f"{plural(cov.unreached_regions, 'region')}; the largest {len(cov.unreached)}:"
        )
        for s, e in cov.unreached:
            out.append(f"  {hx(s)}-{hx(e - 1)} {e - s:6} bytes  {where(facts, s, labels)}")
    return out


def exec_cell(cov: Coverage, start: int, end: int) -> dict[str, int]:
    """{observed, simulated} executed bytes of `start..end` (exclusive)."""
    c = Counter(cov.executed[a] for a in range(start, end) if a in cov.executed)
    return {k: c[k] for k in ("observed", "simulated") if c[k]}


def describe_exec(cell: dict[str, Any]) -> str:
    return ", ".join(f"{k} {cell[k]}" for k in ("observed", "simulated") if cell.get(k))
