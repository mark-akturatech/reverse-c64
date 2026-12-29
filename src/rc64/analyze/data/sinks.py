"""The `sinks` pass: kind evidence for data, from where its bytes end up.

Three ways a range gets a kind, each a `derived` record citing its evidence:
- flow: a value loaded from the range reaches a store (same register, nothing in between in the
  block) whose role fixes the kind: SID register (`sid_data`), screen (`screen_data`), colour RAM
  (`colours`), charset (`charset`), bitmap (`bitmap`), sprite shape (`sprites`);
- print: a value loaded from the range is passed to the KERNAL's `CHROUT` (`text`), or the
  range is the zero-terminated string whose address BASIC's `STROUT` is called with;
- copy: a copy whose destination has such a role gives its source the destination's kind;
- relocated: image bytes a copy moves to other RAM take every sink of the place they are
  moved to (a program that relocates its data at start reads it only there);
- the VIC reads it: under a configuration the program sets, the screen, charset, bitmap or a
  sprite shape named by a sprite pointer store lies in the loaded image;
- a SID driver reads it: bytes read through a table-loaded pointer (`pointer_read`) by a routine
  that itself writes a SID voice register are the driver's data (`sid_driver`, a guess).
"""

from __future__ import annotations

from collections.abc import Iterable

from rc64.analyze.base import Pass, RunContext, StoreView
from rc64.analyze.data.vic import configs, sprite_shapes
from rc64.analyze.util import decoder, hx, image, parse_hex, program_mask, runs
from rc64.store.records import Record

KIND = {
    "sid_register": "sid_data",
    "screen": "screen_data",
    "colour_ram": "colours",
    "charset": "charset",
    "bitmap": "bitmap",
    "sprite_shape": "sprites",
}
LOAD = {"lda": "a", "ldx": "x", "ldy": "y", "lax": "a"}
STORE = {"sta": "a", "stx": "x", "sty": "y"}
CLOBBER = {
    "a": {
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
    },
    "x": {"ldx", "tax", "tsx", "inx", "dex", "lax", "las", "sbx", "jsr"},
    "y": {"ldy", "tay", "iny", "dey", "jsr"},
}


# the least a load must cover for its bytes to be graphics a store moves
FLOW_MIN = {"charset": 8, "bitmap": 8, "sprites": 3}
MOVE_MIN = 16  # bytes: a copy this long to other RAM moves data, it does not set variables


