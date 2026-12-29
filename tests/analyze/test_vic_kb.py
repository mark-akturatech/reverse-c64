"""vic.py decodes `$D018` and `$DD00` through the KB's register fields, not hand-coded shifts."""

from __future__ import annotations

import json
import shutil
from collections.abc import Iterator
from pathlib import Path

import pytest

from rc64 import kbdata
from rc64.analyze import hwfields
from rc64.analyze.data.vic import VicConfig

TEST_KB = Path(__file__).resolve().parents[1] / "data" / "kb"


def _clear() -> None:
    from rc64.analyze.data import io_view
    from rc64.analyze.state import banking

    for f in (kbdata.table, kbdata.registers, kbdata.io_chips, banking.areas, banking._rows):
        f.cache_clear()
    io_view._io_chips.cache_clear()
    hwfields.base.cache_clear()  # (a screen base an earlier test computed)


@pytest.fixture
def kb(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[Path]:
    root = tmp_path / "kb"
    shutil.copytree(TEST_KB, root)
    monkeypatch.setenv("RC64_KB", str(root))
    _clear()
    yield root
    _clear()


def test_screen_and_bank_from_the_kb(kb: Path) -> None:
    c = VicConfig(bank=hwfields.bank_base(0x02, 0x03), d018=0x18)
    assert (c.bank, c.screen, c.charset) == (0x4000, 0x4400, 0x4000 + 0x2000)


def test_a_changed_screen_scale_changes_the_screen_base(kb: Path) -> None:
    p = kb / "tables" / "registers.json"
    d = json.loads(p.read_text())
    vm = next(f for f in d["registers"]["$D018"]["bits_write"] if f["name"] == "VM")
    vm["scale"] = "$0800"
    p.write_text(json.dumps(d))
    _clear()
    assert VicConfig(bank=0, d018=0x10).screen == 0x0800


def test_io_mirrors_fold_by_the_kb_period(kb: Path) -> None:
    from rc64.analyze.data import io_view

    assert io_view.fold_io(0xD040) == (0xD000, "vic")
    assert io_view.fold_io(0xD06F) == (0xD02F, "vic")  # an unused slot mirrors too
    assert io_view.fold_io(0xDD1D) == (0xDD0D, "cia2")
    assert io_view.fold_io(0xD900) == (0xD900, "colour")
    assert io_view.fold_io(0xDE00) == (0xDE00, None)
    p = kb / "tables" / "io_chips.json"
    d = json.loads(p.read_text())
    next(c for c in d["chips"] if c["id"] == "cia2")["period"] = "$20"
    p.write_text(json.dumps(d))
    _clear()
    assert io_view.fold_io(0xDD1D) == (0xDD1D, "cia2")  # a $20 period: its own slot
    assert io_view.fold_io(0xDD2D) == (0xDD0D, "cia2")
    assert io_view.fold_io(0xD43D) == (0xD41D, "sid")


def test_missing_field_is_an_error_naming_it(kb: Path) -> None:
    p = kb / "tables" / "registers.json"
    data = json.loads(p.read_text())
    reg = data["registers"]["$D018"]
    reg["bits_write"] = [f for f in reg["bits_write"] if f["name"] != "CB"]
    p.write_text(json.dumps(data))
    _clear()
    with pytest.raises(kbdata.KBMissing, match=r"\$D018.*CB"):
        hwfields.check()
