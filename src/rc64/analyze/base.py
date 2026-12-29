"""The pass interface, the read-only store view passes see, and the run context.

A pass is a pure function of the store: `run(view, ctx)` returns its complete record set. The
runner diffs it against the previous set; a pass never reports "changed" itself. `needs` are
record types that must come from an earlier pass (they order the registry); `uses` are
feedback inputs from later passes, empty on the first round. Every pass may also produce
`unknown.<name>` records: open questions with what would settle them.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any, ClassVar

from rc64.store.records import Record


class StoreView:
    """The current records by type, plus in-memory artifacts (decoded image, CFG, oracle)."""

    def __init__(self) -> None:
        self._by_type: dict[str, dict[str, Record]] = {}
        self.artifacts: dict[str, Any] = {}

    def of(self, rtype: str) -> list[Record]:
        return [self._by_type[rtype][k] for k in sorted(self._by_type.get(rtype, {}))]

    def map(self, rtype: str) -> dict[str, Record]:
        return self._by_type.get(rtype, {})

    def get(self, rid: str) -> Record | None:
        for recs in self._by_type.values():
            r = recs.get(rid)
            if r is not None:
                return r
        return None

    def has(self, rtype: str) -> bool:
        return bool(self._by_type.get(rtype))

    def types(self) -> list[str]:
        return sorted(self._by_type)

    def replace(self, rtype: str, records: dict[str, Record]) -> None:
        self._by_type[rtype] = records

    def all(self) -> list[Record]:
        return [r for t in sorted(self._by_type) for r in self.of(t)]

    def artifact(self, name: str, default: Any = None) -> Any:
        return self.artifacts.get(name, default)


@dataclass
class RunContext:
    input_bytes: bytes
    input_name: str
    directives: dict[str, Any] = field(default_factory=dict)
    semantics: dict[str, Any] = field(default_factory=dict)
    settings: dict[str, Any] = field(default_factory=dict)
    round: int = 0
    # ids of decision records the runner froze absent (a claim that removes its own evidence)
    frozen: frozenset[str] = frozenset()
    # what changed in the running pass's inputs since it last ran (set by the runner; None on
    # the pass's first run, when everything is new)
    changes: dict[str, Changes] | None = None
    # the workspace's trace directory (`.rc64/trace/`): read only by the trace passes
    trace_dir: str | None = None
    # the workspace's probe sessions (`.rc64/probes/`): read only by `probe_records`
    probe_dir: str | None = None
    # the workspace's profile (`.rc64/profile/`): read only by `display_use` and
    # `run_profile`
    profile_dir: str | None = None
    # the workspace's origins runs (`.rc64/origins.json`): read only by `address_bytes`
    origins: str | None = None
    # what a pass turned down on its last run (rejected decodes, losing candidates), per pass
    # name: read only by the provenance step after the fixpoint, never by a pass
    notes: dict[str, Any] = field(default_factory=dict)

    def setting(self, key: str, default: Any) -> Any:
        return self.settings.get(key, default)

    def changed(self, rtype: str) -> Changes | None:
        """The `rtype` record ids added, removed or changed since the running pass last ran;
        None when it never ran (treat everything as new)."""
        if self.changes is None:
            return None
        return self.changes.get(rtype, NO_CHANGES)


@dataclass(frozen=True)
class Changes:
    added: frozenset[str] = frozenset()
    removed: frozenset[str] = frozenset()
    changed: frozenset[str] = frozenset()

    def __bool__(self) -> bool:
        return bool(self.added or self.removed or self.changed)

    @property
    def ids(self) -> frozenset[str]:
        return self.added | self.removed | self.changed


NO_CHANGES = Changes()


class Pass:
    name: ClassVar[str] = ""
    version: ClassVar[int] = 1
    stage: ClassVar[str] = "analysis"
    needs: ClassVar[frozenset[str]] = frozenset()
    uses: ClassVar[frozenset[str]] = frozenset()
    produces: ClassVar[frozenset[str]] = frozenset()
    stub: ClassVar[bool] = False

    @classmethod
    def all_produces(cls) -> frozenset[str]:
        return cls.produces | {f"unknown.{cls.name}"}

    def run(self, view: StoreView, ctx: RunContext) -> Iterable[Record]:
        raise NotImplementedError

    # helpers ---------------------------------------------------------------------------------

    def rec(
        self,
        rtype: str,
        rid: str,
        authority: str,
        data: dict[str, Any] | None = None,
        supports: Iterable[str] = (),
    ) -> Record:
        return Record(rid, rtype, authority, data or {}, tuple(sorted(set(supports))), self.name)

    def unknown(
        self,
        kind: str,
        where: str,
        why: str,
        settle: str,
        authority: str = "derived",
        supports: Iterable[str] = (),
        detail: dict[str, Any] | None = None,
    ) -> Record:
        """An open question. `detail` is what the pass saw before it gave up, for whoever
        (a model, a person) takes the question on."""
        data: dict[str, Any] = {"kind": kind, "where": where, "why": why, "settle": settle}
        if detail:
            data["detail"] = detail
        return self.rec(
            f"unknown.{self.name}", f"unknown.{self.name}:{kind}:{where}", authority, data, supports
        )


class StubPass(Pass):
    """A registered pass whose body is not implemented yet: it fixes its place in the DAG."""

    stub = True

    def run(self, view: StoreView, ctx: RunContext) -> Iterable[Record]:
        return []
