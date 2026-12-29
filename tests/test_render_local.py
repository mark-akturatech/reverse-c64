"""Local labels in the readable tree (multi-labels): which labels become `!loop`, `!next`, `!skip`
and `!return`, how clashes settle, comments that name one, `// fall through`, and plain bytes:
`.fill` runs and the few bytes nobody explains. Every build is byte-identical."""

from __future__ import annotations

import json
import re
import shutil
from pathlib import Path
from typing import Any

import pytest

from conftest import needs_kickass
from programs import Ran, run
from rc64 import lint, pipeline, verify
from rc64.analyze.util import hx
from rc64.render import byte_rows, local, tree
from rc64.semantics import setter
from rc64.store.workspace import Workspace

pytestmark = needs_kickass


def _ws(tmp_path: Path, sem: dict[str, Any] | None = None,
        names: dict[str, str] | None = None) -> tuple[Ran, Workspace]:  # fmt: skip
    """The program built with `sem` (keys `r:name` and addresses `@name` by the source's names)
    and `names` set on its labels."""
    r = run("local_labels")
    shutil.copytree(r.ws.root, tmp_path / "ws")
    ws = Workspace(tmp_path / "ws")
    text = re.sub(r"@(\w+)", lambda m: hx(r.sym(m.group(1))), json.dumps(sem or {}))
    ws.semantics_path.write_text(text)
    for key, name in (names or {}).items():
        kind, _, at = key.partition(":")
        setter.apply(ws, "label", f"{kind}:{hx(r.sym(at))}", name)
    pipeline.analyze(ws)
    pipeline.build(ws)
    assert pipeline.verify_workspace(ws).result.status is verify.Status.PASS
    return r, ws


def _text(ws: Workspace, root: str = "") -> str:
    return (ws.root / root / "src" / "program.asm").read_text()


def _routine(ws: Workspace, r: Ran, name: str, root: str = "") -> str:
    """The rendered lines from a routine's label to the next routine's."""
    at, text = r.sym(name), _text(ws, root)
    body = text[text.index(f"sub_{at:04x}:") :]
    return re.split(r"\n(?=sub_|dat_)", body)[0]


def _code(text: str) -> list[str]:
    return [ln.split("//")[0].strip() for ln in text.splitlines() if ln.split("//")[0].strip()]


def test_names_come_from_the_shape(tmp_path: Path) -> None:
    r, ws = _ws(tmp_path)
    assert _code(_routine(ws, r, "counted"))[1:] == [
        "ldx #$05", "!loop:", "lda $0700,x", "beq !next+", "cmp #$07", "bne !skip+", "lda #$01",
        "!skip:", "sta $0400,x", "inc EXTCOL", "!next:", "dex", "bpl !loop-", "rts",
    ]  # fmt: skip
    got = _code(_routine(ws, r, "nested"))
    assert got[2] == "!outer_loop:" and "bne !loop-" in got and "bne !outer_loop-" in got
    # an if/else: the second forward branch passes over the first one's target
    got = _code(_routine(ws, r, "either"))
    assert [x for x in got if "!" in x] == ["beq !skip+", "jmp !next+", "!skip:", "!next:"]
    assert "beq !return+" in _routine(ws, r, "leaves")


def test_labels_reached_from_elsewhere_stay_flat(tmp_path: Path) -> None:
    r, ws = _ws(tmp_path)
    text = _text(ws)
    for name in ("l_shared", "b_patch"):  # (another routine's branch, a patched operand)
        assert f"\nlbl_{r.sym(name):04x}:" in text
    assert pipeline.build(ws).local[1] == (
        "tool-named labels left as they are: 2 (other routine 1, operand 1)"
    )
    assert lint.workspace(ws) == []


def test_the_orig_tree_and_the_label_files_keep_the_flat_names(tmp_path: Path) -> None:
    r, ws = _ws(tmp_path)
    at = r.sym("c_loop")
    orig = _text(ws, "build/orig")
    assert "!" not in orig.replace("!=", "") and f"bpl lbl_{at:04x}" in orig
    assert re.search(
        rf"^al C:0?{at:x} \.lbl_{at:04x}$", (ws.build_dir / "main.vs").read_text(), re.M
    )
    lm = json.loads((ws.build_dir / "linemap.json").read_text())
    (e,) = [m for m in lm if m.get("name") == f"lbl_{at:04x}"]
    assert e["label"] == "!loop" and e["start"] == e["end"] == hx(at)
    assert _text(ws).splitlines()[e["line"] - 1] == "!loop:"
    assert pipeline.build_static(ws).result.status is verify.Status.PASS
    assert "!loop:" in (ws.build_dir / "static" / "src" / "program.asm").read_text()


def test_a_name_that_says_something_stays(tmp_path: Path) -> None:
    names = {"r:counted": "count_cells", "l:c_loop": "count_cells_loop",
             "l:c_skip": "store_cell", "l:l_return": "return_from_keyboard",
             "l:e_join": "return_result", "l:c_next": "count_cells_skip"}  # fmt: skip
    _r, ws = _ws(tmp_path, names=names)
    text = _text(ws)
    # they repeat the routine and the shape
    assert "bpl !loop-" in text and "beq !return+" in text
    assert "return_from_keyboard" not in text and "count_cells_loop" not in text
    # these say something, or say another thing than the code's shape
    assert "bne store_cell" in text and "\nstore_cell:" in text
    assert "\nreturn_result:" in text and "\ncount_cells_skip:" in text
    assert "return_from_keyboard:" in _text(ws, "build/orig")


