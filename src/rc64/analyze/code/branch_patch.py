"""Self-modified branch offsets: the targets a patched conditional branch can take.

`smc` records a store that reaches a branch's offset byte (`patched_ins` with role `operand_lo`).
Each value a walked store puts there (from the state's `stores`) is an offset; its target is
`next + signed offset`, a `branch_value` the walker adds as a taken edge and the state walk
follows. The image offset stays a possible target (it runs if the branch executes before the
first store). Only a proven branch counts: in bytes decoded on a guess (`inferred`), a "patched
offset" is a data store. A store whose value is not an enumerable set gives an `unknown` and a
`branch_value` marked `unknown` (no target): the taken arm can go anywhere, so the state walk
treats it as an unknown exit.

A patched opcode (`patched_ins` with role `opcode`) is an `opcode_value` when the bytes there
need not decode as the image's instruction: a stored value is unknown, or a value (the image's
own among them) gives another length, or one of them changes the flow (a jump, call, return,
branch, `BRK` or jam) and they differ, and a proven store writes it; `stored` lists the values
the stores put there when all are known. Where they are, and every value gives the image
instruction's length, the walker walks each decode; otherwise it walks
such a site only on a guess. An `INX`/`DEX` toggle keeps one length and one flow: its bytes stay
proven code.
"""

from __future__ import annotations

from collections.abc import Iterable

from rc64.analyze.base import Pass, RunContext, StoreView
from rc64.analyze.util import hx, parse_hex
from rc64.cpu.domain_abstract import AV
from rc64.cpu.opcodes import info
from rc64.cpu.state import AState
from rc64.store.records import Record, weakest

BRANCHES = frozenset({"bpl", "bmi", "bvc", "bvs", "bcc", "bcs", "bne", "beq"})


def target(site: int, offset: int) -> int:
    return (site + 2 + (offset - 0x100 if offset & 0x80 else offset)) & 0xFFFF


class BranchPatch(Pass):
    name = "branch_patch"
    stage = "analysis"
    needs = frozenset({"patched_ins", "state", "ins"})
    produces = frozenset({"branch_value", "opcode_value"})

    def run(self, view: StoreView, ctx: RunContext) -> Iterable[Record]:
        stores: dict[int, list[tuple[AV, AV, AState]]] = view.artifact("stores") or {}
        auth = {x.data["site"]: x.authority for x in view.of("xref")}
        proven = {r.data["addr"] for r in view.of("ins") if r.authority != "inferred"}
        image = view.artifact("image")
        ops = {
            parse_hex(p.data["cell"]) for p in view.of("patched_ins") if p.data["role"] == "opcode"
        }
        into = _stores_into(stores, ops) if image is not None and ops else {}
        for p in view.of("patched_ins"):
            if p.data["role"] == "opcode" and image is not None:
                cell = parse_hex(p.data["cell"])
                yield from self._opcode(p, into.get(cell, []), auth, image.read(cell))
                continue
            if p.data["role"] != "operand_lo" or p.data["mn"] not in BRANCHES:
                continue
            if p.data["ins"] not in proven:
                continue  # a "branch" in bytes decoded only on a guess: its stores are data
            site, cell = parse_hex(p.data["ins"]), parse_hex(p.data["cell"])
            offsets: dict[int, list[int]] = {}
            unknown: list[int] = []
            for w, lst in sorted(stores.items()):
                for addr, v, _post in lst:
                    m = addr.members(256)
                    if m is None or cell not in {a & 0xFFFF for a in m}:
                        continue
                    vals = v.members(256)
                    if vals is None:
                        unknown.append(w)
                        continue
                    for o in vals:
                        offsets.setdefault(o, []).append(w)
            if unknown:
                ws = sorted(set(unknown))
                yield self.unknown(
                    "offset",
                    hx(site),
                    f"the offset of {p.data['mn'].upper()} at {hx(site)} is stored from a value "
                    f"the analysis does not know ({', '.join(hx(w) for w in ws[:4])})",
                    "a known value at the writing store",
                    p.authority,
                    [p.id, *(f"xref:{hx(w)}" for w in ws)],
                )
                # the state walk reads this one: the taken arm leaves for an unknown target
                yield self.rec(
                    "branch_value",
                    f"branch_value:{hx(site)}>?",
                    p.authority,
                    {
                        "site": hx(site),
                        "cell": hx(cell),
                        "unknown": True,
                        "writers": [hx(w) for w in ws],
                    },
                    [p.id, *(f"xref:{hx(w)}" for w in ws)],
                )
            for o, ws in sorted(offsets.items()):
                ws = sorted(set(ws))
                t = target(site, o)
                yield self.rec(
                    "branch_value",
                    f"branch_value:{hx(site)}>{hx(t)}",
                    weakest(p.authority, *(auth.get(hx(w), "inferred") for w in ws)),
                    {
                        "site": hx(site),
                        "cell": hx(cell),
                        "offset": f"${o:02X}",
                        "target": hx(t),
                        "writers": [hx(w) for w in ws],
                    },
                    [p.id, *(f"xref:{hx(w)}" for w in ws)],
                )

    def _opcode(
        self,
        p: Record,
        writes: list[tuple[int, AV]],
        auth: dict[str, str],
        own: int,
    ) -> Iterable[Record]:
        """An `opcode_value` where the patched opcode's bytes need not decode as the image's
        (`writes`: the store sites that reach its cell and the values they store)."""
        values = {own}
        stored: set[int] = set()
        writers: set[int] = set()
        unknown = False
        for w, v in writes:
            writers.add(w)
            vals = v.members(256)
            if vals is None:
                unknown = True
            else:
                stored.update(vals)
        values |= stored
        if not writers or (not unknown and _fixed(values)):
            return
        ws = sorted(writers)
        if all(auth.get(hx(w), "inferred") == "inferred" for w in ws):
            return  # (only guessed code writes it: a store into data, as for branch offsets)
        yield self.rec(
            "opcode_value",
            f"opcode_value:{p.data['ins']}",
            weakest(p.authority, *(auth.get(hx(w), "inferred") for w in ws)),
            {
                "site": p.data["ins"],
                "values": None if unknown else [f"${v:02X}" for v in sorted(values)],
                **({} if unknown else {"stored": [f"${v:02X}" for v in sorted(stored)]}),
                "writers": [hx(w) for w in ws],
            },
            [p.id, *(f"xref:{hx(w)}" for w in ws)],
        )


def _stores_into(
    stores: dict[int, list[tuple[AV, AV, AState]]], cells: set[int]
) -> dict[int, list[tuple[int, AV]]]:
    """Cell -> (store site, value stored) for every store whose address can be one of `cells`."""
    out: dict[int, list[tuple[int, AV]]] = {}
    for w, lst in stores.items():
        for addr, v, _post in lst:
            m = addr.members(256)
            if m is None:
                continue
            for a in {a & 0xFFFF for a in m} & cells:
                out.setdefault(a, []).append((w, v))
    return out


def _fixed(values: set[int]) -> bool:
    """Every opcode in `values` gives one length and one flow (no control change among several)."""
    infos = [info(v) for v in values]
    lengths = {2 if i.mnemonic == "brk" else i.length for i in infos}
    flow = any(
        i.jam or i.mode == "rel" or i.mnemonic in ("jmp", "jsr", "rts", "rti", "brk") for i in infos
    )
    return len(lengths) == 1 and (not flow or len(values) == 1)
