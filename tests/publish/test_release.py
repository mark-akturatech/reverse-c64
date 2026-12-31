"""The release of a small workspace: source, pages, README, the missing list, drafts, the place, and
the editor's answer. No VICE and no model."""

from __future__ import annotations

import json
import random
import shutil
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from conftest import needs_kickass
from programs import run
from rc64 import cli
from rc64.ai import plan
from rc64.facts import Facts
from rc64.publish import check, editor, pages, prove, readme, records, resources, source, write
from rc64.render import png
from rc64.store.workspace import Workspace

DIV = "//" + "-" * 118


def test_names_a_reader_understands() -> None:
    taken: set[str] = set()
    name = source.asset_name
    assert (
        name("data__playfield_charset", "charset", ".bin", taken) == "assets/charset-playfield.bin"
    )
    assert (
        name("data__playfield_char_list", "charset", ".bin", taken)
        == "assets/charset-playfield-2.bin"
    )
    assert name("data__title_text", None, ".asm", taken) == "assets/data-title-text.asm"
    assert records.slug("Enemy planes fly through the player's plane at x", 6) \
        == "enemy-planes-fly-through-the-players"  # fmt: skip
    assert records.slug("The end of a game", 4) == "the-end"


def test_open_remarks_leave_the_source() -> None:
    lines = [DIV, "// Steps the clock.", "// Notes:", "// - ??? is it ever read", "//   by the "
                                                                                  "game",
             "// Review:", "// - UNCERTAIN: a timer", "// - CANDIDATES: a, b", DIV, "step:",
             "    lda #$01                            // one tick ??? or "
             "two", '    .text "???"']  # fmt: skip
    kept, said = source.clean(lines, "src/a.asm")
    assert kept == [DIV, "// Steps the clock.", DIV, "step:",
                    "    lda #$01                            // one "
                    "tick", '    .text "???"']  # fmt: skip
    assert [(r.place, r.kind, r.text) for r in said] == [
        ("step", "open", "is it ever read by the game"), ("step", "uncertain", "a timer"),
        ("step", "open", "or two")]  # fmt: skip


def test_the_tree_of_a_workspace(tmp_path: Path) -> None:
    (tmp_path / "src/data").mkdir(parents=True)
    (tmp_path / "main.asm").write_text('// in.prg: made\n// more\n\n#import "src/a.asm"\n')
    (tmp_path / "src/a.asm").write_text(
        '.import binary "data/data__ship_list.bin"\n.import binary "data/data__gap.bin"\n'
    )
    (tmp_path / "src/data/data__ship_list.bin").write_bytes(b"\x01\x02")
    (tmp_path / "src/data/data__gap.bin").write_bytes(b"\x07" * 9)
    t = source.tree(
        tmp_path, {"data__ship_list": "sprites"}, "X", "a game", "x.prg", None, {"in.prg"}
    )
    assert sorted(t.files) == ["assets/sprites-ship.bin", "main.asm", "src/a.asm"]
    assert t.files["src/a.asm"].decode() == (
        '.import binary "../assets/sprites-ship.bin"\n.fill 9, $07\n'
    )
    assert "in.prg" not in t.files["main.asm"].decode()


def test_a_page_for_a_stranger(tmp_path: Path) -> None:
    (tmp_path / "docs/claims").mkdir(parents=True)
    (tmp_path / "docs/claims/a.png").write_bytes(b"1")
    (tmp_path / "docs/claims/b.png").write_bytes(b"2")  # (no picture of the release)
    text = ("# Works\n\nWritten by `rc64 ai docs write`.\n\n## The clock\n\nIt ticks.[^1]\n\n"
            "![t](claims/a.png)\n\n![t](claims/b.png)\n\nMore.\n\n"
            "![t](claims/a.png)\n\n| a | status |\n| --- | --- |\n"
            "| 1 | draft |\n\n## Still open\n\n- Why so fast?\n\n[^1]: Checked "
            "2026-01-02T03:04:05+00:00 "
            "on rc64's machine.\n")  # fmt: skip
    out = pages.Pages()
    got = pages.take(text, "WORKINGS.md", out)
    assert "rc64" not in got and "status" not in got and "Why so fast?" not in got
    assert ".png" not in got  # (the README shows the screens)
    assert "Checked 2026-01-02 on an emulated C64." in got and "Still open" not in got
    assert out.open == [("WORKINGS.md", "Why so fast?")]