def test_what_a_name_restates() -> None:
    assert local.restates("return_from_move_player_x", "move_player_x")
    assert local.restates("draw_row_loop", "draw_row") and local.restates("loop", "draw_row")
    for name in ("check_next_piece", "mix_in_timers", "return_without_item", "draw_tile_loop"):
        assert not local.restates(name, "draw_row")


def test_comments_describe_a_replaced_label(tmp_path: Path) -> None:
    sem = {
        "r:@counted": {
            "header": "Runs lbl_c until done; the lbl_n label is the step.",
            "comments": {"@c_next": "lbl_n: last step", "@c_skip": "back to `lbl_c` soon"},
            "blocks": {"@c_loop": "lbl_c reads one cell and lbl_n steps."},
        },
        "r:@nested": {"header": "Clears what lbl_c in the first routine left, then lbl_i."},
    }
    raw = json.dumps(sem)
    r = run("local_labels")
    for short, name in (("lbl_c", "c_loop"), ("lbl_n", "c_next"), ("lbl_i", "n_inner")):
        raw = raw.replace(short, f"lbl_{r.sym(name):04x}")
    sem = json.loads(raw)
    _r, ws = _ws(tmp_path, sem)
    text = _text(ws)
    assert "// Runs the loop until done; the next step is the step." in text
    assert "// This loop reads one cell and the next step below steps." in text
    assert "// This next step: last step" in text and "// back to the loop above soon" in text
    routine = f"sub_{r.sym('counted'):04x}"
    assert f"// Clears what the loop in {routine} in the first routine left, then the loop." in text
    loop = f"lbl_{r.sym('c_loop'):04x}"
    assert loop not in text and f"back to `{loop}` soon" in _text(ws, "build/orig")
    kept = json.loads(ws.semantics_path.read_text())["r:" + hx(r.sym("counted"))]
    assert loop in kept["header"]  # (the stored prose is not touched)


@pytest.mark.parametrize("said", ["the operand at {n}+1", "{n}'s count", "`bne {n}` again",
                                  "from {n}-3 on"])  # fmt: skip
def test_a_mention_no_phrase_fits_keeps_the_label(tmp_path: Path, said: str) -> None:
    n = f"lbl_{run('local_labels').sym('c_loop'):04x}"
    _r, ws = _ws(tmp_path, {"r:@counted": {"blocks": {"@c_skip": said.format(n=n)}}})
    text = _text(ws)
    assert f"\n{n}:" in text and f"bpl {n}" in text and said.format(n=n) in text
    assert any(n in ln for ln in pipeline.build(ws).local)


def test_fall_through_is_marked(tmp_path: Path) -> None:
    r, ws = _ws(tmp_path)
    for root in ("", "build/orig"):
        assert _text(ws, root).count("// fall through") == 1
    lines = _text(ws).splitlines()
    i = lines.index("    // fall through")
    assert "sta $0602" in lines[i - 1] and lines[i + 1] == ""
    assert lines[i + 2] == f"sub_{r.sym('leaves'):04x}:"


def test_fall_through_into_another_module(tmp_path: Path) -> None:
    sem = {f"r:@{n}": {"module": m} for n, m in (("start", "game"), ("runs_on", "game"),
                                                 ("leaves", "input"))}  # fmt: skip
    r, ws = _ws(tmp_path, sem)
    game = (ws.root / "src" / "game.asm").read_text()
    assert f"    // fall through to input.sub_{r.sym('leaves'):04x}\n" in game


def test_long_runs_of_one_value_are_a_fill() -> None:
    data = bytes([1, 0, 2, *[0] * 40, 3, *[7] * 15])
    got = list(byte_rows.split(data.__getitem__, 0, len(data)))
    assert got[0] == (0, 3, ".byte $01,$00,$02") and got[1] == (3, 43, ".fill 40, $00")
    assert got[2][2].startswith(".byte $03,$07") and got[2][1] == len(data)
    assert list(byte_rows.split(data.__getitem__, 5, 5)) == []


def test_a_few_unexplained_bytes_sit_in_the_file_around_them(tmp_path: Path) -> None:
    def item(s: int, e: int, cls: str, file: str) -> tree.Item:
        return tree.Item(s, e, f"x:{s}", cls, file, file)

    one, two, far = (item(s, e, "unknown", tree.UNKNOWN)
                     for s, e in ((10, 11), (20, 80), (90, 92)))  # fmt: skip
    items = [
        item(0, 10, "code", "src/game.asm"),
        one,
        item(11, 20, "data", tree.RESOURCES),
        two,
        item(80, 90, "data", tree.RESOURCES),
        far,
        item(92, 99, "code", "src/sound.asm"),
    ]
    tree._place_leftovers(items, False)
    assert one.container == "src/game.asm" and two.container == tree.UNKNOWN
    assert far.container == "src/sound.asm"  # (a module before the resources)
    _r, ws = _ws(tmp_path)
    assert "unprocessed/" not in (ws.root / "main.asm").read_text()
    assert "// purpose not known" in _text(ws)
