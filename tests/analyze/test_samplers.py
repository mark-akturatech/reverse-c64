"""The table samplers (static-splitters group 6): exact tables, and what is not one."""

from __future__ import annotations

import math

from conftest import needs_kickass
from programs import Ran, run
from rc64.analyze.data import samplers
from rc64.analyze.data.samplers import Bytes
from rc64.analyze.util import hx

SAMPLED = {k for k, _, _ in samplers.SAMPLERS}


def at(data: bytes) -> samplers.Hit | None:
    return samplers.at(Bytes(data))


def ok(name: str) -> Ran:
    r = run(name)
    assert r.gate == "PASS", f"{name}: the rebuilt program is not byte-identical"
    assert r.res.converged, f"{name}: did not converge ({r.res.still_changing})"
    return r


def sampled(r: Ran) -> list[tuple[str, str, str]]:
    return [
        (c.data["kind"], c.data["start"], c.data["end"])
        for c in r.of("cand")
        if c.data["kind"] in SAMPLED
    ]


def test_row_table_forms() -> None:
    lo = bytes((0x400 + 40 * i) & 255 for i in range(25))
    hi = bytes((0x400 + 40 * i) >> 8 for i in range(25))
    for data, form in ((lo + hi, "lo_hi"), (hi + lo, "hi_lo")):
        h = at(data + b"\x09\x77")
        assert h is not None and (h.kind, h.end) == ("row_table", 50)
        assert h.params == {"base": 0x400, "stride": 40, "count": 25, "form": form}
    words = bytes(b for i in range(12) for b in ((0x2000 + 320 * i) & 255, (0x2000 + 320 * i) >> 8))
    h = at(words)
    assert h is not None and h.params["form"] == "words" and h.params["stride"] == 320
    h = at(lo)
    assert h is not None and h.params == {"base": 0, "stride": 40, "count": 25, "form": "bytes"}


def test_a_count_is_not_a_row_table() -> None:
    assert at(bytes(range(40))) is None
    assert at(bytes(range(0, 80, 2))) is None  # never passes 127: not rows of anything


def test_sine_whole_and_part_periods() -> None:
    full = bytes(round(128 + 100 * math.sin(2 * math.pi * i / 256)) for i in range(256))
    h = at(full)
    assert h is not None and (h.kind, h.end, h.params["period"]) == ("sine", 256, 256)
    assert h.params["amplitude"] == 100.0 and h.params["centre"] == 128.0
    quarter = bytes(round(40 * math.sin(math.pi / 2 * i / 64)) for i in range(64))
    h = at(quarter)
    assert h is not None and (h.kind, h.end, h.params["period"]) == ("sine", 64, 256)
    # a curve that is not a sine: a parabola
    assert at(bytes(min(255, i * i // 16) for i in range(64))) is None


def test_frequency_table_forms_and_the_negative() -> None:
    f = [round(268 * 2 ** (i / 12)) for i in range(96)]
    lo, hi = bytes(x & 255 for x in f), bytes(x >> 8 for x in f)
    for data, form in ((lo + hi, "lo_hi"), (hi + lo, "hi_lo")):
        h = at(data)
        assert h is not None and (h.kind, h.end) == ("freq_table", 192)
        assert h.params == {"notes": 96, "first": 268, "form": form}
    g = [268 + i * i * 9 for i in range(24)]
    assert at(bytes(x & 255 for x in g) + bytes(x >> 8 for x in g)) is None


def test_quarter_squares_and_bit_masks() -> None:
    h = at(bytes((i * i // 4) & 255 for i in range(512)))
    assert h is not None and h.params == {"byte": "low", "offset": 0, "count": 512}
    h = at(bytes((i * i // 4) >> 8 for i in range(512)))
    assert h is not None and h.params["byte"] == "high"
    h = at(bytes(((i - 255) ** 2 // 4) & 255 for i in range(512)))
    assert h is not None and h.params["offset"] == -255
    h = at(bytes([128, 64, 32, 16, 8, 4, 2, 1, 0]))
    assert h is not None and (h.kind, h.end, h.params["order"]) == ("bit_masks", 8, "falling")
    assert at(bytes([1, 2, 4, 8, 16, 32, 64, 129])) is None


def test_scan_finds_tables_between_other_bytes() -> None:
    sine = bytes(round(60 + 60 * math.cos(2 * math.pi * i / 64)) for i in range(64))
    data = b"\xa9\x00\x8d\x20\xd0\x60" + sine + bytes(40) + bytes([1, 2, 4, 8, 16, 32, 64, 128])
    hits = [(h.kind, h.start, h.end) for h in samplers.scan(data)]
    assert hits == [("sine", 6, 70), ("bit_masks", 110, 118)]


@needs_kickass
def test_bounded_bit_masks() -> None:
    r = ok("sampler_bit_masks")
    m = r.sym("masks")
    assert sampled(r) == [("bit_masks", hx(m), hx(m + 8))]
    (c,) = [c for c in r.of("cand") if c.data["kind"] == "bit_masks"]
    assert c.supports and c.supports[0].startswith("acc:")


@needs_kickass
def test_bounded_row_table_columns() -> None:
    r = ok("sampler_row_table")
    lo = r.sym("row_lo")
    assert sampled(r) == [("row_table", hx(lo), hx(lo + 50))]
    (c,) = [c for c in r.of("cand") if c.data["kind"] == "row_table"]
    assert c.data["params"] == {"base": 0x400, "stride": 40, "count": 25, "form": "lo_hi"}
    assert len(c.supports) == 2


@needs_kickass
def test_free_sine_freq_and_squares() -> None:
    r = ok("sampler_sine")
    assert sampled(r) == [("sine", hx(r.sym("sine")), hx(r.sym("sine") + 256))]
    r = ok("sampler_freq")
    assert sampled(r) == [("freq_table", hx(r.sym("freq_lo")), hx(r.sym("freq_lo") + 72))]
    r = ok("sampler_squares")
    assert sampled(r) == [("quarter_squares", hx(r.sym("sq_lo")), hx(r.sym("sq_lo") + 256))]
    # free tables become objects of their kind, described by the fitted rule
    o = r.obj(r.sym("sq_lo") + 100)
    assert (o.data["kind"], o.data["start"]) == ("quarter_squares", hx(r.sym("sq_lo")))


@needs_kickass
def test_rising_columns_that_are_no_table() -> None:
    r = ok("freq_not_table")
    assert sampled(r) == []
