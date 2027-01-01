"""Paired dispatch tables for vector tracking: two tables read with one index in the block
that jumps (or a few single-successor blocks before it)."""

from __future__ import annotations

from typing import Any

from rc64.analyze.base import StoreView
from rc64.analyze.util import hx, image, parse_hex
from rc64.cpu.state import AState
from rc64.store.records import Record


def tables(view: StoreView) -> list[dict[str, Any]]:
    """Dispatch through two tables read with one index: `LDA lo,X / STA v / LDA hi,X / STA
    v+1 / JMP (v)` and `LDA hi,X / PHA / LDA lo,X / PHA / RTS`. Entry `i` pairs the two
    bytes at index `i`; the index set comes from the loop counter or the oracle at the
    loads, else from the low table's accessor extent (then the targets are inferred)."""
    from rc64.analyze.util import decoder

    dec = decoder(view)
    oracle: dict[int, AState] = view.artifact("oracle") or {}
    img = image(view)
    loop_index = {
        parse_hex(r.data["site"]): [v for lo, hi in r.data["values"] for v in range(lo, hi + 1)]
        for r in view.of("index_range")
    }
    accessors = view.of("accessor")
    out: list[dict[str, Any]] = []
    clob = {
        "x": {"ldx", "tax", "tsx", "inx", "dex", "lax", "las", "sbx", "jsr"},
        "y": {"ldy", "tay", "iny", "dey", "jsr"},
    }
    a_writers = {
        "lda",
        "txa",
        "tya",
        "pla",
        "adc",
        "sbc",
        "and",
        "ora",
        "eor",
        "asl",
        "lsr",
        "rol",
        "ror",
        "lax",
        "las",
        "jsr",
    }
    blocks = {parse_hex(b.data["start"]): b for b in view.of("block")}
    for b in blocks.values():
        seq = [parse_hex(a) for a in b.data["ins"]]
        held: tuple[int, int, str] | None = None  # A <- (load site, table, index reg)
        stored: dict[int, tuple[int, int, str]] = {}
        pushed: list[tuple[int, int, str] | None] = []
        jumped = False
        for a in seq:
            ins = dec.at(a)
            mn = ins.mnemonic
            if mn == "jmp" and ins.mode == "ind":
                c = int(ins.operand or 0)
                _pair_jump(c, a, stored, oracle, loop_index, accessors, img, out)
                jumped = True
                continue
            if mn == "lda" and ins.mode in ("abx", "aby"):
                held = (a, int(ins.operand or 0), "x" if ins.mode == "abx" else "y")
                continue
            if mn == "sta" and ins.mode in ("zp", "abs") and held is not None:
                stored[int(ins.operand or 0)] = held
                continue
            if mn == "pha":
                pushed.append(held)
                continue
            if mn == "rts" and len(pushed) >= 2 and pushed[-1] and pushed[-2]:
                hi_src, lo_src = pushed[-2], pushed[-1]
                t = _pair(lo_src, hi_src, oracle, loop_index, accessors, img, 1)
                if t is not None:
                    out.append({**t, "cell": "stack", "site": hx(a), "rts": True})
                continue
            if mn in a_writers:
                held = None
            if mn in ("sta", "stx", "sty") and ins.mode in ("zp", "abs"):
                stored.pop(int(ins.operand or 0), None)  # overwritten by something else
            for reg, mns in clob.items():
                if mn in mns:
                    for k in [k for k, v in stored.items() if v[2] == reg]:
                        del stored[k]
                    pushed = [p if p is None or p[2] != reg else None for p in pushed]
                    if held is not None and held[2] == reg:
                        held = None
        if jumped or not stored:
            continue
        # the stores flow on to the jump: follow single-successor blocks (a `JMP abs` or a
        # fall-through) that do not write the cells or call anything
        nxt = b.data.get("succ") or []
        for _ in range(4):
            if len(nxt) != 1 or b.data.get("calls"):
                break
            dst, kind = nxt[0]
            if kind not in ("fallthrough", "jump"):
                break
            nb = blocks.get(parse_hex(dst))
            if nb is None or nb.data.get("calls"):
                break
            done = False
            for a in (parse_hex(x) for x in nb.data["ins"]):
                ins = dec.at(a)
                if ins.mnemonic == "jmp" and ins.mode == "ind":
                    c = int(ins.operand or 0)
                    _pair_jump(c, a, stored, oracle, loop_index, accessors, img, out)
                    done = True
                    break
                if (
                    ins.mnemonic in ("sta", "stx", "sty", "inc", "dec")
                    and int(ins.operand or 0) in stored
                ):
                    done = True
                    break
            if done:
                break
            nxt = nb.data.get("succ") or []
    return out


