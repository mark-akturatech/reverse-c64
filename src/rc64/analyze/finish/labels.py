"""The `labels` pass: a name for every address the renderer defines, before any model.

Precedence: human (semantics.json), KB symbol, analysis-derived, auto. Auto names are
`sub_xxxx` (routine entries), `lbl_xxxx` (other code targets), `dat_<kind>_xxxx` (data
objects), `u_xxxx` (unknown runs), `zp_xx` (zero-page cells) and are flagged `auto` so later
stages know they are placeholders. One name maps to one address.
"""

from __future__ import annotations

import bisect
import re
from collections.abc import Iterable

from rc64 import kbdata
from rc64.analyze.base import Pass, RunContext, StoreView
from rc64.analyze.data import io_view
from rc64.analyze.load import context
from rc64.analyze.util import hx, parse_hex, program_mask
from rc64.semantics.system_cells import kb_names
from rc64.store.records import Record

_IDENT = re.compile(r"[^a-z0-9_]+")
# kinds that say only that the bytes are unused: never the name of a cell the program writes
FILLER_KINDS = frozenset({"padding", "screen_unused"})


def kind_slug(kind: str | None) -> str:
    return _IDENT.sub("_", (kind or "").lower()).strip("_")


class Labels(Pass):
    name = "labels"
    stage = "finish"
    needs = frozenset({"object", "routine", "edge", "ins"})
    uses = frozenset(
        {
            "derived_name",
            "xref",
            "sink",
            "address_byte",
            "imm_link",
            "pointer",
            "copy",
            "handler_root",
            "semantic_status",
            "signature_match",
        }  # fmt: skip
    )
    produces = frozenset({"label", "label_under_io", "label_conflict"})

    def run(self, view: StoreView, ctx: RunContext) -> Iterable[Record]:
        mask = program_mask(view)
        want: dict[int, tuple[str, str, str]] = {}  # addr -> (name, tier, for)
        tool: dict[int, str] = {}  # addr -> the best name the tools give (no draft)
        rank = {"human": 0, "kb": 1, "signature": 2, "derived": 3, "auto": 4}

        def offer(a: int, name: str, tier: str, for_: str) -> None:
            old = want.get(a)
            if old is None or rank[tier] < rank[old[1]]:
                if old is not None and old[1] != "human":
                    tool[a] = old[0]
                want[a] = (name, tier, for_)

        for r in view.of("routine"):
            e = parse_hex(r.data["entry"])
            offer(e, f"sub_{e:04x}", "auto", r.id)
        # sites whose operand is a chip register's address, whatever bytes the image holds
        # there: register address -> its KB name
        chips: dict[int, str] = {}
        chip_sites: set[int] = set()
        for xr in view.of("xref"):
            if not io_view.chip_site(xr.data) or xr.data["mode"] not in ("abs", "abx", "aby"):
                continue
            at = parse_hex(xr.data["base"])
            reg = io_view.register_name(at, xr.data["ranges"])
            if reg is not None or io_view.in_io(at):
                chip_sites.add(parse_hex(xr.data["site"]))
            if reg is not None:
                chips[reg[0]] = reg[1]
        # cells a proven instruction writes by its own operand (no index): a filler object
        # starting there is named as the variable it is
        written = {
            parse_hex(x.data["base"])
            for x in view.of("xref")
            if x.authority != "inferred"
            and x.data["index"] is None
            and x.data["mode"] in ("abs", "zp")
            and x.data["kind"] in ("write", "modify")
            and parse_hex(x.data["site"]) not in chip_sites
        }
        for o in view.of("object"):
            s = parse_hex(o.data["start"])
            cls = o.data["class"]
            if cls == "code":
                offer(s, f"lbl_{s:04x}", "auto", o.id)
            elif cls == "data":
                k = kind_slug(o.data.get("kind"))
                if k in FILLER_KINDS and s in written:
                    k = "variable"
                if k == "variable" and s < 0x100:
                    offer(s, f"zp_{s:02x}", "auto", o.id)  # as a PRG's zero-page cell is named
                    continue
                offer(s, f"dat_{k}_{s:04x}" if k and k != "bytes" else f"dat_{s:04x}", "auto", o.id)
            else:
                offer(s, f"u_{s:04x}", "auto", o.id)
        ins_at = {parse_hex(i.data["addr"]): i for i in view.of("ins")}
        for ed in view.of("edge"):
            t = parse_hex(ed.data["dst"])
            if t in ins_at and ed.data["kind"] != "fallthrough":
                offer(t, f"lbl_{t:04x}", "auto", f"ins:{hx(t)}")
        # operand targets inside the image need a label at (or before) the target
        starts = sorted(ins_at)
        for i in ins_at.values():
            op, mode = i.data.get("op"), i.data["mode"]
            if op is None or mode in ("imm", "rel", "imp", "acc"):
                continue
            if parse_hex(i.data["addr"]) in chip_sites:
                continue
            if mask[op] and op in ins_at:
                offer(op, f"lbl_{op:04x}", "auto", f"ins:{hx(op)}")
            elif mask[op]:
                idx = bisect.bisect_right(starts, op) - 1
                if idx >= 0:
                    s = starts[idx]
                    if s <= op < s + int(ins_at[s].data["len"]):
                        offer(s, f"lbl_{s:04x}", "auto", f"ins:{hx(s)}")
        sure: set[int] = set()
        for ed in view.of("edge"):
            if ed.data.get("external") and not str(ed.data.get("rom", "")).startswith("maybe_"):
                sure.add(parse_hex(ed.data["dst"]))
        for ed in view.of("edge"):
            if not ed.data.get("external"):
                continue
            t = parse_hex(ed.data["dst"])
            sym, at = ed.data.get("symbol"), t
            if not sym and ed.data.get("rom") and (entry := kbdata.rom_entry(t)):
                at, sym = entry  # (inside an entry the KB knows: named from its start)
            if sym:
                # reached only under banking that might map RAM there: say so in the name
                offer(at, str(sym) if t in sure else f"maybe_{sym}", "kb", "external")
        # cells outside the image: zero page gets zp_xx, the rest a KB symbol when one exists
        syms = {**{a: n for a, (n, owner, _d) in kb_names().items() if owner == "vector"},
                **kbdata.symbols()}  # (a vector's second byte: `CINV_hi`)  # fmt: skip
        port = {a: r.symbol for a, r in kbdata.registers().items() if a < 2 and r.symbol}
        part = context.of(view)
        for i in ins_at.values():
            op, mode = i.data.get("op"), i.data["mode"]
            if op is None or mode in ("imm", "rel", "imp", "acc"):
                continue
            if op in port and mode in ("zp", "abs"):
                offer(op, port[op], "kb", f"ins:{i.data['addr']}" if mask[op] else "external")
            if mask[op]:
                continue
            if part is not None and op in part.labels and op >= 0x100:
                offer(op, part.labels[op], "kb", "external")  # the loading program's name
            elif op < 0x100:
                offer(op, f"zp_{op:02x}", "auto", "cell")
            elif op in syms:
                offer(op, syms[op], "kb", "external")
            if mode in ("izx", "izy") and op < 0xFF and not mask[op + 1]:
                offer(op + 1, f"zp_{op + 1:02x}", "auto", "cell")
        for at, sym in port.items():
            if at in want and want[at][1] == "auto":
                offer(at, sym, "kb", want[at][2])  # (a snapshot's object there)
        # targets of linked immediates (`#<label / #>label`): a label wherever one can be defined
        objs_sorted = sorted(view.of("object"), key=lambda o: parse_hex(o.data["start"]))
        starts_o = [parse_hex(o.data["start"]) for o in objs_sorted]
        for link in view.of("imm_link"):
            t = parse_hex(link.data["target"])
            if link.data.get("io"):
                reg = io_view.register_name(t)
                if reg is not None:
                    chips[reg[0]] = reg[1]
                continue
            j = bisect.bisect_right(starts_o, t) - 1
            if j < 0 or t >= parse_hex(objs_sorted[j].data["end"]):
                continue
            cls = objs_sorted[j].data["class"]
            if cls == "code" and t not in ins_at:
                continue  # inside an instruction: the operand stays a number
            prefix = {"code": "lbl", "data": "dat"}.get(cls, "u")
            offer(t, f"{prefix}_{t:04x}", "auto", link.id)
        # analysis-derived names: what the evidence says the thing is
        sink_kinds = {"sid_data", "screen_data", "colours", "charset", "bitmap", "sprites"}
        copies_from = {parse_hex(c.data["src"]): c for c in view.of("copy")}
        for o in view.of("object"):
            s0 = parse_hex(o.data["start"])
            kind = kind_slug(o.data.get("kind"))
            if o.data["class"] != "data" or o.data.get("pinned"):
                continue
            c = copies_from.get(s0)
            if c is not None:
                dst = parse_hex(c.data["dst"])
                base = kind if kind and kind != "copied" else "copy"
                offer(s0, f"{base}_to_{dst:04x}", "derived", c.id)
            elif kind in sink_kinds:
                offer(s0, f"{kind}_{s0:04x}", "derived", o.id)
        vec_names = {
            "CINV (IRQ)": "irq",
            "IRQ": "irq",
            "NMINV (NMI)": "nmi",
            "NMI": "nmi",
            "CBINV (BRK)": "brk",
            "RESET": "reset",
        }
        for h in view.of("handler_root"):
            t = parse_hex(h.data["addr"])
            prefix = vec_names.get(h.data.get("vector") or "", "handler")
            offer(t, f"{prefix}_{t:04x}", "derived", h.id)
        for p in view.of("pointer"):
            lo, hi = parse_hex(p.data["lo"]), parse_hex(p.data["hi"])
            if lo < 0x100 and not mask[lo] and "indirect_y" in p.data["kinds"]:
                offer(lo, f"ptr_{lo:02x}", "derived", p.id)
                offer(hi, f"ptr_{lo:02x}_hi", "derived", p.id)
        for d in view.of("derived_name"):
            offer(parse_hex(d.data["addr"]), d.data["name"], "derived", d.data.get("for", ""))
        # routines at the declared entries of a matched signature: `<player>_<entry>`
        entries_at = {parse_hex(r.data["entry"]) for r in view.of("routine")}
        for m in view.of("signature_match"):
            for ename, t in sorted(m.data.get("entries", {}).items()):
                if parse_hex(t) in entries_at:
                    name = kind_slug(f"{m.data['name']}_{ename}")
                    offer(parse_hex(t), name, "signature", m.id)
        # human names from semantics.json, through each record's migration status: a current,
        # stale or unstamped record names what it now follows; an absorbed one does not replace
        # the survivor's name; an orphaned one names nothing
        objs = {o.id: o for o in view.of("object")}
        routs = {r.id: r for r in view.of("routine")}
        status = {s.data["key"]: s.data for s in view.of("semantic_status")}
        # a routine's name wins over the name of the code object at the same address
        for key in sorted(ctx.semantics, key=lambda k: (not k.startswith("r:"), k)):
            rec = ctx.semantics[key]
            if key.startswith("_"):
                continue  # reserved sections (proposals, groups, ...) are not records
            given = rec.get("label") if isinstance(rec, dict) else None
            st = status.get(key)
            if given and st is not None and st["status"] == "absorbed" and key.startswith("r:"):
                at = parse_hex(key[2:])  # (a routine that is part of another now: its first line)
                if at in ins_at and at in want and f"r:{hx(at)}" != st.get("follows"):
                    offer(at, given, "human", key)
                continue
            if not given or st is None or st["status"] in ("absorbed", "orphaned"):
                continue
            target = st.get("follows")
            a = None
            if target in objs:
                a = parse_hex(objs[target].data["start"])
                was = parse_hex(key[2:]) if key.startswith(("d:", "u:")) else a
                if st.get("reason") == "start_moved" \
                        and a < was < (parse_hex(objs[target].data["end"]) or 0x10000):  # fmt: skip
                    a = was  # (more bytes in front of the table now: its name stays with it)
            elif target in routs:
                a = parse_hex(routs[target].data["entry"])
            elif target and target.startswith(("v:", "l:")):
                a = parse_hex(target[2:])
            if a is not None and a not in port:  # (the processor's port has its own names)
                offer(a, given, "human", key)
        # targets of the bytes that hold half of an address: a label of their own, or, inside data
        # that has a name, `name+N` (`Renderer.ref`)
        for r in view.of("address_byte"):
            t = parse_hex(r.data["target"])
            j = bisect.bisect_right(starts_o, t) - 1
            if j < 0 or t >= (parse_hex(objs_sorted[j].data["end"]) or 0x10000):
                continue
            cls, what = objs_sorted[j].data["class"], objs_sorted[j].data.get("kind")
            named = want.get(starts_o[j], ("", "", ""))[1] == "human"
            if (cls == "code" and t not in ins_at) or (
                named and cls == "data" and what not in (None, *FILLER_KINDS)
            ):
                continue
            prefix = {"code": "lbl", "data": "dat"}.get(cls, "u")
            offer(t, f"{prefix}_{t:04x}", "auto", r.id)
        # a chip's name where the image holds bytes at its address: the register keeps
        # `label`, the bytes' own name is `label_under_io`
        under = {a: n for a, n in chips.items() if mask[a]}
        for a, n in chips.items():
            if a not in under:
                offer(a, n, "kb", "external")
        # run addresses of relocated code are defined inside its `.pseudopc` block
        relocated = {parse_hex(i.data["addr"]) for i in view.of("ins") if i.data.get("stored_at")}
        used: dict[str, int] = {}
        for a, n in sorted(under.items()):
            used[n.upper()] = a
            yield self.rec(
                "label",
                f"label:{hx(a)}",
                "derived",
                {"addr": hx(a), "name": n, "tier": "kb", "for": "external", "internal": False},
            )
        for a in sorted(want):
            name, tier, for_ = want[a]
            # a name from a draft keeps the tools' own name beside it: AI packets show that one,
            # so a packet does not depend on whether an analysis ran since drafts were written
            extra = {"tool_name": tool.get(a)} if tier == "human" else {}  # None: no tool name
            if name.upper() in used:
                yield self.rec(
                    "label_conflict",
                    f"label_conflict:{hx(a)}",
                    "derived",
                    {"addr": hx(a), "name": name, "taken_by": hx(used[name.upper()])},
                )
                name, tier = f"{name}_{a:04x}" if tier != "auto" else f"l_{a:04x}", "auto"
            used[name.upper()] = a
            kind_ = "label_under_io" if a in under else "label"
            yield self.rec(
                kind_,
                f"{kind_}:{hx(a)}",
                "derived",
                {
                    "addr": hx(a),
                    "name": name,
                    "tier": tier,
                    "for": for_,
                    "internal": bool(mask[a]) or a in relocated,
                    **extra,
                },
            )
