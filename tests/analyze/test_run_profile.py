"""The `run_profile` pass: a profile of the program, made on the timed
machine with no ROM image, mapped onto its routines."""

from __future__ import annotations

import gzip
import hashlib
import json
from pathlib import Path
from typing import Any

import pytest

from conftest import needs_kickass
from programs import Ran, run
from rc64.analyze.util import hx
from tracehelp import with_profile

pytestmark = needs_kickass


@pytest.fixture(autouse=True)
def _cache(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RC64_CACHE_DIR", str(tmp_path / "cache"))


def profiled(name: str, frames: int, edit: Any = None, sha: str | None = None) -> Ran:
    return with_profile(run(name), frames, edit=edit, sha=sha)


def rp(r: Ran, label: str) -> dict[str, Any]:
    got = r.get(f"run_profile:r:{hx(r.sym(label))}")
    assert got is not None and got.authority == "inferred"
    return got.data


def test_ran_calls_frames_and_writes() -> None:
    r = profiled("profile_main_irq", 100)
    assert r.gate == "PASS"
    never = rp(r, "never")
    assert all(not s["ran"] and s["first_frame"] is None for s in never["scripts"].values())
    snd = rp(r, "sound")["scripts"]["idle"]
    first = snd["first_frame"]
    assert snd["ran"] and snd["frames_active"] == 100 - first
    assert snd["calls"] == 100 - first and snd["instructions"] == 5 * snd["calls"]
    irq = rp(r, "irq")["scripts"]["idle"]
    assert irq["calls"] == snd["calls"]  # one interrupt a frame, through the vector
    spin = rp(r, "spin")["scripts"]["idle"]
    draw = rp(r, "draw")["scripts"]["idle"]
    # the branch back to the entry is no call (the run may end between the two calls)
    assert draw["calls"] - 1 <= spin["calls"] <= draw["calls"] and spin["calls"] > 0
    assert 7 * (spin["calls"] - 1) < spin["instructions"] <= 7 * spin["calls"]
    d = rp(r, "draw")
    assert d["writes"] == {"screen": [[0, 1, 0, 39, 80]], "colour": [[0, 1, 0, 39, 80]]}
    hud = rp(r, "hud")
    assert hud["writes"] == {}
    assert hud["writes_with_callees"] == {"screen": [[0, 0, 30, 35, 6]]}
    assert rp(r, "sound")["writes"] == {"sid": ["voice1"], "sprite": {"0": ["position"]}}


def test_a_shared_tail_counts_for_both() -> None:
    r = profiled("profile_main_irq", 10)
    for name in ("one", "two"):
        d = rp(r, name)
        assert d["scripts"]["idle"]["ran"]
        assert d["writes"] == {"vic": ["$D020"]}
    assert rp(r, "one")["scripts"]["idle"]["calls"] == 1


def test_profile_runs_and_starts_in_no_routine() -> None:
    def outside(obj: dict[str, Any]) -> None:
        obj["runs"][0]["starts"].update({"$C000": [3, 1, [[1, 1]]], "$C002": [3, 1, [[1, 1]]]})

    r = profiled("profile_main_irq", 10, outside)
    idle = r.get("profile_run:idle")
    assert idle is not None and idle.authority == "inferred"
    assert idle.data["outside"] == {"starts": 2, "ranges": [["$C000", "$C002"]]}
    assert idle.data["stop"]["reason"] == "frames" and idle.data["ran"] == 10
    fire = r.get("profile_run:fire")
    assert fire is not None and fire.data["outside"]["starts"] == 0
    rec = r.get(f"run_profile:r:{hx(r.sym('draw'))}")
    assert rec is not None and "profile_run:idle" in rec.supports


def test_routines_since_the_last_picture() -> None:
    r = profiled("profile_bitmap_switch", 120)
    once = f"r:{hx(r.sym('once'))}"
    pics = {p.data["frame"]: p for p in r.of("run_picture") if p.data["script"] == "idle"}
    assert sorted(pics) == [30, 50, 100, 119]
    assert once in pics[30].data["routines"]
    assert once not in pics[50].data["routines"]
    assert pics[30].data["why"] == "mode" and pics[30].data["mode"] == "bitmap hires"
    assert pics[30].data["file"] == ".rc64/profile/pictures/idle-30.png"
    assert pics[30].supports == ("profile_run:idle",)


def test_no_profile_no_records() -> None:
    r = run("profile_main_irq")
    assert not r.of("run_profile") and not r.of("profile_run") and not r.of("run_picture")


def test_another_inputs_profile() -> None:
    r = profiled("profile_main_irq", 5, sha=hashlib.sha256(b"other").hexdigest())
    assert not r.of("run_profile")
    (u,) = r.unknowns("profile_input")
    assert u.type == "unknown.run_profile" and "profile.json.gz" in u.data["where"]


def test_profile_file_is_valid_json() -> None:
    r = profiled("profile_main_irq", 5)
    p = r.ws.dir / "profile" / "profile.json.gz"
    assert json.loads(gzip.decompress(p.read_bytes()))["format"] == 2