class Sinks(Pass):
    name = "sinks"
    needs = frozenset({"xref", "role", "state", "block", "vic_layout_fact", "edge"})
    uses = frozenset({"copy", "accessor", "pointer_read", "routine"})
    produces = frozenset({"sink"})

    def run(self, view: StoreView, ctx: RunContext) -> Iterable[Record]:
        dec = decoder(view)
        mask = program_mask(view)
        roles: dict[int, set[str]] = {}
        guessed_roles: set[tuple[int, str]] = set()  # (site, role) of roles that are guesses
        for r in view.of("role"):
            roles.setdefault(parse_hex(r.data["site"]), set()).add(r.data["role"])
            if r.authority == "inferred":
                guessed_roles.add((parse_hex(r.data["site"]), r.data["role"]))
        acc_of: dict[str, list[tuple[int, int, str]]] = {}
        guessed = {a.id for a in view.of("accessor") if a.authority == "inferred"}
        for acc in view.of("accessor"):
            for site_s in acc.data["sites"]:
                acc_of.setdefault(site_s, []).append(
                    (parse_hex(acc.data["start"]), parse_hex(acc.data["end"]), acc.id)
                )
        xrefs = view.map("xref")
        out: dict[tuple[str, int, int], dict[str, set[str]]] = {}

        weak: dict[tuple[str, int, int], bool] = {}
        # image bytes a copy moves to other RAM (a program that relocates its data at start):
        # what they are is what the destination is used as, not what their own memory later
        # becomes, so a VIC window claims none of them
        moves = [
            (parse_hex(c.data["src"]), parse_hex(c.data["dst"]), int(c.data["len"]), c)
            for c in sorted(view.of("copy"), key=lambda r: r.id)
            if c.data.get("src_in_image")
            and c.authority != "inferred"
            and int(c.data["len"]) >= MOVE_MIN
            and not 0xD000 <= parse_hex(c.data["dst"]) < 0xE000
        ]
        moved = {a for src, _d, n, _c in moves for a in range(src, src + n)}

        def put(
            kind: str, s: int, e: int, evidence: str, sup: list[str], firm: bool = True
        ) -> None:
            for cs, ce in runs(a for a in range(s, e) if mask[a]):
                o = out.setdefault((kind, cs, ce), {"evidence": set(), "supports": set()})
                o["evidence"].add(evidence)
                o["supports"].update(sup)
                weak[kind, cs, ce] = weak.get((kind, cs, ce), True) and not firm
            if evidence == "relocated":
                return
            # what the destination of a move is used as says what the moved bytes are
            for src, dst, n, c in moves:
                lo, hi = max(s, dst), min(e, dst + n)
                if lo < hi:
                    put(kind, src + lo - dst, src + hi - dst, "relocated", [c.id, *sup], firm)

        def source(site: int) -> list[tuple[int, int, list[str], bool]]:
            """The ranges a load reads, what says so, and whether that is more than a guess
            (a fallback extent says only where the table starts)."""
            got = acc_of.get(hx(site))
            if got:
                return [(s, e, [aid], aid not in guessed) for s, e, aid in got]
            x = xrefs.get(f"xref:{hx(site)}")
            if x is None or not x.data["bounded"]:
                return []
            return [
                (parse_hex(lo), parse_hex(hi), [x.id], True)
                for lo, hi in x.data["ranges"]
                if parse_hex(hi) - parse_hex(lo) <= 0x2000
            ]

        prints = {
            parse_hex(e.data["src"]): (e.data["symbol"], e.id)
            for e in view.of("edge")
            if e.data.get("external") and e.data.get("symbol") in ("CHROUT", "STROUT")
            and not str(e.data.get("rom", "")).startswith("maybe_")
        }  # fmt: skip
        img = image(view)
        blocks = sorted(view.of("block"), key=lambda b: parse_hex(b.data["start"]))
        into: dict[int, list[tuple[int, str]]] = {}
        for b in blocks:
            for d, how in b.data.get("succ", []):
                into.setdefault(parse_hex(d), []).append((parse_hex(b.data["start"]), how))
        left: dict[int, dict[str, int]] = {}  # block -> what each register still holds at its end
        for b in blocks:
            start = parse_hex(b.data["start"])
            # a value survives the branch not taken into a block nothing else enters
            only = into.get(start, [])
            held = (
                dict(left.get(only[0][0], {}))
                if len(only) == 1 and only[0][1] == "fallthrough"
                else {}
            )  # noqa: E501
            imm: dict[str, int] = {}
            for a in (parse_hex(t) for t in b.data["ins"]):
                ins = dec.at(a)
                mn = ins.mnemonic
                if mn in STORE and STORE[mn] in held:
                    sure: dict[str, bool] = {}  # kind -> some role that gives it is no guess
                    for ro in roles.get(a, set()):
                        if ro in KIND:
                            k = KIND[ro]
                            sure[k] = sure.get(k, False) or (a, ro) not in guessed_roles
                    for k in sorted(sure):
                        for s, e, sup, firm in source(held[STORE[mn]]):
                            # (less than one glyph or shape row is a variable, not graphics)
                            if e - s >= FLOW_MIN.get(k, 1):
                                put(k, s, e, "flow", sup + [f"xref:{hx(a)}"], firm and sure[k])
                    continue
                if a in prints:
                    name, eid = prints[a]
                    if name == "CHROUT" and "a" in held:
                        for s, e, sup, firm in source(held["a"]):
                            put("text", s, e, "chrout", sup + [eid], firm)
                    elif name == "STROUT" and "a" in imm and "y" in imm:
                        s = imm["a"] | imm["y"] << 8
                        e = next(
                            (x + 1 for x in range(s, min(s + 256, 0x10000)) if img.read(x) == 0), s
                        )  # noqa: E501
                        if e > s and all(mask[x] for x in range(s, e)):
                            put("text", s, e, "strout", [eid])
                for reg, mns in CLOBBER.items():
                    if mn in mns:
                        held.pop(reg, None)
                        imm.pop(reg, None)
                if mn in LOAD and ins.mode == "imm":
                    imm[LOAD[mn]] = int(ins.operand or 0)
                if mn in LOAD and ins.mode not in ("imm", "imp") and f"xref:{hx(a)}" in xrefs:
                    held[LOAD[mn]] = a
            left[start] = held
        for c in view.of("copy"):
            ckinds: set[str] = set()
            for cs in c.data["sites"]:
                ckinds |= {KIND[r] for r in roles.get(parse_hex(cs), set()) if r in KIND}
            for k in sorted(ckinds):
                put(k, parse_hex(c.data["src"]), parse_hex(c.data["src_end"]), "copy", [c.id])

        def shown(kind: str, s: int, e: int, what: str, firm: bool) -> None:
            for ps, pe in runs(a for a in range(s, e) if a not in moved):
                put(kind, ps, pe, what, [], firm)

        cfgs = configs(view)
        firm_cfgs = set(configs(view, firm=True))
        for cfg in cfgs:
            what = f"vic:{hx(cfg.bank)}:d018=${cfg.d018:02X}"
            parts = [("screen_data", cfg.screen, 1000)] if cfg.has_screen else []
            if cfg.has_chars and cfg.bitmap_mode:
                parts.append(("bitmap", cfg.bitmap, 0x1F40))
            elif cfg.has_chars and not cfg.charset_is_rom():
                parts.append(("charset", cfg.charset, 0x800))
            for kind, vs, n in parts:
                for cs, ce in cfg.cpu_ranges(vs, n):
                    if kind == "charset" and cfg.has_screen:
                        # the screen the same layout shows lies inside the 2K the character
                        # base selects: those glyphs are never the set's own
                        (ss, se), *_ = cfg.cpu_ranges(cfg.screen, 0x400)
                        for ps, pe in runs(a for a in range(cs, ce) if not ss <= a < se):
                            shown(kind, ps, pe, what, cfg in firm_cfgs)
                        continue
                    shown(kind, cs, ce, what, cfg in firm_cfgs)
        for start, sites in sprite_shapes(view).items():
            put(
                "sprites",
                start,
                start + 64,
                "sprite_pointer",
                [f"xref:{hx(s)}" for s in sorted(sites) if f"xref:{hx(s)}" in xrefs],
            )
        for pr, cites in sid_driven(view):
            for lo, hi in pr.data["ranges"]:
                put("sid_data", parse_hex(lo), parse_hex(hi), "sid_driver", [pr.id, *cites], False)
        for (kind, s, e), o in sorted(out.items(), key=lambda kv: (kv[0][1], kv[0][0])):
            yield self.rec(
                "sink",
                f"sink:{kind}:{hx(s)}:{hx(e)}",
                # a guess: a range only a layout that hangs on an early interrupt shows, or
                # one whose extent is a fallback
                "inferred" if weak[kind, s, e] else "derived",
                {"start": hx(s), "end": hx(e), "kind": kind, "evidence": sorted(o["evidence"])},
                sorted(o["supports"]),
            )


