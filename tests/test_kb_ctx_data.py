"""The context builder's test KB (`tests/data/kb_ctx/`): it loads, and its records carry the
fields the builder reads. The records are copies of shipped ones."""

from __future__ import annotations

import json
from typing import Any

import kbctx
from rc64.ai.kbctx import triggers

REGISTERS = ("D011", "D012", "D016", "D018", "D019", "D01A", "D020", "DC0D", "DD0D", "0001")


def _rec(space: str, key: str) -> dict[str, Any]:
    row = (
        kbctx.kb()
        .db.execute("SELECT doc FROM rec WHERE space=? AND key=?", (space, key))
        .fetchone()
    )
    assert row, f"{space}:{key} is missing"
    rec: dict[str, Any] = json.loads(row[0])
    return rec


def test_spaces_and_core_sheet() -> None:
    kb = kbctx.kb()
    assert kb.spaces() == ["1541", "c64", "c64-ram"]
    assert (kb.root / "core" / "C64_CORE.md").is_file()
    assert json.loads((kb.root / "index.json").read_text())["core"]["sheet"] == "core/C64_CORE.md"


def test_registers_carry_the_schema_fields() -> None:
    for key in REGISTERS:
        r = _rec("c64", key)
        assert r.get("bits_write") and r.get("bits_read"), key
        assert r.get("write_mode"), key
        tagged = [g for g in r["gotchas"] if g.get("when")]
        assert tagged, f"{key} has no tagged gotcha"
        assert all(isinstance(g, dict) and "text" in g and "when" in g for g in r["gotchas"]), key


def test_special_records() -> None:
    assert _rec("c64", "00A0-00A2")["rom_dependent"] == ["kernal"]
    assert _rec("c64", "0314-0315")["card"]
    assert _rec("c64", "0314-0315")["default"]["power_on"].startswith("$EA31")
    assert _rec("c64", "E3A2")["end"] == "$E3B9"
    assert _rec("c64-ram", "D000-DFFF") and _rec("c64-ram", "E000-FFF9")
    assert _rec("1541", "1C00")
    assert any("read" in g["when"] for g in _rec("c64", "DD0D")["gotchas"])
    assert any("in_irq" in g["when"] for g in _rec("c64", "D019")["gotchas"])


def test_topics_have_triggers_or_are_pull_only() -> None:
    topics = triggers.all_topics(kbctx.kb())
    assert {"raster-irq", "illegal-opcodes", "banking-01"} <= {t["id"] for t in topics}
    assert sum(1 for t in topics if t.get("pull_only")) == 1
    for t in topics:
        assert t.get("pull_only") or t.get("triggers"), t["id"]
        assert "snippets" not in t
        for tr in t.get("triggers") or []:
            assert tr["kind"] in ("address", "record", "opcode") and tr["strength"] in (
                "strong",
                "weak",
            )


def test_tables_the_builder_reads() -> None:
    kb = kbctx.kb()
    assert len(triggers.opcode_rows(kb)) == 256
    assert len(triggers.table(kb, "memory_config")["rows"]) >= 8
