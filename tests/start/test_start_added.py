"""What an earlier stage changed and added, as facts, source comments and packet lines,
on a release that hooks a routine of its own into the game."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent), str(HERE.parent / "trace")]
import releases as R  # noqa: E402
from emulator_trap import no_emulator  # noqa: E402, F401
from releases import quick  # noqa: E402, F401

from conftest import needs_kickass  # noqa: E402
from rc64 import earlier, show  # noqa: E402
from rc64.ai import docs_packet, overview_packet  # noqa: E402
from rc64.analyze.finish.earlier_stage import spelled  # noqa: E402
from rc64.cli import main  # noqa: E402
from rc64.cpu.decode import decode  # noqa: E402
from rc64.facts import Facts  # noqa: E402
from rc64.store.workspace import Workspace  # noqa: E402

pytestmark = needs_kickass


def build(tmp: Path, data: bytes, *keys: str) -> Workspace:
    (tmp / "r.prg").write_bytes(data)
    ws = tmp / "ws"
    press = [x for k in keys for x in ("--press", k)]
    assert main(["init", str(ws), str(tmp / "r.prg")]) == 0
    assert main(["start", str(ws), *press, "--at", "2000"]) == 0
    for cmd in ("analyze", "build", "verify"):
        assert main([cmd, str(ws)]) == 0, cmd
    return Workspace.find(ws)


@pytest.fixture(scope="module")
def hooked(tmp_path_factory: pytest.TempPathFactory) -> Workspace:
    with pytest.MonkeyPatch.context() as mp:
        from rc64.start import idle, vice  # noqa: PLC0415

        mp.setattr(vice, "pictures", lambda *a, **k: ([], "no emulator in tests"))
        mp.setattr(idle, "FRAMES", (10,))
        return build(tmp_path_factory.mktemp("hooked"), R.release(hook=True), "space")


def source(ws: Workspace) -> str:
    files = [ws.root / "main.asm", *(ws.root / "src").rglob("*.asm")]
    return "\n".join(p.read_text() for p in files)


def test_the_changed_call_and_the_added_routine_are_facts(hooked: Workspace) -> None:
    sym = R.game()[1]
    f = Facts.load(hooked)
    (c,) = f.of("earlier_change")
    assert c.data["start"] == f"${sym['call']:04X}" and c.authority == "derived"
    assert c.data["was"] == [f"jsr ${sym['level']:04X}"]
    assert c.data["now"] == [f"jsr ${R.HOOKED:04X}"]
    assert c.data["by"] and all(b.startswith("$01") for b in c.data["by"])
    (a,) = f.of("added_code")
    assert a.data["routines"][0] == f"r:${R.HOOKED:04X}" and a.authority == "inferred"
    # (the game's own level routine is behind the hook and is not taken for added)
    assert [s for s, _e in a.data["ranges"]] == [f"${R.HOOKED:04X}"]
    assert c.id in a.supports


def test_the_source_says_what_was_there_and_what_was_added(hooked: Workspace) -> None:
    text = source(hooked)
    lines = text.splitlines()
    (i,) = [i for i, x in enumerate(lines) if "Changed by an earlier stage" in x]
    assert "was jsr " in lines[i] and lines[i + 1].split("//")[0].split()[0] == "jsr"
    assert text.count("Not the program's own code") == 1


def test_the_packets_say_so_and_a_workspace_without_has_nothing(
    hooked: Workspace, tmp_path: Path
) -> None:
    f = Facts.load(hooked)
    got = show.routine(hooked, R.HOOKED)
    assert "not the program's own" in got and "this routine was added" in got
    for text in (overview_packet.build(hooked, f), docs_packet.build(hooked, f, "workings")):
        assert "## not the program's own" in text and "[added_code:" in text

    ws = build(tmp_path, R.release(), "space")
    g = Facts.load(ws)
    assert not g.of("earlier_change") and not g.of("added_code")
    assert earlier.program_lines(g) == []
    assert "earlier stage" not in source(ws)


def test_a_changed_instruction_with_nothing_added(tmp_path: Path) -> None:
    """The trainer's patch: a `DEC` made a `LDA` leads nowhere new."""
    ws = build(tmp_path, R.release(True), "space", "y")
    f = Facts.load(ws)
    (c,) = f.of("earlier_change")
    assert (c.data["was"], c.data["now"]) == (["dec $30"], ["lda $30"])
    assert not f.of("added_code")


def test_an_instruction_is_spelled_with_its_mode() -> None:
    def said(*raw: int) -> str:
        return spelled(decode(lambda a: (*raw, 0, 0)[a - 0x1000], 0x1000))

    assert said(0xB1, 0x04) == "lda ($04),y" and said(0xBD, 0x00, 0x20) == "lda $2000,x"
    assert said(0xA9, 0x07) == "lda #$07" and said(0xD0, 0x02) == "bne $1004"
    assert said(0x6C, 0x14, 0x03) == "jmp ($0314)" and said(0x60) == "rts"
