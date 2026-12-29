"""What no pass used to ask a name for (run-hardening 5a.4): a zero-page table the code only
indexes, a table whose length nobody knows, code several routines share; and operands whose base
is not where their table starts."""

from __future__ import annotations

import shutil
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from conftest import needs_kickass
from programs import Ran, run
from rc64 import pipeline
from rc64.ai import (
    code_labels,
    data_check,
    data_groups,
    data_packet,
    data_write,
    var_groups,
    var_packet,
)
from rc64.analyze.util import hx, parse_hex
from rc64.facts import Facts
from rc64.render import datafiles
from rc64.render.comments import unreached, worded
from rc64.semantics import setter
from rc64.semantics.shown import packet_text
from rc64.store.workspace import Workspace

pytestmark = needs_kickass


def _ran() -> Ran:
    r = run("table_bases")
    assert r.gate == "PASS" and r.res.converged
    return r


def _code(r: Ran) -> str:
    return "\n".join(ln.split("//")[0].strip() for ln in r.main_asm().splitlines())


def test_a_table_is_named_from_where_it_starts() -> None:
    r = _ran()
    code = _code(r)
    flags, rows = r.sym("flags"), r.sym("rows")
    assert f"lda dat_table_{flags:04x}-1,y" in code  # counted from 1
    assert "sta zp_30+1,x" in code and "zp_31" not in code  # filled from its second entry
    # two bytes of one entry, read with one index, are no base too low
    assert f"lda dat_table_{rows + 1:04x},y" in code and f"adc u_{rows:04x},y" in code


def test_tables_with_no_profile_or_length_are_asked_for(tmp_path: Path) -> None:
    r = _ran()
    ws = Workspace(shutil.copytree(r.ws.root, tmp_path / "ws"))
    f = Facts.load(ws)
    (g,) = [g for g in var_groups.groups(f) if 0x60 in g.cells]
    assert "every access is indexed" in var_packet.build(ws, f, g.gid)
    assert "cell_profile:$0060" not in var_packet.build(ws, f, g.gid)  # (nothing to cite there)
    rows = hx(r.sym("rows"))
    (d,) = [g for g in data_groups.groups(f) if g.objects[0].oid == f"u:{rows}"]
    assert len(d.objects) == 1 and d.objects[0].users
    # bytes nothing reads stay out
    assert all(o.oid != f"u:{hx(r.sym('flags') - 1)}" for o in data_groups.objects(f))


def test_code_routines_share_is_named_once_and_only_by_the_labels_question(tmp_path: Path) -> None:
    r = _ran()
    ws = Workspace(shutil.copytree(r.ws.root, tmp_path / "ws"))
    f = Facts.load(ws)
    tail = hx(r.sym("shared"))
    asked = [x.id for x in f.of("routine") if tail in code_labels.targets(f, x.id, shared=True)]
    assert asked == [f"r:{hx(r.sym('left'))}"]
    assert all(tail not in code_labels.targets(f, x.id) for x in f.of("routine"))
    q = code_labels.question(f, asked[0])
    assert q is not None and f"{tail}  sta $0404" in q[0]  # (its code is there to read)
    setter.apply(ws, "label", f"l:{tail}", "show_direction")
    pipeline.analyze(ws)
    pipeline.build(ws)
    assert "jmp show_direction" in (ws.root / "src" / "program.asm").read_text()


def test_an_answer_names_bytes_no_pass_classified_and_the_groups_stay(tmp_path: Path) -> None:
    r = _ran()
    ws = Workspace(shutil.copytree(r.ws.root, tmp_path / "ws"))
    rows = hx(r.sym("rows"))
    answer = {
        "objects": [{
            "object": rows, "label": "data__step_list", "kind": "table",
            "purpose": "The steps read_steps adds.", "header": "Read with Y, two bytes each.",
            "elements": {"count": 1, "stride": 1, "index": "the entry times two",
                         "meaning": "a step"},
            "cites": [f"u:{rows}"],
        }],
        "open_questions": [], "findings": [],
    }  # fmt: skip
    key = "sha256:" + "a" * 64
    assert data_check.check(answer, Facts.load(ws), ws, f"data:{rows}") == []
    data_write.write(ws, answer, key, Facts.load(ws), f"data:{rows}")
    setter.apply(ws, "label", "v:$0060", "data__order_list")
    pipeline.analyze(ws)
    pipeline.build(ws)
    src = (ws.root / "src" / "program.asm").read_text()
    assert "adc data__step_list,y" in src and "Read with Y, two bytes each." in src
    f = Facts.load(ws)
    g = data_groups.group_of(f, f"data:{rows}")
    assert data_write.written(f.semantics, g, key)
    # a table that has its name keeps the group it got it from
    assert [c for c in var_groups.groups(f) if 0x60 in c.cells]


