"""How an object is written, by what it is.

`form` picks the written form of a data object from the static pass's kind and its layout, and
takes it back when the data pass or the final rewrite settled another kind: bytes that only looked
like text are no `.text`, a table is no picture. `decoded` gives the instructions of bytes an
answer settled as code, when they decode to the end. `spare` says of a few bytes nobody explained
that no instruction refers to them, where the facts show it.
"""

from __future__ import annotations

from typing import Any

from rc64.analyze.util import hx, parse_hex
from rc64.cpu.decode import Instruction, decode
from rc64.facts import Facts
from rc64.render import language_names, settled, splits
from rc64.style import tool_names

BINARY = ("charset", "bitmap", "screen_data", "colours")
TEXT = ("text", "screen_text")
SPARE_MAX = 16  # more bytes than a line of them: an answer says what they are
CHARS_MAX = 32 * 8  # bytes of a table of characters that stands in the source
INLINE_MAX = 40  # a graphics object shorter than one screen row stays in its module as bytes
# a written form -> the settled kinds it may stand for
STANDS_FOR = {"sprites": ("sprites",), "binary": BINARY, "text": ("text",),
              "music": ("music", "sound", "stream")}  # fmt: skip
WORD_KINDS = ("pointers", "table", "code", "state", "stream", "other")  # may hold addresses


def _static(o: Any, lay: splits.Layout | None) -> str:
    kind = o.data.get("kind")
    size = parse_hex(o.data["end"]) - parse_hex(o.data["start"])
    if kind == "sprites" and lay is not None and lay.has("sprite"):
        return "sprites"
    if kind in BINARY and size >= INLINE_MAX:
        return "binary"
    if kind in TEXT and lay is not None and lay.has("text"):
        return "text"
    if kind == "music" and lay is not None and lay.source.startswith("split.music"):
        return "music"
    return "inline"


def fits(sem: dict[str, Any], oid: str, form: str) -> bool:
    """Whether a written form may stand for what the object was settled as."""
    kind = settled.kind(sem, oid, None)
    return kind is None or form not in STANDS_FOR or kind in STANDS_FOR[form]


def form(o: Any, layouts: dict[str, splits.Layout], sem: dict[str, Any]) -> str:
    if o.data["class"] != "data" or o.data.get("joined"):  # (a joined table: its rows)
        return "inline"
    got = _static(o, layouts.get(o.id))
    if fits(sem, o.id, got):
        return got
    size = parse_hex(o.data["end"]) - parse_hex(o.data["start"])
    picture = settled.kind(sem, o.id, None) in ("charset", "bitmap", "screen_data")
    return "binary" if picture and size >= INLINE_MAX else "inline"


def few_characters(o: Any, sem: dict[str, Any]) -> bool:
    size = parse_hex(o.data["end"]) - parse_hex(o.data["start"])
    return settled.kind(sem, o.id, None) == "charset" and size <= CHARS_MAX


def may_hold_addresses(sem: dict[str, Any], oid: str) -> bool:
    return settled.kind(sem, oid, None) in (None, *WORD_KINDS)


def is_text(sem: dict[str, Any], oid: str) -> bool:
    """No answer says the object is something else than text."""
    return settled.kind(sem, oid, None) in (None, "text", "screen_data")


def decoded(r: Any, o: Any) -> list[Instruction] | None:
    """The instructions of an object an answer settled as code, or of bytes nobody explained that
    are the walk's instructions: they fill it, the assembler writes each as it stands, and no label
    falls inside one but on its operand. None when it is no such object."""
    s, e = parse_hex(o.data["start"]), parse_hex(o.data["end"])
    walked = o.data["class"] == "unknown" and s in r.ins
    kind = settled.kind(r.f.semantics, o.id, None)
    if o.data["class"] == "code" or not (kind == "code" or (walked and kind is None)):
        return None
    out: list[Instruction] = []
    a = s
    while a < e:
        ins = decode(r.img.read, a)
        if ins is None or a + ins.length > e or r.text(ins) is None:
            return None
        if any(x in r.internal for x in range(a + 2, a + ins.length)):
            return None
        if walked and a not in r.ins:
            return None
        out.append(ins)
        a += ins.length
    return out


def link_pairs(r: Any, code: list[Instruction]) -> None:
    """`lda #lo`, store, `lda #hi`, store one byte on: the two halves of a label's address, in
    code that has no address-load records of its own."""
    for lo, st, hi, st2 in zip(code, code[1:], code[2:], code[3:], strict=False):
        if (lo.mode, hi.mode) != ("imm", "imm") or st.mode not in ("abs", "zp") \
                or st.mnemonic[:2] != "st" or st2.mnemonic[:2] != "st" \
                or st2.operand != (st.operand or 0) + 1:  # fmt: skip
            continue
        target = (lo.operand or 0) | (hi.operand or 0) << 8
        if target in r.internal:
            for i, half in ((lo, "lo"), (hi, "hi")):
                r.imm_links.setdefault(i.addr, {"half": half, "target": hx(target)})


