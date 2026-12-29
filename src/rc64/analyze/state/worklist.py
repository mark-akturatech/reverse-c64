"""The order a routine's instructions are visited in.

A dataflow walk reaches its fixpoint whatever the order, but the number of visits depends on it,
and so does where the visit cap cuts a loop short. Reverse post-order of the routine's own
control flow visits a join point after the paths into it wherever the flow allows, and states
waiting at one instruction are joined into a single visit: a diamond costs one visit of what
follows it, not one per arm. The order is a function of the routine's flow alone.
"""

from __future__ import annotations

import heapq
from collections.abc import Mapping, Sequence
from typing import Any

from rc64.cpu.state import AState

UNRANKED = 1 << 30  # an instruction the static flow does not reach from the entry: after the rest


def reverse_post_order(
    entry: int, members: set[int] | frozenset[int], succ: Mapping[int, Sequence[int]]
) -> tuple[int, ...]:
    """The routine's instructions reachable from `entry` through `succ` (kept to `members`),
    in reverse post-order of a depth-first walk that takes successors in the order given."""
    seen = {entry}
    post: list[int] = []
    stack: list[tuple[int, int]] = [(entry, 0)]
    while stack:
        a, i = stack[-1]
        nxt = succ.get(a, ())
        while i < len(nxt) and (nxt[i] in seen or nxt[i] not in members):
            i += 1
        if i < len(nxt):
            stack[-1] = (a, i + 1)
            seen.add(nxt[i])
            stack.append((nxt[i], 0))
        else:
            stack.pop()
            post.append(a)
    post.reverse()
    return tuple(post)


class Worklist:
    """States waiting to be visited, lowest rank first (first come first among equals); a state
    pushed for an instruction that already waits is joined into the one waiting."""

    def __init__(self, order: Sequence[int], env: Any) -> None:
        self.rank = {a: i for i, a in enumerate(order)}
        self.env = env
        self.heap: list[tuple[int, int, int]] = []
        self.waiting: dict[int, AState] = {}
        self.pushed = 0

    def push(self, a: int, st: AState) -> None:
        old = self.waiting.get(a)
        if old is not None:
            self.waiting[a] = old.join(st, self.env)
            return
        self.waiting[a] = st
        self.pushed += 1
        heapq.heappush(self.heap, (self.rank.get(a, UNRANKED), self.pushed, a))

    def pop(self) -> tuple[int, AState]:
        _rank, _n, a = heapq.heappop(self.heap)
        return a, self.waiting.pop(a)

    def __bool__(self) -> bool:
        return bool(self.heap)
