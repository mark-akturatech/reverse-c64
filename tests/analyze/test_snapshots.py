"""Snapshot inputs: the whole machine is the input, so the gate covers all 64 KB, and RAM under
a ROM joins the program once the code banks the ROM out."""

from __future__ import annotations

import pytest

from programs import Ran, run, run_snapshot
from rc64.analyze import passes
from rc64.analyze.base import RunContext
from rc64.analyze.runner import Runner
from rc64.analyze.util import hx, parse_hex
from rc64.load import roms


def test_full_memory_gate_and_ram_under_basic() -> None:
    r = run_snapshot("snap_banks_basic", fill=0xEA)
    assert r.gate == "PASS"
    built = (r.ws.build_dir / "main.prg").read_bytes()
    assert len(built) == 2 + 0x10000  # every byte of the machine
    (w,) = [x for x in r.of("ram_window") if x.data["under"] == "basic"]
    assert w.authority == "derived"
    under = r.sym("under")
    code = [o for o in r.of("object") if o.data["class"] == "code"]
    assert any(parse_hex(o.data["start"]) <= under < parse_hex(o.data["end"]) for o in code)
    # RAM under the KERNAL and I/O is emitted as it is, outside the program
    assert (r.ws.root / "unprocessed" / "ram.asm").is_file()


def _classes(r: object, lo: int, hi: int) -> set[str]:
    out = set()
    for x in r.of("extent"):  # type: ignore[attr-defined]
        s, e = parse_hex(x.data["start"]), parse_hex(x.data["end"])
        if s < hi and lo < e:
            out.add(x.data["class"])
    return out


def test_extent_classes_and_the_keep_set() -> None:
    r = run_snapshot("snap_extent", fill=0)
    assert r.gate == "PASS"
    table = r.sym("table")
    assert _classes(r, table, table + 16) == {"program"}
    # the sprite registers are I/O at the store: the RAM beneath is never touched
    assert "state" not in _classes(r, 0xD000, 0xD010)
    assert _classes(r, 0x6000, 0x7000) == {"fill"}
    odd = r.sym("odd")
    assert _classes(r, odd, odd + 16) == {"unexplained"}
    (ks,) = r.of("keep_set")
    assert "unexplained" in ks.data["classes"]
    assert "fill" not in ks.data["classes"]
    from rc64.cli_ws import status_lines  # noqa: PLC0415

    (line,) = [x for x in status_lines(r.ws) if x.startswith("extent: ")]
    assert "unexplained 16" in line and f"keep set {ks.data['bytes']} bytes" in line


def test_build_targets_refuse_what_does_not_apply() -> None:
    import pytest  # noqa: PLC0415

    from programs import run  # noqa: PLC0415
    from rc64 import pipeline  # noqa: PLC0415

    prg = run("fallthrough_tail")
    with pytest.raises(pipeline.TargetError, match="a PRG is the program"):
        pipeline.build_target(prg.ws, "pruned")
    snap = run_snapshot("snap_extent", fill=0)
    with pytest.raises(pipeline.TargetError, match="applies to --target pruned"):
        pipeline.build_target(snap.ws, "restore", drop_unexplained=True)


def test_stack_return_address_is_an_entry_and_pushed_data_is_not() -> None:
    r = run_snapshot("snap_stack_return", pc="inside")
    assert r.gate == "PASS"
    ret, main, saved = r.sym("ret"), r.sym("main"), r.sym("saved")
    (s,) = r.of("stack_return")
    assert s.authority == "derived"
    assert s.data == {
        "addr": hx(ret),
        "cells": ["$01F8", "$01F9"],
        "jsr": hx(main),
        "callee": hx(r.sym("sub")),
    }
    e = r.get(f"entry:{hx(ret)}")
    assert e is not None and e.authority == "derived" and e.data["proven"]
    assert e.data["sources"] == ["stack_return"] and s.id in e.supports
    # the caller is found only through the stack: the walk from the PC ends at the RTS
    i = r.get(f"ins:{hx(main)}")
    assert i is not None and i.authority != "inferred"
    # $01FA/$01FB point at `saved`, but no JSR ends right before it
    assert r.get(f"entry:{hx(saved)}") is None
    assert r.get(f"ins:{hx(saved)}") is None


TYPES = ("ins", "edge", "vector_value", "dispatch_target")


