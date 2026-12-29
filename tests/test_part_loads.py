"""Loads found statically (`part_loads`): the name and its authority, the load address,
wildcards, transfers into a loaded part, and what each file of a disk is known to be."""

from __future__ import annotations

from typing import Any

import pytest

from conftest import needs_kickass
from programs import Ran, run, run_disk
from rc64.cli import main

PART = bytes([0x00, 0xC0, 0xEE, 0x20, 0xD0, 0x4C, 0x00, 0xC0])  # $C000: inc $d020 / jmp $c000


def loads(r: Ran) -> list[dict[str, Any]]:
    return [x.data | {"authority": x.authority} for x in r.of("part_load")]


@needs_kickass
def test_a_constant_name_is_derived_and_its_jump_is_a_part_target() -> None:
    r = run_disk((("boot", "PRG", "disk_load_const"), ("part", "PRG", PART)))
    assert r.gate == "PASS"
    (pl,) = loads(r)
    assert pl["authority"] == "derived"
    assert (pl["name"], pl["device"], pl["secondary"], pl["load"]) == ("PART", 8, 1, "own")
    assert pl["file"] == "part" and pl["range"] == ["$C000", "$C006"]
    (pt,) = r.of("part_target")
    assert pt.data["target"] == "$C000" and pt.data["parts"] == ["part"]
    assert not r.unknowns("target_not_loaded")
    roles = {f.data["name"]: f.data["role"] for f in r.of("disk_file")}
    assert roles == {"boot": "boot", "part": "code_part"}


@needs_kickass
def test_without_a_part_the_jump_is_not_loaded() -> None:
    r = run("disk_load_const")
    (pl,) = loads(r)
    assert pl["authority"] == "derived" and pl["name"] == "PART" and pl["file"] is None
    assert not r.of("part_target")
    (u,) = r.unknowns("target_not_loaded")
    assert u.data["where"] == "$C000"


@needs_kickass
def test_a_program_that_never_loads_has_no_part_load() -> None:
    r = run("count_to_ten")
    assert r.of("part_load") == [] and r.of("disk_file") == []


@needs_kickass
def test_names_from_a_table_are_inferred_from_the_text() -> None:
    files: list[tuple[str, str, str | bytes]] = [("boot", "PRG", "disk_load_table")]
    files += [(f"part{i}", "PRG", bytes([0x00, 0xC0, i])) for i in (1, 2, 3)]
    r = run_disk(tuple(files))
    assert r.gate == "PASS"
    got = sorted(loads(r), key=lambda d: d["name"])
    assert [d["name"] for d in got] == ["PART1", "PART2", "PART3"]
    assert all(d["authority"] == "inferred" and d["name_from"] == "text_value" for d in got)
    for d, rec in zip(got, sorted(r.of("part_load"), key=lambda x: x.data["name"]), strict=True):
        assert any(s.startswith("text_value:") for s in rec.supports)
        assert d["name_at"] == f"${r.sym('n' + d['name'][-1]):04X}"
    # loaded and never jumped into: data parts, not decoded
    roles = {f.data["name"]: (f.data["role"], f.data["decoded"]) for f in r.of("disk_file")}
    assert roles["part2"] == ("data_part", False)


@needs_kickass
def test_an_unknown_name_without_a_disk_is_an_open_question() -> None:
    r = run("disk_load_table")
    (pl,) = loads(r)
    assert pl["name"] is None
    (u,) = r.unknowns("part_name_unknown")
    assert "rc64 load" in u.data["settle"]


@needs_kickass
def test_load_to_a_given_address() -> None:
    r = run_disk((("boot", "PRG", "disk_load_to"), ("code", "PRG", bytes([0x00, 0x40, 1, 2, 3]))))
    (pl,) = loads(r)
    assert pl["secondary"] == 0 and pl["load"] == "$C000" and pl["range"] == ["$C000", "$C003"]
    (pt,) = r.of("part_target")
    assert pt.data["parts"] == ["code"]


@needs_kickass
def test_a_wildcard_names_the_first_match() -> None:
    files = (
        ("boot", "PRG", "disk_load_wild"),
        ("part1", "PRG", PART),
        ("part2", "PRG", PART),
    )
    r = run_disk(files)
    (pl,) = loads(r)
    assert pl["name"] == "PA*" and pl["file"] == "part1"


