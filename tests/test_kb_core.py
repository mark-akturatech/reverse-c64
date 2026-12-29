"""The core sheet (`rc64.kb.core`, `rc64 kb core`): generated from KB fields only, the same
bytes every time, never silently cut. Runs on the context test KB, never the shipped `kb/`."""

from __future__ import annotations

import hashlib
import json
import shutil
from pathlib import Path

import pytest

import kbctx
from rc64.cli import main
from rc64.kb import core
from rc64.kb.store import KB


@pytest.fixture
def root() -> Path:
    return kbctx.copy_kb()


def _rename(root: Path, key: str, name: str) -> None:
    p = root / "addresses" / "c64" / "records.json"
    doc = json.loads(p.read_text())
    for r in doc["records"]:
        if r["key"] == key:
            r["name"] = name
    p.write_text(json.dumps(doc, indent=1) + "\n")


def test_two_generations_are_identical(root: Path) -> None:
    a = core.generate(KB(root), core.load_spec(root))
    shutil.rmtree(root / ".build")
    b = core.generate(KB(root), core.load_spec(root))
    assert a == b
    assert a[0] == (root / "core" / "C64_CORE.md").read_text()


def test_manifest_matches_the_sheet(root: Path) -> None:
    text, man = core.generate(KB(root), core.load_spec(root))
    assert man["sha256"] == hashlib.sha256(text.encode()).hexdigest()
    assert man["bytes"] == len(text.encode())
    assert man == core.manifest(root)
    for e in man["entries"]:
        space, key = e["id"].split(":")
        want = f"{key}:" if space == "topic" else f"${key.split('-')[0]}"
        assert want in text, e
    assert "c64:FFD2" in core.covered_full(root)
    assert "c64:D011" not in core.covered_full(root)


def test_sections_in_order(root: Path) -> None:
    text = (root / "core" / "C64_CORE.md").read_text()
    heads = [line for line in text.splitlines() if line.startswith("## ")]
    assert [h[3:] for h in heads] == [s["title"] for s in core.load_spec(root)["sections"]]


def test_a_renamed_record_changes_one_line(root: Path) -> None:
    old = (root / "core" / "C64_CORE.md").read_text().splitlines()
    _rename(root, "D020", "Frame colour")
    new = core.generate(KB(root), core.load_spec(root))[0].splitlines()
    assert len(old) == len(new)
    changed = [(a, b) for a, b in zip(old, new, strict=True) if a != b]
    assert len(changed) == 1 and "Frame colour" in changed[0][1]


def test_over_budget_names_the_section(root: Path) -> None:
    spec = core.load_spec(root)
    for s in spec["sections"]:
        if s["id"] == "registers":
            s["budget"] = 200
    with pytest.raises(core.CoreError, match="registers"):
        core.generate(KB(root), spec)


def test_a_bad_spec_is_refused(root: Path) -> None:
    p = root / "core" / "spec.json"
    spec = json.loads(p.read_text())
    spec["cap"] = "big"
    p.write_text(json.dumps(spec))
    with pytest.raises(core.CoreError, match="cap"):
        core.load_spec(root)


def test_cli_up_to_date(root: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["kb", "--kb", str(root), "core", "--check"]) == 0
    man = core.manifest(root)
    assert capsys.readouterr().out.strip() == (
        f"core sheet up to date ({man['bytes']} bytes, sha256 {man['sha256']})"
    )
    assert main(["kb", "--kb", str(root), "core"]) == 0
    assert capsys.readouterr().out == (root / "core" / "C64_CORE.md").read_text()
    assert main(["kb", "--kb", str(root), "core", "--manifest"]) == 0
    assert json.loads(capsys.readouterr().out) == man


def test_cli_stale_sheet(root: Path, capsys: pytest.CaptureFixture[str]) -> None:
    _rename(root, "D020", "Frame colour")
    assert main(["kb", "--kb", str(root), "core", "--check"]) != 0
    out = capsys.readouterr()
    assert "+" in out.out + out.err and "Frame colour" in out.out + out.err


def test_cli_no_core_entry(root: Path, capsys: pytest.CaptureFixture[str]) -> None:
    p = root / "index.json"
    index = json.loads(p.read_text())
    del index["core"]
    p.write_text(json.dumps(index))
    assert main(["kb", "--kb", str(root), "core", "--check"]) != 0
    assert "no core sheet" in capsys.readouterr().err
    assert main(["kb", "--kb", str(root), "addr", "D020"]) == 0
    assert "EXTCOL" in capsys.readouterr().out