def _labels_and_comments(r: Ran) -> dict[str, dict[str, object]]:
    """Semantics a model or a human could have written: a name and comments for every routine
    and object, and a name for a bare address."""
    sem: dict[str, dict[str, object]] = {"l:$4000": {"label": "named_address"}}
    for n, x in enumerate(r.of("routine") + r.of("object")):
        at = x.data.get("entry") or x.data["start"]
        sem[x.id] = {
            "label": f"name_{n}",
            "purpose": "jumps through the table",
            "header": "dispatch: targets $1234, $5678",
            "comments": {at: "entry point, called from $C000"},
            "status": "verified",
        }
    return sem


@pytest.mark.parametrize("name", ["snap_stack_return", "table_dispatch_six"])
def test_semantics_never_change_the_transfers(name: str, monkeypatch: pytest.MonkeyPatch) -> None:
    snapshot = name.startswith("snap_")
    r = run_snapshot(name, pc="inside") if snapshot else run(name)
    monkeypatch.setattr(roms, "search_dirs", list)
    file = "p.vsf" if snapshot else "p.prg"
    got = []
    # reserved sections without proposals change nothing either (a proposal does: test_proposals)
    reserved = {**_labels_and_comments(r), "_version": 2, "_proposals": [], "_groups": {}}
    for sem in ({}, _labels_and_comments(r), reserved):
        ctx = RunContext(r.prg, file, {"entries": []}, sem, {})
        res = Runner(passes.stages(), ctx).run()
        assert res.converged
        view = res.view
        got.append({t: [(x.id, x.authority, x.content_hash) for x in view.of(t)] for t in TYPES})
        labels = {x.data["name"] for x in res.view.of("label")}
        assert ("name_0" in labels) == bool(sem)  # the semantics did reach the analysis
    assert got[0]["ins"] and got[0]["edge"]
    assert snapshot or got[0]["vector_value"]
    assert got[0] == got[1] == got[2]


def test_live_vector_value_is_a_candidate_not_an_entry() -> None:
    r = run_snapshot("snap_live_vector", fill=0)
    assert r.gate == "PASS"
    left = r.sym("left")
    (cand,) = [c for c in r.of("vector_candidate") if c.data.get("observed") == "snapshot"]
    assert parse_hex(cand.data["target"]) == left and cand.authority == "inferred"
    assert not any(parse_hex(e.data["addr"]) == left for e in r.of("entry"))


def test_no_basic_text_without_a_txttab() -> None:
    # the generated machine has TXTTAB ($2B/$2C) zero: not a BASIC machine, so no BASIC chain
    # is read from wherever zero points (it would claim the bytes from $0000 up)
    r = run_snapshot("snap_no_txttab", fill=0)
    assert r.gate == "PASS"
    assert not r.of("basic_program")
    assert not any(o.data.get("kind") == "basic_stub" for o in r.of("object"))


def test_inferred_code_does_not_unsettle_the_port() -> None:
    r = run_snapshot("snap_junk_port", fill=0)
    assert r.gate == "PASS"
    assert r.sym("one") in {parse_hex(e.data["addr"]) for e in r.of("entry")}  # inferred
    # the proven banking keeps the KERNAL in: the stale RAM vector is no entry
    assert not any(parse_hex(e.data["addr"]) == r.sym("data") for e in r.of("entry"))
    assert {w.data["under"] for w in r.of("ram_window")} <= {"basic"}


def test_a_guess_adds_only_what_it_knows() -> None:
    r = run_snapshot("snap_guess_jump_in", fill=0)
    assert r.gate == "PASS"
    ins = {parse_hex(i.data["addr"]): i.authority for i in r.of("ins")}
    assert {ins[r.sym(n)] for n in ("one", "two", "three")} == {"inferred"}
    assert ins[r.sym("sub")] == ins[r.sym("mid")] == "derived"
    st = {parse_hex(s.data["addr"]): s.data["state"] for s in r.of("state")}
    val, mode = hx(r.sym("val")), hx(r.sym("mode"))
    # `one` jumps in knowing nothing of `val`: the proven call's 5 stands (it was unknown)
    assert st[r.sym("sub")].get(val) == "$05" and st[r.sym("mid")].get(val) == "$05"
    # what a guess does know is added: `two` calls with 2 in `mode`, `three` jumps in with A = 3
    assert st[r.sym("sub")].get(mode) == "{$02,$07}"
    assert st[r.sym("mid")].get("A") == "{$03,$05}"
    assert {r.sym(n) for n in ("one", "two", "three")} <= st.keys()  # (they keep their states)


