"""Provenance: where every record comes from, scores, rejections and tries,
the journal's cause ids and history, and `rc64 explain`."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from conftest import needs_kickass
from programs import run
from rc64 import pipeline
from rc64.analyze import provenance
from rc64.cli import main
from rc64.load import roms
from rc64.store.records import Record
from rc64.store.workspace import Workspace

pytestmark = needs_kickass

# a mix: code and branches, islands, a bitmap, address tables, BASIC, KERNAL calls, a music
# player, a pattern stream, screen text, stack tricks
MIX = (
    "clc_bcc",
    "abandoned",
    "bitmap_hires",
    "addr_table_minus_one",
    "boot_drive_cmd",
    "call_kernal_port",
    "music_stray",
    "int_pattern_player",
    "ctx_print",
    "cfe_pop",
)


def _links(r: Record) -> list[str]:
    return [*r.supports, *((r.prov or {}).get("via", []))]


@pytest.mark.parametrize("name", MIX)
def test_every_record_has_supports_via_or_a_root(name: str) -> None:
    bad = [
        r.id
        for r in run(name).res.view.all()
        if not r.supports and not (r.prov or {}).get("via") and not (r.prov or {}).get("root")
    ]
    unlinked = [r.id for r in run(name).res.view.all() if (r.prov or {}).get("root") == "unlinked"]
    assert bad == []
    assert unlinked == []


def test_an_instruction_leads_back_to_its_entry() -> None:
    ran = run("clc_bcc")
    by = {r.id: r for r in ran.res.view.all()}
    ins = by["ins:$0814"]  # the branch target
    assert ins.prov is not None and ins.prov["via"] == ["edge:$080F>$0814:branch"]
    seen, todo = set(), ["ins:$0814"]
    while todo:
        cur = todo.pop()
        if cur in seen or cur not in by:
            continue
        seen.add(cur)
        todo += _links(by[cur])
    assert "entry:$080E" in seen
    assert "image:main" in seen  # and on to the loaded program, through the BASIC SYS line
    assert by["image:main"].prov == {"root": "load"}


def test_a_state_names_its_instruction_and_the_state_before() -> None:
    st = run("clc_bcc").res.view.get("state:$0814")
    assert st is not None and st.prov is not None
    assert st.prov["via"][0] == "ins:$0814"
    assert "state:$080F" in st.prov["via"]


def test_an_island_has_its_score_and_threshold() -> None:
    isl = run("abandoned").res.view.get("island:$0814")
    assert isl is not None and isl.prov is not None
    assert isl.prov["score"] == isl.data["score"]
    assert isl.prov["threshold"] == 30
    obj = run("abandoned").res.view.get("c:$0814")
    assert obj is not None and obj.prov is not None
    assert obj.prov["capped_by"] == "island:$0814"  # why the code is only inferred
    assert obj.prov["score"] > 0  # the arbiter's weight


def test_an_unknown_range_says_what_was_tried() -> None:
    u = run("clc_bcc").res.view.get("u:$0811")
    assert u is not None and u.prov is not None
    assert u.prov["root"] == "leftover"
    by = [t["by"] for t in u.prov["tried"]]
    assert "islands" in by and "detectors" in by
    assert any("undocumented" in t["why"] for t in u.prov["tried"])
    low = run("abandoned").res.view.get("u:$080D")
    assert low is not None and low.prov is not None
    scored = [t for t in low.prov["tried"] if "score" in t]
    assert scored and scored[0]["threshold"] == 30 and scored[0]["score"] < 30


def test_a_guess_that_lost_says_why() -> None:
    pad = run("bitmap_hires").res.view.get("cand:padding:$3F40")
    assert pad is not None and pad.prov is not None
    assert pad.prov["rejected"]["by"] == "resolve"
    assert pad.prov["rejected"]["rival"] == "d:$3F40"
    acc = run("boot_drive_cmd").res.view.get("acc:$0837:fallback:$085D")
    assert acc is not None and acc.prov is not None
    rej = acc.prov["rejected"]
    assert rej["rival"] == "d:$0837" and rej["score"] < rej["rival_score"]


def test_an_object_names_the_rival_it_beat() -> None:
    obj = run("addr_table_minus_one").res.view.get("c:$0814")
    assert obj is not None and obj.prov is not None
    ru = obj.prov["runner_up"]
    assert ru["id"] == "ins:$0814"
    # the inferred code lost to the set of winners over it, not to the island alone
    assert ru.get("against", obj.prov["score"]) >= ru["score"]


def test_provenance_is_outside_the_content_hash() -> None:
    r = Record("ins:$1000", "ins", "derived", {"addr": "$1000"})
    h = r.content_hash
    object.__setattr__(r, "prov", {"root": "load"})
    assert Record("ins:$1000", "ins", "derived", {"addr": "$1000"}).content_hash == h
    assert r.to_json()["prov"] == {"root": "load"}
    assert Record.from_json(r.to_json()).prov == {"root": "load"}


def test_provenance_changes_no_fact_and_no_round(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(roms, "search_dirs", list)
    src = run("clc_bcc").ws.root
    a, b = tmp_path / "a", tmp_path / "b"
    shutil.copytree(src, a)
    shutil.copytree(src, b)
    with_prov = pipeline.analyze(Workspace(a))
    monkeypatch.setattr(provenance, "annotate", lambda view, notes: {})
    without = pipeline.analyze(Workspace(b))
    assert with_prov.rounds == without.rounds
    strip = [{k: v for k, v in r.to_json().items() if k != "prov"} for r in with_prov.view.all()]
    assert strip == [r.to_json() for r in without.view.all()]
    assert [e for e in with_prov.journal] == [e for e in without.journal]


def test_journal_causes_are_record_ids() -> None:
    res = run("clc_bcc").res
    assert any(e["cause"] for e in res.journal)
    for e in res.journal:
        rec = res.view.get(e["id"])
        for c in e["cause"]:
            assert c.split(":")[0]  # an id, not a type name
            assert ":" in c
        if rec is not None and e["op"] == "add":
            assert set(e["cause"]) <= set(rec.supports)
    st = res.steps[res.journal[-1]["step"]]
    assert st["pass"] == res.journal[-1]["pass"] and st["round"] == res.journal[-1]["round"]


def test_a_rerun_keeps_the_history_and_marks_directives(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(roms, "search_dirs", list)  # (as the first run: no ROM images)
    ws = Workspace(tmp_path / "ws")
    shutil.copytree(run("clc_bcc").ws.root, ws.root)
    first = len(ws.read_journal())
    pipeline.analyze(ws)  # unchanged
    d = ws.directives()
    d["no_return"] = ["$0814"]
    ws.write_json(ws.directives_path, d, "directives")
    pipeline.analyze(ws)
    heads = [json.loads(ln) for ln in ws.journal_path.read_text().splitlines() if '"run"' in ln[:8]]
    assert [h["run"] for h in heads] == [1, 2, 3]
    assert heads[1]["same_as"] == 1
    assert heads[2]["directives_changed"] == ["no_return"]
    assert "same_as" not in heads[2]
    assert first > 0 and len(ws.read_journal(all_runs=True)) > first


def test_explain_code_unknown_and_not_found(capsys: pytest.CaptureFixture[str]) -> None:
    w = str(run("clc_bcc").ws.root)
    assert main(["explain", "$0814", "-w", w]) == 0
    out = capsys.readouterr().out
    assert "c:$0814" in out and "ins:$0814" in out and "entry:$080E" in out
    assert main(["explain", "u:$0811", "-w", w, "--json"]) == 0
    rep = json.loads(capsys.readouterr().out)
    rec = rep["records"][0]
    assert rec["prov"]["tried"]
    assert any(s.startswith(("force_code", "force_data", "ignore")) for s in rec["settle"])
    assert {s.split()[0] for s in rec["settle"]} >= {"force_code", "force_data", "ignore"}
    assert rec["journal"] and rec["journal"][0]["pass"] == "resolve"
    assert main(["explain", "nothing:here", "-w", w]) == 1
