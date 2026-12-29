"""Stored prose with today's names everywhere it is shown, stale tool names, and one render
that renames every operand (ai-data, owner review of the A5 Archon slice)."""

from __future__ import annotations

from pathlib import Path

from conftest import needs_kickass
from programs import run
from rc64.cli import main
from rc64.facts import Facts
from rc64.semantics.shown import Names, names_of, shown
from rc64.store.records import Record

pytestmark = needs_kickass


def _names() -> Names:
    labs = [
        Record("label:$1000", "label", "derived",
               {"addr": "$1000", "name": "reverse_time", "tool_name": "sub_1000"}),
        Record("label:$2000", "label", "derived",
               {"addr": "$2000", "name": "data__table", "tool_name": "dat_table_2000"}),
        Record("label:$3000", "label", "derived", {"addr": "$3000", "name": "lbl_3000",
                                                    "tier": "auto"}),
    ]  # fmt: skip
    objs = [
        Record(
            "d:$2000",
            "object",
            "derived",
            {"class": "data", "start": "$2000", "end": "$2010", "kind": "table"},
        )
    ]
    r = run("rename_refs")
    real = Facts.load(r.ws)
    return Names.of(Facts(labs + objs, real.meta, real.image))


def test_prose_names_and_stale_names() -> None:
    n = _names()
    # a renamed label; a derived name the analysis now gives differently, mapped through its
    # address; one inside an object; one that maps to nothing (stale, reported)
    text = "Calls sub_1000, reads dat_variable_2000 and dat_variable_2004; sub_9999 is gone."
    assert n.text(text) == (
        "Calls reverse_time, reads data__table and data__table+4; sub_9999 is gone."
    )
    assert n.stale(text) == ["sub_9999"]
    assert n.stale("lbl_3000 and level_10 and voice_3 stay") == []


def test_a_rename_updates_operands_and_prose_in_one_render(tmp_path: Path) -> None:
    r = run("rename_refs")
    ws = str(r.ws.root)
    f = Facts.load(r.ws)
    flash = f"${r.sym('flash'):04X}"
    tool = f"sub_{r.sym('flash'):04x}"
    start = f"${r.sym('start'):04X}"
    assert tool in {lab.data["name"] for lab in f.of("label")}
    assert main(["set", "-w", ws, "label", f"r:{flash}", "flash_border"]) == 0
    assert main(["set", "-w", ws, "header", f"r:{start}",
                 f"Calls {tool}, then jumps to it through the table."]) == 0  # fmt: skip
    assert main(["analyze", ws]) == 0 and main(["build", ws]) == 0
    src = "\n".join(p.read_text() for p in r.ws.root.rglob("*.asm") if "build" not in p.parts)
    assert "jsr flash_border" in src
    assert "#<flash_border" in src and "#>flash_border" in src
    assert "jmp (zp_fd)" in src and "-> flash_border" in src  # (the jump's targets note)
    # the word table the jump reads is one object of `.word` entries
    assert ".word flash_border, sub_" in src
    assert "Calls flash_border, then" in src and tool not in src
    assert main(["verify", ws]) == 0
    seen = shown(Facts.load(r.ws))
    assert "flash_border" in seen[f"r:{start}"]["header"]
    assert names_of(Facts.load(r.ws)).stale(seen[f"r:{start}"]["header"]) == []


def test_a_stale_name_is_refused_and_reported() -> None:
    from rc64.style import report

    r = run("rename_refs")
    ws = str(r.ws.root)
    start = f"r:${r.sym('start'):04X}"
    assert main(["set", "-w", ws, "header", start, "Calls sub_9999 first."]) != 0
    f = Facts.load(r.ws)
    sem = {**f.semantics, start: {"header": "Calls sub_9999 first."}}  # (before the rule)
    f = Facts(f.records, f.meta, f.image, sem)
    got = report.stale_findings(f)
    assert [(x.rule, x.key) for x in got] == [("stale_name", start)]