def _pair_jump(
    c: int,
    site: int,
    stored: dict[int, tuple[int, int, str]],
    oracle: dict[int, AState],
    loop_index: dict[int, list[int]],
    accessors: list[Record],
    img: Any,
    out: list[dict[str, Any]],
) -> None:
    hi_c = (c & 0xFF00) | ((c + 1) & 0xFF)
    if c in stored and hi_c in stored:
        t = _pair(stored[c], stored[hi_c], oracle, loop_index, accessors, img, 0)
        if t is not None:
            out.append({**t, "cell": hx(c), "site": hx(site), "rts": False})


def _pair(
    lo: tuple[int, int, str],
    hi: tuple[int, int, str],
    oracle: dict[int, AState],
    loop_index: dict[int, list[int]],
    accessors: list[Record],
    img: Any,
    plus: int,
) -> dict[str, Any] | None:
    if lo[2] != hi[2]:
        return None
    reg = lo[2]
    loose = False  # the index is known by its bits only, so it may pass the table's end
    idx: list[int] | None = loop_index.get(lo[0])
    basis = "loop counter"
    if idx is None:
        st = oracle.get(lo[0])
        iv = getattr(st, reg) if st is not None else None
        # a set of values is evidence, and so is a widened value whose top bit is known clear
        # (a mask); "any even number" is not: then the table's own extent bounds the index,
        # and the targets are only inferred
        bounded = iv is not None and (
            iv.kind == "set" or (iv.kind == "tnum" and (iv.tv | iv.tm) < 0x80)
        )
        m = iv.members(256) if iv is not None and bounded else None
        if m is not None:
            idx, basis = sorted(m), "index values"
            loose = iv is not None and iv.kind == "tnum"
    auth = "derived"
    if idx is None:
        spans = {
            parse_hex(a.data["start"]): parse_hex(a.data["end"])
            for a in accessors
            if parse_hex(a.data["start"]) in (lo[1], hi[1])
        }
        if not spans:
            return None
        if hi[1] == lo[1] + 1 and hi[1] in spans:
            # one table of words (`LDA t,Y / LDA t+1,Y`): the index steps by two over the
            # whole table, which ends where the high bytes' extent ends
            idx = list(range(0, spans[hi[1]] - lo[1] - 1, 2))
        else:
            idx = list(range(min(e - s for s, e in spans.items())))
        basis, auth = "table extent", "inferred"
    targets: list[int] = []
    kept: list[int] = []
    end = 0x10000
    for i in idx:
        la, ha = lo[1] + i, hi[1] + i
        if loose and max(la, ha) >= end:
            break
        kept.append(i)
        if not (img.loaded(la) and img.loaded(ha)):
            continue
        targets.append(((img.read(ha) << 8 | img.read(la)) + plus) & 0xFFFF)
        if targets[-1] > max(lo[1], hi[1]):  # (the code it leads to is no part of the table)
            end = min(end, targets[-1])
    idx = kept
    if not targets:
        return None
    # one table of words (the high bytes one after the low ones, the index stepping by two):
    # its count is in words
    words = hi[1] == lo[1] + 1 and all(i % 2 == 0 for i in idx)
    return {
        "lo": hx(lo[1]),
        "hi": hx(hi[1]),
        "count": max(idx) // 2 + 1 if words else max(idx) + 1,
        "words": words,
        "index": reg,
        "index_basis": basis,
        "authority": auth,
        "targets": targets,
        "loads": [hx(lo[0]), hx(hi[0])],
    }
