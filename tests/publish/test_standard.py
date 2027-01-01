"""The one layout of a release (release-layout): the page and the code agree, git pushes no
program."""

from __future__ import annotations

import re
import shutil
from pathlib import Path

import pytest

from conftest import needs_kickass
from rc64.publish import merge, pages, resources, source, standard, write
from rc64.render import png

PAGE = Path(__file__).parents[2] / "docs" / "RELEASE-LAYOUT.md"
HOLDS = {"<module>": "game_flow", "<what>": "playfield", "<name>": "x"}


def tree() -> list[str]:
    """Every path of the page's template, the placeholders filled in."""
    text = PAGE.read_text(encoding="utf-8")
    block = text.split("## Template", 1)[1].split("```")[1]
    out, stack = [], [""]
    for ln in block.strip().split("\n")[1:]:
        m = re.match(r"^([│ ]*)[├└]── (\S+)", ln)
        if not m:
            continue
        depth, name = len(m.group(1)) // 4, m.group(2)
        for k, v in HOLDS.items():
            name = name.replace(k, v)
        stack = [*stack[: depth + 1], name]
        out.append("".join(stack))
    return out


def test_the_page_and_the_code_agree() -> None:
    got = tree()
    files = [f for f in got if not f.endswith("/")]
    assert len(files) > 20 and "docs/WORKINGS.md" in files and "x.prg" in files
    assert standard.differs(files, "x") == []
    # and the other way: every pattern of the code has a line on the page
    dirs = [f + "a-game.png" for f in got if f == "resources/screenshots/"]
    for p in standard.ALLOWED:
        assert any(re.fullmatch(p.replace("{name}", "x"), f) for f in [*files, *dirs]), p
    assert {f"docs/{d}" for d in standard.DOCS} == {f for f in files if f.startswith("docs/")}
    text = PAGE.read_text(encoding="utf-8")
    listed = text.split("## .gitignore", 1)[1].split("##", 1)[0]
    assert set(re.findall(r"`\*(\.\w+)`", listed)) == set(standard.IMAGES)


def test_what_differs_is_listed() -> None:
    files = ["README.md", "main.asm", "x.prg", "docs/MEMORY_MAP.md", "build/main.sym",
             *(f"resources/screenshots/{c}.png" for c in "abcd")]  # fmt: skip
    got = dict(standard.differs(files, "x"))
    assert set(got) == {"docs/MEMORY_MAP.md", "build/main.sym", ".gitignore",
                        "resources/screenshots/d.png"}  # fmt: skip


@needs_kickass
@pytest.mark.skipif(shutil.which("git") is None, reason="git not installed")
def test_git_pushes_the_source_and_never_the_program(tmp_path: Path) -> None:
    root = tmp_path / "x"
    (root / "assets").mkdir(parents=True)
    (root / "main.asm").write_text("*=$1000\n    lda #1\n    rts\n")
    (root / "README.md").write_text("```\njava -jar KickAss.jar main.asm -o x.prg\n```\n")
    (root / ".gitignore").write_text(standard.ignore("x.prg"))
    (root / "x.prg").write_bytes(b"\x00\x10\xa9\x01\x60")
    (tmp_path / "a").mkdir()
    assert standard.git(root, tmp_path / "a", "x") == []
    # the program under another name, a build product, a file the README needs left behind
    (root / "assets/image.bin").write_bytes(b"\x00\x00\xa9\x01\x60")
    (root / ".gitignore").write_text("*.prg\nassets/s*\n")
    (root / "assets/ship.bin").write_bytes(b"\x07")
    (root / "README.md").write_text(
        "```\njava -jar KickAss.jar main.asm -o x.prg -symbolfile\n```\n"
    )
    (tmp_path / "b").mkdir()
    got = dict(standard.git(root, tmp_path / "b", "x"))
    assert "is the program itself" in got["assets/image.bin"]
    assert "written by the build" in got["main.sym"] and "left" in got["assets/ship.bin"] \
        or "leave" in got["assets/ship.bin"]  # fmt: skip


