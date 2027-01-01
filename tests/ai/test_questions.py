"""The open questions of a program and their answers (answer-questions): collected once with all
their
places, closed for free, answered with a proof or as a best guess, written as a layer that moves no
earlier packet. On `digest_game` after a written final rewrite; no model, no emulator."""

from __future__ import annotations

import copy
import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from test_architect import _a
from test_deep import _answer as deep_answer
from test_deep import done  # noqa: F401  (the fixture)
from test_rewrite import _edit, ran  # noqa: F401  (the fixture `done` stands on)

from conftest import needs_kickass
from programs import Ran
from rc64 import cli, cli_rewrite
from rc64.ai import (
    answers,
    deep,
    deep_again,
    look,
    question_check,
    question_write,
    questions,
    rewrite_packet,
)
from rc64.ai.questions import Item, Place
from rc64.ai.tiers import append_jsonl
from rc64.semantics import layers, rewritten, tables
from rc64.semantics.lock import write as write_semantics
from rc64.store.workspace import Workspace

LOOK = "look:0123456789"


def _ask(ws: Workspace, subject: str, text: str) -> None:
    append_jsonl(ws.dir / "ai" / "unknowns.jsonl", {
        "kind": "routine_question", "subject": subject, "question": text, "cites": [subject],
        "key": "sha256:q"})  # fmt: skip


@pytest.fixture
def open_(done: tuple[Ran, Workspace]) -> tuple[Ran, Workspace]:  # noqa: F811
    """Questions at two routines and the overview, a hedge in a header, a look that was made."""
    r, ws = done
    step, other = f"r:{_a(r, 'step')}", f"r:{_a(r, 'main')}"
    _ask(ws, step, "Which creature does sprite 3 show here?")
    _ask(ws, other, "Which creature does sprite 3 show?")
    sem = ws.semantics()
    for k in (step, other):
        sem.setdefault(k, {"label": "main_loop_start"})
        sem[k]["ai"] = {**(sem[k].get("ai") or {}), "key": "sha256:q"}
    sem[step]["header"] = "Runs the state. It is probably called twice."
    prog = sem["_program"]
    prog["overview"] = {
        "version": 1, "status": "draft", "prompt_version": "overview/1", "history": [],
        "identification": {"title": "Digest", "author": "Nobody", "publisher": "None", "year": 1984,
                           "status": "identified", "alternatives": []},
        "terms": [{"term": "State", "definition": "What the program does now", "not": [],
                   "cites": [step]}],
        "sketch": {"summary": "It might be a game.", "phases": [], "irq_map": [], "subsystems": [],
                   "open_questions": [{"question": "Is there a title screen at all?",
                                       "cites": [step]}]}}  # fmt: skip
    write_semantics(ws, sem)
    assert cli.main(["analyze", str(ws.root)]) == 0
    store = answers.Store(ws.root / "store.jsonl")
    got = {"id": LOOK, "program": ws.project()["sha256"], "backend": "vice", "looks": []}
    store.put(answers.make("look", LOOK, "{}", got, model="tool"), "{}")
    return r, ws


def _items(ws: Workspace) -> tuple[Any, list[Item], dict[str, Any]]:
    s = question_write.scene(ws)
    items = questions.collect(s)
    return s, items, questions.closed(s, items)


def _one(items: list[Item], text: str) -> Item:
    return next(i for i in items if text in i.text)