@needs_kickass
def test_files_nothing_loads_are_listed_never_decoded() -> None:
    basic = bytes.fromhex("0108") + bytes.fromhex("0b080a00994922484922000000")  # 10 PRINT"HI"
    files = (
        ("boot", "PRG", "disk_load_const"),
        ("lvl1", "SEQ", b"level data"),
        ("art", "DEL", b""),
        ("other", "PRG", "count_to_ten"),
        ("readme", "PRG", basic),
        ("tiles", "PRG", bytes([0x00, 0x20]) + bytes(range(64))),
    )
    r = run_disk(files)
    got = {f.data["name"]: f for f in r.of("disk_file")}
    assert {n: f.data["role"] for n, f in got.items()} == {
        "boot": "boot",
        "lvl1": "not_program",
        "art": "not_program",
        "other": "program",
        "readme": "basic",
        "tiles": "raw",
    }
    assert [n for n, f in got.items() if f.data["decoded"]] == ["boot"]
    assert got["other"].authority == "inferred"


@needs_kickass
def test_a_name_copied_with_its_code_is_read_through_the_copy() -> None:
    r = run_disk((("boot", "PRG", "disk_load_copied"), ("part", "PRG", PART)))
    assert r.gate == "PASS"
    (rec,) = r.of("part_load")
    assert rec.authority == "derived" and rec.data["name"] == "PART"
    assert any(s.startswith("address_region:") for s in rec.supports)


@needs_kickass
def test_a_register_an_interrupt_may_change_is_assumed_from_the_block() -> None:
    r = run_disk((("boot", "PRG", "disk_load_nmi"), ("part", "PRG", PART)))
    assert r.gate == "PASS"
    (rec,) = r.of("part_load")
    assert rec.authority == "inferred" and rec.data["name"] == "PART"
    assert rec.data["assumes"] and any(s.startswith("note:") for s in rec.supports)


@needs_kickass
def test_a_file_opened_by_name_is_data_read() -> None:
    r = run_disk((("boot", "PRG", "disk_open_seq"), ("lvl01", "SEQ", b"\x01\x02\x03")))
    (rec,) = r.of("part_load")
    assert rec.data["how"] == "open" and rec.data["file"] == "lvl01" and "range" not in rec.data
    roles = {f.data["name"]: f.data["role"] for f in r.of("disk_file")}
    assert roles["lvl01"] == "data_read"


@needs_kickass
def test_show_loads_lists_the_inferred_names_with_their_text(
    capsys: pytest.CaptureFixture[str],
) -> None:
    files: list[tuple[str, str, str | bytes]] = [("boot", "PRG", "disk_load_table")]
    files += [(f"part{i}", "PRG", bytes([0x00, 0xC0, i])) for i in (1, 2, 3)]
    r = run_disk(tuple(files))
    assert main(["show", "loads", "-w", str(r.ws.root)]) == 0
    out = capsys.readouterr().out
    for i in (1, 2, 3):
        assert f'loads "PART{i}" [inferred] = part{i}' in out
    assert out.count("name found in the program's text at") == 3
    assert "data_part" in out


# ---- load evidence for `rc64 load` (load-to-run L3) -------------------------------------------


@needs_kickass
def test_a_drive_code_upload_is_a_derived_drive_command() -> None:
    r = run("boot_drive_cmd")
    assert r.gate == "PASS"
    (dc,) = r.of("drive_command")
    assert dc.authority == "derived"
    assert dc.data["site"] == f"${r.sym('start') + 14:04X}"  # the OPEN
    assert (dc.data["command"], dc.data["address"], dc.data["from"]) == ("M-W", "$0500", "read")
    assert dc.data["at"] == f"${r.sym('mw'):04X}"
    # the command channel opens no file: no part_load, no open question for its empty name
    assert r.of("part_load") == [] and not r.unknowns("part_name_unknown")


@needs_kickass
def test_a_directory_read_is_no_drive_command() -> None:
    r = run("disk_open_seq")
    assert r.of("drive_command") == [] and len(r.of("part_load")) == 1


@needs_kickass
def test_a_send_loop_on_the_serial_bus() -> None:
    r = run("boot_serial")
    assert r.gate == "PASS"
    got = {x.data["site"]: x for x in r.of("serial_bus")}
    start = r.sym("loop")
    # stx #$08 (ATN), stx #$00 and the EOR'd port value (CLK): each can move a bus line
    assert sorted(got) == [f"${start + 2:04X}", f"${start + 7:04X}", f"${start + 15:04X}"]
    assert "ATN" in got[f"${start + 2:04X}"].data["bits"]
    assert "CLK" in got[f"${start + 15:04X}"].data["bits"]
    assert all(x.authority == "derived" for x in got.values())


@needs_kickass
def test_a_vic_bank_switch_is_no_serial_bus() -> None:
    r = run("vic_bank_only")
    assert r.gate == "PASS"
    assert r.of("serial_bus") == []
