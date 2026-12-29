"""The deep rewrite: one packet for the whole program, its answers file by file as
a second overlay, the guards on what is known, the window and the change list. On `digest_game`
after a written final rewrite; no model is called."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from test_architect import _a
from test_rewrite import _edit, ran  # noqa: F401  (the fixture)
from test_rewrite_tables import joining

from conftest import needs_kickass
from programs import Ran
from rc64 import cli, cli_rewrite
from rc64.ai import answers, deep, deep_packet, plan, rewrite_packet, rewrite_write, tiers
from rc64.facts import Facts
from rc64.semantics import rewritten, tables
from rc64.semantics.lock import write as write_semantics
from rc64.store.workspace import Workspace

TABLE = "data__state_fn_list"


@pytest.fixture
def done(ran: tuple[Ran, Workspace], monkeypatch: pytest.MonkeyPatch) -> tuple[Ran, Workspace]:  # noqa: F811
    """`game_flow` written by the final rewrite, two of its objects joined into one table."""
    r, ws = ran
    monkeypatch.setenv("RC64_AI_ANSWERS", str(ws.root / "store.jsonl"))
    rewrite_write.write(cli_rewrite.scene(ws), "game_flow", joining(r), "sha256:" + "c" * 64,
                        answers.Store(ws.root / "store.jsonl"))  # fmt: skip
    assert cli.main(["analyze", str(ws.root)]) == 0
    return r, ws


def _table(ws: Workspace) -> str:
    return tables.key(tables.of(ws.semantics())[0])


def _answer(ctx: str, *edits: Any, **more: Any) -> dict[str, Any]:
    return {"context": ctx, "edits": list(edits), "uses": [], "moves": [], "file_header": None,
            "keep": [], "settled": [], **more}  # fmt: skip


def no_questions(ws: Workspace) -> None:
    """As if every question of the program had been answered."""
    sem = ws.semantics()
    sem["_program"]["answers"] = {"complete": True, "questions": {}, "contexts": {}}
    write_semantics(ws, sem)


def better(r: Ran, ws: Workspace) -> dict[str, Any]:
    step, t = f"r:{_a(r, 'step')}", _table(ws)
    line = f"ins:{_a(r, 'step')}"
    return _answer("game_flow",
                   _edit(step, "label", "run_current_state", line),
                   _edit(step, "purpose", "Jumps to the routine of the state.", line),
                   _edit(t, "label", "data__state_routine_list", line),
                   _edit(t, "header", "The routine of each state.", line))  # fmt: skip


def codes(ws: Workspace, a: Any, ctx: str = "game_flow") -> set[str]:
    return {f.code for f in deep.check(a, deep.scene(ws), ctx, prove=False)}


@needs_kickass
def test_it_needs_the_final_rewrite(ran: tuple[Ran, Workspace],  # noqa: F811
                                    capsys: pytest.CaptureFixture[str]) -> None:  # fmt: skip
    _r, ws = ran
    with pytest.raises(deep.NotReady):
        deep.scene(ws)
    capsys.readouterr()
    assert cli.main(["ai", "deep", "packet", str(ws.root), "--json"]) == 2
    assert json.loads(capsys.readouterr().out)["answer"] == "not_ready"


@needs_kickass
def test_the_packet_holds_every_file(done: tuple[Ran, Workspace]) -> None:
    r, ws = done
    s = deep.scene(ws)
    text = deep_packet.build(s)
    assert text == deep_packet.build(deep.scene(ws)) and str(ws.root) not in text
    for ctx in s.contexts:
        assert f"# file `{ctx}`" in text
    for want in (f"{TABLE}:", "## registers", "## findings", "## open questions", "idx__state",
                 f"r:{_a(r, 'step')} step_state: needs"):  # fmt: skip
        assert want in text, want


@needs_kickass
def test_a_second_overlay_moves_nothing_below_it(done: tuple[Ran, Workspace]) -> None:
    r, ws = done

    def below() -> list[str]:
        s = cli_rewrite.scene(ws)
        own = deep_packet.build(deep.scene(ws))
        return [own, *(rewrite_packet.build(s, c) for c in s.contexts)]

    def plain(sem: dict[str, Any]) -> dict[str, Any]:  # (which facts a record was written for)
        return {k: {f: v for f, v in x.items() if f != "written_for"}
                if isinstance(x, dict) else x for k, x in sem.items()}  # fmt: skip

    before, was = below(), ws.semantics()
    a = better(r, ws)
    s = deep.scene(ws)
    assert [f.text() for f in deep.check(a, s, "game_flow")] == []
    deep.write(s, "game_flow", a, "sha256:" + "d" * 64, answers.Store(ws.root / "store.jsonl"))
    sem = ws.semantics()
    step = f"r:{_a(r, 'step')}"
    assert sem[step]["label"] == "run_current_state"
    assert tables.of(sem)[0]["label"] == "data__state_routine_list"
    assert below() == before
    assert plain(rewritten.below(sem, "deep")) == plain(was)
    assert plain(rewritten.base(sem)) == plain(rewritten.base(was))
    # the source has both new names and its bytes
    for cmd in ("analyze", "build", "verify"):
        assert cli.main([cmd, str(ws.root)]) == 0, cmd
    src = "\n".join(p.read_text() for p in (ws.root / "src").glob("*.asm"))
    assert "run_current_state" in src and "data__state_routine_list:" in src
    assert TABLE not in src and "step_state" not in src
    assert below() == before
    # the owner's list
    said = "\n".join(deep.changes(ws))
    assert f"{step} step_state -> run_current_state: The code says so." in said
    assert f"{TABLE} -> data__state_routine_list" in said
    assert "Jumps to the routine of the state." in said
    # the final rewrite written again: this layer stood on it
    rewrite_write.write(cli_rewrite.scene(ws), "game_flow", joining(r), "sha256:" + "e" * 64,
                        answers.Store(ws.root / "store.jsonl"))  # fmt: skip
    assert "deep" not in ws.semantics()["_program"]
    assert ws.semantics()[step]["label"] == "step_state"


@needs_kickass
def test_what_is_known_goes_only_with_a_line(done: tuple[Ran, Workspace]) -> None:
    r, ws = done
    state, step, at = f"d:{_a(r, 'state')}", f"r:{_a(r, 'step')}", _a(r, "step")
    sem = ws.semantics()
    sem["_program"]["pokes"] = {"pokes": [
        {"id": "p1", "variable": _a(r, "state"), "effect": "Stays in one state.", "bytes": [],
         "test": {"verdict": "confirmed"}}]}  # fmt: skip
    sem[step].update(comments={at: "The state's number."}, header="Runs it. ??? Why twice.",
                     ai={"key": "sha256:s"})  # fmt: skip
    write_semantics(ws, sem)
    log = ws.dir / "ai" / "findings.jsonl"
    log.parent.mkdir(parents=True, exist_ok=True)
    log.write_text(
        json.dumps(
            {
                "kind": "oddity",
                "subject": step,
                "key": "sha256:s",
                "text": "The state is read twice.",
                "cites": [f"ins:{at}"],
            }
        )
        + "\n"
    )
    line = f"ins:{at}"
    for code, field, value, k, where in (
        ("confirmed_lost", "label", "idx__phase", state, None),
        ("finding_lost", "comment", None, step, at),
        ("dropped", "header", "Runs it.", step, None),
    ):
        weak = _answer("game_flow", _edit(k, field, value, "overview", where))
        assert code in codes(ws, weak), code
        sure = _answer("game_flow", _edit(k, field, value, line, where))
        assert code not in codes(ws, sure), code
    t = _table(ws)
    assert "table_field" in codes(ws, _answer("game_flow", _edit(t, "elements", "{}", line)))
    assert "outside" in codes(ws, _answer("game_flow", _edit("d:$2000", "label", "x__y", line)))
    assert "wrong_subject" in codes(ws, _answer("display"))
    style = _answer("game_flow", _edit(step, "comment", "Reads $0867.", line, at))
    assert "raw_address" in codes(ws, style)
    # the whole program is read for the house style before a write, only what is new counts
    s = deep.scene(ws)
    was = s.facts.semantics
    assert deep._style(s, s.facts) == []
    worse = {**was, step: {**was[step], "purpose": "Reads $0867."}}
    assert [f.code for f in deep._style(s, s.facts.with_semantics(worse))] == ["style"]


@needs_kickass
def test_a_file_at_a_time_then_from_the_store(
    done: tuple[Ran, Workspace],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    r, ws = done
    root = str(ws.root)
    f = tmp_path / "a.json"

    def packet(*more: str) -> tuple[int, dict[str, Any]]:
        capsys.readouterr()
        code = cli.main(["ai", "deep", "packet", root, "--json", *more])
        return code, json.loads(capsys.readouterr().out)

    files = list(deep.scene(ws).contexts)
    code, info = packet()
    assert (code, info["answer"]) == (0, "questions_open") and "/re-answer" in info["why"]
    f.write_text(json.dumps(better(r, ws)))
    assert cli.main(["ai", "deep", "record", "game_flow", str(f), root]) == 2
    no_questions(ws)
    code, info = packet("--tier", "opus-5.6:high")
    assert (code, info["answer"], info["left"]) == (0, "ask", files)
    assert info["model"] == "claude-opus-5-6" and info["effort"] == "high"
    for ctx in files:
        a = better(r, ws) if ctx == "game_flow" else _answer(ctx)
        f.write_text(json.dumps(a))
        assert cli.main(["ai", "deep", "record", ctx, str(f), root]) == 0
        states = packet()[1]["files"]
        assert states[ctx] == "written"
    assert packet()[1]["answer"] == "written"
    # stored: the same program without the layer is written with no call
    sem = ws.semantics()
    write_semantics(ws, rewritten.below(sem, "deep"))
    monkeypatch.setenv("RC64_AI_MODE", "replay")
    assert packet()[1]["answer"] == "hit"
    assert cli.main(["ai", "deep", "write", "-w", root]) == 0
    assert packet()[1]["answer"] == "written"
    assert cli.main(["ai", "deep", "changes", root, "--out", str(tmp_path / "c.md")]) == 0
    # the program moved below it: the answers stand until they are asked for again
    sem = ws.semantics()
    for c in sem["_program"]["deep"]["contexts"].values():
        c["key"] = "sha256:" + "0" * 64
    write_semantics(ws, sem)
    (ws.root / "store.jsonl").unlink()
    assert packet()[1]["answer"] == "moved"
    assert packet("--again")[0] == 11  # (a question, and replay mode asks none)


@needs_kickass
def test_a_program_that_does_not_fit_is_refused(
    done: tuple[Ran, Workspace],
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _r, ws = done
    raw = json.loads(tiers.DEFAULT.read_text())
    for m in raw["models"].values():
        m["window"] = 20_000
    small = tmp_path / "tiers.json"
    small.write_text(json.dumps(raw))
    no_questions(ws)
    capsys.readouterr()
    assert cli.main(["ai", "deep", "packet", str(ws.root), "--json", "--tiers", str(small)]) == 0
    got = json.loads(capsys.readouterr().out)
    assert got["answer"] == "too_large" and "20,000" in got["why"] and got["packet_parts"] == []
    assert not (ws.dir / "ai" / "deep" / "packet.txt").exists()


def test_the_setting_of_a_pass(tmp_path: Path) -> None:
    cfg = plan.load_tiers()
    assert cfg.pick("deep").model_id == "claude-opus-5-6" and cfg.pick("deep").effort == "high"
    assert cfg.pick("deep", "hard").model_id == "claude-opus-5-6"
    assert cfg.window(cfg.pick("deep")) == 1_000_000
    assert "deep" not in cfg.by_name  # (nothing escalates to it)
    for bad in ("nobody", "opus-5.6", "opus-5.6:loud"):
        with pytest.raises(tiers.TierError):
            cfg.pick("deep", bad)
    raw = json.loads(tiers.DEFAULT.read_text())
    raw["passes"]["deep"]["model"] = "none"
    (tmp_path / "t.json").write_text(json.dumps(raw))
    with pytest.raises(tiers.TierError):
        tiers.load(tmp_path / "t.json")


@needs_kickass
def test_nothing_changes_without_it(done: tuple[Ran, Workspace]) -> None:
    _r, ws = done
    sem = ws.semantics()
    assert rewritten.below(sem, "deep") is sem
    assert set(tables.contexts(sem)) == {"game_flow"}
    assert Facts.load(ws).semantics == sem
