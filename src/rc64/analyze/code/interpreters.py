"""Interpreter loops: fetch routines, and the command table of a routine that fetches a byte
and dispatches on it (part of the `idioms` pass).

A fetch reads one byte through a pointer and advances the pointer by a constant on every path
(`LDA (p),Y / INC p / BNE + / INC p+1`), or is a `JMP (cell)` whose every target is such a
routine (one pointer per target). A command table is a fetch followed by a comparison chain on
the fetched byte: one entry per compared value plus the default range. Each entry has the
handler, the number of bytes its paths fetch (null when they disagree), and its effect on the
stream: `jump`, `call`, `return`, `next` (the pointer is reloaded from a word list), `end`, or
`plain`.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from rc64.analyze.util import Decoder, hx, parse_hex
from rc64.store.records import Record

MAX_PATHS = 256
IO = range(0xD000, 0xE000)


@dataclass
class Fetch:
    routine: int
    pointers: list[int]  # the low cell of each pointer it can read through
    step: int = 1
    via: int | None = None  # the vector cell, for a `JMP (cell)` dispatcher
    sites: list[int] = field(default_factory=list)  # the loads
    mixed: bool = False  # the cell also takes targets (from another table) that fetch nothing


@dataclass
class Loader:
    """A routine that reloads a fetch pointer from a word list: `LDA (q),Y / STA p / INY /
    LDA (q),Y / STA p+1` with `q` advanced by two."""

    routine: int
    pairs: list[tuple[int, int]]  # (list pointer q, fetch pointer p)
    via: int | None = None


def _advance(dec: Decoder, seq: list[int], n: int, p: int) -> int:
    """How far `p` is advanced by the instructions from `seq[n]`: the `INC p / BNE / INC p+1`
    idiom gives 1, `LDA p / CLC / ADC #k / STA p / BCC / INC p+1` gives k; else 0."""
    mns = [(dec.at(a).mnemonic, dec.at(a).mode, dec.at(a).operand) for a in seq[n:]]
    for i, (mn, _mode, op) in enumerate(mns):
        if mn == "inc" and op == p and i + 2 < len(mns) + 1:
            rest = mns[i + 1 : i + 3]
            if len(rest) == 2 and rest[0][0] == "bne" and rest[1] == ("inc", rest[1][1], p + 1):
                return 1
            if len(rest) >= 1 and rest[0][0] == "bne":
                return 1  # the high-byte increment is in the next block
        if mn == "adc" and _mode == "imm" and i >= 1:
            before = [m for m in mns[:i] if m[0] == "lda"]
            after = [m for m in mns[i + 1 :] if m[0] == "sta"]
            if before and before[-1][2] == p and after and after[0][2] == p:
                return int(op or 0)
    return 0


class Interpreters:
    def __init__(
        self,
        dec: Decoder,
        routines: list[Record],
        blocks: dict[int, Record],
        vector_values: list[Record],
        xrefs: dict[int, Record],
        auth: dict[int, str],
    ) -> None:
        self.dec = dec
        self.blocks = blocks
        self.auth = auth
        self.xrefs = xrefs
        self.routines = {parse_hex(r.data["entry"]): r for r in routines}
        self.by_site: dict[int, list[int]] = {}
        self.by_table: dict[int, dict[str, list[int]]] = {}  # site -> table -> targets
        for v in vector_values:
            if v.data.get("site"):
                site, target = parse_hex(v.data["site"]), parse_hex(v.data["target"])
                self.by_site.setdefault(site, []).append(target)
                for t in v.data.get("tables") or [v.data.get("table")]:
                    if t:
                        self.by_table.setdefault(site, {}).setdefault(t, []).append(target)
        self.fetches: dict[int, Fetch] = {}
        self.loaders: dict[int, Loader] = {}
        self._find_fetches()

    # ---- fetch routines and list loaders --------------------------------------------------------

    def _ins(self, entry: int) -> list[int]:
        r = self.routines.get(entry)
        if r is None:
            return []
        out: list[int] = []
        for b in [*r.data["blocks"], *r.data.get("shared", [])]:
            blk = self.blocks.get(parse_hex(b))
            if blk is not None:
                out += [parse_hex(a) for a in blk.data["ins"]]
        return sorted(out)

    def _find_fetches(self) -> None:
        for entry in sorted(self.routines):
            seq = self._ins(entry)
            if not seq or len(seq) > 24:
                continue
            izy = [
                (n, self.dec.at(a))
                for n, a in enumerate(seq)
                if self.dec.at(a).mnemonic == "lda" and self.dec.at(a).mode == "izy"
            ]
            last = self.dec.at(seq[-1]).mnemonic
            if len(izy) == 1 and last == "rts":
                n, ins = izy[0]
                p = int(ins.operand or 0)
                step = _advance(self.dec, seq, n + 1, p)
                writes_a = any(
                    self.dec.at(a).mnemonic in ("lda", "txa", "tya", "pla", "adc", "sbc")
                    for a in seq[n + 1 :]
                )
                if step and not writes_a:
                    self.fetches[entry] = Fetch(entry, [p], step, None, [ins.addr])
                    continue
            if len(izy) == 2 and last == "rts":
                # a list loader: two bytes through q stored into p and p+1, q advanced by two
                (n0, i0), (n1, i1) = izy
                q = int(i0.operand or 0)
                stores = [
                    int(self.dec.at(a).operand or 0)
                    for a in seq[n0 + 1 :]
                    if self.dec.at(a).mnemonic == "sta" and self.dec.at(a).mode in ("zp", "abs")
                ]
                paired = i1.operand == q and len(stores) >= 2 and stores[1] == stores[0] + 1
                if paired and stores[0] != q and _advance(self.dec, seq, n1 + 1, q) == 2:
                    self.loaders[entry] = Loader(entry, [(q, stores[0])])
        # a `JMP (cell)` whose every target is a fetch (or a loader) is one too
        for entry in sorted(self.routines):
            seq = self._ins(entry)
            if not seq or len(seq) > 4:
                continue
            j = self.dec.at(seq[-1])
            if j.mnemonic != "jmp" or j.mode != "ind":
                continue
            every = sorted(set(self.by_site.get(j.addr, [])))
            if not every:
                continue
            cell = int(j.operand or 0)
            # a cell several tables fill (a table per game phase): one table whose every entry
            # fetches makes the jump a fetch when that table is the one in use
            by = sorted(self.by_table.get(j.addr, {}).items())
            for targets in [every, *(sorted(set(g)) for _, g in by)]:
                if all(t in self.fetches for t in targets):
                    fs = [self.fetches[t] for t in targets]
                    if len({f.step for f in fs}) == 1:
                        self.fetches[entry] = Fetch(
                            entry,
                            [p for f in fs for p in f.pointers],
                            fs[0].step,
                            cell,
                            [s for f in fs for s in f.sites],
                            targets != every,
                        )
                        break
                elif all(t in self.loaders for t in targets):
                    self.loaders[entry] = Loader(
                        entry, [pr for t in targets for pr in self.loaders[t].pairs], cell
                    )
                    break

    # ---- command tables --------------------------------------------------------------------------

    def tables(self, chain: Any) -> list[dict[str, Any]]:
        """One command table per `JSR fetch` (or inline fetch) followed by a compare chain.
        `chain(rest, "cmp")` is the idioms pass's chain follower."""
        out = []
        for bstart in sorted(self.blocks):
            seq = [parse_hex(a) for a in self.blocks[bstart].data["ins"]]
            for n, a in enumerate(seq):
                ins = self.dec.at(a)
                f: Fetch | None = None
                if ins.mnemonic == "jsr" and int(ins.operand or 0) in self.fetches:
                    f = self.fetches[int(ins.operand or 0)]
                    rest = seq[n + 1 :]
                    if not rest:  # a call ends its block: the chain is in the block after it
                        ft = [
                            parse_hex(d)
                            for d, kind in self.blocks[bstart].data.get("succ", [])
                            if kind == "fallthrough"
                        ]
                        if len(ft) == 1 and ft[0] in self.blocks:
                            rest = [parse_hex(x) for x in self.blocks[ft[0]].data["ins"]]
                elif ins.mnemonic == "lda" and ins.mode == "izy":
                    p = int(ins.operand or 0)
                    if _advance(self.dec, seq, n + 1, p) != 1:
                        continue
                    k = n + 1
                    while k < len(seq) and self.dec.at(seq[k]).mnemonic in ("inc", "bne"):
                        k += 1
                    f = Fetch(bstart, [p], 1, None, [a])
                    rest = seq[k:]
                    if not rest:  # the chain starts in the block after the pointer increment
                        nb = [
                            parse_hex(d)
                            for d, kind in self.blocks[bstart].data.get("succ", [])
                            if kind == "branch"
                        ]
                        if len(nb) == 1 and nb[0] in self.blocks:
                            rest = [parse_hex(x) for x in self.blocks[nb[0]].data["ins"]]
                if f is None:
                    continue
                states, default, sites = chain(rest, "cmp")
                if not states or default is None:
                    continue
                out.append(self._table(a, bstart, f, states, default, sites))
        return out

    def _table(
        self,
        site: int,
        top: int,
        f: Fetch,
        states: list[tuple[int, int]],
        default: int,
        sites: list[int],
    ) -> dict[str, Any]:
        ptrs = set(f.pointers) | {p + 1 for p in f.pointers}
        saves: set[int] = set()
        raw = []
        for value, handler in [*states, (None, default)]:
            raw.append((value, handler, self._paths(handler, top, f, ptrs)))
        # cells a `call` handler saves the pointer in (a `return` handler loads them back)
        for _v, _h, paths in raw:
            for p in paths:
                if p["ptr_writes"] and p["saved"]:
                    saves |= p["saved"]
        commands = []
        sink: str | None = None
        lists: dict[int, set[int]] = {}
        for value, handler, paths in raw:
            counts = {p["count"] for p in paths}
            cyc = any(p["end"] == "cycle" for p in paths)
            args: int | None = counts.pop() if len(counts) == 1 and not cyc and paths else None
            effect = "plain"
            entry: dict[str, Any] = {"handler": hx(handler), "args": args}
            if any(p["next"] for p in paths):
                effect = "next"
                qs = sorted({q for p in paths for q, _ in p["next"]})
                entry["lists"] = [hx(q) for q in qs]
                for p in paths:
                    for q, fp in p["next"]:
                        lists.setdefault(q, set()).add(fp)
            elif any(p["ptr_writes"] for p in paths):
                if any(p["saved"] for p in paths):
                    effect = "call"
                elif any(p["loads"] & saves for p in paths):
                    effect = "return"
                elif all(p["count"] >= 2 for p in paths):
                    effect = "jump"
                # which argument bytes hold the target: known only when every path agrees
                tg = {(p["target"].get("lo"), p["target"].get("hi")) for p in paths}
                if effect in ("jump", "call") and len(tg) == 1:
                    lo, hi = tg.pop()
                    if lo is not None and hi is not None:
                        entry["target"] = {"lo": lo, "hi": hi}
            elif (
                paths
                and all(p["end"] == "exit" and p["count"] == 0 for p in paths)
                and not any(p["ram_writes"] for p in paths)
            ):
                effect = "end"  # fetches nothing, changes no player state, and leaves
            entry["effect"] = effect
            entry["continues"] = sorted({p["end"] for p in paths})
            s = next((p["sink"] for p in paths if p["sink"]), None)
            if s:
                entry["sink"] = s
                sink = sink or s
            if value is None:
                entry["range"] = "other"
            else:
                entry["value"] = value
            commands.append(entry)
        return {
            "site": site,
            "top": top,
            "fetch": f,
            "commands": commands,
            "compares": sites,
            "sink": sink,
            "lists": {q: sorted(v) for q, v in lists.items()},
        }

    def _paths(self, start: int, top: int, f: Fetch, ptrs: set[int]) -> list[dict[str, Any]]:
        """Every path from a handler to the interpreter's exit or back to its fetch."""
        done: list[dict[str, Any]] = []
        stack: list[tuple[int, dict[str, Any], frozenset[int]]] = [
            (
                start,
                {
                    "count": 0, "ptr_writes": set(), "saved": set(), "loads": set(),
                    "next": [], "ram_writes": False, "sink": None, "end": "",
                    "tags": {}, "stack": (), "target": {},
                },
                frozenset(),
            )
        ]  # fmt: skip
        while stack and len(done) < MAX_PATHS:
            at, st, seen = stack.pop()
            blk = self.blocks.get(at)
            if blk is None or at in seen:
                done.append({**st, "end": "cycle" if at in seen else "exit"})
                continue
            st = {
                **st,
                "ptr_writes": set(st["ptr_writes"]),
                "saved": set(st["saved"]),
                "loads": set(st["loads"]),
                "next": list(st["next"]),
                "tags": dict(st["tags"]),
                "target": dict(st["target"]),
            }
            held: int | None = None  # the cell A was last loaded from
            seq = [parse_hex(a) for a in blk.data["ins"]]
            for n, a in enumerate(seq):
                ins = self.dec.at(a)
                mn, op = ins.mnemonic, int(ins.operand or 0)
                tags = st["tags"]  # register -> which fetched byte it holds
                got: int | None = None
                if mn == "jsr":
                    if op in self.fetches and set(self.fetches[op].pointers) & ptrs:
                        if self.fetches[op].step == 1:
                            got = st["count"]
                        st["count"] += self.fetches[op].step
                        tags.pop("y", None)  # a fetch keeps X (it reads through `(p),Y`)
                    else:
                        tags.clear()
                        if op in self.loaders:
                            st["next"] += [pr for pr in self.loaders[op].pairs if pr[1] in ptrs]
                    held = None
                elif mn == "lda" and ins.mode == "izy" and op in f.pointers:
                    if _advance(self.dec, seq, n + 1, op):
                        got = st["count"]
                        st["count"] += 1
                    held = None
                if got is not None:
                    tags["a"] = got
                elif mn in ("tax", "tay"):
                    tags[mn[2]] = tags.get("a")
                elif mn in ("txa", "tya"):
                    tags["a"] = tags.get(mn[1])
                elif mn == "pha":
                    st["stack"] = (*st["stack"], tags.get("a"))
                elif mn == "pla":
                    tags["a"] = st["stack"][-1] if st["stack"] else None
                    st["stack"] = st["stack"][:-1]
                elif mn in ("sta", "stx", "sty") and ins.mode in ("zp", "abs"):
                    if op in f.pointers or op - 1 in f.pointers:
                        st["target"]["lo" if op in f.pointers else "hi"] = tags.get(mn[2])
                elif mn[:2] in ("ld", "ad", "sb", "an", "or", "eo", "as", "ls", "ro", "in", "de"):
                    reg = mn[2] if mn in ("ldx", "ldy", "inx", "iny", "dex", "dey") else "a"
                    loads = mn[:2] in ("ld", "ad", "sb", "an", "or", "eo")
                    if loads or ins.mode in ("imp", "acc", "imm"):
                        tags.pop(reg, None)
                if got is not None:
                    pass
                elif mn == "lda" and ins.mode in ("zp", "abs"):
                    held = op
                    st["loads"].add(op)
                elif mn in ("sta", "stx", "sty") and ins.mode in ("zp", "abs"):
                    if op in ptrs:
                        st["ptr_writes"].add(op)
                    elif held is not None and held in ptrs:
                        st["saved"].add(op)
                    if 0xD400 <= op <= 0xD418:
                        st["sink"] = "sid"
                    elif 0xD000 <= op <= 0xD02E:
                        st["sink"] = st["sink"] or "vic"
                    elif op not in IO:
                        st["ram_writes"] = True
                elif mn in ("inc", "dec") and ins.mode in ("zp", "abs", "zpx", "abx"):
                    if op not in IO and op not in ptrs:
                        st["ram_writes"] = True
                elif mn in ("sta", "stx", "sty"):
                    # an indexed or indirect store: a chip register sink, or player state
                    x = self.xrefs.get(a)
                    rs = x.data["ranges"] if x else []
                    rng = [(parse_hex(lo), parse_hex(hi)) for lo, hi in rs]
                    if rng and all(lo >= 0xD400 and hi <= 0xD420 for lo, hi in rng):
                        st["sink"] = "sid"
                    elif rng and all(lo >= 0xD000 and hi <= 0xD030 for lo, hi in rng):
                        st["sink"] = st["sink"] or "vic"
                    elif ins.mode != "izy":
                        # a store through a pointer is output (a voice's registers, the
                        # screen); the interpreter's own state lives in addressed cells
                        st["ram_writes"] = True
                if mn in ("txa", "tya", "pla", "adc", "sbc", "and", "ora", "eor"):
                    held = None
            succ = [(parse_hex(d), k) for d, k in blk.data.get("succ", [])]
            succ = [(d, k) for d, k in succ if k in ("fallthrough", "branch", "jump")]
            if not succ:
                done.append({**st, "end": "exit"})
                continue
            for d, _k in succ:
                if d == top:
                    done.append({**st, "end": "loop"})
                else:
                    stack.append((d, st, seen | {at}))
        return done
