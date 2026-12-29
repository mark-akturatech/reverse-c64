"""Routine checks: naming agreement, prediction grading, answer checks,
KB citation checks, the tiers' checks table and the tier re-tune's ladder replay. Pure data:
no workspace, no model."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from typing import Any

import pytest

from conftest import needs_build_scripts
from rc64.ai import agreement, routine_checks, routine_kbcite, routines, tiers
from rc64.facts import Facts
from rc64.load.image import Image

ROOT = Path(__file__).resolve().parents[2]


def _load(name: str) -> Any:
    sys.path.insert(0, str(ROOT / "dev"))
    spec = importlib.util.spec_from_file_location(name, ROOT / "dev" / f"{name}.py")
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


# ---- agreement --------------------------------------------------------------------------------


def _n(label: str, purpose: str = "") -> dict[str, str]:
    return {"label": label, "purpose": purpose}


@pytest.mark.parametrize(
    ("a", "b", "level"),
    [
        ("draw_score", "render_scores", "same"),  # one act, plural dropped
        ("ptr__screen_row", "screen_row", "same"),  # role prefix dropped
        ("read_joystick", "poll_joystick_port", "close"),
        ("play_music", "clear_screen", "differ"),
    ],
)
def test_naming_levels(a: str, b: str, level: str) -> None:
    assert agreement.compare(_n(a), _n(b))["level"] == level


def test_close_by_purpose() -> None:
    a = _n("tick", "Advances the tape loader's bit counter after each pulse.")
    b = _n("next_bit", "Advances the bit counter of the tape loader after a pulse.")
    assert agreement.compare(a, b)["level"] == "close"


# ---- prediction grading -----------------------------------------------------------------------


def _pred(**kw: Any) -> dict[str, Any]:
    base = {"reads": [], "writes": ["vic"], "rom_calls": "no", "loops": "no", "returns": "yes"}
    return {**base, **kw}


def _got(**kw: Any) -> dict[str, Any]:
    base = {"reads": [], "writes": ["vic"], "rom_calls": False, "loops": False, "returns": True,
            "open_reads": False, "open_writes": False}  # fmt: skip
    return {**base, **kw}


def test_prediction_levels() -> None:
    assert routine_checks.compare_prediction(_pred(), _got())["level"] == "agree"
    one = routine_checks.compare_prediction(_pred(writes=["vic", "sid"]), _got())
    assert one["level"] == "close" and one["extra"] == ["sid"]
    two = routine_checks.compare_prediction(_pred(loops="yes", writes=[]), _got())
    assert two["level"] == "differ" and two["missing"] == ["vic"] and two["wrong"] == ["loops"]


def test_an_unbounded_write_excuses_an_extra_area() -> None:
    got = routine_checks.compare_prediction(
        _pred(writes=["vic", "colour_ram"]), _got(open_writes=True)
    )
    assert got["level"] == "agree"


@pytest.mark.parametrize(
    ("a", "area"),
    [(0xD020, "vic"), (0xD418, "sid"), (0xDC00, "cia1"), (0xDD00, "cia2"), (0xD800, "colour_ram"),
     (0x0001, "cpu_port"), (0x0314, "vectors"), (0xFFFE, "vectors"), (0x0400, None)],
)  # fmt: skip
def test_areas(a: int, area: str | None) -> None:
    assert routine_checks.area_of(a) == area


# ---- answer checks ----------------------------------------------------------------------------


def test_namer_answer_checks() -> None:
    good = {"routine": "r:$1000", "label": "draw_score", "purpose": "x", "why": "y"}
    assert routine_checks.check("second", good, "r:$1000") == []
    codes = {f.code for f in routine_checks.check("blind", {**good, "label": "DrawScore"},
                                                     "r:$1000")}  # fmt: skip
    assert codes == {"bad_casing"}
    assert {f.code for f in routine_checks.check("second", good, "r:$2000")} == {"wrong_routine"}
    assert routine_checks.check("second", {"routine": "r:$1000"}, "r:$1000")
    pred = {"routine": "r:$1000", **_pred(), "note": "x"}
    assert routine_checks.check("predict", pred, "r:$1000") == []
    assert routine_checks.check("predict", {**pred, "writes": ["screen"]}, "r:$1000")


# ---- KB citations -----------------------------------------------------------------------------


def _answer(claim: str, cites: list[str], comment: str = "x") -> dict[str, Any]:
    return {"routine": "r:$1000", "label": "x", "purpose": "x", "header": "x",
            "comments": [{"at": "$1000", "text": comment}], "blocks": [],
            "evidence": [{"claim": claim, "cites": ["r:$1000", *cites]}],
            "open_questions": []}  # fmt: skip


def _kbcodes(a: dict[str, Any]) -> set[str]:
    kb = routines._kb()
    if kb is None:
        pytest.skip("no knowledge base")
    facts = Facts([], {}, Image(), {})
    return {c for c, _p, _d in routine_kbcite.check(facts, "r:$1000", a, kb)}


def test_kb_citations() -> None:
    assert _kbcodes(_answer("It sets the border colour at $D020.", ["kb:c64:D020"])) == set()
    assert "kb_cite_unknown" in _kbcodes(_answer("x", ["kb:topic:no-such-topic-anywhere"]))
    got = _kbcodes(_answer("It reads the joystick in port two.", ["kb:c64:D020"]))
    assert "kb_cite_unrelated" in got
    got = _kbcodes(_answer("It writes $D418 for the volume.", ["kb:c64:D020"]))
    assert "kb_cite_wrong_entry" in got


def test_kb_addresses_in_texts() -> None:
    assert "kb_address_mismatch" in _kbcodes(_answer("x", [], "prints through CHROUT ($FFE4)"))
    assert _kbcodes(_answer("x", [], "prints through CHROUT ($FFD2)")) == set()
    assert routine_kbcite.addresses("set to $FFFF, then $D020") == [0xD020]


# ---- tiers ------------------------------------------------------------------------------------


def test_checks_table() -> None:
    cfg = tiers.load()
    assert cfg.check_tier("second", "hard").name == "hard"
    assert cfg.check_tier("blind", "hard").name == cfg.checks["blind"]
    assert cfg.check_tier("predict", "medium").name == cfg.checks["predict"]


def test_checks_table_refuses_unknown_tiers(tmp_path: Path) -> None:
    import json  # noqa: PLC0415

    raw = json.loads((ROOT / "src/rc64/ai/tiers.json").read_text())
    raw["checks"] = {"second": "huge"}
    bad = tmp_path / "tiers.json"
    bad.write_text(json.dumps(raw))
    with pytest.raises(tiers.TierError):
        tiers.load(bad)


# ---- tier re-tune -----------------------------------------------------------------------------


@needs_build_scripts
def test_tier_tune_ladder() -> None:
    tt = _load("tier_tune")
    caps = {"trivial": 1, "low": 1, "medium": 1, "hard": 2, "extreme": 1}
    rec = [{"tier": "medium", "outcome": "refused"}, {"tier": "hard", "outcome": "accepted"}]
    assert tt.ladder("medium", rec, caps) == ["medium", "hard"]
    assert tt.ladder("hard", rec, caps) == ["hard"]  # started where it passed
    assert tt.ladder("low", rec, caps) == ["low", "medium", "hard"]  # below the lowest: as it
    two = [{"tier": "hard", "outcome": "refused"}, {"tier": "hard", "outcome": "accepted"}]
    assert tt.ladder("hard", two, caps) == ["hard", "hard"]
    assert tt.ladder("medium", two, caps) == ["medium", "hard", "hard"]  # below: as hard did
    gap = [{"tier": "low", "outcome": "refused"}, {"tier": "hard", "outcome": "accepted"}]
    assert tt.ladder("low", gap, caps) == ["low", "medium"]  # between: passes above failures


# ---- replay of one record ---------------------------------------------------------------------


def test_replay_reads_the_record_it_replays(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from rc64.ai import answers  # noqa: PLC0415

    store = answers.Store(tmp_path / "answers.jsonl")
    for label in ("first_name", "second_name"):  # asked again under one key (a disputed name)
        store.put(answers.make("routine", "r:$1000", "packet", {"label": label},
                               prompt_version="routines/1"), "packet")  # fmt: skip
    k = store.records()[0]["key"]
    monkeypatch.setenv("RC64_AI_MODE", "replay")
    monkeypatch.delenv("RC64_AI_RECORD", raising=False)
    assert answers.lookup(store, k)["answer"]["label"] == "second_name"  # type: ignore[index]
    monkeypatch.setenv("RC64_AI_RECORD", "0")
    assert answers.lookup(store, k)["answer"]["label"] == "first_name"  # type: ignore[index]