def test_an_unknown_port_opens_windows_and_proves_no_vector() -> None:
    r = run_snapshot("snap_port_unknown", fill=0)
    assert r.gate == "PASS"
    (w,) = [x for x in r.of("ram_window") if x.data["under"] == "basic"]
    assert w.authority == "inferred" and w.data["port_unknown"]
    under, table = r.sym("under"), r.sym("table")
    ins = {parse_hex(i.data["addr"]): i.authority for i in r.of("ins")}
    # before: no window, so `under` was never walked
    assert ins.get(under) == "inferred"
    # before: the RAM word at $FFFE made `table` an observed handler, proven code
    assert ins.get(table) in (None, "inferred")
    (e,) = [x for x in r.of("entry") if parse_hex(x.data["addr"]) == table]
    assert e.authority == "inferred" and not e.data["proven"]


def test_a_callee_and_a_handler_get_the_stack_pointer_they_run_with() -> None:
    r = run_snapshot("snap_callee_sp")
    assert r.gate == "PASS"

    def x_at(label: str) -> str | None:
        st = r.get(f"state:{hx(r.sym(label))}")
        assert st is not None, label
        return st.data["state"].get("X")  # type: ignore[no-any-return]

    # the caller's $F5 (after the PHA) minus the two bytes of the return address
    assert x_at("peek") == "$F3"
    # taken in `loop` or right after the CLI, both at $F6: the CPU pushes PC and status
    assert x_at("hseen") == "$F3"


def test_a_possible_vector_into_a_proven_instruction_is_no_handler() -> None:
    r = run_snapshot("snap_nmi_mid_ins", fill=0)
    assert r.gate == "PASS"
    inner = r.sym("mid") + 1
    # before: the RAM word at $FFFA made the operand of `ldx #$a9` an NMI handler that loses A
    assert not any(parse_hex(e.data["addr"]) == inner for e in r.of("entry"))
    assert not any(parse_hex(h.data["addr"]) == inner for h in r.of("irq_handler"))
    st = r.get(f"state:{hx(r.sym('show'))}")
    assert st is not None
    assert st.data["state"].get("A") == "$07" and st.data["state"].get("X") == "$A9"


def test_a_call_into_ram_under_a_rom_the_port_may_map_joins_the_rom() -> None:
    r = run_snapshot("snap_rom_call_maybe", fill=0)
    assert r.gate == "PASS"
    assert r.sym("under") in {parse_hex(x.data["entry"]) for x in r.of("routine")}
    st = r.get(f"state:{hx(r.sym('show'))}")
    assert st is not None
    # before: A was the RAM routine's $63, wrong whenever the KERNAL is in
    assert "A" not in st.data["state"]


def test_a_call_into_ram_the_port_always_shows_keeps_the_routine() -> None:
    r = run_snapshot("snap_ram_call_kernal_out", port=0x35, fill=0)
    assert r.gate == "PASS"
    st = r.get(f"state:{hx(r.sym('show'))}")
    assert st is not None
    # (the summary of `sub` sees a symbolic port: the port `under` was entered with decides)
    assert st.data["state"].get("A") == "$05"


def test_a_call_inside_a_text_is_no_return_address() -> None:
    """`" BY CAPTAIN"` holds `JSR $5942`; an old pair on the stack may point behind it."""
    from types import SimpleNamespace  # noqa: PLC0415

    from rc64.analyze.code.stack_entries import StackEntries  # noqa: PLC0415

    def call(body: bytes) -> bool:
        img = SimpleNamespace(read=lambda a: body[a - 0x1000] if 0x1000 <= a < 0x1020 else 0)
        at = body.index(b"\x20\x42\x59")
        return StackEntries._is_call(  # noqa: SLF001
            img,  # type: ignore[arg-type]
            bytearray(b"\x01" * 0x10000), 0x1000 + at, 0x1003 + at)  # fmt: skip

    assert not call(b"MUSIC PERFORMED BY CAPTAIN KEYBOARD"[6:].ljust(32, b"!"))
    assert call(bytes.fromhex("A9008D20D0A2052042598D21D0CAD0F7604C0010").ljust(32, b"\xea"))
