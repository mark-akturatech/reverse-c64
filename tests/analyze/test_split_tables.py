"""`split_tables` on purpose-built programs (static-splitters group 6)."""

from __future__ import annotations

from conftest import needs_kickass
from programs import Ran, run
from rc64.analyze.split.common import row
from rc64.analyze.split.tables import repeat_stride
from rc64.analyze.util import hx

pytestmark = needs_kickass


def ok(name: str) -> Ran:
    r = run(name)
    assert r.gate == "PASS", f"{name}: the rebuilt program is not byte-identical"
    assert r.res.converged, f"{name}: did not converge ({r.res.still_changing})"
    return r


def test_repeat_stride_needs_a_clear_period() -> None:
    recs = b"".join(bytes([i, 0x10, 0x20, 0xFF, i * 3 & 255, 0x80]) for i in range(10))
    assert repeat_stride(recs) == 6
    assert repeat_stride(bytes(range(60))) is None
    assert repeat_stride(bytes(60)) is None  # every stride fits a fill: no stride stands out


def test_record_array_read_through_a_pointer_table() -> None:
    r = ok("record_array")
    recs, lo, hi = r.sym("recs"), r.sym("rec_lo"), r.sym("rec_hi")
    sp = r.get(f"split.tables:{hx(recs)}")
    assert sp is not None and sp.authority == "derived"
    assert sp.data["rows"] == [row(6, 8)]
    assert (sp.data["stride"], sp.data["stride_basis"], sp.data["kind"]) == (6, "reads", "table")
    a, b = r.get(f"split.tables:{hx(lo)}"), r.get(f"split.tables:{hx(hi)}")
    assert a is not None and b is not None
    assert a.data["rows"] == [row(1, 8, "address", part="lo")]
    assert b.data["rows"] == [row(1, 8, "address", part="hi")]
    assert a.data["pair"] == hx(hi) and b.data["pair"] == hx(lo)
    assert a.data["targets"] == [hx(recs + 6 * i) for i in range(8)]
    assert r.of("piece.tables") == []
    lay = r.get(f"layout:d:{hx(recs)}")
    assert lay is not None and lay.data["rows"] == [row(6, 8)]


def test_dispatch_table_rows_name_their_targets() -> None:
    r = ok("table_dispatch_six")
    (d,) = [d for d in r.of("dispatch_table") if d.data["count"] == 6]
    lo = r.get(f"split.tables:{d.data['lo']}")
    assert lo is not None and lo.data["kind"] == "address_table"
    assert lo.data["rows"] == [row(1, 6, "address", part="lo")]
    assert lo.data["targets"] == d.data["targets"]
    assert {f"ins:{t}" for t in d.data["targets"]} <= set(lo.supports)
    (rts,) = [d for d in r.of("dispatch_table") if d.data.get("rts")]
    sp = r.get(f"split.tables:{rts.data['lo']}")
    assert sp is not None and sp.data["entry"] == "address - 1"


def test_parallel_arrays_name_each_other() -> None:
    r = ok("parallel_arrays")
    starts = [hx(r.sym(n)) for n in ("xs", "ys", "speeds")]
    for s in starts:
        sp = r.get(f"split.tables:{s}")
        assert sp is not None and sp.data["parallel"] == starts
        assert sp.data["rows"] == [row(1, 8)] and sp.authority == "derived"


def test_sampled_table_rows_carry_the_fit() -> None:
    r = ok("sampler_row_table")
    sp = r.get(f"split.tables:{hx(r.sym('row_lo'))}")
    assert sp is not None and sp.data["kind"] == "row_table" and sp.authority == "inferred"
    assert sp.data["rows"] == [
        row(1, 25, "hex", comment="low bytes: $0400 + 40 * i, 25 rows (lo_hi)"),
        row(1, 25, "hex", comment="high bytes"),
    ]