def test_a_packet_file_shows_todays_names_and_its_key_reads_the_stored_text(
    tmp_path: Path,
) -> None:
    """The agent's file shows the current names; the key reads the prose as stored, so a rename
    alone never moves a key (a replay of older answers matches at their place)."""
    from rc64.ai import routine_packet
    from rc64.semantics.shown import packet_text

    r = run("rename_refs")
    ws = str(r.ws.root)
    flash = f"r:${r.sym('flash'):04X}"
    start = f"r:${r.sym('start'):04X}"
    tool = f"sub_{r.sym('flash'):04x}"
    assert main(["set", "-w", ws, "purpose", flash, f"Flashes the border; {tool} returns."]) == 0
    before = routine_packet.build(r.ws, Facts.load(r.ws), start)
    assert main(["set", "-w", ws, "label", flash, "flash_border"]) == 0
    f = Facts.load(r.ws)
    assert routine_packet.build(r.ws, f, start) == before.replace(tool, tool)  # (stored text)
    shown_file = packet_text(lambda: routine_packet.build(r.ws, f, start))
    assert "Flashes the border; flash_border returns." in shown_file


def test_a_name_an_earlier_version_gave_is_shown_as_today() -> None:
    """A header written when a cell was `temp__tape_byte` follows the rename (run-hardening 5a.3),
    and a role-prefixed name nothing has is reported."""
    real = Facts.load(run("rename_refs").ws)
    sem = {
        "v:$00BD": {"label": "data__tape_byte", "ai": {"history": [{"label": "temp__tape_byte"}]}},
        "r:$0164": {"label": "read_byte", "header": "Shifts bits into temp__tape_byte."},
    }
    f = Facts([], real.meta, real.image).with_semantics(sem)
    assert shown(f)["r:$0164"]["header"] == "Shifts bits into data__tape_byte."
    n = names_of(f)
    assert n.stale("Adds to ptr__gone and data__tape_byte", roles=True) == ["ptr__gone"]
    assert n.stale("Adds to ptr__gone") == []  # (an answer may name what it has just named)


def test_prose_says_the_name_a_cell_kept_not_the_one_the_answer_gave_it() -> None:
    labs = [Record("label:$0030", "label", "derived", {"addr": "$0030", "name": "data__col"}),
            Record("label:$0031", "label", "derived",
                   {"addr": "$0031", "name": "cnt__row"})]  # fmt: skip
    sem = {
        "v:$0030": {"label": "data__col"},
        "v:$0031": {"label": "cnt__row"},
        "r:$1000": {"label": "a", "ai": {"cell_names": {"v:$0030": "data__item_col",
                                                        "v:$0031": "temp__both"}}},
        "r:$2000": {"label": "b", "ai": {"cell_names": {"v:$0030": "temp__both"}}},
    }  # fmt: skip
    real = Facts.load(run("rename_refs").ws)
    n = Names.of(Facts(labs, real.meta, real.image).with_semantics(sem))
    assert n.text("data__item_col steps") == "data__col steps"
    assert n.text("temp__both") == "temp__both"  # (two cells' name: it says neither)
    assert n.stale("temp__both", roles=True) == ["temp__both"]


def test_a_candidate_name_is_shown_as_it_was_offered() -> None:
    """An earlier answer's name is a candidate beside today's: shown as today's name it would
    offer the name the routine has."""
    from rc64.semantics.shown import view

    n = _names()
    n.renames["turn_time_back"] = "reverse_time"
    items = [
        {"kind": "CANDIDATES", "text": "turn_time_back (medium answer, disagree)"},
        {"kind": "REJECTED", "text": "turn_time_back waits"},
    ]
    got = view({"r:$1000": {"review": items}}, n)["r:$1000"]["review"]
    assert [i["text"] for i in got] == [items[0]["text"], "reverse_time waits"]
