"""`rc64 start` and `rc64 ai start` on a workspace: synthetic answers recorded, the start proven
and written, replay, a failed proof, the start set by hand, a stretch in VICE (faked) and the
model session (faked). No model, no emulator."""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent), str(HERE.parent / "trace")]
import releases as R  # noqa: E402
import test_start_path as P  # noqa: E402
from emulator_trap import no_emulator  # noqa: E402, F401
from releases import quick  # noqa: E402, F401

from conftest import needs_kickass  # noqa: E402
from disk_writer import F, image  # noqa: E402
from rc64 import cli_start  # noqa: E402
from rc64.ai import calls, plan, start_check  # noqa: E402
from rc64.ai.overview import Finding  # noqa: E402
from rc64.cli import main  # noqa: E402
from rc64.load import formats  # noqa: E402
from rc64.start import proof, search, vice  # noqa: E402
from rc64.store.workspace import Workspace  # noqa: E402

pytestmark = needs_kickass

PRESS = [
    {"do": "press", "keys": ["space"], "asks": "to go on", "why": "an intro", "cites": ["s1"]},
    {"do": "press", "keys": ["n"], "opposite": ["y"], "asks": "Unlimited lives?",
     "why": "no keeps the program as it is", "cites": ["s2"]},
    {"do": "press", "keys": ["joy2:fire"], "asks": "to go on", "why": "an added page",
     "cites": ["s3"]},
]  # fmt: skip


def final(ws: Workspace, ref: str = "") -> dict[str, Any]:
    path = json.loads((ws.dir / "start" / "path.json").read_text())
    hs = path["handovers"]
    ref = ref or next(h["id"] for h in hs if h["to"] == "$2000")
    step = next((h["step"] for h in hs if h["id"] == ref), 0)
    before = [x["id"] for x in [*hs, *path["rests"]] if x["step"] < step]
    return {"do": "start", "start": ref, "why": "its own title follows",
            "cites": [path["rests"][-1]["id"]],
            "stages": [{"id": i, "what": "intro", "why": "added"} for i in before],
            "evidence": [{"claim": "the title", "cites": [path["rests"][-1]["id"]]}]}  # fmt: skip


IDLE = {"do": "idle", "what": "title", "says": "It shows its title and waits for fire.",
        "cites": ["i1"]}  # fmt: skip


def finish(ws: Workspace, answer: dict[str, Any] | None = None) -> None:
    """Prove the start, answer the last question and write."""
    assert main(["ai", "start", "write", str(ws.root)]) == 13
    assert record(ws, answer or IDLE) == 0
    assert main(["ai", "start", "write", str(ws.root)]) == 0


def make(tmp: Path, data: bytes, name: str = "release.prg") -> Workspace:
    src = tmp / name
    src.write_bytes(data)
    assert main(["init", str(tmp / "ws"), str(src)]) == 0
    return Workspace.find(tmp / "ws")


def record(ws: Workspace, answer: dict[str, Any], *more: str) -> int:
    f = ws.root / "answer.json"
    f.write_text(json.dumps(answer))
    return main(["ai", "start", "record", str(ws.root), "--answer", str(f), *more])


@pytest.fixture(scope="module")
def played(tmp_path_factory: pytest.TempPathFactory) -> Workspace:
    """The full release with its three screens answered; no start named yet."""
    ws = make(tmp_path_factory.mktemp("played"), R.release(True, True))
    assert main(["ai", "start", "packet", str(ws.root)]) == 0
    for a in PRESS:
        assert record(ws, a) == 0
    return ws


@pytest.fixture
def ws(played: Workspace, tmp_path: Path) -> Workspace:
    shutil.copytree(played.root, tmp_path / "ws")
    return Workspace.find(tmp_path / "ws")