def refers(facts: Facts) -> set[int]:
    """Every address an instruction names, as far as the code says: where its access lands
    (`direct_spans`), an address it loads, a place it goes to."""
    held: set[int] | None = facts.memo.get("refers")
    if held is None:
        from rc64.ai.data_groups import direct_spans  # noqa: PLC0415

        held = facts.memo["refers"] = set()
        for x in facts.of("xref"):
            for lo, hi in direct_spans(facts, x):
                held.update(range(lo, min(hi, 0x10000)))
        held |= {parse_hex(r.data["target"]) for r in facts.of("imm_link")}
        held |= {parse_hex(r.data["dst"]) for r in facts.of("edge") if r.data.get("dst")}
        # (an arm the analysis proves is never taken has no edge: the branch names it all the same)
        held |= {
            int(i["op"])
            for i in facts.ins().values()
            if i.get("op") is not None and (i["mode"] == "rel" or i["mn"] in ("jmp", "jsr"))
        }
    return held


def finished(facts: Facts) -> bool:
    """Every routine has an answer: nothing in the source may wait for one."""
    return any(True for _ in facts.of("routine")) and not tool_names.partial(facts)


def _may_reach(facts: Facts, s: int, e: int) -> bool:
    """Whether an access whose index or pointer is not known may land in `s..e`, counting what
    follows a table (it may be more of it), not what follows code."""
    ends = facts.memo.get("code_ends")
    if ends is None:
        ends = facts.memo["code_ends"] = {
            parse_hex(o.data["end"]) for o in facts.of("object") if o.data["class"] == "code"
        }
    if s in ends:
        return False
    return any(parse_hex(lo) < e and parse_hex(hi) > s
               for x in facts.of("xref") for lo, hi in x.data.get("ranges") or [])  # fmt: skip


def spare(facts: Facts, o: Any) -> str | None:
    """In a finished program, what a few bytes nobody explained are when the facts say it: one
    value (or a lone `rts`), which no instruction names or may reach. None: an answer has to say."""
    s, e = parse_hex(o.data["start"]), parse_hex(o.data["end"])
    if e - s > SPARE_MAX or not finished(facts) or refers(facts) & set(range(s, e)):
        return None
    vals = {facts.image.read(a) for a in range(s, e)}
    if len(vals) > 1 or _may_reach(facts, s, e):
        return None
    if e - s == 1:
        return f"a spare {'rts' if vals == {0x60} else 'byte'}: no instruction refers to it"
    return f"{e - s} spare bytes: no instruction refers to them"


def unexplained_says(r: Any, o: Any, s: int, e: int, row: int) -> tuple[str, str]:
    """(the line above bytes nobody explained, the remark on a single row of them). A header an
    answer wrote says what they are; the clean source says once why they could not go."""
    if s in r.prose.headers:
        return "", ""
    clean = r.f.meta.get("clean")
    if clean is not None:
        for k in clean["kept"]:
            if parse_hex(k["start"]) <= s < (parse_hex(k["end"]) or 0x10000):
                return ("", "") if parse_hex(k["start"]) < s else (k["why"], "")
    what = spare(r.f, o) or "purpose not known"
    return (f"{e - s} bytes whose purpose is not known", "") if e - s > row else ("", what)


def _in_language(facts: Facts, o: Any) -> bool:
    """Every byte belongs to a stream a small language explains (data-languages)."""
    left = set(range(parse_hex(o.data["start"]), parse_hex(o.data["end"])))
    for g in language_names.usable(facts):
        for s, e in g.spans():
            left -= set(range(s, e))
    return not left


def unexplained(facts: Facts) -> list[tuple[str, str]]:
    """(id, why) of each run of a finished program that neither the facts nor an answer explain and
    no kept question accounts for."""
    if not finished(facts):
        return []
    out = []
    asked = tool_names.kept(facts.semantics)
    for o in facts.of("object"):
        if o.id in asked:
            continue
        rec = facts.semantics.get(o.id) or {}
        if o.data["class"] in ("code", "data") or rec.get("header") or settled.view(
                facts.semantics, o.id) or parse_hex(o.data["start"]) in facts.ins():  # fmt: skip
            continue
        if spare(facts, o) is None and not _in_language(facts, o):
            at = f"{o.data['start']}-{hx(parse_hex(o.data['end']) - 1)}"
            out.append((o.id, f"nothing says what the bytes at {at} are"))
    return out