def _file(r: Ran, ws: Workspace) -> dict[str, Any]:
    """One answer for each question left, the listed ones with what they change."""
    _s, items, closed = _items(ws)
    step, line = f"r:{_a(r, 'step')}", f"ins:{_a(r, 'step')}"
    proof = [{"kind": "code", "cites": [line], "shows": "It stands there."}]
    run = [{"kind": "run", "look": LOOK, "shows": "the snake"}]
    sprite, hedge = _one(items, "sprite 3"), _one(items, "probably")
    page, title = _one(items, "might be a game"), _one(items, "title screen")
    rows: list[dict[str, Any]] = [
        {"questions": [sprite.id], "end": "settled", "answer": "Sprite 3 shows the snake.",
         "proof": [*proof, *run]},
        {"questions": [hedge.id], "end": "settled", "answer": "It is called once a frame.",
         "proof": proof, "edits": [{"subject": step, "field": "header",
                                    "value": "Runs the state, once a frame."}]},
        {"questions": [page.id, title.id], "end": "best_guess", "no_look": "it has no screen",
         "answer": "It is most likely a test program.", "why": "it draws nothing",
         "tried": [{"how": "code", "what": "all of it"}],
         "texts": [{"at": "overview:sketch.summary", "value": "Most likely a test program."}],
         "terms": [{"term": "State", "definition": "Which routine runs next"}]},
    ]  # fmt: skip
    ids = {q for a in rows for q in a["questions"]}
    left = [i for i in items if i.id not in ids and i.id not in closed]
    names = iter(("data__unused_first", "data__unused_second", "data__unused_third"))
    for i in left:
        rows.append(
            {
                "edits": [
                    {"subject": p.subject, "field": "label", "value": next(names)}
                    for p in i.places
                    if p.at == "name"
                ],
                "questions": [i.id],
                "end": "best_guess",
                "answer": "It is most likely unused.",
                "why": "nothing reads it",
                "tried": [{"how": "code", "what": "its readers"}],
                "no_look": "nothing to see",
                "stands": [
                    {"place": p.id, "why": "it is right"} for p in i.places if p.kind != "question"
                ],
            }
        )
    return {"answers": rows}


def _codes(ws: Workspace, a: dict[str, Any]) -> set[str]:
    s, items, closed = _items(ws)
    rows, bad = question_check.answers_of({"answers": [a]})
    store = answers.Store(ws.root / "store.jsonl")
    todo = [i for i in items if i.id not in closed]
    return {f.code for f in bad or question_check.check(
        s, todo, rows, [], store, lambda at: question_write.known_at(s, at))}  # fmt: skip


# ---- collecting ---------------------------------------------------------------------------------


def test_one_question_is_one_only_with_the_same_numbers() -> None:
    w = questions.words
    assert questions.same(w("Which creature does sprite 3 show?"),
                          w("Which creature does sprite 3 show here?"))  # fmt: skip
    assert not questions.same(w("Which creature does sprite 3 show?"),
                              w("Which creature does sprite 4 show?"))  # fmt: skip
    assert not questions.same(w("Is the second table read by anything?"),
                              w("Is the second table never read by anything?"))  # fmt: skip


@pytest.mark.parametrize(("text", "n"), [
    ("It is probably a leftover. It ends here.", 1), ("??? Why twice.", 1),
    ("It is most likely a leftover.", 0), ("The snake moves left.", 0),
])  # fmt: skip
def test_a_sentence_that_leaves_something_open(text: str, n: int) -> None:
    assert len(questions.hedged(text)) == n


@needs_kickass
def test_each_question_once_with_its_places(open_: tuple[Ran, Workspace]) -> None:
    r, ws = open_
    _s, items, _closed = _items(ws)
    it = _one(items, "sprite 3")
    assert {p.subject for p in it.places} == {f"r:{_a(r, 'step')}", f"r:{_a(r, 'main')}"}
    assert it.asked and it.on_code and question_check.seen(it)
    h = _one(items, "probably")
    assert not h.asked and h.places[0].at == "header"
    assert _one(items, "might be a game").places[0].at == "overview:sketch.summary"
    assert [i.id for i in items] == [i.id for i in _items(ws)[1]]


# ---- the checks ---------------------------------------------------------------------------------


@needs_kickass
def test_no_question_ends_open(open_: tuple[Ran, Workspace]) -> None:
    r, ws = open_
    sprite, hedge, page, _t = (copy.deepcopy(a) for a in [*_file(r, ws)["answers"][:3], {}])
    assert _codes(ws, sprite) == set()
    assert "look_first" in _codes(ws, {**sprite, "proof": sprite["proof"][:1]})
    assert "no_proof" in _codes(ws, {**sprite, "proof": []})
    assert "unknown_look" in _codes(ws, {**sprite, "proof": [
        {"kind": "run", "look": "look:ffffffffff", "shows": "x"}]})  # fmt: skip
    web = {"kind": "source", "url": "https://example.org/snake", "shows": "a snake"}
    assert "source_only" in _codes(ws, {**sprite, "proof": [web], "no_look": "no"})
    assert "still_open" in _codes(ws, {**sprite, "answer": "It may be the snake."})
    assert "schema" in _codes(ws, {**sprite, "end": "unknown"})
    assert "query_word" in _codes(ws, {**sprite, "queries": ["Digest c64 step_state"]})
    assert "query_word" not in _codes(ws, {**sprite, "queries": ["Digest c64 1984"]})
    guess = {**sprite, "end": "best_guess", "proof": []}
    assert {"no_why", "not_worded", "not_tried"} <= _codes(ws, guess)
    # a place stays as it was, or gets a new doubt
    assert "left_open" in _codes(ws, {**hedge, "edits": []})
    assert "new_doubt" in _codes(ws, {**hedge, "edits": [
        {**hedge["edits"][0], "value": "Runs the state, perhaps."}]})  # fmt: skip
    assert "left_open" in _codes(ws, {**page, "texts": []})
    assert "unknown_place" in _codes(ws, {**page, "texts": [
        *page["texts"], {"at": "overview:nowhere", "value": "x"}]})  # fmt: skip


