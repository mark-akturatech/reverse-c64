"""The program overview pass: the packet, the answer checks, the records,
recording and replay, on the test program `digest_game` (a start prompt, two raster handlers,
a main loop and a two-state table). Answers here are synthetic: no model is called."""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any

import pytest

from conftest import needs_kickass
from programs import Ran, run
from rc64.ai import answers, overview, overview_packet, overview_write
from rc64.cli import main
from rc64.facts import Facts
from rc64.store.records import Record
from rc64.store.workspace import Workspace


def _ran() -> Ran:
    r = run("digest_game")
    assert r.gate == "PASS"
    return r


def _copy(r: Ran, tmp: Path, name: str = "quokkaprog") -> Workspace:
    dest = tmp / name
    shutil.copytree(r.ws.root, dest)
    return Workspace(dest)


def _a(r: Ran, sym: str) -> str:
    return f"${r.sym(sym):04X}"


def answer(r: Ran) -> dict[str, Any]:
    title = f"text_value:d:{_a(r, 'title')}"
    sm = Facts.load(r.ws).of("state_machine")[0].id
    top, bottom = f"irq_handler:{_a(r, 'top')}", f"irq_handler:{_a(r, 'bottom')}"
    return {
        "identification": {
            "status": "unidentified", "title": None, "author": None, "publisher": None,
            "year": None, "kind": "game",
            "evidence": [{"claim": "The only text is a start prompt.", "cites": [title]}],
            "alternatives": [], "note": "No title, author or publisher string.",
        },
        "terms": [
            {"term": "Fire", "definition": "The joystick button that starts play",
             "not": ["trigger"], "cites": [title]},
        ],
        "sketch": {
            "summary": "A raster-split screen driven by a two-state table.",
            "main_loop": {"claim": "Waits for the frame flag, then steps and draws.",
                          "cites": [f"r:{_a(r, 'start')}"]},
            "phases": [{"name": "Play", "claim": "The table's two states alternate.",
                        "cites": [sm]}],
            "irq_map": [
                {"handler": top, "phases": ["Play"], "claim": "Bitmap at the top.",
                 "cites": [top]},
                {"handler": bottom, "phases": ["Play"], "claim": "Text at the bottom.",
                 "cites": [bottom]},
            ],
            "subsystems": [{"name": "Display", "claim": "Draws the prompt.",
                            "routines": [f"r:{_a(r, 'draw')}"], "cites": [title]}],
            "open_questions": [{"question": "What do the two states do?", "cites": []}],
        },
    }  # fmt: skip


# ---- packet and tiers --------------------------------------------------------------------------


@needs_kickass
def test_packet_deterministic_and_anonymous(tmp_path: Path) -> None:
    r = _ran()
    ws = _copy(r, tmp_path)
    before = ws.semantics_path.read_bytes() if ws.semantics_path.is_file() else b""
    one, two = overview_packet.build(ws), overview_packet.build(ws)
    assert one == two
    for name in ("quokkaprog", "digest_game", str(tmp_path)):
        assert name not in one
    assert '"PRESS FIRE TO START"' in one
    assert f"irq_handler:{_a(r, 'top')}" in one and "## routines: 7" in one
    after = ws.semantics_path.read_bytes() if ws.semantics_path.is_file() else b""
    assert before == after


@needs_kickass
def test_pictures_are_part_of_the_key(tmp_path: Path) -> None:
    ws = _copy(_ran(), tmp_path)
    f = Facts.load(ws)
    pic = ws.root / ".rc64" / "profile" / "pictures" / "idle-50.png"
    pic.parent.mkdir(parents=True, exist_ok=True)
    rec = Record(
        "run_picture:idle:50", "run_picture", "inferred",
        {"script": "idle", "frame": 50, "why": "interval", "mode": "text hires",
         "file": ".rc64/profile/pictures/idle-50.png", "routines": []},
    )  # fmt: skip
    facts = Facts([*f.records, rec], f.meta, f.image)
    keys = []
    for body in (b"one", b"two"):
        pic.write_bytes(body)
        text = overview_packet.build(ws, facts)
        assert "VIEW run_picture:idle:50" in text
        keys.append(answers.key(overview_packet.TASK, text, overview_packet.PROMPT_VERSION))
    assert keys[0] != keys[1]