def test_graphics_nobody_can_recognise() -> None:
    p: dict[str, Any] = {"settled": True, "mode": "hires", "colours": {}}
    assert resources.unfit("sprites", p, b"\x01\x02" * 40) is None
    assert resources.unfit("sprites", p, bytes(64)) and resources.unfit("colours", p, b"\x01\x02")
    assert resources.unfit("charset", {**p, "settled": False}, b"\x01\x02" * 40)
    assert resources.unfit("charset", {**p, "mode": "unknown"}, b"\x01\x02" * 40)
    assert resources.unfit("bitmap", p, random.Random(1).randbytes(1024))


# ---- a whole workspace --------------------------------------------------------------------------


def _claim(i: str, text: str, cites: list[str]) -> dict[str, Any]:
    return {"id": i, "kind": "structure", "text": text, "cites": cites, "label": "Code"}


@pytest.fixture
def ws(tmp_path: Path) -> Workspace:
    """`digest_game` with the records a finished program has, written as the passes store them."""
    r = run("digest_game")
    dest = tmp_path / "w"
    shutil.copytree(r.ws.root, dest)
    w = Workspace(dest)
    facts = Facts.load(w)
    sem = w.semantics()
    doc = {"version": 1, "status": "draft", "open_questions": [], "bugs": []}
    sem["_program"] = {
        "overview": {"version": 1, "status": "draft", "terms": [], "sketch": {},
                     "identification": {"title": "Stripe "
                                                 "Game", "status": "identified", "kind": "game",
                                        "author": "A. Coder", "publisher": None, "year": None,
                                        "evidence": [{"claim": "The screen says BY A. CODER"}]}},
        "bugs": {"routines": {}},
        "docs": {
            "workings": {**doc, "sections": [{"title": "The loop", "claims": [
                _claim("workings-1", "The loop waits for the frame.", [])]}]},
            "interesting": {**doc, "sections": [{"title": "Tricks", "claims": []}]},
            "bugs": {**doc, "sections": []},
            "readme": {**doc, "sections": [{"title": "What it is", "claims": [
                _claim("readme-1", "A game of stripes.", ["overview", "claim:workings-1"])]}]},
        },
    }  # fmt: skip
    for q in facts.of("routine"):
        sem.setdefault(q.id, {})["ai"] = {"key": "x"}
    w.semantics_path.write_text(json.dumps(sem))
    w.docs_dir.mkdir(exist_ok=True)
    for name, text in (("WORKINGS", "# Works\n\n## The loop\n\nThe loop waits for the frame.\n"),
                       ("INTERESTING", "# Tricks\n"), ("BUGS", "# Bugs\n"),
                       ("SOURCE_GUIDE", "# Guide\n")):  # fmt: skip
        (w.docs_dir / f"{name}.md").write_text(text)
    shutil.rmtree(dest / "unprocessed", ignore_errors=True)
    return w


@needs_kickass
def test_what_is_missing(ws: Workspace, capsys: pytest.CaptureFixture[str]) -> None:
    b = records.Book.of(ws)
    assert not [
        m for m in write.missing(b) if "routines" in m or "documentation" in m or "bugs" in m
    ]
    sem = ws.semantics()
    rid = next(k for k in sem if k.startswith("r:"))
    del sem[rid]["ai"]
    sem[rid].pop("label", None)
    del sem["_program"]["docs"]["bugs"]
    ws.semantics_path.write_text(json.dumps(sem))
    got = "\n".join(write.missing(records.Book.of(ws)))
    assert "1 of " in got and "BUGS.md" in got
    assert cli.main(["publish", str(ws.root)]) == 1
    assert "is not finished" in capsys.readouterr().out and not (ws.root / "release").exists()
    assert cli.main(["publish", str(ws.root), "--draft", "--no-run"]) == 0
    text = (ws.root / "release/stripe-game-draft/README.md").read_text()
    head = text.split("\n## ", 1)[0]
    assert "This is a draft" in head and "routines have not been read" in head
    assert "/re-routines" not in text and "not been tried on an emulator" in text


