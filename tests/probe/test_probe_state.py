"""The probe state file: the machine, the layers, the origin map and the refusals (state-probes
spec, "The starting state", "Every byte accounted for")."""

from __future__ import annotations

import base64
import json
from pathlib import Path
from typing import Any

import pytest

from rc64.load import vsf
from rc64.probe import state
from rc64.probe.machine import Machine, split
from rc64.store.records import Record


def snap(fill: int = 0x11, pc: int = 0x1234, extra: bytes = b"") -> bytes:
    ram = bytes([fill]) * 0x10000
    return vsf.build(ram, {"pc": pc, "a": 1, "sp": 0xF0, "p": 0x24}, cia1=bytes(24)) + extra


@pytest.fixture
def base_dir(tmp_path: Path) -> Path:
    (tmp_path / "base.vsf").write_bytes(snap())
    return tmp_path


def build(base_dir: Path, overrides: list[dict[str, Any]], **kw: Any) -> list[state.Variant]:
    obj = {"base": {"kind": "snapshot", "path": "base.vsf"}, "overrides": overrides}
    return state.build(obj, state.Sources(base_dir, **kw))


def ranges(v: state.Variant) -> list[tuple[str, str, str]]:
    return [(r["space"], r["range"], r["origin"]) for r in v.origins.to_json()["ranges"]]


# ---- the machine ------------------------------------------------------------------------------


def test_a_saved_machine_saves_to_the_same_bytes() -> None:
    first = Machine().to_snapshot()
    m = Machine.from_snapshot(first)
    assert m.to_snapshot() == first
    again = Machine.from_snapshot(m.to_snapshot())
    assert again.to_snapshot() == first


def test_a_real_snapshot_keeps_the_modules_rc64_does_not_model() -> None:
    other = vsf.module("DRIVE8", 1, 0, b"drive state")
    data = snap(extra=other)
    m = Machine.from_snapshot(data)
    m.ram[0x0C34] = 0x99
    m.cpu["pc"] = 0xC000
    m.io_set(0xD020, 0x05)
    m.colour[3] = 0x07
    out = m.to_snapshot()
    _head, mods = split(out)
    assert ("DRIVE8", 1, 0, b"drive state") in mods
    back = vsf.parse(out)
    assert back.ram[0x0C34] == 0x99 and back.cpu["pc"] == 0xC000
    assert back.vic[0x20] == 0x05 and back.colour[3] == 0x07
    assert Machine.from_snapshot(out).to_snapshot() == out


# ---- layers -----------------------------------------------------------------------------------


def test_kilobytes_from_a_file_and_a_cell(base_dir: Path) -> None:
    blob = bytes(range(256)) * 32  # 8 KB
    (base_dir / "level.bin").write_bytes(blob)
    (v,) = build(
        base_dir,
        [{"range": "$4000-$5FFF", "file": "level.bin"}, {"cell": "$0C34", "value": "$03"}],
    )
    m = v.machine
    assert bytes(m.ram[0x4000:0x6000]) == blob and m.ram[0x0C34] == 3
    assert all(
        m.ram[a] == 0x11 for a in range(0x10000) if not (0x4000 <= a < 0x6000 or a == 0x0C34)
    )
    assert ranges(v)[:5] == [
        ("ram", "$0000-$0C33", "base"),
        ("ram", "$0C34-$0C34", "override"),
        ("ram", "$0C35-$3FFF", "base"),
        ("ram", "$4000-$5FFF", "override"),
        ("ram", "$6000-$FFFF", "base"),
    ]


def test_hex_base64_and_fill(base_dir: Path) -> None:
    (v,) = build(
        base_dir,
        [
            {"range": "$1000", "hex": "01 02 03"},
            {"range": "$2000-$2001", "base64": base64.b64encode(b"\xaa\xbb").decode()},
            {"fill": "$0400-$07E7", "value": "$20"},
        ],
    )
    m = v.machine
    assert bytes(m.ram[0x1000:0x1004]) == b"\x01\x02\x03\x11"
    assert bytes(m.ram[0x2000:0x2002]) == b"\xaa\xbb"
    assert set(m.ram[0x0400:0x07E8]) == {0x20} and m.ram[0x07E8] == 0x11


def test_registers_flags_port_io_and_colour(base_dir: Path) -> None:
    (v,) = build(
        base_dir,
        [
            {"reg": "pc", "value": "$C000"},
            {"reg": "x", "value": 7},
            {"flag": "c", "value": 1},
            {"port": "data", "value": "$35"},
            {"io": "$D020-$D021", "hex": "0006"},
            {"colour": "$D800-$D803", "value": "$01"},
        ],
    )
    m = v.machine
    assert (m.cpu["pc"], m.cpu["x"], m.cpu["a"], m.flag("c"), m.flag("i")) == (0xC000, 7, 1, 1, 1)
    assert (m.port_data, m.io_get(0xD020), m.io_get(0xD021)) == (0x35, 0, 6)
    assert bytes(m.colour[:5]) == b"\x01\x01\x01\x01\x00"
    regs = v.origins.to_json()["registers"]
    assert regs["PC"]["origin"] == regs["C"]["origin"] == regs["$01"]["origin"] == "override"
    assert regs["A"]["origin"] == "base" and regs["A"]["from"] == "snapshot base.vsf"
    assert ("io", "$D020-$D021", "override") in ranges(v)
    assert ("colour", "$D800-$D803", "override") in ranges(v)