@needs_kickass
def test_plan_has_the_overview_task(capsys: pytest.CaptureFixture[str]) -> None:
    r = _ran()
    rc = main(["ai", "plan", str(r.ws.root), "--kind", "overview", "--subject", "program",
               "--json"])  # fmt: skip
    assert rc == 0
    task = json.loads(capsys.readouterr().out)
    assert task["agent"] == "program-overview" and task["kind"] == "overview"
    assert any(x["measure"] == "irq_handlers" and x["value"] == 2 for x in task["reasons"])


# ---- checks ------------------------------------------------------------------------------------


@needs_kickass
def test_a_good_answer_passes_and_round_trips() -> None:
    r = _ran()
    assert overview.check(answer(r), Facts.load(r.ws)) == []


def _set(path: str, value: Any) -> Any:
    def edit(a: dict[str, Any], r: Ran) -> None:
        *head, last = path.split(".")
        node: Any = a
        for k in head:
            node = node[int(k)] if k.isdigit() else node[k]
        node[int(last) if last.isdigit() else last] = value(r) if callable(value) else value

    return edit


CASES = [
    ("schema", _set("identification.confidence", 0.9)),
    ("unknown_cite", _set("sketch.phases.0.cites", ["r:$1234"])),
    ("no_cite", _set("sketch.phases.0.cites", [])),
    ("two_way_identified", lambda a, r: a["identification"].update(
        status="identified", title="Press Fire", alternatives=["Another"])),
    ("title_not_shown", lambda a, r: a["identification"].update(
        status="identified", title="Archon")),
    ("title_unidentified", _set("identification.title", "Something")),
    ("term_not_in_text", _set("terms.0.term", "Piece")),
    ("term_no_source", _set("terms.0.cites", lambda r: [f"r:{_a(r, 'draw')}"])),
    ("duplicate_term", lambda a, r: a["terms"].append(dict(a["terms"][0], term="FIRE"))),
    ("banned_is_term", lambda a, r: a["terms"].append(dict(a["terms"][0], term="Start",
                                                           **{"not": ["fire"]}))),
    ("banned_abbreviation", _set("terms.0.not", ["ptr"])),
    ("bad_term", _set("terms.0.term", "Fire/Button")),
    ("duplicate_phase", lambda a, r: a["sketch"]["phases"].append(a["sketch"]["phases"][0])),
    ("unknown_phase", _set("sketch.irq_map.0.phases", ["Title"])),
    ("not_a_handler", _set("sketch.irq_map.0.handler", lambda r: f"r:{_a(r, 'top')}")),
    ("not_a_routine", _set("sketch.subsystems.0.routines", lambda r: [f"d:{_a(r, 'title')}"])),
]  # fmt: skip


@needs_kickass
@pytest.mark.parametrize(("code", "edit"), CASES, ids=[c for c, _ in CASES])
def test_refusals(code: str, edit: Any) -> None:
    r = _ran()
    a = answer(r)
    edit(a, r)
    got = {f.code for f in overview.check(a, Facts.load(r.ws))}
    assert code in got, got


@needs_kickass
def test_not_an_object() -> None:
    got = overview.check([], Facts.load(_ran().ws))
    assert [f.code for f in got] == ["schema"]


# ---- records, recording, replay ----------------------------------------------------------------