def test_a_question_exits_10_and_in_replay_11(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    w = make(tmp_path, R.release())
    assert main(["start", str(w.root)]) == 10
    assert "/re-start" in capsys.readouterr().out
    monkeypatch.setenv("RC64_AI_MODE", "replay")
    assert main(["start", str(w.root)]) == 11
    assert w.project()["format"] == "prg"  # (nothing changed)


def test_the_start_is_written_and_replays_with_no_call(
    ws: Workspace, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    before = ws.input_path.read_bytes()
    assert record(ws, final(ws)) == 0
    finish(ws)
    proj = ws.project()
    prov = proj["provenance"]
    assert proj["format"] == "vsf" and prov["entry"] == "$2000" and prov["proof"]["ok"]
    assert [a["keys"] for a in prov["answers"]] == [["space"], ["n"], ["joy2:fire"]]
    assert (ws.dir / prov["original"]["path"]).read_bytes() == before
    assert prov["changes"]["pokes"] == [] and prov["changes"]["cannot_tell"]
    assert len(prov["changes"]["opposite_answers"][0]["differs"]) == 1
    img = formats.load(ws.input_path)
    left = [(int(a[1:], 16), int(b[1:], 16)) for a, b in prov["not_loaded"]]
    assert left and not any(img.mask[x] or img.data[x] for a, b in left for x in range(a, b))
    assert img.mask[R.GAME]
    doc = (ws.root / "docs" / "start.md").read_text()
    assert "pressed n. Unlimited lives? no keeps the program as it is." in doc
    assert "100.0% of the picture" in doc
    assert "The program sits at a title or menu screen. It shows its title and waits" in doc
    assert ws.semantics()["_program"]["start"]["status"] == "started"

    monkeypatch.setenv("RC64_AI_MODE", "replay")
    other = tmp_path / "again"
    other.mkdir()
    w = make(other, before)
    store = ["--store", str(ws.dir / "ai" / "answers.jsonl")]
    assert main(["ai", "start", "packet", str(w.root), *store]) == 0
    assert main(["ai", "start", "write", str(w.root), *store]) == 0
    assert w.input_path.read_bytes() == ws.input_path.read_bytes()
    rows = [json.loads(x) for x in calls.log_path(w.root).read_text().splitlines()]
    assert [r["source"] for r in rows] == ["replay"] * 5


def test_the_workspace_analyses_builds_and_verifies(ws: Workspace) -> None:
    assert record(ws, final(ws)) == 0
    finish(ws)
    for cmd in ("analyze", "build", "verify"):
        assert main([cmd, str(ws.root)]) == 0, cmd
    text = "".join(p.read_text() for p in ws.root.rglob("*.asm"))
    assert "CRACKED" not in text and "UNLIMITED" not in text


def test_the_checks_refuse_what_the_path_does_not_carry(ws: Workspace) -> None:
    s = search.Search(ws)
    s.decide()
    good = final(ws)
    assert start_check.check(good, s) == []

    def kinds(a: Any) -> set[str]:
        return {f.code for f in start_check.check(a, s)}

    assert kinds({"do": "guess"}) == {"schema"}
    assert "schema" in kinds({**good, "more": 1})
    assert "start" in kinds({**good, "start": "h99"})
    assert "stages" in kinds({**good, "stages": []})
    assert "citation" in kinds({**good, "cites": ["s99"]})
    assert "evidence" in kinds({**good, "evidence": [{"claim": "x", "cites": ["s1"]}]})
    assert "input" in kinds({**PRESS[0], "keys": ["hyperspace"]})
    s.route = s.follow(s.answers[:1])
    asked = {k: v for k, v in PRESS[1].items() if k != "opposite"}
    assert "opposite" in kinds(asked)
    assert kinds({**asked, "keys": ["0"]}) == set()  # (no yes or no)


def test_a_refused_answer_is_recorded_and_changes_nothing(ws: Workspace) -> None:
    assert record(ws, {**final(ws), "start": "h99"}) == 1
    rec = json.loads((ws.dir / "ai" / "answers.jsonl").read_text().splitlines()[-1])
    assert rec["outcome"] == "refused" and search.Search(ws).state["final"] is None


def test_an_answer_todays_checks_refuse_is_asked_again(
    ws: Workspace, monkeypatch: pytest.MonkeyPatch
) -> None:
    first = final(ws)
    assert record(ws, first) == 0
    f = ws.dir / "start" / "state.json"
    f.write_text(json.dumps({**json.loads(f.read_text()), "final": None}))
    real = start_check.check

    def check(a: Any, s: Any) -> Any:
        return [Finding("start", "start", "a mover")] if a == first else real(a, s)

    monkeypatch.setattr(start_check, "check", check)
    assert main(["ai", "start", "packet", str(ws.root)]) == 0
    assert search.Search(ws).state["final"] is None  # (the stored answer is not taken)
    assert record(ws, {**first, "why": "another reason"}) == 0
    assert search.Search(ws).state["final"] is not None


def test_a_failed_proof_asks_once_more_and_then_falls_back(
    ws: Workspace, monkeypatch: pytest.MonkeyPatch
) -> None:
    before = ws.input_path.read_bytes()
    bad = {"ok": False, "why": "not the same", "rests": [], "code_shared": 0.0}
    monkeypatch.setattr(proof, "prove", lambda *a: (dict(bad), False))
    assert record(ws, final(ws)) == 0
    assert main(["ai", "start", "write", str(ws.root)]) == 12
    assert main(["ai", "start", "packet", str(ws.root)]) == 0
    assert "FAILED ITS PROOF" in (ws.dir / "start" / "packet.txt").read_text()
    assert record(ws, final(ws)) == 0
    assert main(["ai", "start", "write", str(ws.root)]) == 0
    rec = ws.semantics()["_program"]["start"]
    assert rec["status"] == "fallback" and "failed" in rec["why"]
    assert ws.input_path.read_bytes() == before  # as `rc64 init` left it


def test_a_clean_program_stays_as_it_is(tmp_path: Path) -> None:
    w = make(tmp_path, R.plain("clean"))
    before = {p.name: p.read_bytes() for p in (w.project_path, w.input_path)}
    assert main(["start", str(w.root)]) == 0
    assert {p.name: p.read_bytes() for p in (w.project_path, w.input_path)} == before
    assert w.semantics()["_program"]["start"]["status"] == "clean"
    assert not calls.log_path(w.root).exists() and not (w.root / "docs" / "start.md").exists()


def test_two_decrunchers_need_no_model(tmp_path: Path) -> None:
    w = make(tmp_path, R.chain())
    s = search.Search(w)
    assert s.route.m is not None
    steps = {c.dst: c.step for c in s.route.m.handovers()}
    assert s.too_early(steps[0x080E]) is not None  # a decruncher is no start of the program
    assert s.too_early(steps[R.GAME]) is None
    assert main(["start", str(w.root)]) == 0
    assert w.project()["provenance"]["entry"] == "$2000"
    assert not calls.log_path(w.root).exists()
    assert main(["start", str(w.root)]) == 0  # (done: nothing is searched again)


def test_the_start_set_by_hand(ws: Workspace, tmp_path: Path) -> None:
    script = json.loads((ws.dir / "start" / "path.json").read_text())["script"]
    base = ["start", str(ws.root)]
    keys = [x for k in ("space", "y", "joy2:fire") for x in ("--press", k)]
    assert main([*base, "--press", "hyperspace"]) == 2
    assert main([*base, *keys, "--at", "2000"]) == 0
    prov = ws.project()["provenance"]
    assert prov["chosen_by"] == "the user" and len(prov["changes"]["pokes"]) == 1
    f = tmp_path / "script.json"
    f.write_text(json.dumps(script))
    assert main([*base, "--script", str(f), "--at", "2000", "--force"]) == 0
    assert ws.project()["provenance"]["changes"]["pokes"] == []
    assert main([*base, "--at", "h99", "--force"]) == 2


def test_a_workspace_with_names_is_left_alone(ws: Workspace) -> None:
    sem = ws.semantics()
    sem["$2000"] = {"label": "start_game", "status": "draft"}
    ws.semantics_path.write_text(json.dumps(sem))
    assert main(["start", str(ws.root)]) == 2
    assert main(["ai", "start", "write", str(ws.root)]) == 1


# ---- the last question --------------------------------------------------------------------------


def test_what_the_program_does_on_its_own_is_the_last_question(
    ws: Workspace, capsys: pytest.CaptureFixture[str]
) -> None:
    assert record(ws, final(ws)) == 0
    assert main(["ai", "start", "write", str(ws.root)]) == 13
    assert ws.project()["format"] == "prg"  # (nothing written yet)
    capsys.readouterr()
    assert main(["ai", "start", "packet", str(ws.root), "--json"]) == 0
    info = json.loads(capsys.readouterr().out)
    assert [Path(p).name for p in info["view"]] == ["idle-1.png", "idle-2.png"]
    text = (ws.dir / "start" / "packet.txt").read_text()
    assert "LAST QUESTION" in text and "STONE GARDEN" in text and "joy2:fire" in text
    for bad in (final(ws), {**IDLE, "what": "nice"}, {**IDLE, "cites": ["i9"]}):
        s = search.Search(ws)
        s.decide()
        from rc64.ai import start_idle  # noqa: PLC0415

        assert start_idle.check(bad, s)
    assert record(ws, IDLE) == 0
    assert main(["ai", "start", "write", str(ws.root)]) == 0
    got = ws.project()["provenance"]["idle"]
    assert got["says"]["what"] == "title" and not got["moves"] and got["tests"] == ["joy2:fire"]


def test_a_game_already_being_played_sends_the_start_back(ws: Workspace) -> None:
    before = ws.input_path.read_bytes()
    assert record(ws, final(ws)) == 0
    assert main(["ai", "start", "write", str(ws.root)]) == 13
    assert record(ws, {**IDLE, "what": "in_play", "says": "Lives go down."}) == 0
    assert main(["ai", "start", "packet", str(ws.root)]) == 0
    text = (ws.dir / "start" / "packet.txt").read_text()
    assert "FAILED ITS PROOF" in text and "already being played: Lives go down." in text
    # (the same start again: its last question has a stored answer, and that was the second time)
    assert record(ws, final(ws)) == 0
    assert main(["ai", "start", "write", str(ws.root)]) == 0
    assert ws.semantics()["_program"]["start"]["status"] == "fallback"
    assert ws.input_path.read_bytes() == before


def test_an_unanswered_last_question_leaves_the_facts(ws: Workspace) -> None:
    assert record(ws, final(ws)) == 0
    assert main(["ai", "start", "write", str(ws.root)]) == 13
    for _ in range(8):
        if record(ws, {"do": "idle"}) != 1:
            break
        s = search.Search(ws)
        if s.state["idle"]["answer"] is not None:
            break
    assert main(["ai", "start", "write", str(ws.root)]) == 0
    doc = (ws.root / "docs" / "start.md").read_text()
    assert "With no key pressed" in doc and ws.project()["format"] == "vsf"


def test_a_doubtful_picture_is_vices_or_none(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from rc64.start import screen  # noqa: PLC0415

    monkeypatch.setattr(screen, "doubt", lambda m: "the display's set-up changes on 99 lines")
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    seen = {}
    for d, shots in (("a", []), ("b", [b"vice's"])):
        monkeypatch.setattr(vice, "pictures", lambda *a, _s=shots, **k: (list(_s), ""))
        w = make(tmp_path / d, R.release())
        capsys.readouterr()
        assert main(["ai", "start", "packet", str(w.root), "--json"]) == 0
        seen[d] = json.loads(capsys.readouterr().out)
        png = w.dir / "start" / "rest-1.png"
        assert png.exists() == bool(shots) and (not shots or png.read_bytes() == shots[0])
    assert seen["a"]["view"] == [] and len(seen["b"]["view"]) == 1
    assert seen["a"]["key"] == seen["b"]["key"]


# ---- a stretch in VICE --------------------------------------------------------------------------


def test_a_disk_with_its_own_loader_goes_on_from_vices_machine(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Two boots never save quite the same machine: the pictures, the saved states and the
    replay of a stored answer hold all the same."""
    r = P.route(R.packed(R.game()[0], R.GAME))
    machine = P.start(r).at
    noise = iter((1, 2))
    booted: list[int] = []

    def boot(disk: bytes, answers: list[Any]) -> dict[str, Any]:
        booted.append(len(answers))
        machine.ram[0x02A7] = next(noise)
        machine.ram[0x9000] = 0
        return {"machine": proof.snapshot(machine, [], False, {}), "frame": 9 + machine.ram[0x02A7],
                "settle_frame": 200, "why": "the disk's own loader needs a real drive"}  # fmt: skip

    monkeypatch.setattr(vice, "_boot", boot)
    disk = image([F("BOOT", P.loader(P.OWN))])
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    a = make(tmp_path / "a", disk, "game.d64")
    assert main(["start", str(a.root)]) == 0
    assert booted == [0] and a.project()["provenance"]["start"] == "loaded"
    assert a.project()["provenance"]["entry"] == "$2000"

    states = {p.name for p in (a.dir / "start").glob("state-*")}
    assert {"state-1.json.gz", "state-0-1.json.gz"} <= states
    s = search.Search(a)
    assert booted == [0]  # (kept beside the path)
    png = (a.dir / "start" / "rest-1.png").read_bytes()
    assert hashlib.sha256(png).hexdigest() == s.route.rests[0]["picture_sha256"]

    # a second workspace, asked: its stored answer is found by the input and the answers before
    b = make(tmp_path / "b", disk, "game.d64")
    assert main(["start", str(b.root), "--ask"]) == 10
    none = {"do": "none", "why": "the program's own title", "cites": ["s1"]}
    assert record(b, none) == 0
    rec = json.loads((b.dir / "ai" / "answers.jsonl").read_text())
    from rc64.ai import answers, start_packet  # noqa: PLC0415

    monkeypatch.setenv("RC64_AI_MODE", "replay")
    store = answers.Store(b.dir / "ai" / "answers.jsonl")
    s = search.Search(b)
    assert start_packet.stored(s, store, "sha256:" + "0" * 64) == rec
    s.answers.append({"do": "wait", "why": "x", "rest": "s1"})
    assert start_packet.stored(s, store, "sha256:" + "0" * 64) is None


def test_a_program_beside_the_boot_file_is_told_and_left_out(tmp_path: Path) -> None:
    files = [F("GAME", R.packed(R.game()[0], R.GAME)), F("NOTES", R.plain("own_page"))]
    w = make(tmp_path, image(files), "two.d64")
    assert main(["start", str(w.root)]) == 0
    prov = w.project()["provenance"]
    assert prov["entry"] == "$2000" and prov["other_files"] == ["notes"]
    assert "`notes`" in (w.root / "docs" / "start.md").read_text()


def test_no_display_keeps_the_disk_as_it_was(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("rc64.trace.vice.display.missing", lambda: ["Xvfb"])
    w = make(tmp_path, image([F("BOOT", P.loader(P.OWN))]), "game.d64")
    assert main(["start", str(w.root)]) == 0
    rec = w.semantics()["_program"]["start"]
    assert rec["status"] == "fallback" and "needs_drive" in rec["why"]


# ---- the session and the pipeline ---------------------------------------------------------------


def _args(**kw: Any) -> argparse.Namespace:
    base = {
        "claude": "claude",
        "settings": None,
        "repo": ".",
        "run": "r1",
        "wait": False,
        "poll": 1,
    }
    return argparse.Namespace(**{"poll": 1, **base, **kw})


def test_the_session_runs_the_skill_and_is_logged(ws: Workspace) -> None:
    seen: list[list[str]] = []

    def runner(cmd: list[str], **kw: Any) -> Any:
        seen.append(cmd)
        assert kw["env"]["RC64_AI_RUN"] == "r1"
        out = {"type": "result", "is_error": False, "result": "ok", "session_id": "x"}
        return SimpleNamespace(returncode=0, stdout=json.dumps(out), stderr="")

    assert cli_start.session(ws, _args(), "r1", runner) is None
    assert any(f"/re-start {ws.root}" in part for part in seen[0])
    row = json.loads(calls.log_path(ws.root).read_text().splitlines()[-1])
    assert row["task"] == cli_start.TASK and row["run"] == "r1"


def test_sessions_that_name_no_start_fall_back(
    ws: Workspace, monkeypatch: pytest.MonkeyPatch
) -> None:
    n: list[int] = []

    def failing(*_a: Any) -> str:
        n.append(1)
        return "error"

    monkeypatch.setattr(cli_start, "session", failing)
    assert cli_start._sessions(ws, _args()) == 0
    assert len(n) == cli_start.SESSIONS
    assert ws.semantics()["_program"]["start"]["status"] == "fallback"
    monkeypatch.setattr(cli_start, "session", lambda *a: {"message": "limit"})
    assert cli_start._sessions(ws, _args()) == cli_start.LIMIT_EXIT


def test_the_stage_and_the_tier_kind() -> None:
    from rc64.cli import build_parser  # noqa: PLC0415

    f = HERE.parents[1] / ".claude" / "skills" / "re-start" / "stage.json"
    stage = json.loads(f.read_text())
    fill = {"{ws}": "ws", "{run}": "r", "{repo}": "."}
    for step in stage["run"]["rc64"]:
        build_parser().parse_args([fill.get(a, a) for a in step["argv"]])
    cfg = plan.load_tiers(None)
    assert cfg.agent("start") == "start-finder"
    total, _why = plan.score(cfg, "start", {"base": 1, "rests": 1, "handovers": 1})
    again, _why = plan.score(
        cfg, "start", {"base": 1, "rests": 1, "handovers": 1, "failed_proof": 1}
    )
    assert again > total
