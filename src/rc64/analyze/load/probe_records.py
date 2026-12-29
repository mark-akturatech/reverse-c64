"""The `probe_records` pass: what probe steps saw, as records.

`rc64 probe step` saves each step as `.rc64/probes/<session>/steps/<k>.json`; this load-stage
pass is their only reader. It writes one `probe_result:<session>:<k>` per step: the session, its
backend, base, routine and context, the step's request, and per variant the PC it started at,
the stop, the starting state's origin summary, the executed ranges with their instruction
starts, the indirect transfers, the pointers used and the watch timeline. Authority is
`observed` for a `vice` step and `inferred` for the simulated backends. A step whose input
SHA-256 is not this input's, or that does not parse, is an open question and no record. With no
probe directory (or no sessions) the pass writes nothing, so dropping a session removes its
records on the next analysis.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable, Iterator
from pathlib import Path
from typing import Any

from rc64.analyze.base import Pass, RunContext, StoreView
from rc64.store.records import Record, rid

SETTLE = "step the session again for this input, or drop it (`rc64 probe drop`)"
_REQUEST = ("frames", "max_steps", "time_limit")


def steps(probe_dir: Path) -> Iterator[tuple[str, Path]]:
    """(session, step file) for every saved step, in name order."""
    if not probe_dir.is_dir():
        return
    for d in sorted(probe_dir.iterdir()):
        if d.name.startswith(".") or not (d / "session.json").is_file():
            continue
        sd = d / "steps"
        for p in sorted(sd.glob("*.json")) if sd.is_dir() else []:
            yield d.name, p


def origin_summary(origins: dict[str, Any]) -> dict[str, Any]:
    """Bytes per origin, and the ranges whose origin is not the base."""
    count: dict[str, int] = {}
    other = []
    for r in origins.get("ranges", []):
        lo, _, hi = str(r["range"]).partition("-")
        n = int(hi[1:], 16) - int(lo[1:], 16) + 1
        count[r["origin"]] = count.get(r["origin"], 0) + n
        if r["origin"] != "base":
            other.append({k: r[k] for k in ("space", "range", "origin", "from") if k in r})
    regs = {k: v["origin"] for k, v in sorted(origins.get("registers", {}).items())}
    return {"bytes": dict(sorted(count.items())), "not_base": other, "registers": regs}


def _variant(v: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {
        "variant": v.get("variant", 0),
        "label": v.get("label", ""),
        "start_pc": v.get("start_pc"),
        "stop": v.get("stop", {}),
        "executed": v.get("executed", []),
        "starts": v.get("starts", []),
        "transfers": v.get("transfers", []),
        "pointers": v.get("pointers", []),
        "timeline": v.get("timeline", []),
    }
    if "origins" in v:
        out["origins"] = origin_summary(v["origins"])
    if "watch_mode" in v:
        out["watch_mode"] = v["watch_mode"]
    return out


class ProbeRecords(Pass):
    name = "probe_records"
    stage = "load"
    needs = frozenset({"image"})
    produces = frozenset({"probe_result"})

    def run(self, view: StoreView, ctx: RunContext) -> Iterable[Record]:
        if not ctx.probe_dir:
            return
        sha: str | None = None
        metas: dict[str, dict[str, Any]] = {}
        for sess, p in steps(Path(ctx.probe_dir)):
            where = f"{sess}/{p.name}"
            try:
                res = json.loads(p.read_text())
                if sess not in metas:
                    metas[sess] = json.loads((p.parent.parent / "session.json").read_text())
                k = int(res["step"])
                variants = [_variant(v) for v in res["variants"]]
            except (OSError, ValueError, KeyError, TypeError) as exc:
                yield self.unknown("probe_file", where, f"{where} is not a step result: {exc}",
                                   SETTLE, "observed")  # fmt: skip
                continue
            if sha is None:
                sha = hashlib.sha256(ctx.input_bytes).hexdigest()
            got = str(res.get("input_sha256", ""))
            if got != sha:
                why = (
                    f"{where} was stepped on an input with SHA-256 {got[:12]}..., not this one "
                    f"({sha[:12]}...)"
                )
                yield self.unknown("probe_input", where, why, SETTLE, "observed")
                continue
            meta = metas[sess]
            backend = str(res.get("backend", meta.get("backend", "")))
            req = res.get("request") or {}
            opts = req.get("options") or {}
            data: dict[str, Any] = {
                "session": sess,
                "step": k,
                "backend": backend,
                "base": meta.get("base", {}),
                "routine": meta.get("routine"),
                "context": meta.get("context"),
                "request": {
                    **{x: req[x] for x in _REQUEST if x in req},
                    "input": req.get("input") is not None,
                    "watch": list(opts.get("watch", [])),
                    "until": list(opts.get("until", [])),
                },
                "variants": variants,
            }
            if meta.get("parent"):
                data["parent"] = meta["parent"]
            mv = meta.get("variants", [])
            for v in variants:
                i = v["variant"]
                if isinstance(i, int) and 0 <= i < len(mv) and mv[i].get("each"):
                    v["each"] = mv[i]["each"]
            yield self.rec(
                "probe_result",
                rid("probe_result", sess, str(k)),
                "observed" if backend == "vice" else "inferred",
                data,
            )
