"""The `routines` pass: the routine partition, shared tails, tail calls, signatures, SCCs.

A routine is the blocks reachable from one entry over branch, fallthrough and jump edges without
crossing another entry. A block reachable from two entries is a shared tail owned by neither. A
JMP (or a fall through) into another entry is a tail call.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from rc64.analyze.base import Pass, RunContext, StoreView
from rc64.analyze.code import frames as fr
from rc64.analyze.util import hx, ins_map, parse_hex
from rc64.store.records import Record, weakest

INTRA = {"fallthrough", "branch", "jump"}
KERNAL_API = (0xFF81, 0xFFF5)  # the KERNAL jump table: every entry is a routine that returns


def _kernal_api(edges: list[dict[str, Any]]) -> bool:
    """An external jump into the KERNAL's jump table (the ROM mapped there)."""
    return any(
        e.get("external") and e.get("rom") == "kernal"
        and KERNAL_API[0] <= parse_hex(e["dst"]) <= KERNAL_API[1]
        for e in edges
    )  # fmt: skip


INDIRECT = {"indirect_jump", "rts_dispatch"}
READS = {
    "lda": "a",
    "ldx": "x",
    "ldy": "y",
    "tax": "",
    "tay": "",
    "txa": "",
    "tya": "",
    "tsx": "",
    "txs": "",
}


def tarjan(nodes: list[int], succ: dict[int, list[int]]) -> list[list[int]]:
    """Strongly connected components, iteratively, in reverse topological order (callees
    first)."""
    index: dict[int, int] = {}
    low: dict[int, int] = {}
    on: set[int] = set()
    stack: list[int] = []
    out: list[list[int]] = []
    counter = 0
    for root in nodes:
        if root in index:
            continue
        work: list[tuple[int, int]] = [(root, 0)]
        while work:
            v, i = work.pop()
            if i == 0:
                index[v] = low[v] = counter
                counter += 1
                stack.append(v)
                on.add(v)
            children = succ.get(v, [])
            if i < len(children):
                work.append((v, i + 1))
                w = children[i]
                if w not in index:
                    work.append((w, 0))
                elif w in on:
                    low[v] = min(low[v], index[w])
                continue
            for w in children:
                if w in on:
                    low[v] = min(low[v], low[w])
            if low[v] == index[v]:
                comp = []
                while True:
                    w = stack.pop()
                    on.discard(w)
                    comp.append(w)
                    if w == v:
                        break
                out.append(sorted(comp))
    return out


# registers read and written by each mnemonic (for signatures)
def _regs(mn: str, mode: str) -> tuple[set[str], set[str]]:
    rd: set[str] = set()
    wr: set[str] = set()
    if mode in ("abx", "zpx", "izx"):
        rd.add("x")
    if mode in ("aby", "zpy", "izy"):
        rd.add("y")
    table: dict[str, tuple[str, str]] = {
        "lda": ("", "a"),
        "ldx": ("", "x"),
        "ldy": ("", "y"),
        "lax": ("", "ax"),
        "sta": ("a", ""),
        "stx": ("x", ""),
        "sty": ("y", ""),
        "sax": ("ax", ""),
        "tax": ("a", "x"),
        "tay": ("a", "y"),
        "txa": ("x", "a"),
        "tya": ("y", "a"),
        "tsx": ("", "x"),
        "txs": ("x", ""),
        "pha": ("a", ""),
        "pla": ("", "a"),
        "inx": ("x", "x"),
        "dex": ("x", "x"),
        "iny": ("y", "y"),
        "dey": ("y", "y"),
        "cpx": ("x", ""),
        "cpy": ("y", ""),
        "cmp": ("a", ""),
        "bit": ("a", ""),
        "adc": ("a", "a"),
        "sbc": ("a", "a"),
        "and": ("a", "a"),
        "ora": ("a", "a"),
        "eor": ("a", "a"),
        "sbx": ("ax", "x"),
        "anc": ("a", "a"),
        "alr": ("a", "a"),
        "arr": ("a", "a"),
        "slo": ("a", "a"),
        "rla": ("a", "a"),
        "sre": ("a", "a"),
        "rra": ("a", "a"),
        "dcp": ("a", ""),
        "isc": ("a", "a"),
    }
    r, w = table.get(mn, ("", ""))
    rd |= set(r)
    wr |= set(w)
    if mn in ("asl", "lsr", "rol", "ror") and mode == "acc":
        rd.add("a")
        wr.add("a")
    return rd, wr


