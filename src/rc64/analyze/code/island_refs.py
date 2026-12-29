"""The `island_refs` pass: who could reach each island, and a class for the ones nobody can.

For every island the whole loaded image is searched for anything that could transfer control to
it, each hit an `inferred` `island_ref`:
- `le_word`: the island's start as a little-endian word (a vector, a table entry, an operand);
- `rts_table_word`: the start minus one (an `RTS`-dispatch table entry);
- `split_immediate`: `#<start` and `#>start` as immediates in proven or island code, in either
  order, at most `WINDOW` instructions apart;
- `vector_cell`: the word in `$0314-$0333` or `$FFFA-$FFFF`.
- `split_table`: an entry of a split low/high address table (a `table_cand`; the word forms
  of a table are `le_word` and `rts_table_word` hits already).
A hit's location is reported as proven code, proven data or unowned bytes ("referenced from
unowned bytes" is the usual thread to pull: a table whose accessor is not found yet).

An island with no hit gets a dead-code class from evidence, never a guess: `rom_copy` (matches a
ROM image), `unused_routine` (uses cells or calls routines of the proven program),
`abandoned_feature` (uses nothing the program uses) or `unknown` (undocumented opcodes). A class
never makes an island reachable.
"""

from __future__ import annotations

from collections.abc import Iterable

from rc64.analyze.base import Pass, RunContext, StoreView
from rc64.analyze.util import decoder, hx, image, parse_hex, program_mask
from rc64.store.records import Record

WINDOW = 8
VECTOR_CELLS = list(range(0x0314, 0x0334, 2)) + [0xFFFA, 0xFFFC, 0xFFFE]


class IslandRefs(Pass):
    name = "island_refs"
    needs = frozenset({"island", "image", "seed_state"})
    uses = frozenset({"ins", "accessor", "table_cand"})
    produces = frozenset({"island_ref", "dead_code_class", "island_promotion"})

    def run(self, view: StoreView, ctx: RunContext) -> Iterable[Record]:
        islands = view.of("island")
        if not islands:
            return
        img = image(view)
        mask = program_mask(view)
        dec = decoder(view)
        proven: dict[int, int] = {}  # byte -> instruction start
        for r in view.of("ins"):
            if r.authority != "inferred":
                a = parse_hex(r.data.get("stored_at") or r.data["addr"])
                for b in range(a, a + int(r.data["len"])):
                    proven[b] = a
        data_bytes: set[int] = set()
        for r in view.of("accessor"):
            if r.authority != "inferred":
                data_bytes.update(range(parse_hex(r.data["start"]), parse_hex(r.data["end"])))
        words: dict[int, list[int]] = {}
        for a in range(0xFFFF):
            if mask[a] and mask[a + 1]:
                words.setdefault(img.read(a) | img.read(a + 1) << 8, []).append(a)
        # immediates in proven and island code, in address order per run
        code_ins: list[tuple[int, int]] = []  # (site, immediate value)
        streams: list[list[int]] = [sorted(set(proven.values()))]
        for isl in islands:
            seq, pos, end = [], parse_hex(isl.data["start"]), parse_hex(isl.data["end"])
            while pos < end:
                seq.append(pos)
                pos += dec.at(pos).length
            streams.append(seq)
        imm_at: dict[int, int] = {}
        for seq in streams:
            for a in seq:
                ins = dec.at(a)
                if ins.mode == "imm" and ins.mnemonic in ("lda", "ldx", "ldy"):
                    imm_at[a] = int(ins.operand or 0)
                    code_ins.append((a, int(ins.operand or 0)))
        order = {a: i for seq in streams for i, a in enumerate(seq)}
        stream_of = {a: k for k, seq in enumerate(streams) for a in seq}

        def where(a: int) -> str:
            if a in proven:
                return "proven_code"
            if a in data_bytes:
                return "proven_data"
            return "unowned"

        for isl in islands:
            s = parse_hex(isl.data["start"])
            hits: list[tuple[str, str, list[str]]] = []  # (kind, at, cites)
            for kind, value in (("le_word", s), ("rts_table_word", (s - 1) & 0xFFFF)):
                for w in words.get(value, []):
                    if s <= w < parse_hex(isl.data["end"]):
                        continue
                    k = "vector_cell" if w in VECTOR_CELLS and kind == "le_word" else kind
                    hits.append((k, hx(w), []))
            lo_sites = [a for a, v in code_ins if v == s & 0xFF]
            hi_sites = [a for a, v in code_ins if v == s >> 8]
            for la in lo_sites:
                for ha in hi_sites:
                    if la == ha or stream_of.get(la) != stream_of.get(ha):
                        continue
                    if abs(order[la] - order[ha]) <= WINDOW:
                        hits.append(("split_immediate", hx(min(la, ha)), [hx(la), hx(ha)]))
            for tc in view.of("table_cand"):
                if tc.data["form"] == "split":
                    lo = parse_hex(tc.data["lo"])
                    hits += [
                        ("split_table", hx(lo + i), [])
                        for i, t in enumerate(tc.data["targets"])
                        if parse_hex(t) == s
                    ]
            seen: set[str] = set()
            for kind, at, cites in hits:
                rid = f"island_ref:{isl.data['start']}:{kind}:{at}"
                if rid in seen:
                    continue
                seen.add(rid)
                yield self.rec(
                    "island_ref",
                    rid,
                    "inferred",
                    {
                        "island": isl.id,
                        "kind": kind,
                        "at": at,
                        "location": where(parse_hex(at)),
                        "cites": cites,
                    },
                    [isl.id] + [f"ins:{c}" for c in cites if parse_hex(c) in proven],
                )
            if hits:
                if any(where(parse_hex(at)) == "unowned" for _k, at, _c in hits):
                    yield self.unknown(
                        "island_unowned_ref",
                        isl.data["start"],
                        "an island is referenced only from bytes nothing owns yet",
                        "find the table those bytes belong to (an accessor), or a trace",
                        "inferred",
                        [isl.id],
                    )
                continue
            if isl.data.get("kind") == "rom_copy":
                cls, why = "rom_copy", "matches the ROM image at the same address"
            elif any("undocumented" in r for r in isl.data["rules"]):
                cls, why = "unknown", "decodes with undocumented opcodes"
            elif isl.data.get("shared_cells") or isl.data.get("calls"):
                cls, why = "unused_routine", "uses the program's cells or calls its routines"
            else:
                cls, why = "abandoned_feature", "uses no cell or routine the program uses"
            yield self.rec(
                "dead_code_class",
                f"dead_code_class:{isl.data['start']}",
                "inferred",
                {"island": isl.id, "class": cls, "why": why},
                [isl.id],
            )
            yield self.unknown(
                "unreferenced_island",
                isl.data["start"],
                f"island {isl.data['start']}-{isl.data['end']} has no reference ({cls})",
                "a trace that executes it, or the table or vector that points at it",
                "inferred",
                [isl.id],
            )
