"""The doc-writer: claim tests' verdicts and "can it fail" refusal, the findings
view, the doc answer's checks, rc64's evidence labels, the fix round, the written and the
deterministic docs, and the triage of a moved doc answer, on the test program `lives_game`.
Answers and step results are synthetic: no model is called and VICE never starts here."""

from __future__ import annotations

import copy
import json
import re
import shutil
from pathlib import Path
from typing import Any

import pytest

from conftest import needs_kickass
from programs import Ran, run
from rc64.ai import (
    answers,
    claim_tests,
    docs,
    docs_code,
    docs_packet,
    docs_static,
    docs_write,
    findings,
    habits,
    poke_tests,
    pokes,
    program_triage,
    triage,
    var_write,
)
from rc64.ai.routine_write import findings_path
from rc64.cli import main
from rc64.facts import Facts
from rc64.store.workspace import Workspace

KEY = "sha256:" + "7" * 64
OLD = "sha256:" + "6" * 64
MOVED = "sha256:" + "8" * 64
pytestmark = needs_kickass
SCRIPTS = {"idle": {"events": [], "frames": 500, "source": "idle"}}


# ---- claim tests (no workspace) ---------------------------------------------------------------


def _step(timeline: list[dict[str, Any]] | None = None, ran: list[tuple[str, str]] | None = None,
          stop: dict[str, str] | None = None) -> poke_tests.Run:  # fmt: skip
    v = {"timeline": timeline or [], "executed": [{"start": s, "end": e} for s, e in ran or []],
         "stop": stop or {"reason": "frames"}, "frames": 100}  # fmt: skip
    return poke_tests.Run("s", {"variants": [v]}, b"p", "live")


def _t(expect: dict[str, Any], overrides: list[dict[str, str]] | None = None) -> dict[str, Any]:
    return {"script": "idle", "frames": 100, "watch": [], "expect": expect,
            "overrides": overrides or []}  # fmt: skip


def test_claim_verdicts() -> None:
    v = claim_tests.verdict
    w = {"kind": "write", "cell": "$07F8-$07FF", "sites": ["$0B03"]}
    hit = [
        {
            "watch": "c07F8_07FF",
            "value": "$01",
            "frames": [
                {"frame": 3, "old": "$00", "new": "$01", "pc": "$0C00", "pcs": ["$0B03", "$0C00"]}
            ],
        }
    ]
    assert v(_t(w), _step(hit))[0] == "confirmed"  # (an earlier writer of the frame counts)
    assert v(_t(w), _step([{"watch": "c07F8_07FF", "value": "$00", "frames": []}]))[0] == (
        "refuted"
    )
    at = {"kind": "at", "cell": "$C010", "value": "$00", "addr": "$1234"}
    there = [{"watch": "cC010", "value": "$00", "frames": []}]
    assert v(_t(at), _step(there, stop={"reason": "pc $1234"}))[0] == "confirmed"
    assert v(_t(at), _step([{"watch": "cC010", "value": "$05", "frames": []}],
                           stop={"reason": "pc $1234"}))[0] == "refuted"  # fmt: skip
    got = v(_t(at), _step(there))
    assert got[0] == "unconfirmed" and claim_tests.NOT_EXERCISED in got[1]
    jam = {"kind": "jam"}
    assert v(_t(jam), _step(stop={"reason": "jam", "detail": "at $2000"}))[0] == "confirmed"
    assert v(_t(jam), _step())[0] == "refuted"
    reach = {"kind": "reach", "addr": "$1000"}
    assert v(_t(reach), _step(ran=[("$1000", "$1010")]))[0] == "confirmed"
    assert v(_t({"kind": "avoid", "addr": "$1000"}), _step(ran=[("$1000", "$1010")]))[0] == (
        "refuted"
    )
    forced = v(_t(reach, [{"addr": "$C000", "value": "$01"}]), _step(ran=[("$1000", "$1010")]))
    assert forced[0] == "confirmed" and "forced" in forced[1]
    broken = poke_tests.Run("s", {}, None, "live", "no display")
    assert v(_t(reach), broken)[0] == "unconfirmed"


