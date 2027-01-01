"""The `semantics_migration` pass: what became of each semantics record when the facts moved.

A semantics record is written against one set of facts (`written_for`, stamped by `rc64 set`).
This pass compares that stamp with the current partition and writes one `semantic_status` per
record: `current`, `stale` (still attached, but what it describes changed), `absorbed` (its
object merged into one that has its own record), `orphaned` (nothing left to attach it to) or
`unstamped` (written before stamps existed). It never writes semantics.json: readers (`labels`,
`rc64 review`, `rc64 status`) read semantics through these records.

There is no lineage across runs, so the cases are decided from the stamp and the partition
alone, in a fixed order: same id, then covered by an earlier start, then a start inside the old
range, then orphaned.
"""

from __future__ import annotations

import bisect
import hashlib
from collections.abc import Iterable
from typing import Any

from rc64.analyze.base import Pass, RunContext, StoreView
from rc64.analyze.util import hx, parse_hex
from rc64.store.records import Record

# a named run of bytes stays a named run of bytes whether or not its kind is known yet
GROUP = {"data": "bytes", "unknown": "bytes", "code": "code"}


def blocks_digest(blocks: list[str]) -> str:
    return hashlib.sha1(",".join(blocks).encode()).hexdigest()[:12]


class SemanticsMigration(Pass):
    name = "semantics_migration"
    stage = "finish"
    needs = frozenset(
        {"object", "routine", "block", "cell_class", "ins", "patched_ins", "shared_tail"}
    )
    produces = frozenset({"semantic_status"})

    def run(self, view: StoreView, ctx: RunContext) -> Iterable[Record]:
        sem = {
            k: v for k, v in ctx.semantics.items() if not k.startswith("_") and isinstance(v, dict)
        }
        if not sem:
            return
        self.objs = sorted(view.of("object"), key=lambda o: parse_hex(o.data["start"]))
        self.starts = [parse_hex(o.data["start"]) for o in self.objs]
        self.by_id = {o.id: o for o in self.objs}
        self.routines = {r.id: r for r in view.of("routine")}
        self.cells = {c.id: c for c in view.of("cell_class")}
        self.sem = sem
        self.view = view
        if hasattr(self, "ins_at"):
            del self.ins_at
        for key in sorted(sem):
            data, sup = self._judge(key, sem[key].get("written_for"))
            data = {"key": key, **{k: v for k, v in data.items() if v not in (None, [], "")}}
            yield self.rec("semantic_status", f"semantic_status:{key}", "derived", data, sup)

    # ---- helpers -----------------------------------------------------------------------------

    def _covering(self, a: int) -> Record | None:
        i = bisect.bisect_right(self.starts, a) - 1
        if i >= 0 and a < parse_hex(self.objs[i].data["end"]):
            return self.objs[i]
        return None

    def _exists(self, key: str) -> bool:
        if key in self.by_id or key in self.routines:
            return True
        return key.startswith(("v:", "l:"))

    def _judge(self, key: str, wf: Any) -> tuple[dict[str, Any], list[str]]:
        if not isinstance(wf, dict):
            return {"status": "unstamped", "follows": key if self._exists(key) else None}, []
        if key.startswith("r:"):
            return self._routine(key, wf)
        if key.startswith("l:"):
            return self._code_label(key, wf)
        if key.startswith("v:"):
            return self._cell(key, wf)
        return self._object(key, wf)

    def _routine(self, key: str, wf: dict[str, Any]) -> tuple[dict[str, Any], list[str]]:
        r = self.routines.get(key)
        if r is not None:
            if blocks_digest(r.data["blocks"]) == wf.get("blocks"):
                return {"status": "current", "follows": key}, [key]
            return {
                "status": "stale",
                "reason": "blocks_changed",
                "follows": key,
                "last": wf,
            }, [key]
        try:
            a = parse_hex(key[2:])
        except ValueError:
            return {"status": "orphaned", "reason": "bad_key", "last": wf}, []
        for rid, other in sorted(self.routines.items()):
            if any(parse_hex(lo) <= a < parse_hex(hi) for lo, hi in other.data.get("ranges", [])):
                # its entry is now inside another routine
                status = "absorbed" if rid in self.sem else "stale"
                return {
                    "status": status,
                    "reason": "entry_gone",
                    "follows": rid,
                    "last": wf,
                }, [rid]
        return {"status": "orphaned", "reason": "entry_gone", "last": wf}, []

    def _cell(self, key: str, wf: dict[str, Any]) -> tuple[dict[str, Any], list[str]]:
        try:
            cid = f"cell_class:{hx(parse_hex(key[2:]))}"
        except ValueError:
            return {"status": "orphaned", "reason": "bad_key", "last": wf}, []
        c = self.cells.get(cid)
        now = c.data["class"] if c is not None else None
        sup = [cid] if c is not None else []
        if now == wf.get("cell_class"):
            return {"status": "current", "follows": key}, sup
        return {
            "status": "stale",
            "reason": "cell_class_changed",
            "detail": f"{wf.get('cell_class')} -> {now}",
            "follows": key,
            "last": wf,
        }, sup

    def _code_label(self, key: str, wf: dict[str, Any]) -> tuple[dict[str, Any], list[str]]:
        """An `l:` code label follows its address while that is still an instruction start
        inside a code object (not a routine entry or object start), or a patched operand."""
        try:
            a = parse_hex(key[2:])
        except ValueError:
            return {"status": "orphaned", "reason": "bad_key", "last": wf}, []
        o = self._covering(a)
        operand = any(
            p.data.get("role") != "opcode" and parse_hex(p.data["ins"]) + 1 == a
            for p in self.view.of("patched_ins")
        )
        entry = any(parse_hex(r.data["entry"]) == a for r in self.routines.values())
        start = o is not None and parse_hex(o.data["start"]) == a
        if start:  # an instruction of a routine that begins before it is the routine's own
            own = {t.data["block"] for t in self.view.of("shared_tail")}
            own.update(b for r in self.routines.values() for b in r.data["blocks"])
            start = not any(
                hx(a) in b.data["ins"] for b in self.view.of("block") if b.data["start"] in own
            )
        if not hasattr(self, "ins_at"):
            self.ins_at = {parse_hex(i.data["addr"]) for i in self.view.of("ins")}
        ins = a in self.ins_at
        if operand or (
            o is not None and o.data["class"] == "code" and ins and not (entry or start)
        ):
            return {"status": "current", "follows": key}, [o.id] if o is not None else []
        return {"status": "orphaned", "reason": "not_code_label", "last": wf}, []

    def _object(self, key: str, wf: dict[str, Any]) -> tuple[dict[str, Any], list[str]]:
        try:
            start = parse_hex(key[2:])
            old_end = parse_hex(wf["end"])
        except (ValueError, KeyError, TypeError):
            return {"status": "orphaned", "reason": "bad_key", "last": wf}, []
        old_group = GROUP.get(wf.get("class", ""), "bytes")
        o = self.by_id.get(key)
        if o is not None:  # 1. the same id
            end = parse_hex(o.data["end"])
            kind_note = (
                f"{wf.get('kind')} -> {o.data.get('kind')}"
                if o.data.get("kind") != wf.get("kind")
                else ""
            )
            if end == old_end:
                if not kind_note:
                    return {"status": "current", "follows": key}, [key]
                return {
                    "status": "stale",
                    "reason": "kind_changed",
                    "detail": kind_note,
                    "follows": key,
                    "last": wf,
                }, [key]
            pieces = [
                p.id
                for p in self.objs
                if end <= parse_hex(p.data["start"]) < old_end and p.id not in self.sem
            ]
            split = end < old_end and any(parse_hex(p.data["start"]) == end for p in self.objs)
            detail = f"{wf['end']} -> {o.data['end']}" + (f", {kind_note}" if kind_note else "")
            return {
                "status": "stale",
                "reason": "split" if split else "end_changed",
                "detail": detail,
                "follows": key,
                "new_pieces": pieces if split else [],
                "last": wf,
            }, [key, *(pieces if split else [])]
        cover = self._covering(start)
        if cover is not None and GROUP[cover.data["class"]] == old_group:
            cs = parse_hex(cover.data["start"])
            if cs == start:  # the same bytes under another class prefix (d: <-> u:)
                return {
                    "status": "stale",
                    "reason": "class_changed",
                    "detail": f"{wf.get('class')} -> {cover.data['class']}",
                    "follows": cover.id,
                    "last": wf,
                }, [cover.id]
            # 2. covered from an earlier start: merged into an object that has its own record,
            # or (when nothing else names that object) the start moved back and the name follows
            if cover.id in self.sem:
                return {
                    "status": "absorbed",
                    "reason": "merged",
                    "follows": cover.id,
                    "last": wf,
                }, [cover.id]
            return {
                "status": "stale",
                "reason": "start_moved",
                "detail": f"{hx(start)} -> {cover.data['start']}",
                "follows": cover.id,
                "last": wf,
            }, [cover.id]
        # 3. an object of the same sort that starts inside the old range
        for p in self.objs:
            ps = parse_hex(p.data["start"])
            if start < ps < old_end and GROUP[p.data["class"]] == old_group:
                if p.id in self.sem:
                    break
                return {
                    "status": "stale",
                    "reason": "start_moved",
                    "detail": f"{hx(start)} -> {p.data['start']}",
                    "follows": p.id,
                    "last": wf,
                }, [p.id]
        # 4. nothing to attach it to
        why = "now_code" if cover is not None and cover.data["class"] == "code" else "gone"
        if cover is not None and old_group == "code":
            why = "now_data"
        return {
            "status": "orphaned",
            "reason": why,
            "was": f"{hx(start)}-{wf['end']}",
            "last": wf,
        }, [cover.id] if cover is not None else []
