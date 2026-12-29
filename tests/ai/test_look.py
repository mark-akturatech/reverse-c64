"""Looking at the running program: moments, a sprite alone, cells, a value
forced at a frame, the stored look replayed. On rc64's own machine, standing in for VICE where a
look has to be stored; no emulator."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from rc64.ai import answers, look, look_sprites, poke_tests
from rc64.probe import backends
from rc64.render import png
from rc64.store.workspace import Workspace
from rc64.trace import inputs

LINE = bytes.fromhex("0b080a009e32303631000000")  # 10 SYS2061
# sprite 1 on at 100, 100, its shape at $0C00 (pointer $30) solid, white; then for ever its color
# from $C000 and a count in $C001
CODE = bytes.fromhex(
    "a9308df907"  # lda #$30, sta $07f9
    "a23ea9ff9d000cca10fa"  # fill the 63 bytes
    "a9648d02d08d03d0"  # x, y
    "a9018d28d08d00c0"  # white, and the cell its color comes from
    "a9028d15d0"  # on
    "ad00c08d28d0ee01c04c3108"
)


@pytest.fixture
def ws(tmp_path: Path) -> Workspace:
    src = tmp_path / "loop.prg"
    src.write_bytes(bytes.fromhex("0108") + LINE + CODE)
    w = Workspace(tmp_path / "ws")
    w.init(src, "prg", None, [])
    return w


def _req(ws: Workspace, **kw: Any) -> dict[str, Any]:
    kw.setdefault("backend", look.QUICK)
    return look.request(ws, inputs.idle_script().to_json(), kw.pop("at", [10, 40]), **kw)


def test_a_sprite_a_cell_and_a_value_forced(ws: Workspace, tmp_path: Path) -> None:
    store = answers.Store(tmp_path / "s.jsonl")
    req = _req(ws, watch=["C001"], force=[(20, "C000", "2")], sprites=[1])
    got, source = look.run(ws, store, req)
    assert source == "live" and not list(store.records())  # (a quick look proves nothing)
    first, last = [x for x in got["looks"] if x["asked"]]
    one = first["sprites"][1]
    assert (one["x"], one["y"], one["pointer"], one["color"]) == (100, 100, 0x30, 1)
    assert look_sprites.in_view(one) and not look_sprites.in_view(first["sprites"][0])
    assert look_sprites.line(one).startswith("sprite 1: on, x 100, y 100, pointer $30")
    assert last["sprites"][1]["color"] == 2 and last["frame"] == 40
    assert any(x["forced"] == [{"cell": "$C000", "value": "$02"}] for x in got["looks"])
    pics = look.pictures(ws, got, [1])
    assert [p.name for p in pics] == ["frame-10.png", "frame-10-sprite-1.png", "frame-40.png",
                                      "frame-40-sprite-1.png"]  # fmt: skip
    _w, _h, rows = png.read(pics[1].read_bytes())
    assert rows[0][0] == 1  # (its shape alone, at the left, is solid white)
    assert not list((ws.dir / "probe").glob("**/look*"))  # its sessions are gone


def test_a_look_that_proves_is_stored_and_replayed(
    ws: Workspace, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setitem(backends.REGISTRY, look.PROOF, backends.REGISTRY[look.QUICK])
    store = answers.Store(tmp_path / "s.jsonl")
    req = _req(ws, at=[10], backend=look.PROOF)
    got, source = look.run(ws, store, req)
    assert source == "live" and look.known(ws, store) == {got["id"]: got}
    monkeypatch.setenv("RC64_AI_MODE", "replay")
    assert look.run(ws, answers.Store(tmp_path / "s.jsonl"), req) == (got, "replay")
    with pytest.raises(poke_tests.TestMiss):
        look.run(ws, store, _req(ws, at=[11], backend=look.PROOF))


def test_what_cannot_be_looked_at_is_refused(ws: Workspace) -> None:
    bads: list[dict[str, Any]] = [
        {"at": []},
        {"at": [look.MAX_FRAMES + 1]},
        {"force": [(40, "C000", "2")]},
        {"watch": ["nothing"]},
    ]
    for bad in bads:
        with pytest.raises(look.LookError):
            _req(ws, **bad)


def test_the_input_goes_on_after_a_forced_frame() -> None:
    evs = [{"frame": 0, "keys": ["a"]}, {"frame": 5, "joy2": ["fire"]}, {"frame": 30, "joy2": []}]
    assert look.shifted(evs, 10) == [{"frame": 0, "joy2": ["fire"], "keys": ["a"]},
                                     {"frame": 20, "joy2": []}]  # fmt: skip
