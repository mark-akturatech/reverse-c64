"""Read a workspace's facts back for rendering, graphing and inspection (never for writing)."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from rc64.analyze.util import parse_hex
from rc64.load import formats
from rc64.load.image import Image
from rc64.store.records import Record
from rc64.store.workspace import Workspace, file_stamp


@dataclass
class Facts:
    records: list[Record]
    meta: dict[str, Any]
    image: Image
    semantics: dict[str, Any] = field(default_factory=dict)
    _by_type: dict[str, list[Record]] = field(default_factory=dict)
    # what is computed from the records alone, once (never from the semantics: a copy of these
    # facts with other semantics, `with_semantics`, shares it)
    memo: dict[str, Any] = field(default_factory=dict, repr=False, compare=False)

    def __post_init__(self) -> None:
        if self._by_type:  # (given with the records: `with_semantics`)
            return
        for r in self.records:
            self._by_type.setdefault(r.type, []).append(r)
        for v in self._by_type.values():
            v.sort(key=lambda r: r.id)

    def with_semantics(self, semantics: dict[str, Any]) -> Facts:
        """The same records under other semantics, with nothing built again."""
        return Facts(self.records, self.meta, self.image, semantics, self._by_type, self.memo)

    def of(self, rtype: str) -> list[Record]:
        return self._by_type.get(rtype, [])

    def by_id(self) -> dict[str, Record]:
        """Record id -> record (built once: do not change it)."""
        if "by_id" not in self.memo:
            self.memo["by_id"] = {r.id: r for r in self.records}
        out: dict[str, Record] = self.memo["by_id"]
        return out

    def labels(self) -> dict[int, str]:
        return {parse_hex(r.data["addr"]): r.data["name"] for r in self.of("label")}

    def ins(self) -> dict[int, dict[str, Any]]:
        """Address -> instruction (built once: do not change it)."""
        if "ins" not in self.memo:
            self.memo["ins"] = {
                parse_hex(r.data["addr"]): {**r.data, "authority": r.authority}
                for r in self.of("ins")
            }
        out: dict[int, dict[str, Any]] = self.memo["ins"]
        return out

    @staticmethod
    def load(ws: Workspace, moves: bool = False) -> Facts:
        """The workspace's facts and semantics. What the source needs to be movable (`MOVES` and
        the labels only an `address_byte` asked for) is left out unless `moves`: the output side
        reads it, a question to a model does not change with it. The records of the last facts file
        read are kept: a command (or a replay in one process) that loads it again takes them."""
        stamp = (str(ws.facts_path), file_stamp(ws.facts_path), file_stamp(ws.project_path))
        if _LAST and _LAST[0][0] == stamp:
            return ws.adapt(_LAST[0][1 + moves].with_semantics(ws.semantics()))
        recs, meta = ws.read_facts()
        proj = ws.project()
        img = formats.load(
            ws.input_path,
            load=parse_hex(proj["load_address"])
            if proj["format"] == "raw" and proj.get("load_address")
            else None,
            boot=ws.boot,
        )
        facts = Facts(recs, meta, img, ws.semantics())
        kept = [r for r in recs if not _for_moves(r)]
        less = facts if len(kept) == len(recs) else Facts(kept, meta, img, facts.semantics)
        _LAST[:] = [(stamp, less.with_semantics({}), facts.with_semantics({}))]
        return ws.adapt(facts if moves else less)


# the last facts file read in this process: (its path and stamps, the facts without and with moves)
_LAST: list[tuple[Any, Facts, Facts]] = []

MOVES = ("address_byte", "pin", "free_space")


def _for_moves(r: Record) -> bool:
    return r.type in MOVES or (
        r.type in ("label", "label_under_io")
        and r.data.get("tier") == "auto"
        and str(r.data.get("for")).startswith("address_byte:")
    )