def test_a_region_from_a_checkpoint(base_dir: Path) -> None:
    level2 = snap(fill=0x77)

    def checkpoint(ref: str, variant: int) -> tuple[bytes, str]:
        assert (ref, variant) == ("level2", 0)
        return level2, "p1/level2"

    (v,) = build(
        base_dir,
        [{"region": "$0800-$9FFF", "from": {"checkpoint": "level2"}}],
        checkpoint=checkpoint,
    )
    assert set(v.machine.ram[0x0800:0xA000]) == {0x77} and v.machine.ram[0x07FF] == 0x11
    got = next(r for r in v.origins.to_json()["ranges"] if r["range"] == "$0800-$9FFF")
    assert got["origin"] == "override" and got["from"].endswith("checkpoint p1/level2")


def test_a_checkpoint_base(tmp_path: Path) -> None:
    obj = {"base": {"kind": "checkpoint", "name": "boss"}}
    src = state.Sources(tmp_path, checkpoint=lambda ref, v: (snap(fill=0x42), "p2/boss"))
    (v,) = state.build(obj, src)
    assert v.machine.ram[0x8000] == 0x42
    assert v.origins.to_json()["ranges"][0]["from"] == "checkpoint p2/boss"


# ---- refusals ---------------------------------------------------------------------------------


def test_an_overlap_names_both_entries(base_dir: Path) -> None:
    with pytest.raises(state.StateError) as e:
        build(base_dir, [{"fill": "$0400-$07FF", "value": 0}, {"cell": "$0500", "value": 1}])
    msg = str(e.value)
    assert "overrides[0]" in msg and "overrides[1]" in msg and "$0500" in msg


def test_p_overlaps_a_flag(base_dir: Path) -> None:
    with pytest.raises(state.StateError, match="overlap"):
        build(base_dir, [{"reg": "p", "value": 0}, {"flag": "z", "value": 1}])


@pytest.mark.parametrize(
    ("entry", "why"),
    [
        ({"range": "$FFFF", "hex": "0102"}, "outside ram"),
        ({"io": "$D100", "value": 1}, "not an I/O register"),
        ({"colour": "$D7FF", "value": 1}, "outside colour"),
        ({"range": "$1000-$1003", "hex": "01"}, "is 4 bytes, the data 1"),
        ({"fill": "$2000-$1000", "value": 1}, "ends before it starts"),
        ({"cell": "$1000"}, "needs a value"),
        ({"cell": "$1000", "range": "$1000", "value": 1}, "exactly one target"),
        ({"reg": "a", "value": "$100"}, "outside"),
        ({"flag": "c", "value": 2}, "outside"),
        ({"range": "$1000", "file": "missing.bin"}, "missing.bin"),
    ],
)
def test_refusals_name_the_entry(base_dir: Path, entry: dict[str, Any], why: str) -> None:
    with pytest.raises(state.StateError) as e:
        build(base_dir, [entry])
    assert why in str(e.value)
    assert "overrides[0]" in str(e.value) or "missing.bin" in str(e.value)


def test_schema_errors_are_refused(tmp_path: Path) -> None:
    p = tmp_path / "s.json"
    p.write_text(json.dumps({"base": {"kind": "snapshot"}, "overides": []}))
    with pytest.raises(state.StateError, match="overides"):
        state.load(p)
    p.write_text(json.dumps({"base": {"kind": "tape"}}))
    with pytest.raises(state.StateError, match="tape"):
        state.load(p)


# ---- the analysis fill, on hand-made records --------------------------------------------------


class View:
    def __init__(self, records: list[Record]) -> None:
        self.records = records

    def of(self, rtype: str) -> list[Record]:
        return [r for r in self.records if r.type == rtype]


def view(ctx: dict[str, str]) -> View:
    return View(
        [
            Record("routine:$C000", "routine", "derived", {"entry": "$C000"}),
            Record(
                "entry_state:r:$C000:main",
                "entry_state",
                "derived",
                {"routine": "r:$C000", "state": ctx},
            ),
        ]
    )