def test_a_place_is_changed_by_one_answer() -> None:
    a = question_check.whole(
        {
            "questions": ["question:1"],
            "end": "settled",
            "answer": "x",
            "edits": [{"subject": "r:$0801", "field": "header", "value": "x"}],
        }
    )
    b = {**a, "questions": ["question:2"]}
    assert [f.code for f in question_check._once([a, b])] == ["twice"]
    assert question_check._once([a]) == []


# ---- the layer ----------------------------------------------------------------------------------


def _plain(sem: dict[str, Any]) -> dict[str, Any]:
    return {k: {f: v for f, v in x.items() if f != "written_for"} if isinstance(x, dict) else x
            for k, x in sem.items()}  # fmt: skip


@needs_kickass
def test_recorded_and_from_the_store(open_: tuple[Ran, Workspace], tmp_path: Path,
                                     monkeypatch: pytest.MonkeyPatch,
                                     capsys: pytest.CaptureFixture[str]) -> None:  # fmt: skip
    r, ws = open_
    root, step = str(ws.root), f"r:{_a(r, 'step')}"

    def below() -> list[str]:
        s = cli_rewrite.scene(ws)
        return [rewrite_packet.build(s, c) for c in s.contexts]

    def packet(*more: str) -> tuple[int, dict[str, Any]]:
        capsys.readouterr()
        code = cli.main(["ai", "questions", "packet", root, "--json", *more])
        return code, json.loads(capsys.readouterr().out)

    was, before = ws.semantics(), below()
    code, info = packet()
    assert (code, info["answer"]) == (0, "ask") and info["left"] == info["questions"] - info[
        "closed"
    ]
    rows = _file(r, ws)["answers"]
    f = tmp_path / "a.json"
    # a session cut off after its first file: the rest is asked
    f.write_text(json.dumps({"answers": rows[:2]}))
    assert cli.main(["ai", "questions", "record", str(f), root]) == 0, capsys.readouterr().out
    assert packet()[1]["left"] == info["left"] - 2
    assert ws.semantics()[step]["header"] == "Runs the state, once a frame."
    f.write_text(json.dumps({"answers": rows[2:]}))
    assert cli.main(["ai", "questions", "record", str(f), root]) == 0, capsys.readouterr().out
    assert packet()[1]["answer"] == "written"
    sem = ws.semantics()
    ov = sem["_program"]["overview"]
    assert ov["sketch"]["summary"] == "Most likely a test program."
    assert ov["sketch"]["open_questions"] == [] and ov["answered"]
    assert "Which routine runs next" in (ws.root / "TERMINOLOGY.md").read_text() \
        or not (ws.root / "TERMINOLOGY.md").is_file()  # fmt: skip
    # nothing below moved
    assert below() == before
    assert _plain(rewritten.below(sem, "answers")) == _plain(was)
    assert _plain(rewritten.base(sem)) == _plain(rewritten.base(was))
    # the deep rewrite may start, and reads the answers
    assert deep_again.still_open(ws) == 0
    text = deep_again.packet(deep.scene(ws))[0]
    assert "Sprite 3 shows the snake." in text and "## open questions" not in text
    # a later answer that leaves a question is refused
    assert questions.refuse_open(sem, ["Why?"], "open") and not questions.refuse_open(sem, [], "x")
    # the same program without the layer: from the store, with no call
    write_semantics(ws, rewritten.below(sem, "answers"))
    question_write.restore_terms(ws)
    monkeypatch.setenv("RC64_AI_MODE", "replay")
    assert packet()[1]["answer"] == "hit"
    assert cli.main(["ai", "questions", "write", root]) == 0
    assert packet()[1]["answer"] == "written"
    now = ws.semantics()
    assert now[step]["header"] == sem[step]["header"]
    assert now["_program"]["answers"]["questions"].keys() == \
        sem["_program"]["answers"]["questions"].keys()  # fmt: skip
    for cmd in ("analyze", "build", "verify"):
        assert cli.main([cmd, root]) == 0, cmd
    assert cli.main(["ai", "questions", "show", root]) == 0
    assert "Sprite 3 shows the snake." in capsys.readouterr().out