def test_a_packet_says_what_the_places_around_are_called_and_its_key_does_not(
    tmp_path: Path,
) -> None:
    r = _ran()
    ws = Workspace(shutil.copytree(r.ws.root, tmp_path / "ws"))
    gid = f"data:{hx(r.sym('rows'))}"
    before = data_packet.build(ws, Facts.load(ws), gid)
    setter.apply(ws, "label", "v:$0051", "data__step_total")
    setter.apply(ws, "purpose", "v:$0051", "The sum of one entry's bytes.")
    f = Facts.load(ws)
    assert data_packet.build(ws, f, gid) == before
    said = packet_text(lambda: data_packet.build(ws, f, gid))
    assert "zp_51 is data__step_total: The sum of one entry's bytes." in said


def test_notes_name_tables_in_zero_page_and_say_who_patches_once() -> None:
    text = _ran().main_asm()
    assert "fills 8 bytes at zp_30 with $00" in text and "at zp_30+1 with $09" in text
    assert "at $0030" not in text and "at $0031" not in text
    r: Any = None  # (the words alone)
    note = "operand patched by init+3, step+6; operand patched by init+9, step+14; always taken"
    assert worded(r, note) == "operand patched by init, step; always taken"
    assert worded(r, "VM +$0400, CB +$0000") == "VM +$0400, CB +$0000"  # (no address: an offset)


def test_a_table_the_data_pass_calls_pointers_is_written_in_words() -> None:
    def r(**asset: Any) -> Any:
        sem = {"d:$1000": {"asset": {"by": "ai-data", **asset}}}
        return SimpleNamespace(layouts={}, f=SimpleNamespace(semantics=sem))

    assert datafiles.in_words(r(kind="pointers", elements={"stride": 2}), "d:$1000")
    assert not datafiles.in_words(r(kind="pointers", elements={"stride": 1}), "d:$1000")  # halves
    assert not datafiles.in_words(r(kind="table", elements={"stride": 2}), "d:$1000")


def test_code_reached_by_no_proven_entry_is_said_once_until_an_answer_tells() -> None:
    def obj(start: str) -> Any:
        end = f"${int(start[1:], 16) + 16:04X}"
        data = {"start": start, "end": end, "inferred_code": True}
        return SimpleNamespace(id=f"c:{start}", authority="inferred", data=data)

    def r(*edges: tuple[str, str], **sem: Any) -> Any:
        rt = SimpleNamespace(id="r:$1000", data={"entry": "$1000", "blocks": ["$1000", "$1010"]})
        by = {"routine": [rt],
              "edge": [SimpleNamespace(data={"src": a, "dst": b}) for a, b in edges]}  # fmt: skip
        f = SimpleNamespace(of=lambda t: by.get(t, []), semantics=sem, memo={})
        return SimpleNamespace(f=f, prose=SimpleNamespace(headers={}))

    assert unreached(r(), obj("$1000")) and unreached(r(), obj("$1010")) is None
    assert unreached(r(), obj("$2000"))  # (in no routine: nothing else says it)
    assert unreached(r(**{"r:$1000": {"label": "place_sprite"}}), obj("$1000")) is None
    assert unreached(r(**{"c:$2000": {"label": "unused_beep"}}), obj("$2000")) is None
    # other code runs into it: reached or not, it is no island
    assert unreached(r(("$3000", "$2004")), obj("$2000")) is None
    assert unreached(r(("$2002", "$2004")), obj("$2000"))  # (only its own loop)


def test_a_shared_ending_goes_to_the_module_of_a_routine_that_runs_it(tmp_path: Path) -> None:
    r = _ran()
    ws = Workspace(shutil.copytree(r.ws.root, tmp_path / "ws"))
    for name in ("left", "right"):
        setter.apply(ws, "module", f"r:{hx(r.sym(name))}", "steering")
    pipeline.analyze(ws)
    pipeline.build(ws)
    tail = f"lbl_{r.sym('shared'):04x}:"
    assert tail in (ws.root / "src" / "steering.asm").read_text()
    assert tail not in (ws.root / "src" / "common.asm").read_text()


def test_a_block_shown_as_bytes_is_not_asked_for() -> None:
    f = Facts.load(_ran().ws)
    rid, at = next((r.id, t[0]) for r in f.of("routine") if (t := code_labels.targets(f, r.id)))
    recs = [
        replace(o, data={**o.data, "class": "data"})
        if o.type == "object"
        and parse_hex(o.data["start"]) <= parse_hex(at) < parse_hex(o.data["end"])
        else o
        for o in f.records
    ]
    assert at not in code_labels.targets(Facts(recs, f.meta, f.image), rid, shared=True)
