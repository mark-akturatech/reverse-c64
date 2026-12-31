"""`tables` in a rewrite answer: several objects of the facts written as the one
table they are, and the free checks on it. No model is called."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from test_architect import _a
from test_rewrite import _edit, codes, flow, ran  # noqa: F401  (the fixture)

from conftest import needs_kickass
from programs import Ran
from rc64 import cli, cli_rewrite
from rc64.ai import answers, rewrite, rewrite_tables, rewrite_write
from rc64.analyze.util import hx, parse_hex
from rc64.facts import Facts
from rc64.render import byte_rows
from rc64.semantics import rewritten, tables
from rc64.store.workspace import Workspace


def table(s: int, e: int, label: str, width: int | None = None, **more: Any) -> dict[str, Any]:
    return {"start": hx(s), "end": hx(e), "width": width, "kind": "table", "label": label,
            "purpose": "Two entries a state.", "header": "What each state starts with.",
            "why": "One index runs through both.", "cites": ["r:$080E"], **more}  # fmt: skip


def joining(r: Ran) -> dict[str, Any]:
    """`flow` with the two halves of the state table, and four bytes after them, as one table."""
    a = flow(r)
    lo, hi = parse_hex(_a(r, "lo")), parse_hex(_a(r, "hi"))
    gone = {f"d:{hx(x)}" for x in (lo, hi)}
    a["edits"] = [e for e in a["edits"] if e["subject"] not in gone]
    s = min(lo, hi)
    return {**a, "tables": [table(s, s + 8, "data__state_fn_list", 2)]}


@needs_kickass
def test_pieces_are_written_as_one_table(ran: tuple[Ran, Workspace]) -> None:  # noqa: F811
    r, ws = ran
    a = joining(r)
    c = cli_rewrite.scene(ws)
    assert rewrite.check(a, c, "game_flow") == []
    rewrite_write.write(c, "game_flow", a, "sha256:" + "c" * 64,
                        answers.Store(ws.root / "none.jsonl"))  # fmt: skip
    f = tables.load(ws)
    s, e = tables.span(a["tables"][0])
    mine = [o for o in f.of("object") if s <= parse_hex(o.data["start"]) < e]
    assert [(o.data["start"], o.data["end"]) for o in mine] == [(hx(s), hx(e))]
    ends = sorted((parse_hex(o.data["start"]), parse_hex(o.data["end"])) for o in f.of("object"))
    raw = sorted((parse_hex(o.data["start"]), parse_hex(o.data["end"]))
                 for o in Facts.load(ws).of("object"))  # fmt: skip
    assert sum(b - a for a, b in ends) == sum(b - a for a, b in raw)  # (every byte once)
    assert tables.joined(f) is f
    assert rewritten.base_facts(f).semantics.get(f"d:{hx(s)}") == \
        rewritten.load(ws).semantics.get(f"d:{hx(s)}")  # fmt: skip
    # the source: one label, rows of two, the second half as a place in the table
    for step in ("analyze", "build", "verify"):
        assert cli.main([step, str(ws.root)]) == 0, step
    src = "\n".join(p.read_text() for p in (ws.root / "src").glob("*.asm"))
    assert src.count("data__state_fn_list:") == 1
    at = src.split("data__state_fn_list:\n")[1].splitlines()
    assert at[0] == "    .byte <enter_state_one, <enter_state_zero"  # (addresses, by name)
    assert "// What each state starts with.\ndata__state_fn_list:" in src  # (one line: no frame)
    assert "data__state_fn_list+" in src


@needs_kickass
def test_a_table_is_checked(ran: tuple[Ran, Workspace]) -> None:  # noqa: F811
    r, ws = ran
    good = joining(r)
    assert codes(ws, good) == set()

    def one(**more: Any) -> set[str]:
        return codes(ws, {**good, "tables": [{**good["tables"][0], **more}]})

    s, e = tables.span(good["tables"][0])
    assert "table_span" in one(end=hx(s))
    assert "table_code" in one(start="$0892")
    assert "table_width" in one(width=99)
    assert "kind_bad" in one(kind="heap")
    assert "tool_name" in one(label=f"data__fn_{s:04x}_list") | one(label=f"dat_{s:04x}")
    assert "duplicate_name" in one(label="txt__start_prompt") | one(label="not a name")
    assert "table_gap" in one(start="$2000", end="$2900")
    assert "wording" in one(header="What rc64 found.")
    assert "schema" in one(width="2")
    two = {**good, "tables": [good["tables"][0], table(e - 1, e + 4, "data__more_list")]}
    assert "table_overlap" in codes(ws, two)
    piece = _edit(f"d:{hx(s)}", "header", "The first half.", f"d:{hx(s)}")
    assert "in_table" in codes(ws, {**good, "edits": [*good["edits"], piece]})


@needs_kickass
def test_a_lost_reference_is_found(
    ran: tuple[Ran, Workspace],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    r, ws = ran
    c = cli_rewrite.scene(ws)
    sem = rewrite.candidate(c, "game_flow", joining(r), ws.semantics()).sem
    f = tables.joined(rewritten.relabel(c.facts, sem))
    assert rewrite_tables.lost(f, "x") == []
    from rc64.render.source import Renderer  # noqa: PLC0415

    real = Renderer.ref

    def raw(self: Any, a: int, site: int | None = None) -> tuple[str, bool]:
        return (f"${a:04X}", False) if self.inside.get(a) else real(self, a, site)

    monkeypatch.setattr(Renderer, "ref", raw)
    assert "it names nothing" in "".join(rewrite_tables.lost(f, "x"))


def test_a_file_name_is_no_reference() -> None:
    text = '    .import binary "data/data__char_list.bin"  // the shapes'
    row = SimpleNamespace(span=(0xB200, 0xB770, 0), orig=text)
    out: Any = SimpleNamespace(rows={"resources": [row]})
    assert "data__char_list" not in rewrite_tables._lines(out)[0xB200, 0xB770]


def test_rows_of_a_table(tmp_path: Path) -> None:
    data = bytes([1, 2, 3, 0] + [0] * 8 + [5, 5, 5, 5] + [0] * 10)
    got = list(byte_rows.table(data.__getitem__, 0, len(data), 4))
    assert [t for _, _, t in got] == [
        ".byte $01,$02,$03,$00", ".byte $00,$00,$00,$00", ".byte $00,$00,$00,$00",
        ".byte $05,$05,$05,$05", ".fill 10, $00"]  # fmt: skip
    assert [(a, b) for a, b, _ in got][-1] == (16, 26)
    even = bytes(4) + bytes([7] * 8)
    assert [t for _, _, t in byte_rows.table(even.__getitem__, 0, 12, 4)][-1] == ".fill 2 * 4, $07"
    assert [t for *_, t in byte_rows.table(bytes(8192).__getitem__, 0, 8192, None)] == [
        ".fill 8192, $00"]  # fmt: skip
    deep = bytes([1]) + bytes(400) + bytes([1])
    rows = [t for *_, t in byte_rows.table(deep.__getitem__, 0, len(deep), 2)]
    assert len(rows) == 3 and rows[1] == ".fill 199 * 2, $00"
