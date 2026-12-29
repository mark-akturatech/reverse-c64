"""The visiting order inside a routine (machine-state: visiting order inside a routine)."""

from __future__ import annotations

from rc64.analyze.state.worklist import Worklist, reverse_post_order
from rc64.cpu import domain_abstract as d
from rc64.cpu.state import AState, Env


def test_join_point_comes_after_both_arms() -> None:
    # 1 branches to 2 and 3, both go to 4, 4 loops back to 1 or leaves to 5
    succ = {1: [2, 3], 2: [4], 3: [4], 4: [1, 5]}
    order = reverse_post_order(1, {1, 2, 3, 4, 5}, succ)
    assert order[0] == 1
    assert order.index(4) > order.index(2) and order.index(4) > order.index(3)
    assert set(order) == {1, 2, 3, 4, 5}


def test_order_keeps_to_members_and_reachable() -> None:
    succ = {1: [2, 9], 2: [3], 7: [3]}
    assert reverse_post_order(1, {1, 2, 3, 7}, succ) == (1, 2, 3)


def test_order_is_a_function_of_the_flow() -> None:
    succ = {1: [2, 3], 2: [4], 3: [4], 4: [1, 5]}
    a = reverse_post_order(1, {1, 2, 3, 4, 5}, succ)
    assert a == reverse_post_order(1, frozenset({5, 4, 3, 2, 1}), dict(reversed(succ.items())))


def test_lowest_rank_first_and_unranked_last_in_order_met() -> None:
    w = Worklist((10, 20, 30), Env())
    for a in (30, 99, 10, 98, 20):
        w.push(a, AState())
    got = []
    while w:
        got.append(w.pop()[0])
    assert got == [10, 20, 30, 99, 98]


def test_states_waiting_at_one_instruction_are_joined() -> None:
    w = Worklist((10,), Env())
    one, two = AState(), AState()
    one.a, two.a = d.const(1), d.const(2)
    w.push(10, one)
    w.push(10, two)
    a, st = w.pop()
    assert a == 10 and st.a == d.of({1, 2})
    assert not w
