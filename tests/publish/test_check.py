"""The publish check: a small release that passes, and one test per refusal."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import pytest

from conftest import needs_kickass
from rc64 import verify
from rc64.publish import check
from rc64.render import png

MAIN = """// X: a Commodore 64 program
#import "src/a.asm"
"""
CODE = """.label EXTCOL = $d020
*=$c000
// Waits for the raster line, then colors the border.
start:
    inc EXTCOL                          // a stripe: the ROM at $A000-$BFFF is not used
    jmp start
"""
EXACT = bytes((0x00, 0xC0, 0xEE, 0x20, 0xD0, 0x4C, 0x00, 0xC0))


def picture(colors: int = 2) -> bytes:
    return png.encode([bytearray((x // 4) % colors for x in range(40)) for _y in range(20)])


@pytest.fixture
def rel(tmp_path: Path) -> Path:
    root = tmp_path / "x"
    for d in ("src", "docs/images", "resources"):
        (root / d).mkdir(parents=True)
    (root / "main.asm").write_text(MAIN)
    (root / "src/a.asm").write_text(CODE)
    (root / "x.prg").write_bytes(EXACT)
    (root / "docs/images/one.png").write_bytes(picture())
    (root / "docs/WORKINGS.md").write_text("# Works\n\n![one](images/one.png)\n\n## A part\n")
    (root / "resources/README.md").write_text("# Pictures\n")
    (root / "README.md").write_text(
        "# X\n\nSee [how](docs/WORKINGS.md#a-part) and [pictures](resources/README.md).\n\n"
        f"SHA-256 of `x.prg` from the unchanged source: `{verify.sha256(EXACT)}`\n\n"
        "## How this was made\n\nWith rc64.\n\n[^1]: a note\n")  # fmt: skip
    return root


def rules(root: Path) -> set[str]:
    return {p.rule for p in check.directory(root)}


def test_a_sound_release_passes(rel: Path) -> None:
    assert check.directory(rel) == []


def add(path: str, text: str) -> Callable[[Path], None]:
    def edit(root: Path) -> None:
        p = root / path
        p.parent.mkdir(exist_ok=True)
        p.write_text((p.read_text() if p.exists() else "") + text)

    return edit


@pytest.mark.parametrize(
    ("rule", "edit"),
    [
        ("link", add("README.md", "\n[x](docs/NONE.md)\n")),
        ("link", add("README.md", "\n[x](docs/WORKINGS.md#no-such)\n")),
        ("link", add("README.md", "\n[x](../../outside.md)\n")),
        ("unreferenced", add("docs/LOST.md", "# Lost\n")),
        ("unreferenced", add("resources/lost.txt", "x\n")),
        ("private", add("docs/WORKINGS.md", "\nsee .claude/skills\n")),
        ("private", add("docs/WORKINGS.md", "\n/home/someone/project\n")),
        ("private", add("src/a.asm", "\n// ask someone@example.org\n")),
        ("private", add("docs/WORKINGS.md", "\nfrom the transcript\n")),
        ("tool_word", add("docs/WORKINGS.md", "\nrc64 says so\n")),
        ("tool_word", add("src/a.asm", "\n// as the packet shows\n")),
        ("tool_name", add("src/a.asm", "\nsub_c100:\n    rts\n")),
        ("open", add("src/a.asm", "\n// ??? why\n")),
        ("open", add("docs/WORKINGS.md", "\n## Still open\n")),
        ("open", add("docs/WORKINGS.md", "\nWhat it counts is not known.\n")),
        ("open", add("src/a.asm", "\n// 5 bytes whose purpose is unclear\n")),
        ("link", add("docs/WORKINGS.md", "\nSee MEMORY_MAP.md for more.\n")),
        ("address", add("src/a.asm", "\n    rts  // back to $C012\n")),
        ("unprocessed", add("unprocessed/raw.asm", "    rts\n")),
    ],
)  # fmt: skip
def test_refusals(rel: Path, rule: str, edit: Callable[[Path], None]) -> None:
    edit(rel)
    assert rules(rel) == {rule}


def test_a_picture_that_shows_nothing(rel: Path) -> None:
    (rel / "docs/images/one.png").write_bytes(picture(1))
    assert rules(rel) == {"picture"}
    (rel / "docs/images/one.png").write_bytes(b"no picture")
    assert rules(rel) == {"picture"}


def test_the_program_text_of_a_quoted_string_is_not_prose(rel: Path) -> None:
    add("src/a.asm", '\n    .text "RC64 // ???"\n')(rel)
    assert rules(rel) == set()


@needs_kickass
def test_the_build_from_the_directory_alone(rel: Path) -> None:
    assert check.rebuilt(rel, EXACT) == []
    (rel / "src/a.asm").write_text(CODE.replace("inc", "dec"))
    bad = check.rebuilt(rel, EXACT)[0]
    assert bad.rule == "build" and "$C000" in bad.text
    (rel / "src/a.asm").write_text("    nonsense\n")
    assert check.rebuilt(rel)[0].rule == "build"


@pytest.mark.parametrize("path", ["src/a.asm", "assets/b.asm", "docs/TERMINOLOGY.md", "README.md"])
def test_nothing_open_in_any_text(tmp_path: Path, path: str) -> None:
    p = tmp_path / path
    p.parent.mkdir(parents=True, exist_ok=True)
    c = "// " if path.endswith(".asm") else ""
    p.write_text(f"{c}Most likely the lane's speed.\n{c}What reads it is not\n{c}known.\n")
    assert [(x.file, x.line, x.rule) for x in check.unsettled(tmp_path)] == [(path, 3, "open")]


@pytest.mark.parametrize("page", ["MEMORY_MAP.md", "DATA_FORMATS.md", "SOUND.md"])
def test_a_page_of_the_workspace_has_no_place(page: str) -> None:
    from rc64.publish import standard  # noqa: PLC0415

    bad = standard.differs(["README.md", ".gitignore", "main.asm", f"docs/{page}"], "x")
    assert (f"docs/{page}") in [f for f, _why in bad]


def test_an_operand_that_is_a_number(rel: Path) -> None:
    (rel / "src/a.asm").write_text(CODE.replace("inc EXTCOL", "sta $2000,y"))
    assert "bare_address" in rules(rel)
    (rel / "src/a.asm").write_text(CODE.replace("inc EXTCOL", "sta data__shapes+$40,y"))
    assert "bare_address" not in rules(rel)
