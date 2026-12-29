"""Self-modified code: every store whose address set touches a walked instruction.

One `patched_ins` per (instruction, byte) with the byte role (opcode, operand low, operand high)
and the stores that reach it. A patched opcode is flagged, never interpreted. Patched `JMP`/`JSR`
operands are vector cells (vector tracking reads `patched_ins`).

A write a run saw land in a walked instruction with another value than the image's
(`trace_patch`) backs a `patched_ins` the stores gave: it adds the run's writers and what it
stored (`seen`). Where no store was found statically the write is a `patch_seen` record of the
trace's authority and nothing more: a run does not say whether the byte ever executed with its
new value (start-up code that ran once is commonly reused as a buffer afterwards), so it must
not turn the instruction into patched code, whose operand the state walk gives up and whose
jump the walker stops trusting. No analysis pass reads `patch_seen`.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from rc64.analyze.base import Pass, RunContext, StoreView
from rc64.analyze.util import decoder, hx, parse_hex, runs
from rc64.store.records import Record, weakest

ROLES = ("opcode", "operand_lo", "operand_hi")
GENERATED_MIN = 8


class Smc(Pass):
    name = "smc"
    stage = "analysis"
    needs = frozenset({"xref", "ins"})
    uses = frozenset({"address_region", "copy", "trace_patch"})
    produces = frozenset({"patched_ins", "generated_region", "patch_seen"})

    def run(self, view: StoreView, ctx: RunContext) -> Iterable[Record]:
        dec = decoder(view)
        # A copy into its own relocated region writes exactly the bytes the walker decodes there
        # (the source bytes): that is relocation, not self-modification.
        relocating: dict[str, tuple[int, int]] = {}
        copies = view.map("copy")
        for reg in view.of("address_region"):
            c = copies.get(reg.data["copy"])
            if c is None:
                continue
            lo = parse_hex(reg.data["dst"])
            for site in c.data["sites"]:
                relocating[site] = (lo, lo + int(reg.data["len"]))

        def relocation(site: str, cell: int) -> bool:
            span = relocating.get(site)
            return span is not None and span[0] <= cell < span[1]

        # a cartridge's ROM cannot be written: a store there lands in the RAM beneath
        rom: set[int] = set()
        img = view.artifact("image")
        for c in (img.cart or {}).get("chips", []) if img is not None else []:
            rom.update(range(c["addr"], c["addr"] + c["size"]))
        byte_of: dict[int, tuple[int, int]] = {}
        auth = {}
        for r in view.of("ins"):
            a = parse_hex(r.data["addr"])
            auth[a] = r.authority
            for k in range(dec.at(a).length):
                if a + k not in rom:
                    byte_of.setdefault(a + k, (a, k))
        hits: dict[tuple[int, int], list[str]] = {}
        sites_auth: dict[str, str] = {}
        for x in view.of("xref"):
            if x.data["kind"] not in ("write", "modify"):
                continue
            # an indexed store whose index is unknown spans a whole page from its base: it
            # patches code only when the base itself is code (as for generated regions below)
            known = x.data.get("index_value", "?") != "?" or x.data.get("loop_index")
            if x.data.get("index") and not known and parse_hex(x.data["base"]) not in byte_of:
                continue
            for lo, hi in x.data["ranges"]:
                for cell in range(parse_hex(lo), parse_hex(hi)):
                    if cell in byte_of and not relocation(x.data["site"], cell):
                        hits.setdefault(byte_of[cell], []).append(x.data["site"])
                        sites_auth[x.data["site"]] = x.authority
        # Runtime-written code: walked bytes that an indexed store over a known range of at least
        # GENERATED_MIN bytes overwrites (a copy or fill over the region). What runs there is what
        # the store put there, not the image bytes; the walker only walks it as inferred.
        gen: dict[int, set[str]] = {}
        for x in view.of("xref"):
            d = x.data
            if d["kind"] not in ("write", "modify") or not d.get("index"):
                continue
            if not d["bounded"]:
                continue
            # An unknown index ("?", also what a full 0-255 loop gives) counts only when the store's
            # base is itself walked code: then the code there is what is being overwritten.
            known = d.get("index_value", "?") != "?" or d.get("loop_index")
            if not known and parse_hex(d["base"]) not in byte_of:
                continue
            span = sum(parse_hex(hi) - parse_hex(lo) for lo, hi in d["ranges"])
            if span < GENERATED_MIN:
                continue
            for lo, hi in d["ranges"]:
                for cell in range(parse_hex(lo), parse_hex(hi)):
                    if cell in byte_of and not relocation(d["site"], cell):
                        gen.setdefault(cell, set()).add(d["site"])
        for s0, e0 in runs(gen):
            writers = sorted(set().union(*(gen[c] for c in range(s0, e0))))
            yield self.rec(
                "generated_region",
                f"generated_region:{hx(s0)}",
                "derived",
                {"start": hx(s0), "end": hx(e0), "writers": writers},
                [f"xref:{w}" for w in writers],
            )
        # what runs saw written into walked instructions (a store of the image's own value
        # changes nothing: not a patch). An observed record's cell whose observed runs stored
        # the image's value, but a simulated run another, is a patch of `inferred` standing
        ran: dict[tuple[int, int], tuple[dict[str, Any], Record, str]] = {}
        for tp in view.of("trace_patch"):
            for wrote in tp.data["cells"]:
                cell = parse_hex(wrote["addr"])
                if cell not in byte_of:
                    continue
                own = [img.read(cell)]
                if wrote["values"] != own:
                    ran[byte_of[cell]] = (wrote, tp, tp.authority)
                elif wrote.get("values_simulated", own) != own:
                    sim = {
                        "values": wrote["values_simulated"],
                        "sites": sorted({*wrote["sites"], *wrote.get("sites_simulated", ())}),
                    }
                    ran[byte_of[cell]] = (sim, tp, "inferred")
        for a, k in sorted(hits):
            stores = hits[(a, k)]
            ins = dec.at(a)
            role = ROLES[k] if k < 3 else "operand"
            sup = [f"ins:{hx(a)}"] + [f"xref:{s}" for s in sorted(set(stores))]
            extra: dict[str, Any] = {}
            if (a, k) in ran:
                wrote, patch, pauth = ran[(a, k)]
                sup.append(patch.id)
                extra["seen"] = _seen(wrote, patch, pauth)
            yield self.rec(
                "patched_ins",
                f"patched_ins:{hx(a)}:{k}",
                weakest(auth[a], *(sites_auth[s] for s in stores)),
                {
                    "ins": hx(a),
                    "cell": hx(a + k),
                    "role": role,
                    "mn": ins.mnemonic,
                    # the operand of `JMP (v)` is where the vector is, not where it jumps
                    "vector": ins.mnemonic in ("jmp", "jsr") and k > 0 and ins.mode == "abs",
                    "mode": ins.mode,
                    "writers": sorted(set(stores)),
                    **extra,
                },
                sup,
            )
        for (a, k), (wrote, patch, pauth) in sorted(ran.items()):
            if (a, k) in hits:
                continue
            yield self.rec(
                "patch_seen",
                f"patch_seen:{hx(a)}:{k}",
                pauth,
                {
                    "ins": hx(a),
                    "cell": hx(a + k),
                    "role": ROLES[k] if k < 3 else "operand",
                    "mn": dec.at(a).mnemonic,
                    **_seen(wrote, patch, pauth),
                },
                [f"ins:{hx(a)}", patch.id],
            )


def _seen(wrote: dict[str, Any], patch: Record, pauth: str) -> dict[str, Any]:
    """What runs stored into one byte of an instruction, for the record that carries it."""
    return {
        "values": wrote["values"],
        "sites": wrote["sites"],
        "runs": patch.data["runs"],
        "evidence": patch.data["evidence"] if pauth == patch.authority else "simulated",
        **{k: wrote[k] for k in ("values_simulated", "sites_simulated") if k in wrote},
    }
