"""rc64 kb: the lookup over a tiny KB of its own (tests/data/kb), never the real kb/."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from rc64.cli import main
from rc64.kb import KB, KBError, parse_address, render

DATA = Path(__file__).parent / "data" / "kb"


@pytest.fixture
def kb(tmp_path: Path) -> KB:
    root = tmp_path / "kb"
    shutil.copytree(DATA, root)
    return KB(root)


def test_build_counts(kb: KB) -> None:
    assert kb.build() == {"records": 7, "topics": 2, "snippets": 2}


@pytest.mark.parametrize(
    ("text", "want"),
    [
        ("$D012", (None, 0xD012, 0xD012)),
        ("D012", (None, 0xD012, 0xD012)),
        ("0xd012", (None, 0xD012, 0xD012)),
        ("53266", (None, 0xD012, 0xD012)),
        ("90", (None, 0x90, 0x90)),
        ("D000-D02E", (None, 0xD000, 0xD02E)),
        ("1541:$1C00", ("1541", 0x1C00, 0x1C00)),
        ("CHROUT", None),
    ],
)
def test_parse_address(text: str, want: object) -> None:
    assert parse_address(text) == want


def test_containment_offset_and_parents(kb: KB) -> None:
    (hit,) = kb.lookup("E3AF")
    assert hit.record["key"] == "E3A2"  # widened by its end field
    assert hit.offset == 0x0D
    assert [k for k, _ in hit.parents] == ["E000-FFFF"]


def test_layout_role(kb: KB) -> None:
    (hit,) = kb.lookup("$15")
    assert hit.record["key"] == "0014-0015" and hit.role == "high byte"


def test_alias_resolves(kb: KB) -> None:
    (hit,) = kb.lookup("D052")
    assert hit.record["key"] == "D012" and hit.alias_from == "D052"


def test_symbol_and_unknown(kb: KB) -> None:
    (hit,) = kb.lookup("raster")
    assert hit.record["key"] == "D012"
    with pytest.raises(KBError, match="rc64 kb search"):
        kb.lookup("XYZZY")


def test_other_layers_and_all(kb: KB) -> None:
    (hit,) = kb.lookup("E000")
    assert hit.other_layers == ["c64-ram"]
    assert {h.space for h in kb.lookup("E000", space="all")} == {"c64", "c64-ram"}


def test_topic_alias_and_snippet(kb: KB) -> None:
    rec, alias = kb.topic("rasters")
    assert rec["id"] == "raster" and alias == "rasters"
    assert "cmp #50" in kb.snippet("raster/wait-line")["code"]
    assert kb.snippet("rasters/wait-line")["title"] == "Wait for a line"


def test_search(kb: KB) -> None:
    kinds = {k for k, *_ in kb.search("raster")}
    assert {"addr", "topic"} <= kinds
    assert kb.search("stable raster", kind="snippet")[0][1] == "raster/double-irq"


def test_compact_view_has_refs_not_code(kb: KB) -> None:
    (hit,) = kb.lookup("D012")
    view = render.address_view(kb, hit)
    assert view["gotchas"] == ["g1", "g2", "g3"] and view["gotchas_more"] == 1
    assert all("code" not in s for s in view["snippets"])
    inline = render.address_view(kb, hit, snippets=1)
    assert len(inline["snippets"]) == 1 and "code" in inline["snippets"][0]


def test_stale_cache_rebuilds(kb: KB) -> None:
    kb.build()
    p = kb.root / "addresses" / "c64" / "io.json"
    p.write_text(p.read_text().replace("Raster counter", "Raster line register"))
    fresh = KB(kb.root)
    (hit,) = fresh.lookup("D012")
    assert hit.record["name"] == "Raster line register"


def test_cli(kb: KB, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["kb", "--kb", str(kb.root), "addr", "D012"]) == 0
    out = capsys.readouterr().out
    assert out.startswith("c64 $D012 RASTER - Raster counter") and "raster/wait-line" in out
    assert main(["kb", "--kb", str(kb.root), "addr", "XYZZY"]) == 2
    assert main(["kb", "--kb", str(kb.root), "topic", "rasters", "--json"]) == 0
    assert '"alias_from": "rasters"' in capsys.readouterr().out


def test_topic_loose_match_and_list(kb: KB) -> None:
    rec, how = kb.topic("raster interrupts")
    assert rec["id"] == "raster" and how and how.startswith("matched")
    assert [t for _, t, _, _ in kb.topics()] == ["raster"]
    with pytest.raises(KBError, match="rc64 kb topics"):
        kb.topic("xyzzy")


def test_search_puts_topics_first(kb: KB) -> None:
    hits = kb.search_grouped("rasters")  # a merged slug still finds its topic
    assert hits[0][:2] == ("topic", "raster")


def test_cli_several_addresses(kb: KB, capsys: pytest.CaptureFixture[str]) -> None:
    root = str(kb.root)
    assert main(["kb", "--kb", root, "addr", "D012", "D011"]) == 0
    out = capsys.readouterr().out
    assert "$D012" in out and "$D011" in out
    assert main(["kb", "--kb", root, "addr", "D012", "XYZZY"]) == 1  # found ones still print
    assert "$D012" in capsys.readouterr().out


def test_compact_view_shows_register_fields_and_tagged_notes(kb: KB) -> None:
    (hit,) = kb.lookup("D012")
    v = render.address_view(kb, hit)
    assert v["write_mode"] == "plain" and v["bits_read"] == "0-7 live"
    assert v["card"].startswith("RASTER")
    assert all(isinstance(g, str) for g in v["gotchas"])  # the text, not the tag objects
    full = render.address_view(kb, hit, full=True)
    assert full["gotchas"][0]["when"] == ["read"]
