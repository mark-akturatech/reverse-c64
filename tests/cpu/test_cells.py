"""`Cells`: a state's memory that notes its writes. Joining and comparing two states through the
notes must give what the cell-by-cell walk over plain dicts gives."""

from __future__ import annotations

import pickle
import random

from rc64.cpu import domain_abstract as d
from rc64.cpu.cells import Cells
from rc64.cpu.state import AState, Env


def _plain(st: AState) -> AState:
    out = st.copy()
    out.mem = dict(st.mem)
    return out


def _vals(rng: random.Random) -> d.AV:
    return rng.choice([d.const(rng.randrange(4)), d.of({1, 2}), d.top(), d.tnum(0, 0x0F)])


def test_join_and_leq_match_the_plain_walk() -> None:
    rng, env = random.Random(7), Env()
    for _ in range(300):
        base = AState(mem={c: _vals(rng) for c in range(0x400, 0x440)}).tracked()
        pair = []
        for _side in range(2):
            st = base.copy()
            for _n in range(rng.randrange(6)):
                how, c = rng.randrange(5), rng.randrange(0x3F8, 0x448)
                if how == 0:
                    st.mem.update({c: _vals(rng), c + 1: _vals(rng)})
                elif how == 1 and c in st.mem:
                    del st.mem[c]
                elif how == 2:  # most cells at once: the notes start afresh
                    st.mem.update(dict.fromkeys(list(st.mem)[: rng.randrange(20, 60)], d.top()))
                else:
                    st.mem[c] = _vals(rng)
            pair.append(st.copy() if rng.random() < 0.5 else st)
        a, b = pair
        assert type(a.mem) is Cells and type(b.mem) is Cells
        got, want = a.join(b, env), _plain(a).join(_plain(b), env)
        assert dict(got.mem) == want.mem
        assert a.leq(b, env) == _plain(a).leq(_plain(b), env)
        assert got.leq(a, env) == want.leq(_plain(a), env)
        # the result carries on: joined again with a state from the same ancestor
        again = got.join(base, env)
        assert dict(again.mem) == want.join(_plain(base), env).mem


def test_a_copy_notes_its_own_writes() -> None:
    a = Cells({1: d.const(1), 2: d.const(2), 3: d.const(3), 4: d.const(4), 5: d.const(5)})
    b = a.copy()
    b[1] = d.const(9)
    assert a.dirty == set() and b.dirty == {1} and a.near(b) == {1}
    b[2] = b[2]  # (the same object: no change, no note)
    assert b.dirty == {1}
    c = pickle.loads(pickle.dumps(b))
    assert type(c) is dict and c == dict(b)