@needs_kickass
def test_a_finished_release(ws: Workspace, monkeypatch: pytest.MonkeyPatch,
                            capsys: pytest.CaptureFixture[str]) -> None:  # fmt: skip
    b = records.Book.of(ws)
    monkeypatch.setattr(write, "missing", lambda _b: [])
    monkeypatch.setattr(check, "named", lambda *_a: [])  # (the small game's names are the tools')
    monkeypatch.setattr(check, "source", lambda _r: [])
    monkeypatch.setattr(check, "unsettled", lambda _r: [])
    ran = prove.Proof(True, "", None, None, 1.0, True)
    monkeypatch.setattr(write, "proof", lambda *_a: ran)
    assert cli.main(["publish", str(ws.root)]) == 0
    dest = ws.root.parent / "output" / "stripe-game"
    assert str(dest) in capsys.readouterr().out
    text = (dest / "README.md").read_text()
    assert text.startswith("# Stripe Game\n") and "A game of stripes.[^1]" in text
    assert "[The loop](docs/WORKINGS.md#the-loop)" in text and "unknown" not in text
    assert "| Author | A. Coder | shown by the program |" in text
    assert (dest / "stripe-game.prg").read_bytes() == ws.program_path.read_bytes()
    assert not (dest / "run.asm").exists() and "digest_game" not in text
    heads = [ln for ln in text.split("\n") if ln.startswith("## ")]
    assert heads == ["## Running it", "## Building it", "## The source", "## Documentation",
                     "## The original", "## Credits", "## How this was made"]  # fmt: skip
    assert "The program itself is not in the repository" in text
    names = [".gitignore", "README.md", "assets", "docs", "main.asm", "src", "stripe-game.prg"]
    assert sorted(p.name for p in dest.iterdir()) == names
    assert (ws.docs_dir / "OPEN-QUESTIONS.md").is_file()
    assert cli.main(["publish", "--check", "--no-run", str(dest)]) == 0
    assert cli.main(["publish", "--check", "--no-run", str(ws.root)]) == 0
    # again over it: the owner's git history and what they built stay out of the way
    (dest / ".git").mkdir()
    (dest / ".git" / "HEAD").write_text("ref")
    (dest / "main.prg").write_text("built")
    assert cli.main(["publish", str(ws.root)]) == 0
    assert (dest / ".git" / "HEAD").read_text() == "ref" and not (dest / "main.prg").exists()
    kept = (dest / "README.md").read_text()
    # one that does not run leaves the release that is there
    monkeypatch.setattr(write, "proof", lambda *_a: prove.Proof(False, "black"))
    assert cli.main(["publish", str(ws.root)]) == 1
    assert (dest / "README.md").read_text() == kept and len(list(dest.parent.iterdir())) == 1
    # what its owner changed there is never replaced
    (dest / "README.md").write_text("mine")
    assert cli.main(["publish", str(ws.root)]) == 2
    assert (dest / "README.md").read_text() == "mine"
    # nothing that is no release is ever replaced
    other = ws.root / "elsewhere"
    other.mkdir()
    (other / "diary.txt").write_text("x")
    assert cli.main(["publish", str(ws.root), "--dest", str(other)]) == 2
    assert (other / "diary.txt").read_text() == "x"
    assert b.name == "stripe-game"


@needs_kickass
def test_a_source_that_gives_other_bytes_is_no_release(
    ws: Workspace, monkeypatch: pytest.MonkeyPatch
) -> None:
    b = records.Book.of(ws)
    real = source.tree

    def broken(*a: Any) -> source.Tree:
        t = real(*a)
        t.files["main.asm"] += b'\n*=$7000 "more"\n    .byte 1\n'
        return t

    monkeypatch.setattr(source, "tree", broken)
    with pytest.raises(write.PublishError, match="byte for byte"):
        write.make(b, ws.root / "t" / "x", [], True)


# ---- the editor ---------------------------------------------------------------------------------


def desk() -> Any:
    shot = resources.Shot("shot:aaaaaaaa", png.encode([bytearray(8)]), ["idle input, frame 1"], [])
    sheet = SimpleNamespace(ref="d:$2000@bbbbbbbb")
    return SimpleNamespace(terms=[], shots=[shot], sheets=[sheet],
                           cites={"overview", "claim:a", "shot:aaaaaaaa"})  # fmt: skip