class Routines(Pass):
    name = "routines"
    needs = frozenset({"block", "edge", "entry", "ins"})
    uses = frozenset({"vector_value"})
    produces = frozenset({"routine", "shared_tail", "tail_call", "scc", "call_graph"})

    def run(self, view: StoreView, ctx: RunContext) -> Iterable[Record]:
        self.view = view
        blocks = {parse_hex(b.data["start"]): b for b in view.of("block")}
        ins = ins_map(view)
        block_of = {parse_hex(a): s for s, b in blocks.items() for a in b.data["ins"]}
        edges = view.of("edge")
        out_edges: dict[int, list[dict[str, Any]]] = {}
        for e in edges:
            out_edges.setdefault(parse_hex(e.data["src"]), []).append({**e.data, "id": e.id})
        entry_kind: dict[int, str] = {}
        why: dict[int, list[str]] = {}
        for e in view.of("entry"):
            a = parse_hex(e.data["addr"])
            if a in blocks:
                entry_kind[a] = e.data["kind"]
                why.setdefault(a, []).append(e.id)
        for e in edges:
            t = parse_hex(e.data["dst"])
            if e.data["kind"] in {"call"} | INDIRECT and t in blocks and not e.data.get("external"):
                entry_kind.setdefault(t, "subroutine" if e.data["kind"] == "call" else "dispatch")
                if len(why.setdefault(t, [])) < 4:
                    why[t].append(e.id)
        resumes = self._resumes(view, entry_kind, blocks, block_of, out_edges)
        for a in resumes:
            del entry_kind[a]
        entries = sorted(entry_kind)

        # reach: entry -> blocks reachable without crossing another entry
        reach: dict[int, set[int]] = {}
        tails: dict[int, set[tuple[int, int, str]]] = {}
        for ent in entries:
            seen, work = {ent}, [ent]
            tails[ent] = set()
            while work:
                b = work.pop()
                last = parse_hex(blocks[b].data["ins"][-1])
                for oe in out_edges.get(last, []):
                    if oe["kind"] not in INTRA or oe.get("external"):
                        continue
                    t = parse_hex(oe["dst"])
                    tb = block_of.get(t)
                    if tb is None:
                        continue
                    if t in entry_kind and t != ent:
                        tails[ent].add((last, t, oe["kind"]))
                        continue
                    if tb not in seen:
                        seen.add(tb)
                        work.append(tb)
            reach[ent] = seen
        owners: dict[int, list[int]] = {}
        for ent, bs in reach.items():
            for b in bs:
                owners.setdefault(b, []).append(ent)

        # call graph between routines
        cg: dict[int, set[int]] = {e: set() for e in entries}
        for ent in entries:
            for b in reach[ent]:
                last = parse_hex(blocks[b].data["ins"][-1])
                for oe in out_edges.get(last, []):
                    t = parse_hex(oe["dst"])
                    if oe["kind"] in {"call"} | INDIRECT and t in entry_kind:
                        cg[ent].add(t)
            for _s, t, _k in tails[ent]:
                cg[ent].add(t)
        sccs = tarjan(entries, {k: sorted(v) for k, v in cg.items()})
        # an SCC is named by its smallest member entry, so adding a routine renames nothing;
        # the callees-first position is the `order` field of the `scc` record
        scc_of = {m: f"scc:{hx(min(comp))}" for comp in sccs for m in comp}

        exits = self._frames(sccs, reach, blocks, ins, out_edges, entry_kind)
        returns = self._returns(entries, reach, blocks, ins, tails, out_edges, exits)
        for ent in entries:
            own = sorted(b for b in reach[ent] if owners[b] == [ent])
            shared = sorted(b for b in reach[ent] if len(owners[b]) > 1)
            ranges = _ranges(
                [
                    (parse_hex(blocks[b].data["start"]), parse_hex(blocks[b].data["end"]))
                    for b in own
                ]
            )
            sig = self._signature(ent, reach[ent], blocks, ins, out_edges, block_of)
            auth = weakest(*(blocks[b].authority for b in own)) if own else "inferred"
            data = {
                "entry": hx(ent),
                "kind": entry_kind[ent],
                "blocks": [hx(b) for b in own],
                "shared": [hx(b) for b in shared],
                "ranges": [[hx(s), hx(e)] for s, e in ranges],
                "calls": [hx(t) for t in sorted(cg[ent] - {t for _s, t, _k in tails[ent]})],
                "tail_calls": [hx(t) for t in sorted({t for _s, t, _k in tails[ent]})],
                "scc": scc_of[ent],
                "returns": returns[ent],
                "no_return": not returns[ent],
                **(
                    {"exits": [x.data() for x in exits[ent].exits]}
                    if exits[ent].kinds - {"return", "rti"}
                    or any(x.drop != 0 for x in exits[ent].exits)
                    else {}
                ),
                **(
                    {"frame_stores": [hx(a) for a in sorted(exits[ent].frame_stores)]}
                    if exits[ent].frame_stores
                    else {}
                ),
                "inline_args": sig.pop("inline_args"),
                **sig,
                **({"resumes": [hx(a) for a in held]} if (held := resumes & reach[ent]) else {}),
            }
            yield self.rec(
                "routine", f"r:{hx(ent)}", auth, data, [f"block:{hx(b)}" for b in own] + why[ent]
            )
            seen_tc: set[tuple[int, int]] = set()
            for s, t, k in sorted(tails[ent]):
                if (s, t) in seen_tc:
                    continue
                seen_tc.add((s, t))
                yield self.rec(
                    "tail_call",
                    f"tail_call:{hx(s)}>{hx(t)}@{hx(ent)}",
                    auth,
                    {"src": hx(s), "from": hx(ent), "to": hx(t), "via": k},
                )
        for b, ents in sorted(owners.items()):
            if len(ents) > 1:
                yield self.rec(
                    "shared_tail",
                    f"shared_tail:{hx(b)}",
                    blocks[b].authority,
                    {"block": hx(b), "shared_by": [f"r:{hx(e)}" for e in sorted(ents)]},
                )
        for i, comp in enumerate(sccs):
            yield self.rec(
                "scc",
                f"scc:{hx(min(comp))}",
                "derived",
                {
                    "order": i,
                    "members": [f"r:{hx(m)}" for m in comp],
                    "recursive": len(comp) > 1 or comp[0] in cg.get(comp[0], set()),
                },
            )
        yield self.rec(
            "call_graph",
            "call_graph:main",
            "derived",
            {"edges": [[f"r:{hx(a)}", f"r:{hx(b)}"] for a in entries for b in sorted(cg[a])]},
        )

    @staticmethod
    def _resumes(
        view: StoreView,
        entry_kind: dict[int, str],
        blocks: dict[int, Record],
        block_of: dict[int, int],
        out_edges: dict[int, list[dict[str, Any]]],
    ) -> set[int]:
        """Snapshot PCs (an entry whose only source is `snapshot_pc`) that flow from another
        proven entry reaches over branch, fall-through and jump edges: where execution was, not
        where a routine starts. Each stays an entry for the walk and is no
        routine head; a PC that a call or an indirect jump also targets keeps its routine."""
        pcs = {
            parse_hex(e.data["addr"])
            for e in view.of("entry")
            if e.data["sources"] == ["snapshot_pc"] and parse_hex(e.data["addr"]) in blocks
        }
        if not pcs:
            return set()
        proven = {parse_hex(e.data["addr"]) for e in view.of("entry") if e.data["proven"]}
        targets: set[int] = set()
        for lst in out_edges.values():
            for oe in lst:
                if oe["kind"] in {"call"} | INDIRECT and not oe.get("external"):
                    targets.add(parse_hex(oe["dst"]))
        pcs -= targets
        seeds = {a for a in entry_kind if a not in pcs and (a in proven or a in targets)}
        seen, work = set(seeds), list(seeds)
        while work:
            b = work.pop()
            if blocks[b].authority == "inferred":
                continue  # (a guess proves no flow)
            for oe in out_edges.get(parse_hex(blocks[b].data["ins"][-1]), []):
                tb = block_of.get(parse_hex(oe["dst"]))
                ok = oe["kind"] in INTRA and not oe.get("external")
                if ok and tb is not None and tb not in seen:
                    seen.add(tb)
                    work.append(tb)
        return pcs & seen

    def _frames(
        self,
        sccs: list[list[int]],
        reach: dict[int, set[int]],
        blocks: dict[int, Record],
        ins: dict[int, dict[str, Any]],
        out_edges: dict[int, list[dict[str, Any]]],
        entry_kind: dict[int, str],
    ) -> dict[int, fr.Frames]:
        """Each routine's exits (`frames`), callees first."""
        nxt: dict[int, int] = {}
        for b in blocks.values():
            seq = [parse_hex(a) for a in b.data["ins"]]
            for x, y in zip(seq, seq[1:], strict=False):
                nxt[x] = y

        def succ(a: int) -> list[tuple[int, str, dict[str, Any]]]:
            if a in nxt:
                return [(nxt[a], "fallthrough", {})]
            return [(parse_hex(e["dst"]), e["kind"], e) for e in out_edges.get(a, [])]

        out: dict[int, fr.Frames] = {}
        for comp in sccs:
            for ent in comp:
                order = [parse_hex(a) for b in reach[ent] for a in blocks[b].data["ins"]]
                out[ent] = fr.analyse(ent, order, ins, succ, lambda t: out.get(t))
        return out

    def _returns(
        self,
        entries: list[int],
        reach: dict[int, set[int]],
        blocks: dict[int, Record],
        ins: dict[int, dict[str, Any]],
        tails: dict[int, set[tuple[int, int, str]]],
        out_edges: dict[int, list[dict[str, Any]]],
        exits: dict[int, fr.Frames],
    ) -> dict[int, bool]:
        own: dict[int, bool] = {}
        via: dict[int, set[int]] = {}  # routine -> the targets its pushed exits dispatch to
        for ent in entries:
            r = False
            for x in exits[ent].exits:
                if x.via == "kernal" or x.kind == "above":
                    continue  # (a handler's KERNAL tail; a return above the caller)
                if x.kind == "pushed" and x.target is not None:
                    via.setdefault(ent, set()).add(x.target)
                else:
                    r = True
            for b in reach[ent]:
                end = parse_hex(blocks[b].data["ins"][-1])
                last = ins.get(end)
                # `JMP CHROUT` ends the routine in a KERNAL jump-table routine, which returns
                # to this routine's caller as a `JSR` to it returns here
                if last and last["mn"] == "jmp" and _kernal_api(out_edges.get(end, [])):
                    r = True
                # `JMP (vec)` ends the routine in whatever the vector holds: a routine that
                # returns, as often as not (`JSR play / play: JMP (state)`). Until the targets
                # say otherwise it may return, so the walk goes on after calls to it.
                if last and last["mn"] == "jmp" and last["mode"] == "ind":
                    r = True
            own[ent] = r
        # Monotone within a run: a routine seen to return in any round keeps returning. A
        # routine whose code is still incomplete reaches no RTS; flagging it no_return stops the
        # walk after every call to it, which starves its callers and locks in a wrong fixpoint.
        ever: set[int] = self.view.artifacts.setdefault("ever_returns", set())
        returns = {e: r or e in ever for e, r in own.items()}
        # (a routine that returns only through what its pushed addresses dispatch to is not
        # kept returning: the dispatch's target is an entry only from the next round on)
        dispatched: set[int] = set()
        for _ in range(len(entries) + 1):
            changed = False
            for ent in entries:
                if returns[ent]:
                    continue
                if any(returns.get(t, True) for _s, t, _k in tails[ent]):
                    returns[ent] = changed = True
                elif any(returns.get(t, True) for t in via.get(ent, ())):
                    returns[ent] = changed = True
                    dispatched.add(ent)
            if not changed:
                break
        ever.update(e for e, r in returns.items() if r and e not in dispatched)
        return returns

    def _signature(
        self,
        ent: int,
        bset: set[int],
        blocks: dict[int, Record],
        ins: dict[int, dict[str, Any]],
        out_edges: dict[int, list[dict[str, Any]]],
        block_of: dict[int, int],
    ) -> dict[str, Any]:
        """Registers read before written (inputs), written (outputs), stack effect and whether
        the routine pulls its own return address (inline arguments)."""
        inputs: set[str] = set()
        outputs: set[str] = set()
        defined_at: dict[int, set[str] | None] = {ent: set()}
        order: list[int] = []
        seen: set[int] = set()
        work = [ent]
        while work:
            b = work.pop(0)
            if b in seen:
                continue
            seen.add(b)
            order.append(b)
            last = parse_hex(blocks[b].data["ins"][-1])
            for e in out_edges.get(last, []):
                tb = block_of.get(parse_hex(e["dst"]))
                if e["kind"] in INTRA and tb in bset and tb not in seen:
                    work.append(tb)
                    defined_at.setdefault(tb, None)
        depth_min, pulls_return = 0, False
        for b in order:
            defined = set(defined_at.get(b) or set())
            depth = 0
            for a in blocks[b].data["ins"]:
                i = ins[parse_hex(a)]
                rd, wr = _regs(i["mn"], i["mode"])
                inputs |= rd - defined
                defined |= wr
                outputs |= wr
                if i["mn"] in ("pha", "php"):
                    depth += 1
                elif i["mn"] in ("pla", "plp"):
                    depth -= 1
                    if b == ent and depth < 0:
                        pulls_return = True
                depth_min = min(depth_min, depth)
            last = parse_hex(blocks[b].data["ins"][-1])
            for e in out_edges.get(last, []):
                tb = block_of.get(parse_hex(e["dst"]))
                if tb in bset:
                    prev = defined_at.get(tb)
                    defined_at[tb] = defined if prev is None else (prev & defined)
        reads_through = any(
            ins[parse_hex(a)]["mode"] == "izy" for b in order for a in blocks[b].data["ins"]
        )
        return {
            "inputs": sorted(inputs),
            "outputs": sorted(outputs),
            "stack_min": depth_min,
            "inline_args": pulls_return and reads_through,
        }


def _ranges(spans: list[tuple[int, int]]) -> list[tuple[int, int]]:
    out: list[tuple[int, int]] = []
    for s, e in sorted(spans):
        if out and s <= out[-1][1]:
            out[-1] = (out[-1][0], max(out[-1][1], e))
        else:
            out.append((s, e))
    return out
