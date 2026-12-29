"""Semantics prose in the rendered source: headers between dividers, block descriptions above
their instruction, inline comments on their line, and the 120-column rule (house style, Line
width): blocks wrap, inline comments never do; bytes never change."""

from __future__ import annotations

import json
import re
import shutil
from pathlib import Path

from conftest import needs_kickass
from programs import run
from rc64 import pipeline, verify
from rc64.analyze.util import hx
from rc64.facts import Facts
from rc64.render import prose
from rc64.semantics import setter
from rc64.semantics.naming import Refused
from rc64.store.workspace import Workspace

LONG = (
    "The routine walks the whole first screen page and writes a space into every cell, so the "
    "next screen starts clean; it runs before anything else is drawn and takes about a frame."
)


class Lines:
    """The orig tree's lines (`lines`) and the readable tree's (`readable`)."""

    def __init__(self) -> None:
        self.lines: list[str] = []
        self.readable: list[str] = []
        self.spans: list[tuple[int, int, str]] = []

    def emit(self, _file: str, text: str | None, s: int | None = None, e: int | None = None,
             obj: str | None = None, orig: str | None = "same",
             **_how: object) -> None:  # fmt: skip
        if text is not None:
            self.readable.append(text)
        o = text if orig == "same" else orig
        if o is not None:
            self.lines.append(o)
        if s is not None and e is not None and obj is not None:
            self.spans.append((s, e, obj))


def test_blocks_wrap_and_items_continue_under_their_text() -> None:
    got = prose.wrap(f"{LONG}\nNotes:\n- {LONG}", "    ")
    assert all(len(ln) <= prose.WIDTH for ln in got)
    assert got[0].startswith("    // The routine") and got[1].startswith("    // ")
    item = got.index(next(ln for ln in got if ln.startswith("    // - ")))
    assert got[item + 1].startswith("    //   ") and not got[item + 1].startswith("    //    ")
    assert " ".join(ln.removeprefix("    // ").strip() for ln in got[item:]).startswith(f"- {LONG}")
    assert prose.wrap("x" * 130) == ["// " + "x" * 130]  # nothing is cut


def test_a_long_tool_note_becomes_a_block_above_its_line() -> None:
    out = Lines()
    note = "opcode patched by fill_loop+29, " + ", ".join(
        f"operand patched by sub_{i}" for i in range(8)
    )
    prose.code_line(out, "f", "lda #$00", "$1000: A9 00", (0x1000, 0x1002, "c:$1000"), note)
    assert all(len(ln) <= prose.WIDTH for ln in out.lines + out.readable)
    assert out.lines[-1].endswith("// $1000: A9 00") and out.spans == [(0x1000, 0x1002, "c:$1000")]
    assert out.lines[0].startswith("    // opcode patched by fill_loop+29,")
    assert out.readable[-1] == "    lda #$00" and out.readable[:-1] == out.lines[:-1]
    short = Lines()
    prose.code_line(short, "f", "lda #$00", "$1000: A9 00", (0x1000, 0x1002, "c:$1000"), "IRQ")
    assert len(short.lines) == 1 and "IRQ" in short.lines[0] and "$1000: A9 00" in short.lines[0]
    # the readable line has the comment and no address column
    assert short.readable == [short.lines[0].split("IRQ")[0] + "IRQ"]


def test_a_comment_that_fits_only_without_the_column_stays_on_its_line() -> None:
    out = Lines()
    room = prose.inline_room("lda #$00")
    note = "x" * room
    prose.code_line(out, "f", "lda #$00", "$1000: A9 00", (0x1000, 0x1002, "c:$1000"), note)
    assert len(out.readable) == 1 and out.readable[0].endswith(note)
    assert len(out.lines) == 1 and out.lines[0].endswith("$1000: A9 00")  # (past 120: audit only)


@needs_kickass
def test_prose_renders_and_the_bytes_stay(tmp_path: Path) -> None:
    r = run("two_callers_01")
    shutil.copytree(r.ws.root, tmp_path / "ws")
    ws = Workspace(tmp_path / "ws")
    start, show = r.sym("start"), r.sym("show")
    sem = ws.semantics()
    sem[f"r:{hx(start)}"] = {
        "header": f"Starts the program.\nSets:\n- A: the port value\nNotes:\n- {LONG}",
        "blocks": {hx(start): LONG},
        "comments": {hx(start + 2): "port value: all ROMs in"},
    }
    (ws.root / ".rc64" / "semantics.json").write_text(json.dumps(sem))
    pipeline.build(ws)
    text = (ws.root / "build" / "orig" / "src" / "program.asm").read_text().splitlines()
    assert all(len(ln) <= prose.WIDTH for ln in text if "//" in ln and ln.lstrip().startswith("//"))
    at = text.index(f"// {start:04X}")
    assert text[at - 1] == prose.DIVIDER and text[at + 1] == "// Starts the program."
    # written before the rename: shown as `Mutates:`, in the house order
    assert text[at + 2 : at + 4] == ["// Mutates:", "// - A: the port value"]
    end = text.index(prose.DIVIDER, at)
    assert text[end + 2].startswith("    // The routine walks")  # the block, under the label
    line = next(ln for ln in text if "// port value: all ROMs in" in ln)
    assert f" {hx(start + 2)}: " in line  # (the orig tree: the address column)
    assert f"// {hx(show)}" in text
    # the readable tree: the same header with no address line, the comment alone
    readable = (ws.root / "src" / "program.asm").read_text().splitlines()
    head = readable.index("// Starts the program.")
    assert readable[head - 1] == prose.DIVIDER and f"// {start:04X}" not in readable
    line = next(ln for ln in readable if ln.endswith("// port value: all ROMs in"))
    assert hx(start + 2) not in line and len(line) <= prose.WIDTH
    assert not any(
        re.search(r"\$[0-9A-F]{4}", ln) for ln in readable if ln.lstrip().startswith("//")
    )
    assert pipeline.verify_workspace(ws).result.status is verify.Status.PASS


@needs_kickass
def test_an_inline_comment_that_would_wrap_is_refused(tmp_path: Path) -> None:
    r = run("two_callers_01")
    shutil.copytree(r.ws.root, tmp_path / "ws")
    ws = Workspace(tmp_path / "ws")
    rid, at = f"r:{hx(r.sym('start'))}", hx(r.sym("start") + 2)
    room = prose.room_at(Facts.load(ws), r.sym("start") + 2)
    assert room is not None and 60 < room < 90
    setter.apply(ws, "comment", rid, "x " * (room // 2), at)
    try:
        setter.apply(ws, "comment", rid, "port value " * 10, at)
    except Refused as exc:
        assert exc.code == "inline_too_long"
    else:
        raise AssertionError("a comment past column 120 was written")