def test_origins_by_range_with_an_analysis_port(base_dir: Path) -> None:
    obj = {
        "base": {"kind": "snapshot", "path": "base.vsf"},
        "routine": "$C000",
        "overrides": [{"fill": "$2000-$27FF", "value": 0}],
    }
    src = state.Sources(base_dir, facts=lambda: view({"$0001": "$35", "A": "?"}))
    (v,) = state.build(obj, src)
    assert v.machine.port_data == 0x35 and v.machine.cpu["pc"] == 0xC000
    got = v.origins.to_json()
    regs = got["registers"]
    assert (regs["$01"]["origin"], regs["$01"]["from"]) == ("analysis", "context r:$C000:main")
    assert regs["A"]["origin"] == "assumed" and v.machine.cpu["a"] == 1  # the base's
    assert [(r["range"], r["origin"]) for r in got["ranges"] if r["space"] == "ram"] == [
        ("$0000-$1FFF", "base"),
        ("$2000-$27FF", "override"),
        ("$2800-$FFFF", "base"),
    ]
    text = "\n".join(state.origins_text(got))
    assert "$2000-$27FF override" in text


def test_each_makes_one_machine_per_member(base_dir: Path) -> None:
    obj = {"base": {"kind": "snapshot", "path": "base.vsf"}, "routine": "$C000"}
    src = state.Sources(base_dir, facts=lambda: view({"$0001": "{$35,$37}", "$D020": "$02"}))
    (low,) = state.build(obj, src)
    assert low.machine.port_data == 0x35 and low.machine.io_get(0xD020) == 2
    assert {
        "what": "$0001",
        "abstract": "{$35,$37}",
        "value": "$35",
        "reason": "lowest member",
    } in (low.choices)
    both = state.build(obj, src, each=["$01"])
    assert [(v.label, v.machine.port_data) for v in both] == [
        ("$0001=$35", 0x35),
        ("$0001=$37", 0x37),
    ]
    with pytest.raises(state.StateError, match="no value"):
        state.build(obj, src, each=["$02"])


def test_a_timer_register_sets_its_latch() -> None:
    """A probe machine's timer register sets the latch too (as a write to a CIA timer does):
    VICE runs a timer from its latch, and a latch of 0 interrupts at every underflow."""
    m = Machine()
    m.io_set(0xDC04, 0x25)
    m.io_set(0xDC05, 0x40)
    m.io_set(0xDD06, 0x12)
    assert (m.cia1[4], m.cia1[5], m.cia1[16], m.cia1[17]) == (0x25, 0x40, 0x25, 0x40)
    assert m.cia2[18] == 0x12
    assert vsf.parse(m.to_snapshot()).cia1[16:18] == b"\x25\x40"
    m.cia2[4:8] = b"\x01\x02\x03\x04"
    m.timers_latched()
    assert m.cia2[16:20] == b"\x01\x02\x03\x04"


# ---- a cartridge --------------------------------------------------------------------------------


def with_cart(kind: int) -> bytes:
    rom = bytes([0x80]) * 0x2000 + bytes([0xA0]) * 0x2000
    return snap(extra=vsf.module("C64CART", 0, 1, b"\x01" + kind.to_bytes(4, "little", signed=True))
                + vsf.module("CARTGENERIC", 0, 0, rom))  # fmt: skip


def test_a_byte_of_a_cartridge_is_changed_in_its_rom(tmp_path: Path) -> None:
    obj = {"base": {"kind": "cartridge"}, "overrides": [
        {"cell": "$8001", "value": "$EA"}, {"cell": "$BFFF", "value": "$EB"},
        {"cell": "$C000", "value": "$EC"}]}  # fmt: skip
    got = state.build(obj, state.Sources(tmp_path, lambda: ("crt", b""),
                                         power_on=lambda: with_cart(-2)))[0].machine  # fmt: skip
    mods = {n: body for n, _a, _b, body in split(got.to_snapshot())[1]}
    rom = mods["CARTGENERIC"]
    assert (rom[0], rom[1], rom[0x3FFF]) == (0x80, 0xEA, 0xEB)
    assert (got.ram[0x8001], got.ram[0xC000]) == (0x11, 0xEC)  # (the RAM below is as it was)
    assert Machine.from_snapshot(got.to_snapshot()).cart() == ((0, 0), (0x8000, 0xA000))
    small = Machine.from_snapshot(with_cart(-3))
    assert not small.cart_set(0xA000, 1) and small.cart_set(0x9FFF, 1)


def test_only_a_plain_cartridge_starts_the_probe(tmp_path: Path) -> None:
    obj = {"base": {"kind": "cartridge"}}
    for fmt, data in (("prg", with_cart(-2)), ("crt", with_cart(5)), ("crt", snap())):
        with pytest.raises(state.StateError):
            state.build(obj, state.Sources(tmp_path, lambda f=fmt: (f, b""),  # type: ignore[misc]
                                           power_on=lambda d=data: d))  # type: ignore[misc]  # fmt: skip
    with pytest.raises(vsf.SnapshotError, match="cartridge"):
        vsf.parse(with_cart(-2))