SID_VOICES = range(0xD400, 0xD415)  # the three voices' registers


def sid_driven(view: StoreView) -> list[tuple[Record, list[str]]]:
    """Every `pointer_read` in a routine that writes a SID voice register (its mirrors folded),
    with the xrefs of those writes."""
    # (by address: where the banking at the store is not known, `role` cannot say it is I/O)
    voice_writes = {
        parse_hex(x.data["site"])
        for x in view.of("xref")
        if x.data["kind"] == "write"
        and 0xD400 + (parse_hex(x.data["base"]) - 0xD400) % 0x20 in SID_VOICES
        and 0xD400 <= parse_hex(x.data["base"]) < 0xD800
    }
    if not voice_writes:
        return []
    ins_of = {b.data["start"]: b.data["ins"] for b in view.of("block")}
    routine_of: dict[int, str] = {}
    for rt in view.of("routine"):
        for b in rt.data["blocks"]:
            for a in ins_of.get(b, []):
                routine_of.setdefault(parse_hex(a), rt.id)
    writes_in: dict[str, list[int]] = {}
    for w in sorted(voice_writes):
        if w in routine_of:
            writes_in.setdefault(routine_of[w], []).append(w)
    out = []
    for pr in sorted(view.of("pointer_read"), key=lambda r: r.id):
        rid = routine_of.get(parse_hex(pr.data["site"]))
        if rid in writes_in:
            out.append((pr, [f"xref:{hx(w)}" for w in writes_in[rid]]))
    return out
