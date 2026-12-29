"""`rc64 load` (load-to-run): the route rule with its reasons, the unpack without being asked,
the snapshot as the input with the original as provenance, the boot run's refusal where the
display tools are missing, and the boot run's result taken (the run itself faked: no test
starts VICE, Xvfb or xdotool)."""

from __future__ import annotations

import gzip
import json
import sys
from pathlib import Path
from typing import Any

import pytest

from conftest import DATA, needs_kickass
from programs import assemble
from rc64 import boot_route, cli_load
from rc64.cli import main
from rc64.load import vsf
from rc64.trace.vice import boot_run, display

sys.path.insert(0, str(Path(__file__).resolve().parent / "trace"))
from emulator_trap import no_emulator  # noqa: E402, F401

pytestmark = needs_kickass


def _records(ws: Path) -> list[dict[str, Any]]:
    facts = json.loads((ws / ".rc64" / "facts.json").read_text())
    return [r for k in ("evidence", "claims", "objects", "lineage") for r in facts[k]]


def _project(ws: Path) -> dict[str, Any]:
    out: dict[str, Any] = json.loads((ws / ".rc64" / "project.json").read_text())
    return out


def _prg(tmp: Path, name: str) -> Path:
    p = tmp / f"{name}.prg"
    p.write_bytes(assemble(name))
    return p


def _disk(tmp: Path, files: list[tuple[str, str, str | bytes]]) -> Path:
    from disk_writer import F, image  # noqa: PLC0415

    made = [F(n, assemble(w) if isinstance(w, str) else w, t) for n, t, w in files]
    p = tmp / "game.d64"
    p.write_bytes(image(made))
    return p