def test_claim_test_can_fail() -> None:
    names = {"idle"}
    poke = [{"addr": "$C010", "value": "$05"}]
    own = _t({"kind": "value", "cell": "$C010", "value": "$05"}, poke)
    assert any("cannot fail" in p for p in claim_tests.problems(own, names))
    patched = _t({"kind": "reach", "addr": "$1000"}, [{"addr": "$1000", "value": "$EA"}])
    assert any("cannot fail" in p for p in claim_tests.problems(patched, names))
    assert claim_tests.problems(_t({"kind": "reach", "addr": "$1000"}), names) == []
    assert claim_tests.problems({**_t({"kind": "jam"}), "script": "nope"}, names)
    assert claim_tests.problems(_t({"kind": "write", "cell": "$0400"}), names)  # (no sites)


def test_claim_request_and_poke_keys() -> None:
    # a poke's session name and key series are what they were before the shared runner
    req = {"a": 1}
    assert poke_tests.session_name("baseline:joystick:500", req).startswith(
        "poke-baseline-joystick-500-"
    )
    assert poke_tests.session_name("poke:lives_nine", req).startswith("poke-lives_nine-")
    assert poke_tests.req_key(req) != poke_tests.req_key(req, claim_tests.TASK,
                                                        claim_tests.PROMPT_VERSION)  # fmt: skip


# ---- on a workspace ---------------------------------------------------------------------------


def _ran() -> Ran:
    r = run("lives_game")
    assert r.gate == "PASS"
    return r


def _ws(r: Ran, tmp: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Workspace, str]:
    dest = tmp / "numbatprog"
    shutil.copytree(r.ws.root, dest)
    ws = Workspace(dest)
    lives = f"${r.sym('lives'):04X}"
    ans = {"cells": [{"cell": lives, "label": "cnt__lives", "purpose": "Lives left.",
                      "game_variable": {"role": "lives", "text": "0 ends the game."},
                      "cites": [f"cell_profile:{lives}"]}],
           "open_questions": [], "findings": []}  # fmt: skip
    var_write.write(ws, ans, KEY, Facts.load(ws), f"cell:{lives}")
    monkeypatch.setattr(pokes, "scripts", lambda _ws: SCRIPTS)
    return ws, lives


def _log(ws: Workspace, rows: list[dict[str, Any]]) -> None:
    p = findings_path(ws.root)
    p.parent.mkdir(parents=True, exist_ok=True)
    with p.open("a", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r) + "\n")


def _ins(ws: Workspace) -> str:
    return next(r.id for r in Facts.load(ws).of("ins") if r.authority == "derived")


