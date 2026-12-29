"""Kept routine summaries inside an SCC's iteration.

An SCC's summaries are iterated to a fixpoint: every member is summarised, again and again,
until none changes. Most of those runs repeat an earlier one exactly: a member whose callees'
summaries did not change since the last pass (always so in the last pass, where nothing
changes), or, when the SCC is recomputed in a later sweep because one answer changed, every
member that never asked that question. Each run is kept with the trace of the questions it
asked, here including the summaries of the SCC's own members as they stood when it ran; a run
is repeated only when no kept one asked the same questions and got today's answers. That is
exactly when a recomputation could produce something else, so the summaries are those of the
plain iteration.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable
from typing import Any

from rc64.analyze.state.env import SPARED
from rc64.analyze.state.summaries import Summary

ROUTINE_DEPTH = 24  # runs kept per routine (an SCC's iteration makes one per pass)

Trace = dict[tuple[Any, ...], Any]


class UnitMemo:
    """Mixin for `Sweep` (the trace machinery and `_summarise` are set up there)."""

    sweep_stats: Counter[str]
    _memo: dict[str, Any]
    _tr: Trace | None
    env: Any
    senv: Any
    _answer: Callable[[tuple[Any, ...]], Any]
    _summarise: Callable[[int], Summary]

    def _trace_to(self, tr: Trace | None) -> None:
        self._tr = self.env.rec = self.senv.rec = tr

    def _trace_on(self) -> Trace:
        tr: Trace = {}
        self._trace_to(tr)
        return tr

    def _trace_off(self) -> None:
        self._trace_to(None)

    def _still(self, tr: Trace, own: frozenset[int] = frozenset()) -> bool:
        """Every traced question gets the same answer now (a summary of the SCC's own members is
        computed inside the SCC, so it is not a question)."""
        for key, v in tr.items():
            if key[0] == "summary" and key[1] in own:
                continue
            if key == SPARED:
                # (the cells an unknown store took: the run stands while none became code)
                if not v.isdisjoint(self.env.code):
                    return False
            elif self._answer(key) != v:
                return False
        return True

    @staticmethod
    def _fold(outer: Trace | None, tr: Trace) -> None:
        """A finished run's questions join the trace of the computation that asked for it."""
        if outer is None:
            return
        took = outer.get(SPARED)
        outer.update(tr)
        if took is not None and SPARED in tr:
            outer[SPARED] = took | tr[SPARED]

    def _summary_kept(self, e: int) -> Summary:
        """Routine `e`'s summary under the summaries as they stand: a kept run's when every
        question it asked gets the same answer now, else computed (and kept). Either way the
        run's questions join the enclosing trace, as if it had just been computed."""
        outer = self._tr
        kept: list[tuple[Trace, Summary]] = self._memo.setdefault("routine", {}).setdefault(e, [])
        self._trace_to(None)  # asking again is not part of any computation
        try:
            for tr, got in reversed(kept):
                if self._still(tr):
                    self.sweep_stats["routine_kept"] += 1
                    self._fold(outer, tr)
                    return got
            tr = {}
            self._trace_to(tr)
            s = self._summarise(e)
        finally:
            self._trace_to(outer)
        kept.append((tr, s))
        del kept[:-ROUTINE_DEPTH]
        self._fold(outer, tr)
        return s
