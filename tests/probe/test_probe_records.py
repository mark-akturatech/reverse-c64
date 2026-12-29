"""Probe results in the facts and as evidence (state-probes spec "Probe results in the facts";
fact-proposals spec "Probe results as evidence"; probe-vice design V7, V8). Steps run on the
`machine` backend; a `vice` step is a saved result whose backend says `vice`."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from conftest import needs_kickass
from programs import assembled
from rc64 import pipeline
from rc64.cli import main
from rc64.load import roms
from rc64.probe import session
from rc64.probe.backends import StepRequest
from rc64.proposals import admissible
from rc64.proposals.touch import touches
from rc64.store.records import Record
from rc64.store.workspace import Workspace

pytestmark = needs_kickass


@pytest.fixture(autouse=True)
def no_roms(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(roms, "search_dirs", list)


def workspace(tmp_path: Path) -> tuple[Workspace, dict[str, int]]:
    prg, syms = assembled("probe_frames")
    p = tmp_path / "probe_frames.prg"
    p.write_bytes(prg)
    ws = Workspace(tmp_path / "ws")
    ws.init(p, "prg", 0x0801, [])
    return ws, syms


def stepped(
    ws: Workspace, tmp_path: Path, name: str, frames: int = 3, watch: str = "f=$0900"
) -> session.Session:
    st = tmp_path / f"{name}.json"
    st.write_text(json.dumps({"base": {"kind": "post_boot"}, "overrides": []}))
    s = session.start(ws, st, "machine", name)
    session.step(s, StepRequest(frames=frames, options={"watch": [watch]}))
    return s


def records(ws: Workspace, rtype: str) -> list[Record]:
    pipeline.analyze(ws)
    recs, _meta = ws.read_facts()
    return [r for r in recs if r.type == rtype]


def test_no_session_gives_no_record(tmp_path: Path) -> None:
    ws, _syms = workspace(tmp_path)
    assert records(ws, "probe_result") == []
    assert records(ws, "unknown.probe_records") == []


def test_a_step_is_a_record_and_a_dropped_session_takes_it_away(tmp_path: Path) -> None:
    ws, syms = workspace(tmp_path)
    stepped(ws, tmp_path, "a")
    (r,) = records(ws, "probe_result")
    assert r.id == "probe_result:a>1" and r.authority == "inferred" and r.by == "probe_records"
    d = r.data
    assert (d["session"], d["step"], d["backend"]) == ("a", 1, "machine")
    assert d["base"] == {"kind": "post_boot"} and d["request"]["frames"] == 3
    (v,) = d["variants"]
    assert v["start_pc"] == f"${syms['start']:04X}" and v["stop"]["reason"] == "frames"
    assert f"${syms['loop']:04X}" in v["starts"] and v["executed"]
    assert v["origins"]["bytes"]["base"] > 0 and v["timeline"][0]["watch"] == "f"
    (rti,) = [t for t in v["transfers"] if t["kind"] == "rti"]
    assert rti["site"] == f"${syms['done'] + 6:04X}"
    session.drop(ws, "a")
    assert records(ws, "probe_result") == []


def _as_vice(s: session.Session) -> None:
    p = s.dir / "steps" / "0001.json"
    res = json.loads(p.read_text())
    res["backend"], res["authority"] = "vice", "observed"
    p.write_text(json.dumps(res))


def test_a_vice_step_is_observed(tmp_path: Path) -> None:
    ws, _syms = workspace(tmp_path)
    _as_vice(stepped(ws, tmp_path, "v"))
    (r,) = records(ws, "probe_result")
    assert r.authority == "observed" and r.data["backend"] == "vice"


def test_a_result_of_another_input_is_an_open_question(tmp_path: Path) -> None:
    ws, _syms = workspace(tmp_path)
    s = stepped(ws, tmp_path, "a")
    p = s.dir / "steps" / "0001.json"
    res = json.loads(p.read_text())
    res["input_sha256"] = "ab" * 32
    p.write_text(json.dumps(res))
    (s.dir / "steps" / "0002.json").write_text("{not json")
    assert records(ws, "probe_result") == []
    got = {u.data["kind"]: u for u in records(ws, "unknown.probe_records")}
    assert set(got) == {"probe_input", "probe_file"}
    assert "abababababab" in got["probe_input"].data["why"]


# ---- as evidence ----------------------------------------------------------------------------


def probe(variants: list[dict[str, Any]], authority: str = "inferred") -> Record:
    return Record("probe_result:a>1", "probe_result", authority, {"variants": variants}, (), "t")


class World:
    ins: dict[int, Record] = {}
    proven: dict[int, int] = {}


RAN = {
    "executed": [{"start": "$A470", "end": "$A476"}],
    "starts": ["$A470", "$A474"],
    "transfers": [
        {"site": "$A476", "kind": "jmp_ind", "cell": "$0314", "targets": ["$EA31"]},
    ],
    "pointers": ["$FB"],
    "timeline": [{"watch": "lives", "range": "$0C34"}],
}


def check(p: dict[str, Any], rec: Record) -> str | None:
    return admissible.check(p, [rec], World(), None)  # type: ignore[arg-type]


def test_code_needs_an_instruction_the_probe_ran() -> None:
    rec = probe([RAN])
    assert check({"command": "code", "addr": "$A474"}, rec) is None
    why = check({"command": "code", "addr": "$A475"}, rec)  # (an operand byte it ran)
    assert why is not None and "a probe that ran an instruction there" in why
    assert touches(rec, [(0xA475, 0xA476)]) and not touches(rec, [(0xB000, 0xB001)])


def test_target_and_cell_roles_from_a_probe() -> None:
    rec = probe([RAN])
    assert check({"command": "target", "site": "$A476", "target": "$EA31"}, rec) is None
    assert check({"command": "target", "site": "$A476", "target": "$EA81"}, rec) is not None
    cell = {"command": "cell", "args": {}}
    assert check({**cell, "cell": "$0314", "args": {"role": "vector"}}, rec) is None
    assert check({**cell, "cell": "$00FB", "args": {"role": "pointer"}}, rec) is None
    assert check({**cell, "cell": "$00FB", "args": {"role": "state"}}, rec) is not None
    # a state: two variants that differ in the cell ran different code
    a = {**RAN, "each": {"$0001": "$35"}}
    b = {**RAN, "each": {"$0001": "$37"}, "starts": ["$A470"]}
    assert check({**cell, "cell": "$0001", "args": {"role": "state"}}, probe([a, b])) is None
    same = {**b, "starts": a["starts"]}
    assert check({**cell, "cell": "$0001", "args": {"role": "state"}}, probe([a, same])) is not None


def test_a_code_proposal_citing_a_probe(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """Through `rc64 propose` and the analysis: admitted when the probe ran the address, refused
    when it did not; the claim is `inferred` whatever the probe's authority."""
    ws, syms = workspace(tmp_path)
    stepped(ws, tmp_path, "a", watch=f"frames=${syms['frames']:04X}")
    (r,) = records(ws, "probe_result")
    w = ["-w", str(ws.root)]
    loop = f"${syms['loop']:04X}"
    inside = f"${syms['frames']:04X}"  # (a cell it watched, never an instruction it ran)
    assert main(["propose", "code", loop, "--evidence", r.id, "--author", "t", *w]) == 0
    good = capsys.readouterr().out.split()[0]
    assert main(["propose", "code", inside, "--evidence", r.id, "--author", "t", *w]) == 0
    bad = capsys.readouterr().out.split()[0]
    pipeline.analyze(ws)
    by = {x.id: x for x in ws.read_facts()[0]}
    assert by[f"outcome:{good}"].data["outcome"] == "accepted"
    assert by[f"outcome:{bad}"].data["reason"] == "citation_inadmissible"
    (claim,) = [x for x in by.values() if x.type == "proposal_claim"]
    assert claim.authority == "inferred" and claim.data["proposal"] == good
