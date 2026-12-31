"""The `walk` pass: instructions, real basic blocks and control edges from proven entries.

Derived entries are walked first along edges whose targets are certainly RAM; whatever is only
reachable through an inferred entry or a maybe-mapped target is walked after, at inferred
authority. A call or jump into mapped ROM is an edge to an external KB symbol and is not walked.
Indirect jumps and RTS dispatches get successors only from vector values. Where the walk goes on
after a `JSR` is `walk_calls`' business (the callee's exits, `frames`; `call_return`). A patched
opcode whose stored values are all known and keep the length is walked as each decode
(`opcode_variants`).

What an observed run executed fixes the decode: every such instruction is
walked as proven code and is `observed`, and a decode that starts inside one is dropped with a
`trace_conflict` open question. What only a simulated run executed is walked at inferred
authority. Where execution entered code that no entry leads to, an `exec_head` record says so
(an entry next round). All of it is in `walk_trace`.
"""

from __future__ import annotations

from collections import deque
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any

from rc64 import kbdata
from rc64.analyze import opcode_variants, trace_use
from rc64.analyze.base import Pass, RunContext, StoreView
from rc64.analyze.code import walk_calls, walk_trace
from rc64.analyze.code.call_returns import Written
from rc64.analyze.load import context
from rc64.analyze.state.banking import layers, seed_port
from rc64.analyze.util import Decoder, decoder, hx, image, parse_hex, program_mask
from rc64.cpu import domain_abstract as d
from rc64.cpu.decode import Instruction, decode
from rc64.store.records import Record

ENDERS = {"jmp", "rts", "rti", "brk"}
BLOCK_ENDERS = ENDERS | {"jsr"}


@dataclass
class WalkState:
    auth: dict[int, str] = field(default_factory=dict)
    ins: dict[int, Instruction] = field(default_factory=dict)
    stored_at: dict[int, int] = field(default_factory=dict)
    edges: dict[tuple[int, int, str], dict[str, Any]] = field(default_factory=dict)
    rejected: dict[int, tuple[str, int]] = field(default_factory=dict)
    jams: list[int] = field(default_factory=list)
    inline: dict[int, int] = field(default_factory=dict)  # jsr site -> argument bytes skipped
    inline_by: dict[int, str] = field(default_factory=dict)  # jsr site -> proposal claim id
    stops: dict[int, str] = field(default_factory=dict)  # jsr site -> why the walk stopped
    conflicts: dict[int, int] = field(default_factory=dict)  # dropped decode -> executed ins