@needs_kickass
def test_write_twice_versions_and_files(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    r = _ran()
    ws = _copy(r, tmp_path)
    a = answer(r)
    overview_write.write(ws, a, "sha256:" + "0" * 64)
    a["sketch"]["summary"] = "A second reading."
    rec = overview_write.write(ws, a, "sha256:" + "1" * 64)
    assert rec["version"] == 2 and rec["status"] == "draft"
    assert [h["version"] for h in rec["history"]] == [1]
    assert "history" not in rec["history"][0]
    assert overview_write.current(ws) == rec
    term = (ws.root / "TERMINOLOGY.md").read_text()
    assert overview.SEED_MARKER in term and "- `Fire`: The joystick button" in term
    assert "Not: trigger." in term
    assert "## Sketch" in (ws.root / "docs" / "OVERVIEW.md").read_text()
    assert main(["style", "check", str(ws.root)]) == 0
    assert "TERMINOLOGY.md" in capsys.readouterr().out


@needs_kickass
def test_a_hand_written_terminology_is_kept(tmp_path: Path) -> None:
    r = _ran()
    ws = _copy(r, tmp_path)
    (ws.root / "TERMINOLOGY.md").write_text("# Mine\n\n- `Fire`: mine.\n")
    sem = ws.semantics_path.read_bytes() if ws.semantics_path.is_file() else None
    with pytest.raises(overview_write.OverviewError, match="not seeded"):
        overview_write.write(ws, answer(r), "sha256:" + "0" * 64)
    assert (ws.root / "TERMINOLOGY.md").read_text() == "# Mine\n\n- `Fire`: mine.\n"
    assert (ws.semantics_path.read_bytes() if ws.semantics_path.is_file() else None) == sem


@needs_kickass
def test_record_and_replay(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    r = _ran()
    ws = _copy(r, tmp_path)
    root = str(ws.root)
    bad = answer(r)
    bad["sketch"]["phases"][0]["cites"] = ["r:$1234"]
    (tmp_path / "bad.json").write_text(json.dumps(bad))
    (tmp_path / "good.json").write_text(json.dumps(answer(r)))
    tok = '{"input": 100, "output": 20}'
    assert main(["ai", "overview", "record", root, "--answer", str(tmp_path / "bad.json"),
                 "--tokens", tok]) == 1  # fmt: skip
    out = capsys.readouterr().out
    assert "unknown_cite" in out and "next attempt" in out
    assert main(["ai", "overview", "record", root, "--answer", str(tmp_path / "good.json"),
                 "--tokens", tok]) == 0  # fmt: skip
    store = answers.Store(ws.dir / "ai" / "answers.jsonl")
    recs = store.records()
    assert [x["outcome"] for x in recs] == ["refused", "accepted"]
    assert recs[0]["key"] == recs[1]["key"] and recs[1]["actions"] == [["ai", "overview", "write"]]
    events = [json.loads(x) for x in (ws.dir / "ai" / "tasks.jsonl").read_text().splitlines()]
    assert [e["outcome"] for e in events] == ["refused", "accepted"]
    assert events[1]["tier"] != events[0]["tier"]  # up one tier after the refusal
    # a fresh copy replays the stored answer with no model call
    fresh = _copy(r, tmp_path, "fresh")
    monkeypatch.setenv("RC64_AI_MODE", "replay")
    monkeypatch.setenv("RC64_AI_ANSWERS", str(store.path))
    capsys.readouterr()
    assert main(["ai", "overview", "packet", str(fresh.root)]) == 0
    assert ": hit" in capsys.readouterr().out
    assert main(["ai", "overview", "write", str(fresh.root)]) == 0
    calls = [json.loads(x) for x in (fresh.dir / "ai" / "calls.jsonl").read_text().splitlines()]
    assert [(c["source"], c["tokens"]["input"]) for c in calls] == [("replay", 0)]
    assert overview_write.current(fresh) is not None
    # a miss under replay writes nothing
    monkeypatch.setenv("RC64_AI_ANSWERS", str(tmp_path / "empty.jsonl"))
    other = _copy(r, tmp_path, "other")
    assert main(["ai", "overview", "packet", str(other.root)]) == 11
    assert main(["ai", "overview", "write", str(other.root)]) == 11
    assert overview_write.current(other) is None


@needs_kickass
def test_a_new_packet_opens_a_new_series(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # A2 leftover (b): after an accepted overview, a changed packet (here a new prompt version,
    # as after a facts change) is open again and its answer is recorded
    r = _ran()
    ws = _copy(r, tmp_path)
    root = str(ws.root)
    (tmp_path / "good.json").write_text(json.dumps(answer(r)))
    assert main(["ai", "overview", "record", root, "--answer", str(tmp_path / "good.json")]) == 0
    monkeypatch.setattr(overview_packet, "PROMPT_VERSION", "overview/test-2")
    capsys.readouterr()
    assert main(["ai", "overview", "packet", root, "--json"]) == 0
    info = json.loads(capsys.readouterr().out)
    assert info["state"] == "open" and info["attempts_left"] >= 1 and info["answer"] == "ask"
    assert main(["ai", "overview", "record", root, "--answer", str(tmp_path / "good.json")]) == 0
    events = [json.loads(x) for x in (ws.dir / "ai" / "tasks.jsonl").read_text().splitlines()]
    assert [e["outcome"] for e in events] == ["accepted", "accepted"]
    assert events[0]["key"] != events[1]["key"]


@needs_kickass
def test_reopen_a_lost_answer_and_keep_a_stronger_identification(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from rc64 import cli_overview  # noqa: PLC0415

    r = _ran()
    ws = _copy(r, tmp_path)
    root = str(ws.root)
    store = str(ws.dir / "ai" / "answers.jsonl")
    guess = answer(r)
    guess["identification"].update(status="guess", title="Quokka Quest",
                                   alternatives=["another start-prompt game"])  # fmt: skip
    (tmp_path / "guess.json").write_text(json.dumps(guess))
    (tmp_path / "plain.json").write_text(json.dumps(answer(r)))
    assert main(["ai", "overview", "record", root, "--answer", str(tmp_path / "guess.json")]) == 0
    # a new packet: the weaker answer, recorded as if before the sticky rule
    monkeypatch.setattr(overview_packet, "PROMPT_VERSION", "overview/test-2")
    monkeypatch.setattr(cli_overview, "_sticky", lambda c, a: (a, None))
    assert main(["ai", "overview", "record", root, "--answer", str(tmp_path / "plain.json")]) == 0
    # the store holds it: no reopen
    assert main(["ai", "overview", "reopen", root, "--why", "x"]) == 1
    monkeypatch.undo()
    monkeypatch.setattr(overview_packet, "PROMPT_VERSION", "overview/test-2")
    capsys.readouterr()
    assert main(["ai", "overview", "sticky", root]) == 0
    assert "identification kept" in capsys.readouterr().out
    last = answers.Store(Path(store)).records()[-1]
    assert last["source"] == "carried" and last["carried"]["decision"] == "sticky"
    assert last["answer"]["identification"]["title"] == "Quokka Quest"
    assert main(["ai", "overview", "sticky", root]) == 0  # (now nothing to keep)
    assert "nothing to keep" in capsys.readouterr().out
    # the answer lost (another store): reopen, then a record starts a new series
    lost = str(tmp_path / "lost.jsonl")
    assert main(["ai", "overview", "record", root, "--store", lost, "--answer",
                 str(tmp_path / "plain.json")]) == 1  # fmt: skip
    assert main(["ai", "overview", "reopen", root, "--store", lost, "--why", "record lost"]) == 0
    assert main(["ai", "overview", "record", root, "--store", lost, "--answer",
                 str(tmp_path / "plain.json")]) == 0  # fmt: skip
    events = [json.loads(x) for x in (ws.dir / "ai" / "tasks.jsonl").read_text().splitlines()]
    assert events[-1]["reopen"] and "reopened: record lost" in events[-1]["evidence"]
    assert not (ws.dir / "ai" / "overview" / "reopen.json").exists()