def test_a_page_becomes_a_section_and_keeps_its_notes() -> None:
    page = "# How\n\nIt runs.[^1]\n\n## Notes\n\n[^1]: seen\n"
    got = merge.insert(page, "Sound", "## The player\n\nPlays.[^1]\n\n[^1]: read\n", "s")
    assert got == ("# How\n\nIt runs.[^1]\n\n## Sound\n\n### The player\n\nPlays.[^s1]\n"
                   "\n## Notes\n\n[^1]: seen\n[^s1]: read\n")  # fmt: skip
    text = ("# Sound\n\nExported.\n\n## Sounds\n\n| sound | length |\n|---|---|\n| hit | 1 |\n"
            "| miss | 2 |\n\n## Proof\n\nsong 1\n")  # fmt: skip
    out = merge.sound(text, [{"name": "hit"}], "resources/x.sid")
    assert "| 1 | hit | 1 |" in out and "|  | miss | 2 |" in out
    assert "Proof" not in out and "Exported" not in out
    links = merge.relink("[a](SOUND.md) [b](MEMORY_MAP.md) [c](BUGS.md#x)", {"BUGS.md"})
    assert links.startswith("[a](WORKINGS.md#") and links.endswith(" b [c](BUGS.md#x)")


def test_the_texts_come_together_in_one_file() -> None:
    t = source.Tree()
    t.files = {
        "src/resources.asm": b'#importonce\n\n.segment A\n#import "../assets/text-a.asm"\n'
                             b'    .byte 1\n\n.segment B\n.import binary "../assets/s.bin"\n'
                             b'#import "../assets/text-b.asm"\n',
        "assets/text-a.asm": b"#importonce\n// X: text\n\nfirst:\n    .text \"A\"\n",
        "assets/text-b.asm": b"#importonce\n// X: text\n\nother:\n    .text \"B\"\n",
        "assets/s.bin": b"\x01",
    }  # fmt: skip
    source.strings(t)
    assert "assets/text-a.asm" not in t.files and "assets/text-b.asm" in t.files
    text = t.files[source.STRINGS].decode()
    assert ".segment A\nfirst:" in text and "    .byte 1" in text
    res = t.files["src/resources.asm"].decode()
    assert '#import "../assets/strings.asm"' in res and ".segment A" not in res


def test_sheets_of_one_kind_are_one_picture() -> None:
    a, b = png.encode(png.canvas(4, 2, 1)), png.encode(png.canvas(6, 3, 2))
    w, h, _px = png.read(resources.together([a, b]))
    assert (w, h) == (6, 2 + resources.BETWEEN + 3)
    pic = resources.plain_charset(bytes(range(1, 17)))
    assert pic is not None and png.read(pic)[0] == resources.COLUMNS * 18
    assert resources.plain_charset(bytes(64)) is None


def test_addresses_follow_what_closed_up() -> None:
    page = ("All addresses are the original program's.\n\n"
            "| Never ends. | `$1100` | `EA EA EA` | `CE 50 11` | `POKE 4352,234` | yes |\n"
            "See `$1150`, `$0400` and #$1150.\n")  # fmt: skip
    to = {a: a - 0x80 for a in range(0x1100, 0x1200)}
    data = b"\x00\x10" + bytes(0x80) + b"\xce\xd0\x10" + bytes(0x80)
    got = merge.follow(page, to, data)
    assert "| `$1080` | `EA EA EA` | `CE D0 10` | `POKE 4224,234` |" in got
    assert "See `$10D0`, `$0400` and #$1150." in got and "this source builds" in got
    assert merge.follow(page, {}, data) == page


def test_a_page_says_what_the_source_leaves_out(tmp_path: Path) -> None:
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "variables.asm").write_text(".label data__list = $0200\nlabel:\n")
    held = write.cells(tmp_path)
    assert held == {0x0200}
    clean = {"gone": [["$0200", "$0210"], ["$A000", "$A010"]]}
    page = ("Copied to `$0200`.\n`$A001` is read by nothing.\n| `$A001` |\n"
            "Kind: own; init $A000, play $A003.")  # fmt: skip
    got = write.left_out(page, clean, held).split("\n")
    assert got[0] == "Copied to `$0200`."
    assert got[1].endswith("nothing. (This source leaves out `$A001`: nothing uses it.)")
    assert got[2:] == page.split("\n")[2:]
    assert write.left_out(page, {}, set()) == page


def test_a_cheats_page_promises_no_poke_before_run() -> None:
    old = ("To use a cheat, load the program, open the monitor and `x` to go back. For a program "
           "file the BASIC `POKE` line does the same before `RUN`.\n\n"
           "| Cheat | Address | POKE | Tested |\n| --- | --- | --- | --- |\n"
           "| Nine lives. | `$1000` | `POKE 4096,9` | yes |\n")  # fmt: skip
    got = pages.take(old, "CHEATS.md", pages.Pages())
    assert "POKE" not in got and "start the program" in got and "| Nine lives. |" in got
