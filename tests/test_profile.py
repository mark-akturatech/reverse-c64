"""Profile runs: what the profiler keeps per start, transfer and writing
site, its pictures, the profile file and its cache, and `rc64 profile`. No installed ROM image
is used: the CHROUT program gets a stand-in KERNAL whose `$FFD2` writes the screen."""

from __future__ import annotations

import gzip
import json
import shutil
from pathlib import Path
from typing import Any

import pytest

from conftest import needs_kickass
from programs import assembled, run
from rc64.analyze.util import hx
from rc64.load import roms
from rc64.trace import profile, profile_store

pytestmark = needs_kickass


@pytest.fixture(autouse=True)
def _cache(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RC64_CACHE_DIR", str(tmp_path / "cache"))


def standin_kernal() -> dict[str, bytes]:
    """JAM everywhere but the KERNAL's IRQ entry and exit and `$FFD2`: `STA $0400 / RTS`."""
    k = bytearray(b"\x02" * 0x2000)

    def put(addr: int, code: str) -> None:
        b = bytes.fromhex(code)
        k[addr - 0xE000 : addr - 0xE000 + len(b)] = b

    put(0xFF48, "488a489848babd04012910f0036c16036c1403")
    put(0xEA31, "4c81ea")
    put(0xEA81, "68a868aa6840")
    put(0xFFD2, "8d000460")
    put(0xFFFA, "47e147e148ff")
    return {"kernal": bytes(k)}


def _run(name: str, script: str, frames: int, rom: dict[str, bytes] | None = None) -> Any:
    prg, syms = assembled(name)
    out, images = profile.run(prg, "prg", rom or {}, script, frames)
    return out, images, syms


def test_irq_callee_count_and_frames() -> None:
    out, _img, s = _run("profile_main_irq", "idle", 100)
    assert out["stop"]["reason"] == "frames"
    calls = [t for t in out["transfers"] if t[1] == hx(s["sound"]) and t[2] == "jsr"]
    assert len(calls) == 1 and calls[0][0] == hx(s["irq"] + 1)
    count, first, ranges = out["starts"][hx(s["sound"])]
    assert ranges == [[first, 99]] and count == calls[0][3] == 100 - first
    assert [t for t in out["transfers"] if t[2] == "irq" and t[1] == hx(s["irq"])]


def test_status_line_and_sid_and_sprite() -> None:
    out, _img, s = _run("profile_main_irq", "idle", 20)
    draw = out["writes"][hx(s["dl"] + 2)]  # sta $0400,x
    assert draw["screen"] == list(range(80))
    colour = out["writes"][hx(s["dl"] + 5)]  # sta $d800,x
    assert colour["colour"] == list(range(80))
    snd = s["sound"]
    assert out["writes"][hx(snd + 2)] == {"sid": ["voice1"]}
    assert out["writes"][hx(snd + 5)] == {"sprite": {"0": ["position"]}}
    assert out["writes"][hx(s["tail"])] == {"vic": ["$D020"]}


def test_back_buffer_is_not_the_screen() -> None:
    out, _img, s = _run("profile_backbuffer", "idle", 5)
    for off in (2, 5, 8, 11):  # the four stores of the fill loop
        assert hx(s["fill"] + off) not in out["writes"]
    shown = out["writes"][hx(s["idle"] - 3)]  # sta $3000 after $D018 = $C5
    assert shown == {"screen": [0]}


def test_rom_writes_count_for_the_calling_site() -> None:
    out, _img, s = _run("profile_chrout", "idle", 100, standin_kernal())
    assert out["writes"][hx(s["start"] + 2)] == {"screen": [0], "via_rom": True}
    assert out["writes"][hx(s["fire"] - 6)] == {"screen": [0], "via_rom": True}
    # the KERNAL's interrupt came 99 times; what the ROM wrote after its RTI is still the call's
    assert sum(t[3] for t in out["transfers"] if t[2] == "irq") == 99
    assert "rom" not in out["writes"]


def test_an_early_stop_leaves_the_other_scripts_running() -> None:
    prg, s = assembled("profile_chrout")
    prof, hit = profile_store.profile(prg, "prg", None, standin_kernal(), "0" * 64,
                                      ["idle", "fire"], 20)  # fmt: skip
    assert not hit
    idle, fire = prof.obj["runs"]
    assert idle["stop"]["reason"] == "frames" and idle["ran"] == 20
    assert fire["stop"]["reason"] == "unloaded" and fire["stop"]["pc"] == hx(s["fire"])


def test_pictures_at_mode_change_interval_and_end() -> None:
    out, images, _s = _run("profile_bitmap_switch", "idle", 120)
    got = [(p["frame"], p["why"], p["mode"]) for p in out["pictures"]]
    assert got == [
        (30, "mode", "bitmap hires"),
        (50, "interval", "bitmap hires"),
        (100, "interval", "bitmap hires"),
        (119, "end", "bitmap hires"),
    ]
    assert sorted(images) == [f"idle-{f}.png" for f in (100, 119, 30, 50)]


def test_a_still_screen_saves_one_picture() -> None:
    out, images, _s = _run("profile_main_irq", "idle", 120)
    assert [p["frame"] for p in out["pictures"]] == [50]
    assert out["equal"] == 2 and len(images) == 1


def test_the_profile_file_is_the_same_bytes_and_cached(tmp_path: Path) -> None:
    prg, _s = assembled("profile_main_irq")
    sha = "1" * 64
    one, hit1 = profile_store.profile(prg, "prg", None, {}, sha, ["idle", "fire"], 30)
    two, hit2 = profile_store.profile(prg, "prg", None, {}, sha, ["idle", "fire"], 30)
    assert (hit1, hit2) == (False, True)
    profile_store.save(one, tmp_path / "a")
    profile_store.save(two, tmp_path / "b")
    for f in ("profile.json.gz", "pictures/idle-29.png"):
        assert (tmp_path / "a" / f).read_bytes() == (tmp_path / "b" / f).read_bytes()
    _p, hit3 = profile_store.profile(prg, "prg", None, {}, sha, ["idle"], 30)
    assert not hit3  # another set of scripts
    obj = json.loads(gzip.decompress((tmp_path / "a" / "profile.json.gz").read_bytes()))
    assert [r["script"] for r in obj["runs"]] == ["idle", "fire"]


def test_a_changed_machine_module_changes_the_key(tmp_path: Path) -> None:
    pkg = Path(profile_store.__file__).resolve().parents[1]
    copy = tmp_path / "rc64"
    shutil.copytree(pkg, copy, ignore=shutil.ignore_patterns("__pycache__"))

    def changed(rel: str) -> str:
        f = copy / rel
        f.write_text(f.read_text() + "\n# changed\n")
        profile_store.machine_hash.cache_clear()
        return profile_store.machine_hash(copy)

    profile_store.machine_hash.cache_clear()
    before = profile_store.machine_hash(copy)
    assert "rc64.show" not in profile_store.closure(package=copy)
    assert changed("show.py") == before  # outside the machine
    assert changed("cpu/core.py") != before
    profile_store.machine_hash.cache_clear()


def test_the_key_holds_every_kb_table_the_machine_reads() -> None:
    files = profile_store.closure()
    assert "rc64.cpu.core" in files and "rc64.trace.timed" in files
    tables, _records, loose = profile_store.kb_reads(files)
    assert not loose, f"KB table reads the key cannot name: {loose}"
    assert "post_boot" in tables


def test_rc64_profile_command(capsys: pytest.CaptureFixture[str]) -> None:
    from rc64 import cli

    r = run("profile_main_irq")
    ws = r.ws.root
    assert cli.main(["profile", str(ws), "--frames", "20", "--script", "idle"]) == 0
    assert "ran;" in capsys.readouterr().out
    assert cli.main(["profile", str(ws), "--frames", "20", "--script", "idle"]) == 0
    assert "read from the cache" in capsys.readouterr().out
    assert (ws / ".rc64" / "profile" / "profile.json.gz").is_file()
    assert cli.main(["profile", str(ws), "--drop"]) == 0
    assert not (ws / ".rc64" / "profile").exists()
    with pytest.raises(SystemExit):
        cli.main(["profile", "--help"])
    text = capsys.readouterr().out
    assert all(o in text for o in ("--script", "--frames", "--drop"))


def test_a_basic_line_at_0801_in_a_prg_loaded_at_0800() -> None:
    prg, s = assembled("basic_at_0800")
    assert prg[:3] == b"\x00\x08\x00"
    out, _img, _s = _run("basic_at_0800", "idle", 3)
    assert hx(s["start"]) in out["starts"] and "$0800" not in out["starts"]
    assert out["writes"][hx(s["start"] + 2)] == {"vic": ["$D020"]}


def test_a_title_that_waits_for_space_is_left_under_keys() -> None:
    idle, _img, s = _run("profile_keys", "idle", 60)
    keys, _img, _s = _run("profile_keys", "keys", 60)
    assert hx(s["game"]) not in idle["starts"]
    count, first, _ranges = keys["starts"][hx(s["game"])]
    assert first == 40 and count > 0


@pytest.mark.skipif(not {"basic", "kernal"} <= set(roms.locate().images), reason="no ROM images")
def test_return_at_ready_runs_what_the_boot_wrote() -> None:
    # the program returns to BASIC; RETURN at READY (frame 80) runs CHRGET at $0073, which the
    # boot copied there: no `unloaded` stop
    out, _img, _s = _run("profile_back_to_basic", "keys", 120, roms.locate().images)
    assert out["stop"]["reason"] == "frames", out["stop"]


@pytest.mark.skipif(not {"basic", "kernal"} <= set(roms.locate().images), reason="no ROM images")
def test_a_title_that_waits_for_a_function_key() -> None:
    # The keys run presses the keys the program tests (RUN/STOP, then F7), each
    # once, and may run on past the frames asked while new code runs
    rom = roms.locate().images
    idle, _img, s = _run("profile_fkeys", "idle", 60, rom)
    keys, _img, _s = _run("profile_fkeys", "keys", 60, rom)
    game = hx(s["game"])
    assert game not in idle["starts"]
    assert keys["events"]["source"] == "keys:stop,f7"
    pressed = [k for e in keys["events"]["events"] for k in e.get("keys_down", [])]
    assert pressed == ["stop", "f7"] and "space" not in pressed
    assert keys["starts"][game][1] >= 80
    assert 60 < keys["ran"] <= keys["frames"] <= 60 * profile.REACH
    assert keys["stop"]["reason"] == "frames"


def test_the_old_keys_when_nothing_is_tested() -> None:
    out, _img, _s = _run("profile_main_irq", "keys", 60)
    assert out["events"]["source"] == "keys" and out["frames"] == 60 and out["ran"] == 60


def test_long_runs_space_their_pictures() -> None:
    assert profile.picture_interval(500) == 50
    assert profile.picture_interval(4000) == 200
    assert profile.picture_interval(4001) == 250
