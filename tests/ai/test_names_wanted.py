"""The `names wanted` section of a data packet: only where the facts leave
an entry unnamed, the same whatever the group answered, under its own prompt version; the names
an answer gives are checked, written and used by the source."""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any

from conftest import needs_kickass
from programs import Ran, run
from rc64.ai import data_check, data_groups, data_packet, data_write, names_wanted, triage
from rc64.facts import Facts
from rc64.render.source import Renderer
from rc64.store.workspace import Workspace

pytestmark = needs_kickass
KEY = "sha256:" + "1" * 64


def _copy(r: Ran, tmp: Path) -> Workspace:
    dest = tmp / "bilbyprog"
    shutil.copytree(r.ws.root, dest)
    return Workspace(dest)


def _group(r: Ran, ws: Workspace, name: str, off: int = 0) -> data_groups.Group:
    return data_groups.group_of(Facts.load(ws), f"${r.sym(name) + off:04X}")


def _answer(r: Ran, g: data_groups.Group, name: str) -> dict[str, Any]:
    objs: list[dict[str, Any]] = []
    for o in g.objects:
        a = f"${o.start:04X}"
        objs.append({"object": a, "label": f"data__pair_{len(objs)}_list",
                     "purpose": "Pairs.", "header": "Colours of a pair.",
                     "kind": "table", "cites": [o.oid]})  # fmt: skip
        if o.start == r.sym("pairs") + 6:
            objs[-1]["elements"] = {
                "count": 1, "stride": 1, "index": "team", "meaning": "colour",
                "entries": [{"value": 3, "name": name}],
            }  # fmt: skip
    return {"objects": objs, "open_questions": [], "findings": []}


def test_a_group_with_an_unnamed_entry_asks_for_it(tmp_path: Path) -> None:
    r = run("named_constants")
    ws = _copy(r, tmp_path)
    text = data_packet.build(ws, Facts.load(ws), _group(r, ws, "pairs", 6).gid)
    assert text.startswith("# rc64 data packet (data/2)")
    assert data_packet.version(text) == names_wanted.VERSION
    section = text.split("## names wanted")[1].split("\n## ")[0]
    assert "value 3 ($03)" in section and "passed to a routine" in section
    assert triage.sections(text)["names wanted"]


def test_a_group_with_nothing_unnamed_is_asked_as_before(tmp_path: Path) -> None:
    r = run("named_constants")
    ws = _copy(r, tmp_path)
    # (the messages have their text for a name)
    text = data_packet.build(ws, Facts.load(ws), _group(r, ws, "messages").gid)
    if "value 3 ($03)" not in text:  # (the pairs are no part of the group)
        assert "names wanted" not in text
        assert data_packet.version(text) == data_packet.PROMPT_VERSION
    r2 = run("data_game")
    f2 = Facts.load(r2.ws)
    text = data_packet.build(r2.ws, f2, "data:$2000")
    assert "names wanted" not in text and text.startswith("# rc64 data packet (data/1)")


def test_the_answer_is_checked_written_and_used_and_the_question_stays(tmp_path: Path) -> None:
    r = run("named_constants")
    ws = _copy(r, tmp_path)
    g = _group(r, ws, "pairs", 6)
    before = data_packet.build(ws, Facts.load(ws), g.gid)
    bad = data_check.check(_answer(r, g, "ENTRY_3"), Facts.load(ws), ws, g.gid)
    assert [x.code for x in bad] == ["const_name"]
    good = _answer(r, g, "TEAM_GREEN")
    assert data_check.check(good, Facts.load(ws), ws, g.gid) == []
    data_write.write(ws, good, KEY, Facts.load(ws), g.gid)
    f = Facts.load(ws)
    rec = next(v for v in f.semantics.values() if isinstance(v, dict) and v.get("ai"))
    assert rec["ai"]["prompt_version"] == names_wanted.VERSION
    src = "\n".join(ln for ls in Renderer(f).render("t").files.values() for ln in ls)
    assert ".const TEAM_GREEN = 3" in src and "lda #TEAM_GREEN" in src
    assert data_packet.key(data_packet.build(ws, f, g.gid)) == data_packet.key(before)
