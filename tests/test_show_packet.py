"""The context packet of `rc64 show routine` and the text in `rc64 show data`
 on `ctx_print.asm` (a printer called with four message numbers and one unknown) and
`ctx_cells.asm` (one cell per use shape, three routines of one shape)."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from conftest import needs_kickass
from programs import run
from rc64 import show, show_data, show_profile
from rc64.analyze.util import hx
from tracehelp import with_profile

pytestmark = needs_kickass

GOLDEN = Path(__file__).parent / "data" / "golden"


def _golden(name: str, text: str) -> None:
    path = GOLDEN / name
    if os.environ.get("RC64_UPDATE_GOLDEN"):
        path.write_text(text)
    assert path.is_file(), f"missing golden file {path} (set RC64_UPDATE_GOLDEN=1)"
    assert text == path.read_text(), f"{name} differs from its golden file"


def _section(text: str, name: str) -> list[str]:
    lines = text.splitlines()
    head = next(i for i, ln in enumerate(lines) if ln.startswith(f";   --- {name}"))
    out = [lines[head]]
    for ln in lines[head + 1 :]:
        if ln.startswith(";   --- "):
            break
        out.append(ln)
    return out


def test_ctx_print_packet() -> None:
    r = run("ctx_print")
    assert r.gate == "PASS"
    text = show.routine(r.ws, r.sym("print"))
    _golden("ctx_print.print.show", text + "\n")
    # the banner: cells equal in all five contexts once, A per context
    assert text.count("$D011=$1B") == 1
    assert ";     regs A=$02  flags N0D0I0Z0" in text
    called = "\n".join(_section(text, "called with"))
    assert "$081A in sub_080e  A=$02  [inferred]" in called
    assert 'screen_data "GET READY"' in called
    assert "words unknown 1" in called  # the keyboard-port site reaches nothing
    assert _section(text, "same shape") == [";   --- same shape  -"]
    assert _section(text, "open questions") == [";   --- open questions  -"]
    caller = show.routine(r.ws, r.sym("start"))
    assert "$0815 -> sub_0829  A=$01" in "\n".join(_section(caller, "calls"))


def test_ctx_print_show_data() -> None:
    r = run("ctx_print")
    text = show_data.data(r.ws, hx(r.sym("m2")))
    _golden("ctx_print.m2.data", text + "\n")
    assert '"GET READY"  terminator $00' in text
    assert "$081A in sub_080e -> sub_0829  A=$02  word" in text


def test_ctx_cells_packet() -> None:
    r = run("ctx_cells")
    text = show.routine(r.ws, r.sym("frame"))
    _golden("ctx_cells.frame.show", text + "\n")
    cells = "\n".join(_section(text, "cells"))
    assert "counter(step_1, 1 site)" in cells and "flag(pair_0_1, 4 sites)" in cells
    assert "webs local sub_08c6; local sub_08d0; local sub_08da" in cells
    # `tog` is read two ways: the open reading prints with every candidate and its sites
    tog = hx(r.sym("tog"))
    i = cells.index(f";     {tog} ")
    assert "open: which reading holds: flag, counter" in cells[i:]
    assert "flag pair_0_1 at" in cells[i:] and "counter step_1 at" in cells[i:]
    assert "phase steady (reason loop" in "\n".join(_section(text, "context"))
    assert _section(text, "same shape") == [";   --- same shape  -"]
    nb = "\n".join(_section(text, "data neighbours"))
    assert "reads        irq_090b" in nb


def test_a_family_lists_the_other_members() -> None:
    r = run("ctx_cells")
    text = show.routine(r.ws, r.sym("s1"))
    fam = _section(text, "same shape")
    assert len(fam) == 4 and "3 members" in fam[1]
    assert {ln.split()[1] for ln in fam[2:]} == {
        f"sub_{r.sym('s2'):04x}",
        f"sub_{r.sym('s3'):04x}",
    }


def test_the_summary_names_its_havoc_sources() -> None:
    """A summary that havocs prints each cause; "may write anywhere" only
    where the reach is every cell."""
    r = run("havoc_reach")
    assert r.gate == "PASS"
    low = show.routine(r.ws, r.sym("low"))
    _golden("havoc_reach.low.show", low + "\n")
    summary = "\n".join(_section(low, "summary"))
    assert "anywhere" not in summary
    assert "writes through pointers, only $0400-$07FF (screen $0400), $0C00-$0FFF" in summary
    cl = hx(r.sym("cl"))
    assert f"{cl} in sub_{r.sym('clear'):04x}  sta (" in summary and "reach $0400-$07FF" in summary
    both = "\n".join(_section(show.routine(r.ws, r.sym("both")), "summary"))
    assert "may write anywhere (havoc)" in both
    inc = hx(r.sym("st") + 5)
    assert f"stored unknown at {inc}" in both


@pytest.fixture
def _cache(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RC64_CACHE_DIR", str(tmp_path / "cache"))


@pytest.mark.usefixtures("_cache")
def test_seen_running() -> None:
    r = with_profile(run("profile_main_irq"), 60)
    move = _section(show.routine(r.ws, r.sym("move")), "seen running")
    assert move[1].startswith(";     rc64's timed machine")
    assert move[2] == ";     idle: not seen"
    assert move[3].startswith(";     joystick: first frame ") and "calls" in move[3]
    assert move[4].startswith(";     fire: first frame 0, active in ")
    assert move[5] == ";     wrote sprite 1 position"
    hud = "\n".join(_section(show.routine(r.ws, r.sym("hud")), "seen running"))
    assert ";     wrote -" in hud
    assert ";     with callees screen row 0 cols 30-35 (6 cells)" in hud
    bare = run("profile_main_irq")
    assert _section(show.routine(bare.ws, bare.sym("move")), "seen running") == [
        ";   --- seen running  -"
    ]


@pytest.mark.usefixtures("_cache")
def test_show_pictures() -> None:
    r = with_profile(run("profile_bitmap_switch"), 60, scripts=("idle", "fire"))
    lines = show_profile.pictures(r.ws).splitlines()
    pics = [ln for ln in lines if "@" in ln]
    assert [ln.split()[0] for ln in pics] == [
        "idle@30", "idle@50", "idle@59", "fire@30", "fire@50", "fire@59"
    ]  # fmt: skip
    assert ".rc64/profile/pictures/idle-30.png" in pics[0] and "mode  bitmap hires" in pics[0]
    assert all((r.ws.root / f).is_file() for f in (ln.split("  ")[3] for ln in pics))


def test_known_algorithms() -> None:
    """known-algorithms spec: a routine's matches with rules, inputs and outputs; a caller's
    line naming the callee that matches; `-` with neither."""
    r = run("algorithms/mul_shift_add")
    text = "\n".join(_section(show.routine(r.ws, r.sym("mult")), "known algorithms"))
    assert ";   --- known algorithms (inferred)" in text
    assert ";     multiply_8x8 shift_add  at loop $0834  shape of" in text
    assert ";       multiplier_shift: $0834" in text
    assert "in multiplicand zp_fb,zp_fc" in text and "multiplier zp_fd" in text
    assert text.endswith("out product A,Y")
    caller = _section(show.routine(r.ws, r.sym("start")), "known algorithms")
    assert caller[1:] == [";     callees: sub_0820 multiply_8x8"]
    plain = run("ctx_print")
    assert _section(show.routine(plain.ws, plain.sym("print")), "known algorithms") == [
        ";   --- known algorithms (inferred)  -"
    ]