@pytest.fixture(autouse=True)
def _short_profiles(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Profiles of 20 frames a script in a cache of the test's own."""
    monkeypatch.setattr(cli_load, "PROFILE_FRAMES", 20)
    monkeypatch.setenv("RC64_CACHE_DIR", str(tmp_path / "cache"))


@pytest.fixture
def no_display(monkeypatch: pytest.MonkeyPatch) -> None:
    """As on this machine: Xvfb and xdotool missing (whatever is installed where tests run)."""
    monkeypatch.setattr(display, "missing", lambda: ["Xvfb", "xdotool"])


def test_a_plain_prg_is_analysed_as_it_is(tmp_path: Path, capsys: Any) -> None:
    ws = tmp_path / "ws"
    assert main(["load", str(ws), str(_prg(tmp_path, "count_to_ten"))]) == 0
    assert "route as_is" in capsys.readouterr().out
    prov = _project(ws)["provenance"]
    assert prov["route"] == "as_is" and prov["reasons"] == []
    assert any(r["type"] == "routine" for r in _records(ws))
    assert main(["load", str(ws), str(_prg(tmp_path, "count_to_ten"))]) == 2  # no --force


def test_a_packed_release_is_unpacked_and_its_snapshot_is_the_input(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: Any
) -> None:
    monkeypatch.setenv("RC64_SIGNATURES", str(DATA / "packed" / "signatures.json"))
    prg = _prg(tmp_path, "packed_reloc")
    ws = tmp_path / "ws"
    assert main(["load", str(ws), str(prg)]) == 0
    out = capsys.readouterr().out
    assert "route unpack" in out and "packed_input" in out
    proj = _project(ws)
    assert proj["format"] == "vsf" and proj["input"] == "input/packed_reloc.vsf"
    prov = proj["provenance"]
    assert prov["route"] == "unpack" and prov["tool"] == "rc64 unpack"
    assert prov["reasons"][0]["kind"] == "packed_input"
    orig = prov["original"]
    assert orig["path"] == "input/original/packed_reloc.prg"
    assert (ws / ".rc64" / orig["path"]).read_bytes() == prg.read_bytes()
    assert orig["sha256"] == boot_route.sha256(prg.read_bytes())
    recs = _records(ws)
    (seed,) = [r for r in recs if r["type"] == "seed_state"]
    assert seed["data"]["source"] == "unpacked" and seed["authority"] == "derived"
    assert any(r["type"] == "routine" for r in recs)  # analysed, not stopped (no --packed)
    snap = vsf.parse((ws / ".rc64" / proj["input"]).read_bytes())
    assert snap.cpu["pc"] == 0x2000  # the unpacked program's entry
    capsys.readouterr()
    assert main(["status", str(ws)]) == 0
    st = capsys.readouterr().out
    assert "route unpack" in st and f"original packed_reloc.prg sha256 {orig['sha256']}" in st


def test_a_drive_code_disk_without_a_display_is_refused_with_a_request(
    tmp_path: Path, no_display: None, capsys: Any
) -> None:
    disk = _disk(tmp_path, [("boot", "PRG", "boot_drive_cmd")])
    ws = tmp_path / "ws"
    assert main(["load", str(ws), str(disk)]) == boot_route.EXIT_BOOT_NEEDED
    out = capsys.readouterr().out
    assert "route boot_run: drive_command (derived): M-W" in out
    req = json.loads((ws / ".rc64" / "requests" / "boot.json").read_text())
    assert "--boot-run" in req["command"] and "Xvfb missing" in req["why"]
    assert req["needs"][:2] == ["Xvfb", "xdotool"] and "Xvfb, xdotool" in req["settle"]
    unknowns = json.loads((ws / ".rc64" / "unknowns.json").read_text())["unknowns"]
    (q,) = [u for u in unknowns if u["kind"] == "boot_run_needed"]
    assert q["detail"]["reasons"][0]["kind"] == "drive_command"
    assert not (ws / "loaded").exists()
    # the static route stands: the boot file is analysed; a re-analysis keeps the question
    assert any(r["type"] == "drive_command" for r in _records(ws))
    assert main(["analyze", str(ws)]) == 0
    unknowns = json.loads((ws / ".rc64" / "unknowns.json").read_text())["unknowns"]
    assert [u["kind"] for u in unknowns].count("boot_run_needed") == 1
    capsys.readouterr()
    assert main(["status", str(ws)]) == 0
    st = capsys.readouterr().out
    assert "open question boot_run_needed" in st and ".rc64/requests/boot.json" in st


def test_names_known_stay_on_the_static_route(tmp_path: Path, no_display: None) -> None:
    part = bytes([0x00, 0xC0, 0xEE, 0x20, 0xD0, 0x4C, 0x00, 0xC0])
    disk = _disk(tmp_path, [("boot", "PRG", "disk_load_const"), ("part", "PRG", part)])
    ws = tmp_path / "ws"
    assert main(["load", str(ws), str(disk)]) == 0
    prov = _project(ws)["provenance"]
    assert prov["route"] == "as_is" and prov["reasons"] == []
    assert (ws / "parts" / "part" / ".rc64" / "facts.json").is_file()


def test_a_basic_loader_that_sys_es_into_what_it_pokes_needs_the_boot_run() -> None:
    recs = [
        _rec("rejected_target", "rejected_target:$0400", {"addr": "$0400", "why": "not_loaded",
                                                           "from": None}),
    ]  # fmt: skip
    (r,) = boot_route.reasons(recs)
    assert r.kind == "target_not_loaded" and r.sites == ["$0400"]
    loads = [_rec("part_load", "part_load:$0900", {"site": "$0900", "how": "load", "name": "P",
                                                    "range": ["$0400", "$0500"]})]  # fmt: skip
    assert boot_route.reasons(recs + loads) == []  # a load static analysis follows covers it


def _rec(t: str, rid: str, data: dict[str, Any]) -> Any:
    from rc64.store.records import Record  # noqa: PLC0415

    return Record(rid, t, "derived", data)


def _fake_boot(tmp: Path) -> Any:
    """A boot run that settled: the machine of a small program as VICE would have dumped it."""
    prg = assemble("count_to_ten")
    ram = bytearray(0x10000)
    load = prg[0] | prg[1] << 8
    ram[load : load + len(prg) - 2] = prg[2:]
    snap = vsf.build(bytes(ram), {"pc": 0x080D, "sp": 0xF6})

    def boot(disk: Path, s: Any = None) -> boot_run.Result:
        assert disk.is_file()
        return boot_run.Result(True, "settled", frames=900, settle_frame=400, snapshot=snap,
                               picture=b"\x89PNG", checks=180,
                               evidence={"frame": 400, "motor": False})  # fmt: skip

    return boot


def test_a_settled_boot_run_is_analysed_with_its_provenance(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: Any
) -> None:
    monkeypatch.setattr(display, "missing", list)
    monkeypatch.setattr(cli_load, "_emulator", lambda: True)
    monkeypatch.setattr(boot_run, "boot", _fake_boot(tmp_path))
    disk = _disk(tmp_path, [("boot", "PRG", "boot_serial")])
    ws = tmp_path / "ws"
    assert main(["load", str(ws), str(disk)]) == 0
    root = _project(ws)["provenance"]
    assert root["route"] == "boot_run" and root["loaded"] == "loaded"
    assert root["reasons"][0]["kind"] == "serial_bus"
    lw = ws / "loaded"
    proj = _project(lw)
    assert proj["format"] == "vsf"
    prov = proj["provenance"]
    assert prov["route"] == "boot_run" and prov["boot_run"]["settle_frame"] == 400
    assert prov["original"]["file"] == "game.d64"
    assert prov["original"]["sha256"] == boot_route.sha256(disk.read_bytes())
    assert (lw / ".rc64" / "input" / "boot.png").is_file()
    (seed,) = [r for r in _records(lw) if r["type"] == "seed_state"]
    assert seed["authority"] == "observed" and seed["data"]["source"] == "boot_run"
    assert seed["data"]["origin"]["input"] == "game.d64"
    capsys.readouterr()
    assert main(["status", str(lw)]) == 0
    st = capsys.readouterr().out
    assert "route boot_run" in st and "settled at frame 400" in st and "game.d64 sha256" in st


def test_a_boot_run_with_no_snapshot_falls_back(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(display, "missing", list)
    monkeypatch.setattr(cli_load, "_emulator", lambda: True)
    monkeypatch.setattr(boot_run, "boot", lambda d, s=None: boot_run.Result(
        False, "time_limit", frames=60000, detail="60000 frames passed"))  # fmt: skip
    disk = _disk(tmp_path, [("boot", "PRG", "boot_serial")])
    ws = tmp_path / "ws"
    assert main(["load", str(ws), str(disk)]) == boot_route.EXIT_BOOT_NEEDED
    req = json.loads((ws / ".rc64" / "requests" / "boot.json").read_text())
    assert "time_limit" in req["why"]
    # every tool is here and the run ran: nothing is said to be missing (gameframework_example)
    assert req["needs"] == [] and "--max-frames" in req["settle"]
    unknowns = json.loads((ws / ".rc64" / "unknowns.json").read_text())["unknowns"]
    (q,) = [u for u in unknowns if u["kind"] == "boot_run_needed"]
    assert q["settle"] == req["settle"] and "Xvfb" not in q["settle"]


def test_boot_run_given_takes_the_boot_files_route_instead_of_unpack(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: Any
) -> None:
    monkeypatch.setenv("RC64_SIGNATURES", str(DATA / "packed" / "signatures.json"))
    monkeypatch.setattr(display, "missing", list)
    monkeypatch.setattr(cli_load, "_emulator", lambda: True)
    monkeypatch.setattr(boot_run, "boot", _fake_boot(tmp_path))
    disk = _disk(tmp_path, [("boot", "PRG", "packed_reloc")])
    ws = tmp_path / "ws"
    assert main(["load", str(ws), str(disk), "--boot-run"]) == 0
    out = capsys.readouterr().out
    assert "instead of unpack" in out and "unpacked:" not in out
    root = _project(ws)["provenance"]
    assert root["route"] == "boot_run" and root["reasons"][0]["kind"] == "asked"
    assert _project(ws / "loaded")["provenance"]["route"] == "boot_run"
    # without --boot-run the same disk's boot file is unpacked
    assert main(["load", str(ws), str(disk), "--force"]) == 0
    assert _project(ws)["provenance"]["route"] == "unpack"


def test_what_does_not_send_a_disk_to_the_boot_run() -> None:
    restore = _rec("serial_bus", "serial_bus:$10D9", {"site": "$10D9", "asserts": ["CLK"],
                                                      "sets": []})  # fmt: skip
    scratch = _rec("drive_command", "drive_command:$80BF", {"site": "$80BF", "command": None,
                                                            "name": "S0:SCORES"})  # fmt: skip
    assert boot_route.reasons([restore, scratch]) == []
    pulls = _rec("serial_bus", "serial_bus:$0900", {"site": "$0900", "sets": ["CLK"]})
    upload = _rec("drive_command", "drive_command:$0810", {"site": "$0810", "command": None})
    assert [r.kind for r in boot_route.reasons([pulls, upload])] == ["drive_command", "serial_bus"]


def test_a_load_profiles_before_its_analysis(tmp_path: Path, capsys: Any) -> None:
    ws = tmp_path / "ws"
    prg = _prg(tmp_path, "count_to_ten")
    assert main(["load", str(ws), str(prg)]) == 0
    out = capsys.readouterr().out
    assert out.index("profiled") < out.index("analysing")
    prof = ws / ".rc64" / "profile" / "profile.json.gz"
    first = prof.read_bytes()
    assert [r["script"] for r in json.loads(gzip.decompress(first))["runs"]] == [
        "idle", "joystick", "fire", "keys"]  # fmt: skip
    assert any(r["type"] == "run_profile" for r in _records(ws))
    assert main(["load", str(ws), str(prg), "--force"]) == 0
    assert "(read from the cache)" in capsys.readouterr().out
    assert prof.read_bytes() == first
    assert main(["load", str(tmp_path / "ws2"), str(prg), "--profile-frames", "0"]) == 0
    assert not (tmp_path / "ws2" / ".rc64" / "profile").exists()


def test_a_disk_profiles_its_separate_program_not_a_loaded_part(
    tmp_path: Path, no_display: None, capsys: Any
) -> None:
    part = bytes([0x00, 0xC0, 0xEE, 0x20, 0xD0, 0x4C, 0x00, 0xC0])
    disk = _disk(tmp_path, [("boot", "PRG", "disk_load_const"), ("part", "PRG", part),
                            ("extra", "PRG", "count_to_ten")])  # fmt: skip
    ws = tmp_path / "ws"
    assert main(["load", str(ws), str(disk)]) == 0
    assert (ws / ".rc64" / "profile" / "profile.json.gz").is_file()  # the boot file
    roles = {d.name: json.loads((d / ".rc64" / "project.json").read_text())["part_of"]["role"]
             for d in (ws / "parts").iterdir()}  # fmt: skip
    assert roles == {"part": "code_part", "extra": "program"}
    assert (ws / "parts" / "extra" / ".rc64" / "profile" / "profile.json.gz").is_file()
    assert not (ws / "parts" / "part" / ".rc64" / "profile").exists()
    assert any(r["type"] == "run_profile" for r in _records(ws / "parts" / "extra"))
