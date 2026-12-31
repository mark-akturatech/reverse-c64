"""Vector tracking: the targets of indirect transfers, from the stores that set them.

Tracked cells: the KERNAL RAM vectors (`$0314-$0319`), the hardware vectors (`$FFFA-$FFFF`,
relevant when RAM is mapped there), and the pointer of every `JMP (abs)`. For each cell pair every
store to either byte is a writer; the word is read from the oracle's state after the store. When
some writer's state has both bytes written by the program, only such writers count (that drops the
half-installed value between `STA lo` and `STA hi`). Where both bytes hold several values the
words are crossed and stay candidates, except a word a writer pair gives (`vector_pairs`).
`RTS` dispatch targets come from the oracle (`rts_target`). Each target becomes a `vector_value`
(an entry next round) with its writers' authority; the walker turns those with a `site` into
indirect edges. What runs saw
(`trace_transfer`, `trace_handler`) is added by `vector_trace`.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from rc64.analyze import vector_pairs, vector_tables, vector_trace
from rc64.analyze.base import Pass, RunContext, StoreView
from rc64.analyze.load import context
from rc64.analyze.util import hx, image, parse_hex
from rc64.cpu.domain_abstract import AV
from rc64.cpu.state import AState, Env
from rc64.store.records import Record, weakest

HW = {
    0x0314: "CINV (IRQ)",
    0x0316: "CBINV (BRK)",
    0x0318: "NMINV (NMI)",
    0xFFFA: "NMI",
    0xFFFC: "RESET",
    0xFFFE: "IRQ",
}
KERNAL_DEFAULTS = {0xEA31, 0xFE66, 0xFE47, 0xFE43, 0xFCE2, 0xFF48, 0xEA81, 0xFEBC}
MAX_TARGETS = 64


class VectorTracking(Pass):
    name = "vector_tracking"
    stage = "analysis"
    needs = frozenset({"xref", "pointer", "accessor", "state"})
    produces = frozenset(
        {
            "vector_cell",
            "vector_value",
            "dispatch_table",
            "handler_root",
            "vector_contradiction",
            "vector_candidate",
        }
    )

    uses = frozenset(
        {
            "block",
            "loop",
            "index_range",
            "patched_ins",
            "copy",
            "proposal_claim",
            "state_machine",
            "entry",
            "trace_transfer",
            "trace_handler",
            "trace_value",
            "inline_arg_bytes",
            "routine",
        }
    )

    def run(self, view: StoreView, ctx: RunContext) -> Iterable[Record]:
        if not (view.has("trace_transfer") or view.has("trace_handler")):
            return self._tracked(view, ctx)
        got = list(self._tracked(view, ctx))
        return vector_trace.merge(self, view, got, HW, KERNAL_DEFAULTS)

    def _tracked(self, view: StoreView, ctx: RunContext) -> Iterable[Record]:
        img = image(view)
        tables = vector_tables.tables(view)
        table_cells = {t["cell"] for t in tables if t["cell"] != "stack"}
        table_rts = {t["site"] for t in tables if t["cell"] == "stack"}
        # table-backed state machines (`idioms`): the same pairing found at the writer, wherever
        # the jump is. Each is a dispatch table for the jump sites `_tables` did not pair.
        machine_stores: dict[str, set[int]] = {}  # cell -> the table stores (no cross product)
        paired = {(t["cell"], t["site"]) for t in tables}
        for sm in view.of("state_machine"):
            d = sm.data
            if d.get("form") != "table":
                continue
            # a paired table whose length is only its fallback extent takes the state
            # machine's bound: entries past it are whatever data follows the table
            for pt in tables:
                if (pt["cell"], pt["lo"], pt.get("index_basis")) == (
                    d["cell"], d["table"], "table extent",
                ) and d["bound"]["count"] < pt["count"]:  # fmt: skip
                    pt.update(
                        count=d["bound"]["count"],
                        index_basis=d["bound"]["basis"],
                        authority=sm.authority,
                        targets=[parse_hex(x["target"]) for x in d["states"]],
                        state_machine=sm.id,
                        words=d.get("stride") == 2,
                    )
            # a cell several tables fill (one jump, a table per game phase) takes them all
            new_sites = [s for s in d["sites"] if (d["cell"], s) not in paired]
            if not new_sites:
                continue
            machine_stores.setdefault(d["cell"], set()).update(parse_hex(x) for x in d["stores"])
            for site in new_sites:
                tables.append(
                    {
                        "lo": d["table"],
                        "hi": d["hi_table"],
                        "count": d["bound"]["count"],
                        "index": d["index"]["register"],
                        "index_basis": d["bound"]["basis"],
                        "authority": sm.authority,
                        "targets": [parse_hex(x["target"]) for x in d["states"]],
                        "loads": d["loads"],
                        "cell": d["cell"],
                        "site": site,
                        "rts": False,
                        "state_machine": sm.id,
                        "words": d.get("stride") == 2,
                    }
                )
        yield from self._table_records(view, tables)
        # (a table's value is one record: the cell's other writers do not give it again)
        tabled = {(t["cell"], x, t["site"]) for t in tables for x in t["targets"]}
        stores: dict[int, list[tuple[AV, AV, AState]]] = view.artifact("stores") or {}
        oracle: dict[int, AState] = view.artifact("oracle") or {}
        env: Env = view.artifact("oracle_env") or Env()
        auth = {parse_hex(r.data["addr"]): r.authority for r in view.of("ins")}
        inside: set[int] = set()  # bytes strictly inside a walked instruction
        for r in view.of("ins"):
            a = parse_hex(r.data["addr"])
            inside.update(range(a + 1, a + int(r.data.get("len", 1))))
        inside -= set(auth)
        cells: dict[int, dict[str, Any]] = {
            c: {"hardware": True, "name": n, "sites": []} for c, n in HW.items()
        }
        roots: dict[int, list[tuple[str, str, int, list[str]]]] = {}
        copies = list(view.of("copy"))
        # cells some walked store writes (a copy's source must not change under it)
        written: set[int] = set()
        for lst in stores.values():
            for addr, _v, _p in lst:
                m = addr.members(64)
                written |= set(m or ())
        for x in view.of("xref"):
            if x.data["mn"] == "jmp" and x.data["mode"] == "ind":
                c = parse_hex(x.data["base"])
                cells.setdefault(c, {"hardware": False, "name": None, "sites": []})
                cells[c]["sites"].append(parse_hex(x.data["site"]))
        # the operand of a patched JMP/JSR is a vector: whatever the writers store there is called
        for p in view.of("patched_ins"):
            if p.data.get("vector") and p.data["role"] == "operand_lo":
                c = parse_hex(p.data["cell"])
                cells.setdefault(c, {"hardware": False, "name": None, "sites": [], "patched": True})
                cells[c]["sites"].append(parse_hex(p.data["ins"]))
        # a `JMP (v)` whose operand low byte is patched jumps through one vector per value
        # stored there (a table of vectors picked by self-modification)
        for p in view.of("patched_ins"):
            if p.data.get("mode") != "ind" or p.data["role"] != "operand_lo":
                continue
            site = parse_hex(p.data["ins"])
            page = (img.read(site + 2) << 8) if img.loaded(site + 2) else None
            hi_patched = view.get(f"patched_ins:{p.data['ins']}:2") is not None
            lows: set[int] | None = set()
            for w in p.data["writers"]:
                for addr, value, _post in stores.get(parse_hex(w), []):
                    am, vm = addr.members(4), value.members(64)
                    if am is None or site + 1 not in am:
                        continue
                    if vm is None or lows is None:
                        lows = None
                    else:
                        lows |= set(vm)
            if page is None or hi_patched or not lows:
                continue
            for lo in sorted(lows):
                c = page | lo
                cells.setdefault(c, {"hardware": False, "name": None, "sites": []})
                if site not in cells[c]["sites"]:
                    cells[c]["sites"].append(site)
        # accepted proposals: a cell to track like a `JMP (abs)` cell, and targets given outright
        claims = view.of("proposal_claim")
        for pc in claims:
            if pc.data["command"] == "cell" and pc.data.get("role") == "vector":
                c = parse_hex(pc.data["cell"])
                cells.setdefault(c, {"hardware": False, "name": None, "sites": []})
                cells[c].setdefault("proposed", pc.id)
        writers_of: dict[int, list[tuple[int, AState]]] = {}
        later: dict[int, list[int]] = {}  # instruction -> the instructions after it in its block
        for b in view.of("block"):
            seq = [parse_hex(a) for a in b.data["ins"]]
            for i, a in enumerate(seq):
                if a in stores:
                    later[a] = [x for x in seq[i + 1 :] if x in stores]
        # a setter's stores once per calling context, where the joined state crosses the bytes
        per_ctx: dict[int, list[tuple[AV, AV, AState]]] = view.artifact("store_posts") or {}
        for site, lst in stores.items():
            for addr, _v, post in per_ctx.get(site) or lst:
                m = addr.members(256)
                if m is None:
                    continue
                for a in m:
                    for c in (a, a - 1):
                        if c in cells:
                            writers_of.setdefault(c, []).append((site, post))
        # a transfer into the program that loads this part, whose summary stores there
        for site, a, post in context.stores(view, oracle, env):
            for c in (a, a - 1):
                if c in cells:
                    writers_of.setdefault(c, []).append((site, post))
        for c, info in sorted(cells.items()):
            hi = (
                c + 1
                if info["hardware"] or info.get("patched") or info.get("proposed")
                else (c & 0xFF00) | ((c + 1) & 0xFF)
            )
            ws = writers_of.get(c, [])
            if not ws and not info["sites"]:
                continue
            from_machine = machine_stores.get(hx(c))
            if from_machine is not None:
                # a state machine's table loads give its targets; the cell's other writers
                # (immediate pairs, copies) still add theirs below
                ws = [(s, p) for s, p in ws if s not in from_machine]
            elif hx(c) in table_cells:
                # the paired table gives the targets entry by entry; the oracle's cross product
                # of the two bytes would add every mismatched pair
                yield self.rec(
                    "vector_cell",
                    f"vector_cell:{hx(c)}",
                    "derived",
                    {
                        "cell": hx(c),
                        "hardware": info["hardware"],
                        "name": info["name"],
                        "writers": [hx(s) for s, _ in sorted(ws, key=lambda w: w[0])],
                        "sites": [hx(s) for s in info["sites"]],
                        "table": True,
                    },
                )
                continue
            # A cell filled by a copy holds the copy's source bytes: one exact word, where the
            # loop's own stores only give "any byte of the source" for each half.
            targets: dict[int, set[int]] = {}
            crossed: set[int] = set()  # targets from a multi-valued low and high byte
            by_copy: set[int] = set()
            for cp in copies:
                d0, d1 = parse_hex(cp.data["dst"]), parse_hex(cp.data["dst_end"])
                if not (d0 <= c < d1 and d0 <= hi < d1) or not cp.data.get("src_in_image", True):
                    continue
                src = parse_hex(cp.data["src"])
                la, ha = src + c - d0, src + hi - d0
                if not (img.loaded(la) and img.loaded(ha)) or la in written or ha in written:
                    continue
                t = img.read(la) | img.read(ha) << 8
                sites_ = {parse_hex(x) for x in cp.data["sites"]}
                targets.setdefault(t, set()).update(sites_)
                by_copy |= sites_
            # the first store of a pair in one block leaves a half-installed word: not a value
            sites_w = {s for s, _ in ws}
            half = set()
            for s_ in sites_w:
                nxt = next((t for t in later.get(s_, ()) if t in sites_w), None)
                if nxt is not None and self._bytes(stores, s_) != self._bytes(stores, nxt):
                    half.add(s_)
            ws = [(s, p) for s, p in ws if s not in half]
            both = [(s, p) for s, p in ws if c in p.mem and hi in p.mem and s not in by_copy]
            use = both or [(s, p) for s, p in ws if s not in by_copy]
            for site, post in use:
                ws_ = self._words(post, c, hi, env)
                for t in ws_ or []:
                    targets.setdefault(t, set()).add(site)
                if ws_ and self._crossed(post, c, hi, env):
                    crossed.update(ws_)
            if both and info["hardware"]:
                high = {s for s, _ in ws if self._bytes(stores, s) == {hi}}
                for t, site in vector_pairs.page_words(ws, c, hi, env, high):
                    targets.setdefault(t, set()).add(site)
            # a word a writer pair stores is real even where both bytes are multi-valued
            pairs = vector_pairs.paired_words(view, c, auth) if crossed else {}
            guessed: set[int] = set()
            for site in info["sites"]:  # the value at the jump itself, when no writer gives one
                st = oracle.get(site)
                if not targets and st is not None and from_machine is None:
                    for t in self._words(st, c, hi, env) or []:
                        targets.setdefault(t, set())
                    plain = not (info.get("patched") or st.mem.keys() & {c, hi})
                    if not targets and st.havoc and plain:
                        # an unknown store on the way here may have changed the cell; what it
                        # holds everywhere else (the image, or the stored values) is a guess.
                        # (Not for the operand of a patched jump: its image value is what the
                        # program replaces.)
                        lv, hv = env.default(c).members(4), env.default(hi).members(4)
                        guessed = {h << 8 | lo_ for lo_ in lv or () for h in hv or ()}
                        targets.update((t, set()) for t in guessed)
            # A snapshot holds the cell's live value. It is a candidate, never an entry: a
            # snapshot taken before the program's init (Archon's, at its entry) holds whatever a
            # loader left there, and walking that as code pulls in junk. Writers decide; the
            # candidate waits for a trace or a plugin. The CPU vectors at $FFFA are left to
            # `entries`, which knows when RAM is seen there.
            observed: set[int] = set()
            live_ok = img.format == "vsf" and from_machine is None
            if live_ok and c < 0xFFFA and img.loaded(c) and img.loaded(hi):
                live = img.read(c) | img.read(hi) << 8
                if live not in targets:
                    observed.add(live)
                    targets[live] = set()
            yield self.rec(
                "vector_cell",
                f"vector_cell:{hx(c)}",
                "derived",
                {
                    "cell": hx(c),
                    "hardware": info["hardware"],
                    "name": info["name"],
                    "writers": [hx(s) for s, _ in sorted(ws, key=lambda w: w[0])],
                    "sites": [hx(s) for s in info["sites"]],
                    **({"table": True} if from_machine is not None else {}),
                },
            )
            for t, wsites in sorted(targets.items()):
                if t in KERNAL_DEFAULTS or not img.loaded(t):
                    continue
                if t in inside:
                    yield self.rec(
                        "vector_contradiction",
                        f"vector_contradiction:{hx(c)}>{hx(t)}",
                        "derived",
                        {
                            "cell": hx(c),
                            "target": hx(t),
                            "why": "target is inside a walked instruction",
                            "writers": [hx(s) for s in sorted(wsites)],
                        },
                        [f"vector_cell:{hx(c)}"],
                    )
                    continue
                # one proving writer is enough (as for a table): the word is stored by proven
                # code whatever is known of the cell's other writers
                auths = [auth.get(s, "inferred") for s in wsites] or ["derived"]
                wauth = "derived" if "derived" in auths else weakest(*auths)
                if t in guessed:
                    wauth = "inferred"
                if t in observed:
                    yield self.rec(
                        "vector_candidate",
                        f"vector_candidate:{hx(c)}>{hx(t)}",
                        "inferred",
                        {
                            "cell": hx(c),
                            "target": hx(t),
                            "writers": [],
                            "why": "the cell's live value in the snapshot (may be left over)",
                            "observed": "snapshot",
                        },
                        [f"vector_cell:{hx(c)}"],
                    )
                    continue
                if t in crossed and t not in pairs:
                    # Both bytes multi-valued: the pairing is lost (non-relational values), so
                    # the word may be spurious. A candidate for the trace stage, never an entry.
                    yield self.rec(
                        "vector_candidate",
                        f"vector_candidate:{hx(c)}>{hx(t)}",
                        "inferred",
                        {
                            "cell": hx(c),
                            "target": hx(t),
                            "writers": [hx(s) for s in sorted(wsites)],
                            "why": "low and high byte each have several values; pairing unknown",
                        },
                        [f"vector_cell:{hx(c)}"],
                    )
                    continue
                base = {
                    "cell": hx(c),
                    "target": hx(t),
                    "hardware": info["hardware"],
                    "writers": [hx(s) for s in sorted(wsites)],
                }
                sup = [f"ins:{hx(s)}" for s in sorted(wsites)]
                if t in crossed:  # (and paired: the pair's instructions support it too)
                    wauth = weakest(wauth, pairs[t][0])
                    sup += [x for x in pairs[t][1] if x not in sup]
                sup.append(f"vector_cell:{hx(c)}")
                if info["hardware"]:
                    yield self.rec(
                        "vector_value", f"vector_value:{hx(c)}>{hx(t)}", wauth, base, sup
                    )
                    # one handler installed in two vectors (CINV and $FFFE) is one root
                    roots.setdefault(t, []).append((wauth, info["name"], c, sup))
                for s in info["sites"]:
                    if (hx(c), t, hx(s)) in tabled:
                        continue
                    yield self.rec(
                        "vector_value",
                        f"vector_value:{hx(c)}>{hx(t)}@{hx(s)}",
                        wauth,
                        {**base, "site": hx(s)},
                        sup,
                    )
                if info.get("proposed") and not info["sites"] and not info["hardware"]:
                    # a proposed vector cell nothing jumps through directly: its stored words
                    # are entries (inferred: the proposal says they are called)
                    yield self.rec(
                        "vector_value",
                        f"vector_value:{hx(c)}>{hx(t)}",
                        "inferred",
                        {**base, "proposed": True},
                        [*sup, info["proposed"]],
                    )
        # a vector that already points into the program when a snapshot is taken: the handler
        # is live from the first instruction, installed by nothing the program still holds
        for e in view.of("entry"):
            for src in e.data.get("sources", []):
                if src.startswith("snapshot_vector_"):
                    c = parse_hex(src.rsplit("_", 1)[1])
                    # (inferred where only an unknown port may map the RAM word in)
                    seen = "inferred" if e.authority == "inferred" else "observed"
                    roots.setdefault(parse_hex(e.data["addr"]), []).append(
                        (seen, HW.get(c, hx(c)), c, ["seed:main"])
                    )
        for t, installs in sorted(roots.items()):
            auths = [x[0] for x in installs]
            yield self.rec(
                "handler_root",
                f"handler_root:{hx(t)}",
                "derived" if "derived" in auths else weakest(*auths),
                {
                    "addr": hx(t),
                    "vector": installs[0][1],
                    "cell": hx(installs[0][2]),
                    **({"vectors": [x[1] for x in installs]} if len(installs) > 1 else {}),
                },
                sorted({s_ for x in installs for s_ in x[3]}),
            )
        for pc in claims:
            if pc.data["command"] != "target" or not img.loaded(parse_hex(pc.data["target"])):
                continue
            site = pc.data["site"]
            yield self.rec(
                "vector_value",
                f"vector_value:proposal>{pc.data['target']}@{site}",
                "inferred",
                {
                    "cell": "proposal",
                    "target": pc.data["target"],
                    "hardware": False,
                    "writers": [],
                    "site": site,
                    "proposed": True,
                },
                [pc.id],
            )
        given = {r.data["site"] for r in view.of("rts_target") if r.data["targets"]}
        yield from self._frame_records(view, given | table_rts)
        for r in view.of("rts_target"):
            if r.data["site"] in table_rts:
                continue  # the paired table gives these targets
            for t in r.data["targets"]:
                tt = parse_hex(t)
                if not img.loaded(tt):
                    continue
                yield self.rec(
                    "vector_value",
                    f"vector_value:stack>{t}@{r.data['site']}",
                    r.authority,
                    {
                        "cell": "stack",
                        "target": t,
                        "hardware": False,
                        "writers": [],
                        "site": r.data["site"],
                    },
                    [r.id],
                )

    def _frame_records(self, view: StoreView, done: set[str]) -> Iterable[Record]:
        """A routine whose `RTS` or `RTI` pulls constants it pushed or stored into its own frame
        (`routine` exits, `frames`) returns to that word: a `vector_value` (an entry). Where the
        exit is a `JMP` into the KERNAL's interrupt tail, the word is the record's `exit`, not
        its `site`: the jump's own target is the KERNAL."""
        img = image(view)
        for r in view.of("routine"):
            for x in r.data.get("exits", ()):
                t = x.get("target")
                if t is None or x["site"] in done or not img.loaded(parse_hex(t)):
                    continue
                at = "exit" if x.get("via") == "kernal" else "site"
                yield self.rec(
                    "vector_value",
                    f"vector_value:frame>{t}@{x['site']}",
                    r.authority,
                    {"cell": "stack", "target": t, "hardware": False, "writers": [], at: x["site"]},
                    [r.id],
                )

    def _table_records(self, view: StoreView, tables: list[dict[str, Any]]) -> Iterable[Record]:
        img = image(view)
        inside: set[int] = set()  # bytes strictly inside a proven instruction
        if tables:
            for r in view.of("ins"):
                if r.authority != "inferred":
                    a = parse_hex(r.data["addr"])
                    inside.update(range(a + 1, a + int(r.data.get("len", 1))))
        refuted: set[tuple[str, int]] = set()
        # one jump can be fed by several tables (two blocks filling the same cell): each table is
        # its own record, and a target any of them gives is one value, citing every table
        values: dict[tuple[str, int, str], dict[str, Any]] = {}
        for t in tables:
            tid = f"dispatch_table:{t['lo']}:{t['hi']}@{t['site']}"
            sup = [f"ins:{s}" for s in t["loads"]]
            if t.get("state_machine"):
                sup = [t["state_machine"], *sup]
            for x in sorted(set(t["targets"])):
                if x in inside and (t["cell"], x) not in refuted:
                    refuted.add((t["cell"], x))
                    yield self.rec(
                        "vector_contradiction",
                        f"vector_contradiction:{t['cell']}>{hx(x)}",
                        "derived",
                        {
                            "cell": t["cell"],
                            "target": hx(x),
                            "why": "a table entry points inside a proven instruction",
                            "writers": t["loads"],
                        },
                        [t.get("state_machine") or f"ins:{t['loads'][0]}"],
                    )
            t = {**t, "targets": [x for x in t["targets"] if x not in inside]}
            yield self.rec(
                "dispatch_table",
                tid,
                t["authority"],
                {k: v for k, v in t.items() if k not in ("authority", "targets")}
                | {
                    "targets": [hx(x) for x in sorted(set(t["targets"]))],
                    "words": bool(t.get("words")),
                },
                sup,
            )
            for x in sorted(set(t["targets"])):
                if x in KERNAL_DEFAULTS or not img.loaded(x):
                    continue
                v = values.setdefault(
                    (t["cell"], x, t["site"]), {"auths": [], "loads": set(), "tables": []}
                )
                v["auths"].append(t["authority"])
                v["loads"].update(t["loads"])
                v["tables"].append(tid)
        for (cell, x, site), v in sorted(values.items()):
            tids = sorted(set(v["tables"]))
            yield self.rec(
                "vector_value",
                f"vector_value:{cell}>{hx(x)}@{site}",
                # one table that proves the target is enough
                "derived" if "derived" in v["auths"] else weakest(*v["auths"]),
                {
                    "cell": cell,
                    "target": hx(x),
                    "hardware": False,
                    "writers": sorted(v["loads"]),
                    "site": site,
                    "table": tids[0],
                    **({"tables": tids} if len(tids) > 1 else {}),
                },
                tids,
            )

    @staticmethod
    def _bytes(stores: dict[int, list[tuple[AV, AV, AState]]], site: int) -> frozenset[int]:
        """The addresses a store site writes (empty when not known)."""
        out: set[int] = set()
        for addr, _v, _post in stores.get(site, []):
            out |= {a & 0xFFFF for a in addr.members(256) or ()}
        return frozenset(out)

    @staticmethod
    def _crossed(st: AState, lo: int, hi: int, env: Env) -> bool:
        lv, hv = st.cell(lo, env).members(MAX_TARGETS), st.cell(hi, env).members(MAX_TARGETS)
        return lv is not None and hv is not None and len(lv) > 1 and len(hv) > 1

    @staticmethod
    def _words(st: AState, lo: int, hi: int, env: Env) -> list[int] | None:
        lv, hv = st.cell(lo, env).members(MAX_TARGETS), st.cell(hi, env).members(MAX_TARGETS)
        if lv is None or hv is None or len(lv) * len(hv) > MAX_TARGETS:
            return None
        return sorted(h << 8 | lo_ for lo_ in lv for h in hv)