class Walk(Pass):
    name = "walk"
    needs = frozenset({"image", "entry", "pinned", "region_class"})
    uses = frozenset(
        {
            "vector_value",
            "branch_value",
            "infeasible",
            "routine",
            "address_region",
            "state_port",
            "generated_region",
            "opcode_value",
            "proposal_claim",
            "xref",
            "call_return",
        }
        | trace_use.READS
    )
    produces = frozenset(
        {
            "ins",
            "block",
            "edge",
            "overlap_entry",
            "skipped",
            "rejected_target",
            "inline_arg_bytes",
            "exec_head",
        }
    )

    def run(self, view: StoreView, ctx: RunContext) -> Iterable[Record]:
        self.img = image(view)
        self.mask = program_mask(view)
        self.dec: Decoder = decoder(view)
        self.syms = kbdata.symbols()
        self.context = context.of(view)
        seed = view.artifact("seed") or {}
        self.default_port = d.const(seed_port(seed.get("cells", {})))
        ports = view.artifact("ports") or {}
        self.ports: dict[int, d.AV] = ports
        # An instruction first walked in this round has no state yet: it runs under the port
        # of the instruction the walk came from until the next round's state says. Without
        # this, code under a ROM is found one transfer a round (each target reads as ROM).
        self.seen = {parse_hex(i.data["addr"]) for i in view.of("ins")}
        self.carried: dict[int, d.AV] = {}
        self.infeasible = {
            (parse_hex(r.data["site"]), r.data["arm"]) for r in view.of("infeasible")
        }
        self.vectors: dict[int, list[tuple[int, str, str]]] = {}
        for v in view.of("vector_value"):
            if v.data.get("site"):
                self.vectors.setdefault(parse_hex(v.data["site"]), []).append(
                    (parse_hex(v.data["target"]), v.authority, v.id)
                )
        # self-modified branch offsets: the stored values' targets (`walk` keeps the image one)
        self.branch_values: dict[int, list[tuple[int, str, str]]] = {}
        for v in view.of("branch_value"):
            if not v.data.get("unknown"):
                self.branch_values.setdefault(parse_hex(v.data["site"]), []).append(
                    (parse_hex(v.data["target"]), v.authority, v.id)
                )
        self.no_return: set[int] = set()
        self.told_no_return: set[int] = set()  # by a directive or an accepted proposal
        self.inline_args: dict[int, int | None] = {}
        self.zero_term: set[int] = set()  # inline-argument callees that stop at a $00 byte
        self.terminator: dict[int, int] = {}  # callee -> the byte that ends its arguments
        self.proposed: dict[int, str] = {}  # callee -> the accepted proposal claim behind it
        directed: set[int] = set()
        for p in view.of("pinned"):
            if p.data["kind"] == "no_return":
                self.no_return.add(parse_hex(p.data["addr"]))
                self.told_no_return.add(parse_hex(p.data["addr"]))
                directed.add(parse_hex(p.data["addr"]))
            if p.data["kind"] == "inline_args":
                r0 = parse_hex(p.data["routine"])
                self.inline_args[r0] = p.data.get("size")
                directed.add(r0)
                if p.data.get("terminator") is not None:
                    self.terminator[r0] = int(p.data["terminator"])
        # accepted proposals (a directive for the same routine wins)
        for c in view.of("proposal_claim"):
            r0 = parse_hex(c.data["start"]) if c.data.get("start") else -1
            if r0 in directed or c.data["command"] not in ("no-return", "inline-args"):
                continue
            self.proposed[r0] = c.id
            if c.data["command"] == "no-return":
                self.no_return.add(r0)
                self.told_no_return.add(r0)
            else:
                self.inline_args[r0] = c.data.get("size")
                if c.data.get("terminator") is not None:
                    self.terminator[r0] = int(c.data["terminator"])
        # where a call to a routine that computes its return address comes back (`call_resume`)
        self.call_return = {
            parse_hex(c.data["site"]): (int(c.data["skips"]), c.authority)
            for c in view.of("call_return")
        }
        # how each routine whose exits are not all plain returns leaves (`frames`)
        self.exit_kinds: dict[int, set[str]] = {}
        self.guessed: set[int] = set()  # jsr sites walked on after only on a guess
        for r in view.of("routine"):
            e = parse_hex(r.data["entry"])
            if r.data.get("exits"):
                self.exit_kinds[e] = {
                    x["kind"] for x in r.data["exits"] if x.get("via") != "kernal"
                }
            if r.data.get("no_return"):
                self.no_return.add(e)
            if r.data.get("inline_args") and e not in self.inline_args:
                self.inline_args[e] = None
                if self._zero_terminated(view, r):
                    self.zero_term.add(e)
        self.generated: set[int] = set()  # bytes the program overwrites before running them
        for g in view.of("generated_region"):
            self.generated.update(range(parse_hex(g.data["start"]), parse_hex(g.data["end"])))
        # an opcode the program stores another instruction into runs only on a guess
        # (unless every stored opcode is known and keeps the length: each decode is walked)
        self.variants = opcode_variants.variants(view, self.img)
        self.generated.update(
            parse_hex(o.data["site"])
            for o in view.of("opcode_value")
            if parse_hex(o.data["site"]) not in self.variants
        )
        self.written = Written(view, self.img, self.mask, self.generated)
        self.regions = [
            (parse_hex(r.data["src"]), parse_hex(r.data["dst"]), int(r.data["len"]))
            for r in view.of("address_region")
        ]
        ws = WalkState()
        entries = view.of("entry")
        proven = [parse_hex(e.data["addr"]) for e in entries if e.authority != "inferred"]
        weak = [parse_hex(e.data["addr"]) for e in entries if e.authority == "inferred"]
        ran = trace_use.ran(view)
        # bytes inside an instruction an observed run executed: nothing else starts there
        self.fixed_inside = ran.inside
        later = self._walk(ws, proven + walk_trace.seeds(self, ran.fixed), "derived")
        self._walk(ws, weak + later + walk_trace.seeds(self, ran.weak), "inferred")
        self._demote_jams(ws)
        if ran is not trace_use.NONE:
            yield from walk_trace.settle(self, ws, ran, entries, view)
            yield from walk_trace.heads(self, ws, ran, entries, view)
        yield from self._records(ws, entries)

    # ---- walking -----------------------------------------------------------------------------

    def _decode(self, a: int) -> tuple[Instruction | None, int | None, str]:
        """The instruction at a, the storage address when relocated, or a rejection reason."""
        for src, dst, n in self.regions:
            if dst <= a < dst + n:
                off = a - dst

                def read(x: int, s: int = src, t: int = dst) -> int:
                    return self.img.read(s + (x - t))

                ins = decode(read, a)
                if off + ins.length > n:
                    return None, None, "relocated instruction runs past its region"
                return ins, src + off, ""
        if not self.mask[a]:
            return None, None, "not_loaded" if not self.img.loaded(a) else "not_program_ram"
        ins = self.dec.at(a)
        if not self.dec.fits(ins, self.mask):
            return None, None, "runs past the loaded image"
        return ins, None, ""

    def _target(self, src: int, t: int) -> tuple[str, str]:
        """('walk'|'maybe'|'external'|'reject', note) for executing at t from src."""
        for _src, dst, n in self.regions:
            if dst <= t < dst + n:
                return "walk", ""
        if self.context is not None and not self.mask[t] and self.context.covers(t):
            return "external", "context"  # the program that loads this part: never decoded
        port = self._port(src)
        lays = layers(port, t)
        roms = lays & {"basic", "kernal"}
        if lays == {"ram"}:
            return ("walk", "") if self.mask[t] else ("reject", "not_loaded")
        if roms and lays <= roms:
            return "external", sorted(roms)[0]
        if roms and self.syms.get(t) and not any(self.img.read(t + i) for i in range(3)) \
                and not any(lo <= t < hi for lo, hi in self.written.ranges):  # fmt: skip
            return "external", sorted(roms)[0]  # (nothing but zeros in the RAM below a ROM entry)
        if "ram" in lays and self.mask[t]:
            return "maybe", "/".join(sorted(lays))
        if lays & {"io", "charrom"} and "ram" not in lays:
            return "reject", "io_or_charrom"
        if roms:
            # RAM or ROM depending on the banking: the call goes to the ROM unless the program
            # put code under it, and nothing is loaded there
            return "external", ("maybe_" if "ram" in lays else "") + sorted(roms)[0]
        return "reject", "not_loaded"

    def _port(self, a: int) -> d.AV:
        got = self.ports.get(a)
        if got is None:
            got = self.carried.get(a)
        return self.default_port if got is None else got

    def _walk(self, ws: WalkState, starts: list[int], auth: str) -> list[int]:
        """Walk at `auth`; return targets that may only be walked at inferred authority."""
        work: deque[int] = deque(starts)
        later: list[int] = []
        inside = self.fixed_inside
        while work:
            a = work.popleft()
            if a in ws.auth:
                continue
            if inside and a in inside:
                ws.conflicts.setdefault(a, inside[a])
                continue
            ins, stored, why = self._decode(a)
            if ins is None:
                ws.rejected.setdefault(a, (why, -1))
                continue
            ws.auth[a], ws.ins[a] = auth, ins
            if stored is not None:
                ws.stored_at[a] = stored
            # (an instruction that names the port cells may have changed them)
            carry = None if ins.operand in (0, 1) and ins.mode != "imm" else self._port(a)
            for t, kind, edge_auth, extra in self._succ(ws, ins):
                key = (a, t, kind)
                if carry is not None and t not in self.seen:
                    self.carried.setdefault(t, carry)
                ws.edges[key] = {"auth": edge_auth if auth == "derived" else "inferred", **extra}
                if extra.get("external"):
                    continue
                mode, note = (
                    self._target(a, t)
                    if kind != "fallthrough"
                    else ("walk", "")
                    if self.mask[t] or any(dst <= t < dst + n for _s, dst, n in self.regions)
                    else ("reject", "not_loaded")
                )
                if mode == "walk" and (
                    t in self.generated or kind == "call" and self.written.zeros(t)
                ):
                    mode, note = "maybe", "runtime_written"
                if mode == "external":
                    names = self.context.labels if note == "context" and self.context else self.syms
                    sym = names.get(t)
                    ws.edges[key].update(external=True, rom=note, symbol=sym)
                elif mode == "reject":
                    ws.rejected.setdefault(t, (note, a))
                elif mode == "maybe" or edge_auth == "inferred":
                    ws.edges[key].update(auth="inferred", maybe=note or None)
                    # already walking at inferred: follow it now, else defer to the inferred walk
                    (work if auth == "inferred" else later).append(t)
                else:
                    work.append(t)
        return later

    @staticmethod
    def _zero_terminated(view: StoreView, r: Record) -> bool:
        """An inline-argument routine whose loop loads through a pointer and branches on zero
        (`LDA (zp),Y / BEQ`): its arguments are a $00-terminated string."""
        blocks = {b.data["start"]: b for b in view.of("block")}
        ins = {i.data["addr"]: i.data for i in view.of("ins")}
        for b in r.data["blocks"]:
            seq = [ins[a] for a in blocks[b].data["ins"] if a in ins] if b in blocks else []
            for i, x in enumerate(seq):
                if (
                    x["mn"] == "lda"
                    and x["mode"] == "izy"
                    and any(y["mn"] == "beq" for y in seq[i + 1 : i + 3])
                ):
                    return True
        return False

    def _succ(self, ws: WalkState, ins: Instruction) -> list[tuple[int, str, str, dict[str, Any]]]:
        v = self.variants.get(ins.addr) if ins.addr not in ws.stored_at else None
        if v is None:
            return self._succ_one(ws, ins)
        # a patched opcode with every stored value known: each decode's successors, the image's
        # own proven only when a store puts it there too (`opcode_variants`)
        out = self._succ_one(ws, ins)
        if not v.image_stored:
            out = [(t, k, "inferred", {**e, "image_operand": True}) for t, k, _a, e in out]
        own = self.img.read(ins.addr)
        for op in v.stored:
            if op != own:
                var = opcode_variants.decode_as(self.img, ins, op)
                out += [
                    (t, k, auth, {**e, "opcode": f"${op:02X}"})
                    for t, k, auth, e in self._succ_one(ws, var)
                ]
        return out

    def _succ_one(
        self, ws: WalkState, ins: Instruction
    ) -> list[tuple[int, str, str, dict[str, Any]]]:
        mn, a = ins.mnemonic, ins.addr
        if ins.info.jam:
            ws.jams.append(a)
            return []
        if mn in ("rts", "rti"):
            return [
                (t, "rts_dispatch", auth, {"via": vid}) for t, auth, vid in self.vectors.get(a, [])
            ]
        if mn == "brk":
            return []
        patched = self.vectors.get(a, []) if ins.mode == "abs" else []
        if mn == "jmp":
            if ins.mode == "abs":
                if patched:
                    # a patched operand: the stored values are the targets; the image bytes
                    # are what runs only if no writer ran first
                    return [
                        (t, "jump", auth, {"via": vid, "patched": True}) for t, auth, vid in patched
                    ] + [(ins.operand or 0, "jump", "inferred", {"image_operand": True})]
                return [(ins.operand or 0, "jump", "derived", {})]
            return [
                (t, "indirect_jump", auth, {"via": vid}) for t, auth, vid in self.vectors.get(a, [])
            ]
        if mn == "jsr":
            return walk_calls.successors(self, ws, ins, patched)
        if ins.info.is_branch:
            out = []
            if (a, "taken") not in self.infeasible:
                bv = self.branch_values.get(a, [])
                if bv:
                    # a patched offset: the stored values are the targets; the image offset runs
                    # only if the branch executes before any writer
                    out += [
                        (t, "branch", auth, {"via": vid, "patched": True}) for t, auth, vid in bv
                    ]
                    out.append(
                        (ins.branch_target or 0, "branch", "inferred", {"image_operand": True})
                    )
                else:
                    out.append((ins.branch_target or 0, "branch", "derived", {}))
            if (a, "fallthrough") not in self.infeasible:
                out.append((ins.next, "fallthrough", "derived", {}))
            return out
        return [(ins.next, "fallthrough", "derived", {})]

    def _demote_jams(self, ws: WalkState) -> None:
        """A path that reaches JAM is wrong back to the last branch or JSR."""
        self.suspects: list[tuple[int, int]] = []
        preds: dict[int, list[int]] = {}
        for s, t, kind in ws.edges:
            if kind == "fallthrough":
                preds.setdefault(t, []).append(s)
        for j in ws.jams:
            cur, suspect = j, None
            seen = set()
            while cur not in seen:
                seen.add(cur)
                ws.auth[cur] = "inferred"
                ps = preds.get(cur, [])
                if len(ps) != 1:
                    break
                p = ps[0]
                pins = ws.ins[p]
                if pins.info.is_branch or pins.mnemonic == "jsr":
                    suspect = p
                    break
                cur = p
            self.suspects.append((j, suspect if suspect is not None else j))

    # ---- records -----------------------------------------------------------------------------

    def _records(self, ws: WalkState, entries: list[Record]) -> Iterable[Record]:
        for a in sorted(ws.ins):
            ins = ws.ins[a]
            data: dict[str, Any] = {
                "addr": hx(a),
                "len": ins.length,
                "mn": ins.mnemonic,
                "mode": ins.mode,
                "op": ins.operand if ins.operand is not None else None,
            }
            if a in ws.stored_at:
                data["stored_at"] = hx(ws.stored_at[a])
            if ins.info.jam:
                data["jam"] = True
            yield self.rec("ins", f"ins:{hx(a)}", ws.auth[a], data)
        for (s, t, kind), e in sorted(ws.edges.items()):
            data = {"src": hx(s), "dst": hx(t), "kind": kind}
            data.update({k: v for k, v in e.items() if k not in ("auth", "via") and v is not None})
            sup = [f"ins:{hx(s)}"] + ([e["via"]] if e.get("via") else [])
            yield self.rec(
                "edge", f"edge:{hx(s)}>{hx(t)}:{kind}", weakest_of(ws.auth[s], e["auth"]), data, sup
            )
        yield from self._blocks(ws, entries)
        for a in sorted(ws.ins):
            ins = ws.ins[a]
            for b in range(a + 1, a + ins.length):
                if b in ws.ins:
                    yield self.rec(
                        "overlap_entry",
                        f"overlap_entry:{hx(b)}@{hx(a)}",
                        ws.auth[b],
                        {"addr": hx(b), "inside": hx(a)},
                        [f"ins:{hx(a)}"],
                    )
        for t, (why, src) in sorted(ws.rejected.items()):
            # (a transfer not loaded is asked about by `part_loads`, where the loads are known)
            yield self.rec(
                "rejected_target",
                f"rejected_target:{hx(t)}",
                "derived",
                {"addr": hx(t), "why": why, "from": hx(src) if src >= 0 else None},
            )
        for site, size in sorted(ws.inline.items()):
            ins = ws.ins[site]
            by = ws.inline_by.get(site)
            yield self.rec(
                "inline_arg_bytes",
                f"inline_arg_bytes:{hx(ins.next)}",
                "inferred" if by else ws.auth[site],
                {"start": hx(ins.next), "end": hx(ins.next + size), "site": hx(site)},
                [by] if by else [],
            )
        for site, why in sorted(ws.stops.items()):
            if "unknown size" in why:
                yield self.unknown(
                    "inline_args_size",
                    hx(site),
                    f"walk stops after {hx(site)}: " + why,
                    "a directive inline_args with size or terminator",
                )
        for site in sorted(self.guessed & set(ws.ins)):
            ins = ws.ins[site]
            yield self.unknown(
                "return_address",
                hx(site),
                f"the routine {hx(ins.operand or 0)} called at {hx(site)} may not return to "
                f"{hx(ins.next)}: its stack depth or the address its RTS pulls is not known",
                "a no_return or inline_args directive for the routine, or a trace of the call",
                supports=[f"ins:{hx(site)}"],
            )
        for j, suspect in self.suspects:
            yield self.unknown(
                "bad_path",
                hx(j),
                f"path reaches JAM at {hx(j)}; suspect "
                f"{hx(suspect)} (an always-taken branch, a call that does not "
                "return, or inline arguments)",
                "a no_return/inline_args or flag directive at the suspect",
                "inferred",
            )
        jumped: set[int] = set()
        for s, t, kind in ws.edges:
            ins = ws.ins[s]
            if kind == "jump" and ins.mnemonic == "jmp" and t > ins.next:
                jumped.update(range(ins.next, t))
        for s, end in _runs_outside(jumped, ws):
            if end - s <= 256:
                yield self.rec(
                    "skipped", f"skipped:{hx(s)}", "inferred", {"start": hx(s), "end": hx(end)}
                )

    def _blocks(self, ws: WalkState, entries: list[Record]) -> Iterable[Record]:
        leaders = {parse_hex(e.data["addr"]) for e in entries}
        for s, t, kind in ws.edges:
            if (
                kind != "fallthrough"
                or ws.ins[s].mnemonic in BLOCK_ENDERS
                or ws.ins[s].info.is_branch
            ):
                leaders.add(t)
        for ins in ws.ins.values():
            if ins.mnemonic in BLOCK_ENDERS or ins.info.is_branch or ins.info.jam:
                leaders.add(ins.next)
        succ: dict[int, list[tuple[int, str]]] = {}
        for (s, t, kind), e in ws.edges.items():
            if not e.get("external") and kind != "call":
                succ.setdefault(s, []).append((t, kind))
        called: dict[int, list[int]] = {}
        for s, t, kind in ws.edges:
            if kind == "call":
                called.setdefault(s, []).append(t)
        done: set[int] = set()
        fall_targets = {t for (_s, t, k) in ws.edges if k == "fallthrough"}
        for a in sorted(ws.ins):
            if a in done or (a not in leaders and a in fall_targets):
                continue
            members = [a]
            cur = a
            while True:
                ins = ws.ins[cur]
                nxt = ins.next
                if (
                    ins.mnemonic in BLOCK_ENDERS
                    or ins.info.is_branch
                    or ins.info.jam
                    or nxt in leaders
                    or nxt not in ws.ins
                    or nxt in done
                ):
                    break
                members.append(nxt)
                cur = nxt
            done.update(members)
            last = ws.ins[members[-1]]
            outs = sorted(succ.get(members[-1], []))
            calls = sorted(called.get(members[-1], ()))
            auth = weakest_of(*(ws.auth[m] for m in members))
            yield self.rec(
                "block",
                f"block:{hx(a)}",
                auth,
                {
                    "start": hx(a),
                    "end": hx(last.addr + last.length),
                    "ins": [hx(m) for m in members],
                    "succ": [[hx(t), k] for t, k in outs],
                    "calls": [hx(c) for c in calls],
                },
                [f"ins:{hx(m)}" for m in members],
            )


def _runs_outside(addrs: set[int], ws: WalkState) -> Iterable[tuple[int, int]]:
    code = {a + i for a, ins in ws.ins.items() for i in range(ins.length)}
    free = sorted(addrs - code)
    start = prev = None
    for a in free:
        if start is None:
            start = prev = a
        elif prev is not None and a == prev + 1:
            prev = a
        else:
            assert prev is not None
            yield start, prev + 1
            start = prev = a
    if start is not None and prev is not None:
        yield start, prev + 1


def weakest_of(*auths: str) -> str:
    order = ["inferred", "derived", "observed"]
    return min(auths, key=order.index)
