"""The record model: every fact a pass writes.

A record has an id built from its subject (never a counter), a type owned by exactly one pass,
an authority, the ids it rests on, and JSON data. Its authority may be no stronger than the
weakest record it rests on (`weakest`). Content hashes decide whether a re-run changed anything.
`prov` (where a record comes from, why it lost or stayed unknown) is written after the fixpoint
by `analyze/provenance.py` and is not part of the content hash: no pass reads it.
"""

from __future__ import annotations

import functools
import hashlib
import json
from dataclasses import dataclass, field
from typing import Any

AUTHORITIES = ("inferred", "derived", "observed")  # weakest first
_RANK = {a: i for i, a in enumerate(AUTHORITIES)}

# Which layer of facts.json a record type belongs to (PLAN 2.4a). Unlisted types are evidence.
CLAIM_TYPES = {
    "basic_program",
    "accessor",
    "cand",
    "island",
    "pinned",
    "copy",
    "fill",
    "sink",
    "proposal_claim",
    "stream_object",
}
# claims that are nothing without the evidence they decode from: refused with no supports
SUPPORTED_CLAIMS = {"stream_object"}
OBJECT_TYPES = {"object"}
LINEAGE_TYPES = {"lineage"}


def weakest(*auths: str) -> str:
    """The weakest of the given authorities (observed if none)."""
    if not auths:
        return "observed"
    return min(auths, key=_RANK.__getitem__)


def stronger(a: str, b: str) -> bool:
    return _RANK[a] > _RANK[b]


def addr(a: int) -> str:
    return f"${a & 0xFFFF:04X}"


def rid(kind: str, *parts: int | str) -> str:
    """A subject-derived id: rid('ins', 0xC000) == 'ins:$C000'."""
    return kind + ":" + ">".join(addr(p) if isinstance(p, int) else p for p in parts)


def layer(rtype: str) -> str:
    if rtype in OBJECT_TYPES:
        return "objects"
    if rtype in LINEAGE_TYPES:
        return "lineage"
    if rtype in CLAIM_TYPES:
        return "claims"
    return "evidence"


@dataclass(frozen=True)
class Record:
    id: str
    type: str
    authority: str
    data: dict[str, Any] = field(default_factory=dict)
    supports: tuple[str, ...] = ()
    by: str = ""  # the pass that wrote it
    # provenance, set after the fixpoint (never read by a pass, not in the content hash)
    prov: dict[str, Any] | None = field(default=None, compare=False)

    def __post_init__(self) -> None:
        if self.authority not in _RANK:
            raise ValueError(f"{self.id}: bad authority {self.authority!r}")

    @functools.cached_property
    def content_hash(self) -> str:
        # (kept: a record is never changed once made, and the runner compares every record
        # of a pass's output with the round before's)
        blob = json.dumps(
            [self.type, self.authority, self.data, sorted(self.supports)],
            sort_keys=True,
            separators=(",", ":"),
        )
        return hashlib.sha1(blob.encode()).hexdigest()

    def to_json(self) -> dict[str, Any]:
        out: dict[str, Any] = {"id": self.id, "type": self.type, "authority": self.authority}
        if self.supports:
            out["supports"] = sorted(self.supports)
        if self.by:
            out["by"] = self.by
        out["data"] = self.data
        if self.prov:
            out["prov"] = self.prov
        return out

    @staticmethod
    def from_json(obj: dict[str, Any]) -> Record:
        return Record(
            obj["id"],
            obj["type"],
            obj["authority"],
            obj.get("data", {}),
            tuple(obj.get("supports", ())),
            obj.get("by", ""),
            obj.get("prov"),
        )
