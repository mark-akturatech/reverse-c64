"""The shipped knowledge base (`kb/`) carries the machine-readable fields code selects by: register
write modes and bit tables, tagged notes, topic triggers and the I/O chip list."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

KB = Path(__file__).resolve().parents[1] / "kb"
TAGS = {"read", "write", "rmw", "call", "indexed", "in_irq", "rom_banked_out", "ntsc", "pal"}
CHIPS = {"6581", "8580", "6567", "6569", "8565", "6526", "6526a"}


def _json(p: Path) -> Any:
    return json.loads(p.read_text())


def _records(space: str) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for f in sorted((KB / "addresses" / space).glob("*.json")):
        recs = _json(f)["records"]
        out += list(recs.values()) if isinstance(recs, dict) else recs
    return out


def _bits(fields: list[dict[str, Any]]) -> list[int]:
    out: list[int] = []
    for f in fields:
        a, _, b = str(f["bits"]).partition("-")
        out += range(int(a), int(b or a) + 1)
    return sorted(out)


def _good_tag(t: str) -> bool:
    kind, _, arg = t.partition(":")
    if not arg:
        return t in TAGS
    if kind == "bit":
        return arg in {str(n) for n in range(8)}
    if kind == "value":
        return len(arg) == 3 and arg[0] == "$" and all(c in "0123456789ABCDEF" for c in arg[1:])
    return kind == "chip" and arg in CHIPS


REGISTERS = _json(KB / "tables" / "registers.json")["registers"]


@pytest.mark.parametrize("addr", sorted(REGISTERS))
def test_register_has_write_mode_and_full_bit_tables(addr: str) -> None:
    r = REGISTERS[addr]
    modes = {"plain", "set_clear_mask", "ack_on_1", "latch", "strobe", "read_only"}
    assert r["write_mode"] in modes
    assert (r.get("write_mode_checked") or {}).get("by")
    assert _bits(r["bits_write"]) == list(range(8))
    assert _bits(r["bits_read"]) == list(range(8))


def test_chip_records_carry_the_register_fields() -> None:
    # a register with a record of its own (not a range such as $D000-$D00F) carries the fields
    recs = {r["key"]: r for r in _records("c64") if not r.get("alias_of")}
    missing = [a for a in REGISTERS if a[1:] in recs and recs[a[1:]].get("write_mode") is None]
    assert not missing
    assert sum(a[1:] in recs for a in REGISTERS) > 50
    assert recs["DD0D"]["write_mode"] == "set_clear_mask"
    assert recs["D019"]["write_mode"] == "ack_on_1"


def test_notes_are_tagged() -> None:
    n = 0
    for sp in (d.name for d in (KB / "addresses").iterdir() if d.is_dir()):
        for r in _records(sp):
            for note in (r.get("gotchas") or []) + (r.get("timing") or []):
                assert isinstance(note, dict) and isinstance(note["text"], str), r.get("addr")
                bad = [t for t in note["when"] if not _good_tag(t)]
                assert not bad, (r.get("addr"), bad)
                n += 1
    assert n > 1000


def test_topics_have_triggers_or_are_pull_only() -> None:
    for f in sorted((KB / "topics").glob("*.json")):
        t = _json(f)
        if t.get("alias_of"):
            continue
        assert t.get("triggers") or t.get("pull_only"), f.name
        for tr in t.get("triggers") or []:
            assert tr["kind"] in {"address", "record", "opcode"}, f.name
            assert tr["strength"] in {"strong", "weak"}, f.name


def test_io_chips_table() -> None:
    chips = {c["id"]: c for c in _json(KB / "tables" / "io_chips.json")["chips"]}
    assert {"vic", "sid", "colour", "cia1", "cia2"} <= set(chips)
    assert chips["vic"]["span"] == "$D000-$D3FF" and chips["cia2"]["period"] == "$10"