def answer() -> dict[str, Any]:
    return {
        "opening": [{"text": "A game of stripes.", "cites": ["overview"]}],
        "controls": [{"input": "Fire", "does": "Starts a game.", "cites": ["claim:a"]}],
        "screens": [{"picture": "shot:aaaaaaaa", "caption": "The "
                                                            "title.", "cites": ["shot:aaaaaaaa"]}],
        "resources": [{"resource": "d:$2000@bbbbbbbb", "use": "keep",
                       "caption": "Ships.", "why": None}],
        "note": None,
    }  # fmt: skip


def test_the_editors_answer() -> None:
    assert editor.check(answer(), desk()) == []


@pytest.mark.parametrize(
    ("code", "edit"),
    [
        ("schema", lambda a: a.pop("note")),
        ("schema", lambda a: a.update(opening=[])),
        ("schema", lambda a: a.update(screens=[])),
        ("no_cite", lambda a: a["opening"][0].update(cites=[])),
        ("unknown_cite", lambda a: a["controls"][0].update(cites=["claim:z"])),
        ("unknown_picture", lambda a: a["screens"][0].update(picture="shot:cccccccc")),
        ("twice", lambda a: a["screens"].append(a["screens"][0])),
        ("resource", lambda a: a.update(resources=[])),
        ("resource", lambda a: a["resources"][0].update(use="leave")),
        ("address", lambda a: a["opening"][0].update(text="It starts at $C000.")),
        ("code_name", lambda a: a["opening"][0].update(text="It calls draw_ship.")),
        ("tool_word", lambda a: a["opening"][0].update(text="The packet does not say.")),
        ("markup", lambda a: a["screens"][0].update(caption="The `title`.")),
        ("start", lambda a: a["controls"][0].update(input="SYS49152")),
    ],
)
def test_editor_refusals(code: str, edit: Any) -> None:
    a = answer()
    edit(a)
    assert code in {f.code for f in editor.check(a, desk())}