@needs_kickass
def test_over_a_deep_rewrite_only_what_changed_is_read_again(
    open_: tuple[Ran, Workspace], tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    r, ws = open_
    store = answers.Store(ws.root / "store.jsonl")
    step, line = f"r:{_a(r, 'step')}", f"ins:{_a(r, 'step')}"
    s = deep.scene(ws)
    files = list(s.contexts)
    for c in files:
        deep.write(
            s,
            c,
            deep_answer(
                c, *([_edit(step, "purpose", "Runs one state.", line)] if c == "game_flow" else [])
            ),
            "sha256:d",
            store,
        )
        s = deep.scene(ws)
    was = ws.semantics()
    f = tmp_path / "a.json"
    f.write_text(json.dumps(_file(r, ws)))
    assert cli.main(["ai", "questions", "record", str(f), str(ws.root)]) == 0
    sem = ws.semantics()
    assert layers.order(sem) == layers.OVER_DEEP and sem[step]["purpose"] == "Runs one state."
    assert _plain(rewritten.below(sem, "answers")) == _plain(was)
    s = deep.scene(ws)
    assert s.layer == "again" and deep_again.contexts(s) == ["game_flow"]
    text = deep_again.build(s)
    assert "Runs the state, once a frame." in text and "Sprite 3 shows the snake." in text
    capsys.readouterr()
    assert cli.main(["ai", "deep", "packet", str(ws.root), "--json"]) == 0
    got = json.loads(capsys.readouterr().out)
    assert (got["answer"], got["left"]) == ("ask", ["game_flow"])
    a = deep_answer("game_flow", _edit(step, "purpose", "Runs the state's routine.", line))
    f.write_text(json.dumps(a))
    assert cli.main(["ai", "deep", "record", "game_flow", str(f), str(ws.root)]) == 0
    now = ws.semantics()
    assert now[step]["purpose"] == "Runs the state's routine."
    assert _plain(rewritten.below(now, "again")) == _plain(sem)
    assert _plain(rewritten.base(now)) == _plain(rewritten.base(was))
    assert set(tables.contexts(now)) == set(tables.contexts(sem))


def test_what_does_not_fit_one_session_is_the_next_ones() -> None:
    from rc64.ai import question_packet as qp  # noqa: PLC0415

    text = "x" * 1_000_000
    window = qp.needs(text, 300)
    assert qp.share(text, 200, window) == 200 and qp.share(text, 516, window) == 258
    assert qp.needs(text, qp.share(text, 516, window)) <= window
    assert qp.share(text, 516, qp.needs(text, 0) - 1) == 0


def test_a_program_with_nothing_open_says_so() -> None:
    sem: dict[str, Any] = {"_program": {"answers": {"complete": True, "questions": {}}}}
    assert questions.written(sem) and questions.answer_lines(sem) == []
    it = Item("question:1", "Why?", [Place("question:1", "question", "r:$0801", "", "Why?")])
    assert it.on_code and look.PROOF == "vice"


def test_a_chips_register_needs_no_name_of_ours() -> None:
    labels = {
        "label:$0000": SimpleNamespace(data={"name": "D6510", "tier": "kb"}),
        "label:$1000": SimpleNamespace(data={"name": "lbl_1000", "tier": "auto"}),
    }
    s: Any = SimpleNamespace(records={}, facts=SimpleNamespace(by_id=lambda: labels))
    ends = [questions._closes(s, Place("q", "question", k, "name", "Which name?", []), {}, {}, {})
            for k in ("u:$0000", "c:$1000")]  # fmt: skip
    assert ends[0] is not None and "D6510" in ends[0]["answer"] and ends[1] is None
