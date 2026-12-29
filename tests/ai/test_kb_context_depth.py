"""The KB context builder: depths, the per-entry caps, the block's text, hashes and
determinism."""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import kbctx
from conftest import needs_kickass
from kbctx import ctx, entry, routine_view
from programs import run
from rc64.ai import kb_context
from rc64.ai.kb_context import Scope
from rc64.ai.kbctx import block, triggers
from rc64.kb.store import KB

pytestmark = needs_kickass
READ_CLEARS = (
    "Any stray read (BIT $DD0D, debugger, indexed dummy read) acks and loses pending flags"
)
TESTS = Path(__file__).resolve().parents[1]


def _write(addr: str, value: str | None = None, mn: str = "sta") -> dict[str, Any]:
    end = f"${int(addr[1:], 16) + 1:04X}"
    d: dict[str, Any] = {
        "mn": mn,
        "mode": "abs",
        "kind": "write" if mn.startswith("st") else "read",
        "ranges": [[addr, end]],
        "roles": [(addr, end, "vic_register")],
    }
    if value is not None:
        d["state"] = {"A": value}
    return d


def _build(view: kbctx.View, profile: str = "routine_comments", kb: KB | None = None):  # type: ignore[no-untyped-def]
    return kb_context.build(view, Scope.routine("r:$1000"), profile, kb or kbctx.kb())


def test_read_clears_gotcha_only_when_the_register_is_read() -> None:
    """KB-ENRICHMENT 9, the seeded case: a mask write must not carry the read-clears gotcha."""
    written = ctx("kbctx_cia_mask", "r:$080E", "routine_comments")
    read = ctx("kbctx_cia_mask_read", "r:$080E", "routine_comments")
    assert ("c64:DD0D", "full") in written.selection and ("c64:D016", "full") in written.selection
    assert READ_CLEARS not in written.block
    assert READ_CLEARS in entry(read, "c64:DD0D")
    assert "read bits 0-4: clears" in entry(read, "c64:DD0D")
    assert "read bit" not in entry(written, "c64:DD0D")
    assert "write bit 7 S/C: 0 = clear, 1 = set" in entry(written, "c64:DD0D")


def test_a_passing_read_is_a_card_and_a_decoded_write_is_full() -> None:
    read = _build(routine_view({0x1000: _write("$D016", mn="lda")}))
    assert read.selection == (("c64:D016", "card"),)
    assert "card: no decoded write and no tag matches" in read.trace["c64:D016"]
    text = entry(read, "c64:D016")
    assert text.splitlines()[-1] == "more: rc64 kb addr D016" and len(text.splitlines()[1]) <= 200
    write = _build(routine_view({0x1000: _write("$D016", "$18")}), "routine_purpose")
    assert write.selection == (("c64:D016", "full"),)
    assert "write $D016 at $1000 (value $18)" in write.trace["c64:D016"]


def test_value_and_bit_tags() -> None:
    # $4F to $DD0D: the gotcha tagged write + value:$4F is sent, and only then
    note = "$4F clears timer A/B, TOD, SP but leaves FLAG enabled"
    hit = _build(routine_view({0x1000: _write("$DD0D", "$4F")}))
    miss = _build(routine_view({0x1000: _write("$DD0D", "$7F")}))
    assert note in entry(hit, "c64:DD0D") and note not in entry(miss, "c64:DD0D")


def test_untagged_gotchas_are_never_sent_and_are_counted() -> None:
    c = ctx("kbctx_cia_mask", "r:$080E", "routine_comments")
    assert "KERNAL holds off RS-232 NMIs" not in c.block  # an untagged gotcha of $DD0D
    assert "not for this use: gotchas 7" in entry(c, "c64:DD0D").splitlines()[-1]


def test_missing_schema_fields_degrade_to_a_card(tmp_path: Path) -> None:
    root = kbctx.copy_kb()
    p = root / "addresses" / "c64" / "records.json"
    doc = json.loads(p.read_text())
    for r in doc["records"]:
        if r["key"] == "D016":
            for f in ("bits_write", "bits_read", "write_mode", "timing"):
                r.pop(f, None)
            r["gotchas"] = [{"text": g["text"], "when": []} for g in r["gotchas"]]
    p.write_text(json.dumps(doc))
    c = _build(routine_view({0x1000: _write("$D016", "$18")}), kb=KB(root))
    assert c.selection == (("c64:D016", "card"),)
    assert "no tagged gotchas" in c.trace["c64:D016"]


def test_full_entry_cap_and_more_line() -> None:
    c = _build(routine_view({0x1000: _write("$D011", "$3B")}))
    text = entry(c, "c64:D011")
    assert c.selection == (("c64:D011", "full"),)
    assert len(text) <= block.FULL_MAX
    last = text.splitlines()[-1]
    assert last.startswith("more: cut: gotchas ") and last.endswith("rc64 kb addr D011 --full")
    assert "write bit 5 BMM: 0 = text mode, 1 = bitmap mode" in text
    for name in kbctx.PROGRAMS:  # no entry of any golden program is over its cap
        whole = ctx(name)
        for eid, d in whole.selection:
            assert len(entry(whole, eid)) <= (
                block.CARD_MAX + 200 if d == "card" else block.FULL_MAX
            )