def test_findings_view(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    r = _ran()
    ws, lives = _ws(r, tmp_path, monkeypatch)
    group = f"cell:{lives}"
    tool = next(x.data.get("tool_name") or x.data["name"] for x in Facts.load(ws).of("label")
                if x.data.get("addr") == lives)  # fmt: skip
    _log(ws, [
        {"kind": "bug", "subject": group, "key": OLD, "text": "an old bug", "cites": []},
        {"kind": "oddity", "subject": group, "key": KEY, "text": f"{tool} drops by one",
         "cites": []},
        {"kind": "callee_draft", "subject": group, "key": KEY, "text": "x", "cites": []},
    ])  # fmt: skip
    assert main(["analyze", str(ws.root)]) == 0  # (the variable's name into the facts)
    rows = [x for x in findings.current(ws.root, Facts.load(ws)) if x["kind"] != "game_variable"]
    assert [x["kind"] for x in rows] == ["oddity"]  # (the superseded bug and the request go)
    assert rows[0]["text"] == "cnt__lives drops by one"  # (today's name)
    raw = findings.current(ws.root, Facts.load(ws), today=False)
    assert any(x["text"].startswith(tool) for x in raw)


def _answer(ins: str, lives: str) -> dict[str, Any]:
    return {"sections": [{"title": "Lives", "intro": None, "claims": [
        {"text": "The game starts with three lives.", "kind": "behaviour", "cites": [ins],
         "test": _t({"kind": "value", "cell": lives, "value": "$03"})},
        {"text": "Lives are kept in one cell.", "kind": "structure", "cites": [ins]},
    ]}], "bugs": [], "open_questions": []}  # fmt: skip


def test_doc_checks(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    r = _ran()
    ws, lives = _ws(r, tmp_path, monkeypatch)
    f = Facts.load(ws)
    ins = _ins(ws)
    good = _answer(ins, lives)
    assert docs.check(good, ws, f, "workings") == []

    def codes(a: dict[str, Any], doc: str = "workings") -> set[str]:
        return {x.code for x in docs.check(a, ws, f, doc)}

    tool = copy.deepcopy(good)
    tool["sections"][0]["claims"][1]["text"] = "sub_1234 draws the score"
    assert "tool_name" in codes(tool)
    ided = copy.deepcopy(good)
    ided["sections"][0]["claims"][1]["text"] = "The packet says r:$1234 draws it."
    assert {"tool_id", "tool_word"} <= codes(ided)
    bare = copy.deepcopy(good)
    del bare["sections"][0]["claims"][0]["test"]
    assert "untested" in codes(bare)
    bare["sections"][0]["claims"][0]["untested"] = "needs a second joystick"
    assert codes(bare) == set()
    own = copy.deepcopy(good)
    own["sections"][0]["claims"][0]["test"]["overrides"] = [{"addr": lives, "value": "$03"}]
    assert "test" in codes(own)
    cite = copy.deepcopy(good)
    cite["sections"][0]["claims"][1]["cites"] = ["nonsense:1"]
    assert "unknown_cite" in codes(cite)
    _log(ws, [{"kind": "bug", "subject": f"cell:{lives}", "key": KEY, "text": "lives wrap",
               "cites": [ins]}])  # fmt: skip
    nobug: dict[str, Any] = {"sections": [], "bugs": [], "open_questions": []}
    assert "bug_left_out" in codes(nobug, "bugs")
    fid = next(x["id"] for x in findings.current(ws.root, Facts.load(ws)) if x["kind"] == "bug")
    kept = {**nobug, "bugs": [{"finding": fid, "verdict": "dismissed", "title": "Not a bug",
                               "visible": None, "what": "Lives go to 0.", "why": "By design.",
                               "where": [], "cites": [ins]}]}  # fmt: skip
    assert codes(kept, "bugs") == set()


def test_labels(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    r = _ran()
    ws, lives = _ws(r, tmp_path, monkeypatch)
    f = Facts.load(ws)
    ins = _ins(ws)
    lab = docs_write.label
    assert lab({"cites": [ins], "result": {"verdict": "confirmed", "forced": False}}, f) == (
        "Observed"
    )
    assert lab({"cites": [ins], "result": {"verdict": "confirmed", "forced": True}}, f) == (
        "Observed, forced"
    )
    assert lab({"cites": [ins, f"v:{lives}"]}, f) == "Code"
    assert lab({"cites": [f"v:{lives}", "overview"]}, f) == "Conclusion"
    assert lab({"cites": [ins], "result": {"verdict": "unconfirmed"}}, f) == "Code"


def test_a_page_with_nothing_open_names_the_page_that_has(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ws, lives = _ws(_ran(), tmp_path, monkeypatch)
    ins = _ins(ws)
    asks = {**_answer(ins, lives), "open_questions": [
        {"question": "Does anything add a life?", "cites": [ins]}]}  # fmt: skip
    docs_write.write(ws, Facts.load(ws), "workings", asks, KEY, KEY)
    answer = _answer(ins, lives)
    answer["sections"][0]["title"] = docs_packet.DEVELOPER
    docs_write.write(ws, Facts.load(ws), "interesting", answer, KEY, KEY)
    still = docs_write.path_of(ws, "interesting").read_text().split("## Still open")[1]
    assert "The open questions are in WORKINGS.md." in still and "Nothing open" not in still


def test_write_fix_round_and_still_open(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    r = _ran()
    ws, lives = _ws(r, tmp_path, monkeypatch)
    ins = _ins(ws)
    a = _answer(ins, lives)
    rec = docs_write.write(ws, Facts.load(ws), "workings", a, KEY, KEY)
    first = docs_write.path_of(ws, "workings").read_text()
    docs_write.write(ws, Facts.load(ws), "workings", a, KEY, KEY)
    assert docs_write.path_of(ws, "workings").read_text() == first  # (same store, same file)
    assert "All addresses are the original program's." in first and "## Still open" in first
    cid = rec["sections"][0]["claims"][0]["id"]
    not_run = {cid: {"verdict": "unconfirmed", "reason": "the test could not run: no VICE",
                     "forced": False, "run": None}}  # fmt: skip
    docs_write.apply_results(ws, Facts.load(ws), "workings", not_run)
    note = docs_write.path_of(ws, "workings").read_text().split("[^1]: ")[1].splitlines()[0]
    assert "Not tested: no run on VICE could be finished" in note and "Tested on VICE" not in note
    refuted ={cid: {"verdict": "refuted", "reason": "never held $03", "forced": False,
                     "run": "stopped: frames"}}  # fmt: skip
    rec = docs_write.apply_results(ws, Facts.load(ws), "workings", refuted)
    assert rec["fix"]["base_key"] == KEY and rec["fix"]["refuted"][0]["verdict"] == (
        "never held $03"
    )
    f = Facts.load(ws)
    assert "## fix round" in docs_packet.build(ws, f, "workings").split(KEY)[0] or (
        docs_packet.fix_lines(f.semantics, "workings", KEY)
    )
    # the agent's file (today's names, another text) keeps the fix round of the keyed packet
    base = docs_packet.base(ws, f, "workings")
    bk = answers.key(docs_packet.task("workings"), base, docs_packet.PROMPT_VERSION)
    sem = ws.semantics()
    sem["_program"]["docs"]["workings"]["fix"]["base_key"] = bk
    g = f.with_semantics(sem)
    with monkeypatch.context() as m:
        m.setattr(docs_packet, "base", lambda *_a: base + "today's names\n")
        assert "## fix round" not in docs_packet.build(ws, g, "workings")
        assert "## fix round" in docs_packet.build(ws, g, "workings", bk)
    # a later run of the same test confirms it (the refutation was the tool's): no fix round left
    ok = {cid: {"verdict": "confirmed", "reason": "held $03", "forced": False, "run": "ok"}}
    assert docs_write.apply_results(ws, Facts.load(ws), "workings", ok)["fix"] is None
    docs_write.apply_results(ws, Facts.load(ws), "workings", refuted)
    # the second answer (asked with the fix round) is refuted again: dropped to Still open
    docs_write.write(ws, Facts.load(ws), "workings", a, OLD, KEY)
    rec = docs_write.apply_results(ws, Facts.load(ws), "workings", refuted)
    assert rec["round"] == 2 and rec["sections"][0]["claims"][0]["dropped"]
    text = docs_write.path_of(ws, "workings").read_text()
    body, still = text.split("## Still open")
    assert "three lives" not in body and "Refuted on VICE, left out" in still
    # the triage carries that answer to a moved packet: its fix round is spent, none opens
    docs_write.write(ws, Facts.load(ws), "workings", a, MOVED, MOVED)
    rec = docs_write.apply_results(ws, Facts.load(ws), "workings", refuted)
    assert rec["round"] == 2 and rec["sections"][0]["claims"][0]["dropped"]


def test_the_readme_lists_what_the_other_pages_leave_open(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The readme's own answer has no open question while another page has two: it never says
    that nothing is open."""
    ws, lives = _ws(_ran(), tmp_path, monkeypatch)
    ins = _ins(ws)
    asked = [{"question": "It stops there. Who starts it again? The code does not say.",
              "cites": [ins]}, {"question": "The last byte has no known use.",
              "cites": [ins]}]  # fmt: skip
    page = {**_answer(ins, lives), "open_questions": asked}
    docs_write.write(ws, Facts.load(ws), "workings", page, KEY, KEY)
    sem = ws.semantics()
    sem["_program"]["docs"]["readme"] = {"version": 1, "sections": [], "open_questions": []}
    ws.semantics_path.write_text(json.dumps(sem))
    out = docs_write.render(ws, Facts.load(ws), "readme")
    assert out is not None
    still = out.read_text().split("## Still open")[1]
    assert "Nothing open" not in still
    assert "- It stops there. Who starts it again? ([WORKINGS.md](WORKINGS.md))" in still
    assert "- The last byte has no known use. ([WORKINGS.md](WORKINGS.md))" in still


def test_static_docs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    r = _ran()
    ws, lives = _ws(r, tmp_path, monkeypatch)
    _log(ws, [{"kind": "game_variable", "subject": f"v:{lives}", "key": KEY, "role": "lives",
               "text": "Lives left.", "cites": []}])  # fmt: skip
    f = Facts.load(ws)
    sem = ws.semantics()
    sem.setdefault("_program", {})["pokes"] = {
        "pokes": [
            {
                "id": "lives_nine",
                "kind": "set",
                "bytes": [{"addr": "$0810", "value": "$09", "old": "$03"}],
                "basic": "POKE 2064,9",
                "effect": "Start with nine lives.",
                "cites": [],
                "test": {"verdict": "confirmed", "reason": "held $09"},
            },
            {
                "id": "split",
                "kind": "patch",
                "bytes": [
                    {"addr": "$0820", "value": "$EA"},
                    {"addr": "$0821", "value": "$EA"},
                    {"addr": "$0830", "value": "$EA"},
                ],
                "basic": "",
                "effect": "Never dies.",
                "cites": [],
                "test": {"verdict": "refuted", "reason": "still died"},
            },
            {
                "id": "lives_ten",
                "kind": "set",
                "bytes": [{"addr": "$0811", "value": "$0A"}],
                "basic": "",
                "effect": "Ten lives.",
                "cites": [],
                "test": {"verdict": "unconfirmed", "reason": "not exercised: never ran $0811"},
            },
        ]
    }
    sem["_program"]["docs"] = {"readme": {"version": 1, "bugs": [], "sections": [
        {"title": "The documents", "claims": [{"id": "readme-1", "text": "Each page, in short.",
                                               "cites": []}]}],
                                          "open_questions": []}}  # fmt: skip
    from rc64.semantics.lock import write as write_semantics  # noqa: PLC0415

    write_semantics(ws, sem)
    f = Facts.load(ws)
    paths = docs_static.write(ws, f)
    cheats, _patterns, guide = (p.read_text() for p in paths)
    assert "| Start with nine lives. | `$0810` | `09` | `03` |" in cheats
    assert "## Tried and did not work" in cheats and "`$0820` = `EA EA`, `$0830` = `EA`" in cheats
    assert "| not confirmed (not exercised: never ran $0811) |" in cheats
    assert "`cnt__lives`" in cheats and "(lives)" in cheats
    # a test that could not run is no test: neither the row nor the page's head claims one
    for p in sem["_program"]["pokes"]["pokes"]:
        p["test"] = {"verdict": "unconfirmed", "reason": "the test could not run: no VICE"}
    write_semantics(ws, sem)
    untried = docs_static.write(ws, Facts.load(ws))[0].read_text()
    assert "| not tested |" in untried and "Each cheat was tested" not in untried
    assert "none has been tested on VICE" in untried and "could not run" not in untried
    assert "Modules are not assigned yet" in guide and "## Reading order" in guide
    # the readme, written before these pages, lists them once they exist
    readme = docs_write.path_of(ws, "readme").read_text()
    assert "[CHEATS.md](CHEATS.md)" in readme
    assert len(re.findall(r"^## .*documents$", readme, re.M)) == len(
        set(re.findall(r"^## .*documents$", readme, re.M))
    )  # (the writer's own section keeps its heading)
    # every known algorithm has a reader's title (its id is the tool's word)
    from rc64.analyze.finish.known_algorithms import FAMILY  # noqa: PLC0415

    assert set(FAMILY) <= set(docs_static.ALGORITHMS)
    assert docs_static.runs([{"addr": "$1000", "value": "$01"}, {"addr": "$1001", "value": "$02"}]
                            ) == [("$1000", "01 02", "")]  # fmt: skip


def test_triage_of_a_moved_doc() -> None:
    old = "# p\n## findings: bug (1)\n[finding:aa] r:$1000 draw_map: rows overrun [ins:$1000]\n"
    renamed = old.replace("draw_map", "draw_tile_map")
    got = program_triage.decide("doc-bugs", old, renamed, {"bugs": []})
    assert got.decision != triage.REASK  # (only a name moved)
    more = old + "[finding:bb] r:$2000 x: wraps [ins:$2000]\n"
    assert program_triage.decide("doc-bugs", old, more, {"bugs": []}).decision == triage.REASK
    fix = old + "## fix round: refuted\n{}\n"
    assert program_triage.decide("doc-bugs", old, fix, {"bugs": []}).decision == triage.REASK
    # the answer a fix round asked for, on a packet that has none any more
    assert program_triage.decide("doc-bugs", fix, old, {"bugs": []}).decision == triage.CARRY


def test_hook_and_batch_status(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from rc64 import hooks  # noqa: PLC0415
    from rc64.cli_docs_ai import docs_status  # noqa: PLC0415

    r = _ran()
    ws, lives = _ws(r, tmp_path, monkeypatch)
    d = ws.dir / "ai" / "docs" / "workings"
    d.mkdir(parents=True)
    bad = _answer(_ins(ws), lives)
    bad["sections"][0]["claims"][1]["text"] = "sub_1234 keeps the lives"
    (d / "answer.json").write_text(json.dumps(bad))
    got = hooks.post_tool({"tool_input": {"file_path": str(d / "answer.json")}})
    assert got is not None and "tool_name" in json.dumps(got)
    (d / "answer.json").write_text(json.dumps(_answer(_ins(ws), lives)))
    assert hooks.post_tool({"tool_input": {"file_path": str(d / "answer.json")}}) is None
    sem = ws.semantics()
    sem.setdefault("_program", {})["overview"] = {"identification": {"title": "Lives"}}
    from rc64.semantics.lock import write as write_semantics  # noqa: PLC0415

    write_semantics(ws, sem)
    st = docs_status(ws)
    assert [x["subject"] for x in st["left"]] == [f"doc:{x}" for x in docs_packet.DOCS]


def test_claim_overrides_are_probe_state() -> None:
    from rc64.probe import state  # noqa: PLC0415

    t = _t({"kind": "reach", "addr": "$1000"}, [{"addr": "$C010", "value": "5"}])
    state.check({"base": {"kind": "post_boot"}, "overrides": claim_tests.overrides(t)})


def test_store_addresses_and_unchanged_writes() -> None:
    from rc64.probe import vice_backend  # noqa: PLC0415

    class Mon:
        def memory_get(self, a: int, _b: int, _bank: int) -> list[int]:
            return [{0xFB: 0x00, 0xFC: 0xC3}.get(a, 0)]

    sta_aby = (0, 0x0AEE, 0, 0, 0x28, 0xFF, bytes([0x99, 0xC0, 0xC3]))  # STA $C3C0,Y (Y=$28)
    assert vice_backend._store_address(Mon(), sta_aby, 0) == 0xC3E8  # type: ignore[arg-type]
    sta_izy = (0, 0x1000, 0, 0, 0xF0, 0xFF, bytes([0x91, 0xFB]))  # STA ($FB),Y
    assert vice_backend._store_address(Mon(), sta_izy, 0) == 0xC3F0  # type: ignore[arg-type]
    lda = (0, 0x1000, 0, 0, 0, 0xFF, bytes([0xAD, 0x00, 0xC0]))
    assert vice_backend._store_address(Mon(), lda, 0) is None  # type: ignore[arg-type]
    # a store of the value already there changes nothing, but its address is recorded
    w = {"kind": "write", "cell": "$C3E8-$C40F", "sites": ["$0AEE"]}
    still = _step([{"watch": "cC3E8_C40F", "value": "$00", "frames": []}])
    still.variant["stores"] = {"$0AEE": [{"start": "$C3E8", "end": "$C40F"}]}
    assert claim_tests.verdict(_t(w), still)[0] == "confirmed"


def test_the_call_log_survives_a_torn_tail(tmp_path: Path) -> None:
    """A power cut leaves NUL bytes and no newline: nothing is removed, and the next line reads."""
    from rc64.ai import calls  # noqa: PLC0415

    p = tmp_path / "calls.jsonl"
    calls.append(p, {"n": 1})
    with p.open("ab") as fh:
        fh.write(b"\0" * 185)
    before = p.read_bytes()
    calls.append(p, {"n": 2})
    calls.append(p, {"n": 3})
    assert p.read_bytes().startswith(before)
    assert calls.read(p) == [{"n": 1}, {"n": 2}, {"n": 3}]


def test_interesting_opens_with_the_developer(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ws, lives = _ws(_ran(), tmp_path, monkeypatch)
    f = Facts.load(ws)
    text = docs_packet.build(ws, f, "interesting")
    assert "## habits" in text and "most used instructions: " in text
    assert "## habits" not in docs_packet.build(ws, f, "workings")
    cited = set(re.findall(r"\bins:\$[0-9A-F]{4}", "\n".join(habits.lines(f))))
    assert cited and cited <= set(f.by_id())  # (every place named can be cited)
    a = _answer(_ins(ws), lives)
    assert {x.code for x in docs.check(a, ws, f, "interesting")} == {"developer"}
    a["sections"][0]["title"] = docs_packet.DEVELOPER
    assert docs.check(a, ws, f, "interesting") == []
    a["sections"][0]["claims"][1]["text"] = "The developer wanted one cell for the lives."
    assert {x.code for x in docs.check(a, ws, f, "interesting")} == {"mind"}
    # a program of some size tells its tricks with their code
    monkeypatch.setattr(docs_code, "SMALL", 1)
    a["sections"][0]["claims"][1]["text"] = "One cell holds the lives."
    assert {x.code for x in docs.check(a, ws, f, "interesting")} == {"no_code"}