@needs_kickass
def test_packet_record_write_and_carry(ws: Workspace, capsys: pytest.CaptureFixture[str]) -> None:
    facts = Facts.load(ws)
    d = editor.Desk(ws, facts)
    assert d.packet() == editor.Desk(ws, facts).packet() and str(ws.root) not in d.packet()
    (row,) = plan.build(ws, plan.load_tiers(), ["publish"], facts)
    assert (row["agent"], row["tier"]) == ("release-editor", "medium")
    good = answer() | {"resources": [], "screens": []}
    good["controls"][0]["cites"] = ["claim:workings-1"]
    f = ws.root / "a.json"
    f.write_text(json.dumps(good))
    root = str(ws.root)
    assert cli.main(["ai", "publish", "write", root]) == 10
    assert cli.main(["ai", "publish", "record", root, "--answer", str(f)]) == 0
    assert cli.main(["ai", "publish", "write", root]) == 0
    assert readme.editor(records.Book.of(ws))["opening"][0]["text"] == "A game of stripes."
    # the packet moves: an answer that still passes is kept, one that does not is asked again
    sem = ws.semantics()
    sem["_program"]["docs"]["workings"]["sections"][0]["claims"][0]["text"] = "The loop waits."
    ws.semantics_path.write_text(json.dumps(sem))
    capsys.readouterr()
    assert cli.main(["ai", "publish", "packet", root, "--json"]) == 0
    got = json.loads(capsys.readouterr().out)
    assert got["answer"] == "hit" and got["carried"] is True
    assert cli.main(["ai", "publish", "write", root]) == 0
    rows = [json.loads(ln) for ln in (ws.dir / "ai/answers.jsonl").read_text().splitlines()]
    assert [r["source"] for r in rows] == ["live", "carried"]
    sem = ws.semantics()
    sem["_program"]["docs"]["workings"]["sections"][0]["claims"][0]["id"] = "workings-2"
    ws.semantics_path.write_text(json.dumps(sem))
    capsys.readouterr()
    assert cli.main(["ai", "publish", "packet", root, "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["answer"] == "ask"


def test_rc64s_own_remarks_name_no_address_in_a_release() -> None:
    from rc64.publish.source import placeless  # noqa: PLC0415

    got = placeless(
        "    sta $4477,y  // Y from $FF down to $01, 255 passes; fills 9 bytes at $4478"
    )
    assert got == "    sta $4477,y  // Y from $FF down to $01, 255 passes; fills 9 bytes"
    assert placeless("    sta $47E2,x  // copies 2 bytes from txt__r to $47E2").endswith("txt__r")
    assert placeless("    sta CI2PRA  // VA14-15 $4000, DATA released").endswith("// DATA released")
    assert placeless("    jsr move  // selects $00BD, $00BE") == "    jsr move"
    assert placeless("    sta CI2PRA  // RS-232 TXD 1, VA14-15 $0000, ATN released").endswith(
        "// RS-232 TXD 1, ATN released"
    )
    assert placeless("    dex  // X from $00, step -1, bound unknown; Y down to $01").endswith(
        "step -1; Y down to $01"
    )
    assert placeless('    jsr show  // selects "FAST"').endswith('selects "FAST"')
    kept = "    lda #1  // the player's own words about $4400"  # an answer's: the check reports it
    assert placeless(kept) == kept


def test_run_asm_has_no_errorif() -> None:
    from rc64.publish import runnable  # noqa: PLC0415

    assert ".errorif" not in runnable.TEMPLATE.read_text(encoding="utf-8")


def test_a_deep_rewritten_program_is_not_released_with_an_open_question(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from types import SimpleNamespace  # noqa: PLC0415

    from rc64.ai import questions  # noqa: PLC0415
    from rc64.publish import write  # noqa: PLC0415

    page = (
        "# X: open questions\n\n- Which sprite is it?\n\n## Readings that were considered\n\n- no\n"
    )
    rel: Any = SimpleNamespace(open=1, stays={"OPEN-QUESTIONS.md": page.encode()})
    b: Any = SimpleNamespace(ws=SimpleNamespace(root=tmp_path), facts=SimpleNamespace(semantics={}))
    assert write.still_open(rel, b) == []  # not rewritten so deep: they stay in the workspace
    monkeypatch.setattr(questions, "written", lambda _sem: True)
    assert [p.text for p in write.still_open(rel, b)] == ["no answer: Which sprite is it?"]


def test_an_answer_from_before_the_pictures_of_play_is_not_kept() -> None:
    old = resources.Shot("shot:1", b"", [], [])
    play = resources.Shot("shot:2", b"", [], [], looked=True)
    answer = {"screens": [{"picture": "shot:1"}]}
    assert editor.chose(answer, SimpleNamespace(shots=[old]))  # type: ignore[arg-type]
    assert not editor.chose(answer, SimpleNamespace(shots=[old, play]))  # type: ignore[arg-type]
    answer["screens"].append({"picture": "shot:2"})
    assert editor.chose(answer, SimpleNamespace(shots=[old, play]))  # type: ignore[arg-type]


def test_a_guessed_author_stands_in_no_sentence() -> None:
    assert records.guessed("Most likely somebody at a publisher", "published")
    assert records.guessed("Ann Author", "a guess: the program does not show it")
    assert not records.guessed("Ann Author", "shown by the program")


def test_a_page_says_what_the_source_leaves_out() -> None:
    from rc64.publish import write  # noqa: PLC0415

    text = "# At $B400\n\nThe code at $B400 is a second copy.\nThe table at $A000 is used.\n"
    got = write.left_out(text, {"gone": [["$B400", "$BE1F"]]}).split("\n")
    assert got[2].endswith(write.LEFT_OUT) and not got[0].endswith(")")
    assert got[3] == "The table at $A000 is used."
    assert write.left_out(text, {}) == text


def test_what_a_reader_cannot_follow_is_left_out() -> None:
    from rc64.publish import merge  # noqa: PLC0415

    page = """# Bugs
It is not known here. The earlier docs/SOUND.md lists two. See [it](SOUND.md).
- Songs 3 and 7 ran. OLD.md lists more.
- The maker is unknown.
[^1]: **Conclusion**. No test: the gap is short. The values that hit it are not known. Rests on X.
[^2]: Unknown."""
    assert (
        merge.settled(page, {"BUGS.md"})
        == """# Bugs
See [it](SOUND.md).
- Songs 3 and 7 ran.
[^1]: **Conclusion**. No test: the gap is short. Rests on X.
[^2]: """
    )


def test_filler_with_no_name_is_said_to_be_filler() -> None:
    from rc64.publish import source  # noqa: PLC0415

    text = ".segment A\n    .fill 26, $AA\n\n.segment B\ndata__x:\n    .fill 8, $00\n"
    got = source.filled(text)
    assert got.count("// Filler") == 1 and got.index("// Filler") < got.index(".fill 26")
    assert source.filled(got) == got
