"""KERNAL calls that drive the serial bus change CIA 2 port A (KB table `kernal_effects`).

The oracle keeps memory across a call that runs the ROM, except the chip bits the KB lists
for the entry: after `LOAD` the ATN, CLK and DATA bits of `$DD00` (and the input bits the
routines store back) are unknown, its VIC bank bits keep their value; `SETLFS` and `SETNAM`
leave it alone.
"""

from __future__ import annotations

from conftest import needs_kickass
from programs import run
from rc64 import kbdata
from rc64.analyze.state.kernal_effects import kernal_writes, table
from rc64.analyze.util import hx
from rc64.cpu import domain_abstract as d
from rc64.cpu.state import AState, Env


def test_the_table_lists_the_serial_entries_by_address() -> None:
    rows = kbdata.table("kernal_effects")["entries"]
    assert rows["$FFD5"]["symbol"] == "LOAD" and rows["$FFD2"]["symbol"] == "CHROUT"
    assert "$FFBA" not in rows and "$FFBD" not in rows  # SETLFS, SETNAM: no bus
    assert table()[0xFFD5] == ((0xDD00, 0xF8),)


def test_the_bits_freed_keep_the_others() -> None:
    before = AState()
    before.mem[0xDD00] = d.of(frozenset({0x97}))
    out = kernal_writes(before.copy(), before, 0xFFD5, Env())
    got = out.mem[0xDD00].members(256)
    assert got is not None and len(got) == 32 and {0x97, 0xC7} <= got
    assert {x & 0x07 for x in got} == {0x07}
    # a second serial call keeps the same set (the bank bits still known)
    again = kernal_writes(out.copy(), out, 0xFFC3, Env())
    assert again.mem[0xDD00].members(256) == got
    # a summary's entry value keeps its bits outside the mask as the entry's
    sym = AState()
    sym.mem[0xDD00] = d.symbol("$DD00")
    got_sym = kernal_writes(sym.copy(), sym, 0xFFD5, Env()).mem[0xDD00]
    assert d.sym_bits(got_sym) == ("$DD00", 0x07, 0x00, 0xF8)
    # many values: the known bits outside the mask stay known
    wide = AState()
    wide.mem[0xDD00] = d.tnum(0x02, 0xFD)
    assert str(kernal_writes(wide.copy(), wide, 0xFFD2, Env()).mem[0xDD00]) == "%xxxxxx1x"
    # an entry the table does not list changes nothing
    same = kernal_writes(before.copy(), before, 0xFFBA, Env())
    assert same.mem[0xDD00].members(256) == frozenset({0x97})


@needs_kickass
def test_load_frees_the_serial_bits_of_dd00() -> None:
    r = run("kernal_dd00")
    assert r.gate == "PASS"
    s = r.get(f"state:{hx(r.sym('before'))}")
    assert s is not None and s.data["state"]["$DD00"] == "$95"
    s = r.get(f"state:{hx(r.sym('after'))}")
    assert s is not None and s.data["state"]["$DD00"] == "%xxxxx101"
    # the same calls inside a routine reach the caller through its summary
    s = r.get(f"state:{hx(r.sym('back'))}")
    assert s is not None and s.data["state"]["$DD00"] == "%xxxxx101"