def test_adding_an_access_leaves_the_other_entries_alone() -> None:
    one = _build(routine_view({0x1000: _write("$D016", "$18")}))
    two = _build(routine_view({0x1000: _write("$D016", "$18"), 0x1003: _write("$D020", "$00")}))
    assert entry(one, "c64:D016") == entry(two, "c64:D016")
    assert one.hashes["c64:D016"] == two.hashes["c64:D016"]
    assert two.changed_since(one.hashes) == ["c64:D020"]


def test_selection_order_and_hashes() -> None:
    c = ctx("kbctx_raster_irq")
    order = [block.ORDER[_section(c, eid)] for eid, _ in c.selection]
    assert order == sorted(order)
    assert [e for e, _ in c.selection][:2] == ["c64:EA31", "c64:EA81"]
    for eid, _ in c.selection:
        assert c.hashes[eid] == hashlib.sha256(entry(c, eid).encode()).hexdigest()
    assert c.changed_since(c.hashes) == []
    assert json.loads(c.to_json())["selection"] == [list(s) for s in c.selection]


def _section(c: kb_context.KbContext, eid: str) -> str:
    head = ""
    for part in c.block.split("\n\n"):
        if part.startswith("## "):
            head = part[3:].strip()
        if part.startswith(f"[{eid}"):
            return next(s for s, title in block.SECTIONS if title == head)
    raise AssertionError(eid)


def test_a_reworded_gotcha_changes_one_hash() -> None:
    view = run("kbctx_raster_irq").res.view
    before = kb_context.build(view, Scope.program(), "debug", kbctx.kb())
    root = kbctx.copy_kb()
    p = root / "addresses" / "c64" / "records.json"
    text = p.read_text()
    assert "Latches never self-clear" in text
    p.write_text(text.replace("Latches never self-clear", "Latches never clear themselves"))
    after = kb_context.build(view, Scope.program(), "debug", KB(root))
    assert after.selection == before.selection
    assert after.changed_since(before.hashes) == ["c64:D019"]


def _fields(x: object, out: list[str]) -> None:
    if isinstance(x, dict):
        for k, v in x.items():
            out.append(str(k))
            _fields(v, out)
    elif isinstance(x, list):
        for v in x:
            _fields(v, out)
    elif x is not None:
        out.append(" ".join(str(x).split()))


def test_every_word_comes_from_the_kb() -> None:
    """A body line is a `more:` line, or built only from text of the entry's own record (the
    illegal-opcodes topic for an opcode entry) under a fixed label."""
    kb = kbctx.kb()
    labels = ("read: ", "write: ", "gotcha: ", "timing: ", "chip: ")
    topic = json.loads(
        kb.db.execute("SELECT doc FROM topic WHERE id='illegal-opcodes'").fetchone()[0]
    )
    for name in kbctx.PROGRAMS:
        for profile in ("debug", "doc_writer"):
            c = ctx(name, "program", profile)
            for eid, _ in c.selection:
                text = entry(c, eid)
                if not text:
                    continue
                space, _, key = eid.partition(":")
                if space == "topic":
                    row = kb.db.execute("SELECT doc FROM topic WHERE id=?", (key,)).fetchone()
                    source = json.loads(row[0])
                elif space == "opcode":
                    source = [triggers.opcode_rows(kb)[int(key, 16)], topic]
                elif space == "banking":
                    source = triggers.table(kb, "memory_config")
                else:
                    row = kb.db.execute(
                        "SELECT doc FROM rec WHERE space=? AND key=?", (space, key)
                    ).fetchone()
                    source = json.loads(row[0])
                have: list[str] = []
                _fields(source, have)
                for line in text.splitlines()[1:]:
                    if line.startswith("more: "):
                        continue
                    for lab in labels:
                        line = line.removeprefix(lab)
                    line = line.removesuffix(" ...")
                    if any(line in f for f in have):
                        continue
                    # a table line: every word of it is a field value, a key or fixed syntax
                    plain = line
                    for ch in ",:;()=":
                        plain = plain.replace(ch, " ")
                    words = plain.split()
                    fixed = {"read", "write", "bit", "bits", "bytes", "cycles", "flags"}
                    fixed |= {"undocumented", "stable", "unstable"}
                    missing = [w for w in words if w not in fixed and not any(w in f for f in have)]
                    assert not missing, (name, eid, line, missing)


def test_deterministic_across_hash_seeds() -> None:
    code = (
        "import sys; sys.path.insert(0, sys.argv[1]);"
        "import kbctx; print(kbctx.ctx('kbctx_raster_irq').to_json())"
    )
    outs = []
    for seed in ("0", "1"):
        env = {**os.environ, "PYTHONHASHSEED": seed}
        got = subprocess.run(
            [sys.executable, "-c", code, str(TESTS)], capture_output=True, text=True, env=env
        )
        assert got.returncode == 0, got.stderr
        outs.append(got.stdout)
    assert outs[0] == outs[1] and '"c64:D019"' in outs[0]
