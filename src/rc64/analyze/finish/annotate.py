"""The `annotate` pass: deterministic comments on instructions, from facts only (no model).

Each comment states a fact the source would otherwise hide: what a write to a chip register does
(decoded from the KB's register fields, first in the comment, also a `reg_write` record), an
operand or opcode the program patches (and who patches it), a branch one arm of which can never
run, the targets of an indirect jump or `RTS` dispatch, a call that never returns, and inline
arguments after a call.

A register write is decoded only where the role at the site is a chip register under every
banking the site can run with (`memory_roles` gives a register role only then), from the value
the state walk stored there; mirrors fold to the base register. An indexed write over at most
`INDEXED_MAX` registers is decoded per register, a wider one named as a range.
"""

from __future__ import annotations

from collections.abc import Iterable

from rc64 import kbdata
from rc64.analyze.base import Pass, RunContext, StoreView
from rc64.analyze.finish.decode import decode
from rc64.analyze.util import hx, parse_hex
from rc64.cpu import domain_abstract as d
from rc64.cpu.domain_abstract import AV
from rc64.cpu.state import AState
from rc64.store.records import Record, weakest

INDEXED_MAX = (
    8  # an indexed register write over at most this many registers is decoded per register
)
CHIP_ROLES = ("vic_register", "sid_register", "cia1_register", "cia2_register")


class Annotate(Pass):
    name = "annotate"
    stage = "finish"
    needs = frozenset({"object", "label", "role"})
    uses = frozenset(
        {"patched_ins", "infeasible", "vector_value", "edge", "routine", "ins", "state"}
    )
    produces = frozenset({"annotation", "reg_write"})

    def run(self, view: StoreView, ctx: RunContext) -> Iterable[Record]:
        names = {parse_hex(r.data["addr"]): r.data["name"] for r in view.of("label")}

        def name(a: str) -> str:
            return str(names.get(parse_hex(a), a))

        notes: dict[str, list[str]] = {}

        def note(site: str, text: str) -> None:
            if text not in notes.setdefault(site, []):
                notes[site].append(text)

        first: dict[str, list[str]] = {}  # decoded register writes lead the comment
        for rec in self._reg_writes(view):
            yield rec
            first.setdefault(rec.data["site"], []).append(str(rec.data["text"]))
        for site, texts in first.items():
            notes[site] = texts + [t for t in notes.get(site, []) if t not in texts]
        for p in view.of("patched_ins"):
            what = "opcode" if p.data["role"] == "opcode" else "operand"
            by = ", ".join(name(w) for w in p.data["writers"][:3])
            note(p.data["ins"], f"{what} patched by {by}")
        for i in view.of("infeasible"):
            note(
                i.data["site"], "always taken" if i.data["arm"] == "fallthrough" else "never taken"
            )
        targets: dict[str, set[str]] = {}
        for v in view.of("vector_value"):
            if v.data.get("site"):
                targets.setdefault(v.data["site"], set()).add(v.data["target"])
        for site, ts in targets.items():
            shown = sorted(ts, key=parse_hex)
            more = f" (+{len(shown) - 6} more)" if len(shown) > 6 else ""
            note(site, "-> " + ", ".join(name(t) for t in shown[:6]) + more)
        no_return = {r.data["entry"] for r in view.of("routine") if r.data.get("no_return")}
        # (a callee that returns only to its caller's caller: `frames`, exit `above`)
        above = {
            r.data["entry"]
            for r in view.of("routine")
            if r.data.get("exits") and {x["kind"] for x in r.data["exits"]} == {"above"}
        }
        inline = {r.data["entry"] for r in view.of("routine") if r.data.get("inline_args")}
        for e in view.of("edge"):
            if e.data["kind"] != "call" or e.data.get("external"):
                continue
            if e.data.get("maybe") == "runtime_written":
                note(e.data["src"], "calls code written at run time")
            elif e.data["dst"] in above:
                note(e.data["src"], "returns to the caller's caller")
            elif e.data["dst"] in no_return:
                note(e.data["src"], "does not return")
            if e.data["dst"] in inline:
                note(e.data["src"], "inline arguments follow")
        for site, texts in sorted(notes.items()):
            yield self.rec(
                "annotation",
                f"annotation:{site}",
                "derived",
                {"site": site, "text": "; ".join(texts)},
            )

    def _reg_writes(self, view: StoreView) -> Iterable[Record]:
        """One `reg_write` per instruction and chip register it writes with a known bit."""
        stores: dict[int, list[tuple[AV, AV, AState]]] = view.artifact("stores") or {}
        states = view.map("state")
        by_site: dict[str, list[Record]] = {}
        for r in view.of("role"):
            if r.data["role"] in CHIP_ROLES and r.data["access"] in ("write", "modify"):
                by_site.setdefault(r.data["site"], []).append(r)
        for site, roles in sorted(by_site.items(), key=lambda kv: parse_hex(kv[0])):
            a = parse_hex(site)
            value: AV | None = None
            for _addr, v, _post in stores.get(a, []):
                value = v if value is None else d.join(value, v)
            st = states.get(f"state:{site}")
            cited = [x.id for x in roles] + ([st.id] if st is not None else [])
            auth = weakest(*(x.authority for x in roles), *([st.authority] if st else []))
            # mirrors fold to their base register: one decode per base (the first mirror noted)
            bases: dict[int, list[Record]] = {}
            for x in sorted(roles, key=lambda x: parse_hex(x.data["start"])):
                at = parse_hex(x.data["start"])
                base = parse_hex(x.data["mirror_of"]) if x.data.get("mirror_of") else at
                bases.setdefault(base, []).append(x)
            regs = sorted({parse_hex(x.data["start"]) for x in roles})
            if len(bases) > INDEXED_MAX:
                lo, hi = regs[0], regs[-1]
                text = f"writes {len(regs)} registers {hx(lo)}-{hx(hi)}"
                yield self.rec(
                    "reg_write",
                    f"reg_write:{site}:{hx(lo)}-{hx(hi)}",
                    auth,
                    {
                        "site": site,
                        "reg": f"{hx(lo)}-{hx(hi)}",
                        "access": roles[0].data["access"],
                        "text": text,
                    },
                    cited,
                )
                continue
            if value is None:
                continue
            for base, xs in sorted(bases.items()):
                x = next((y for y in xs if not y.data.get("mirror_of")), xs[0])
                at = parse_hex(x.data["start"])
                reg = kbdata.register(base)
                if reg is None:
                    continue  # no write mode in the KB
                got = decode(reg, value, rmw=x.data["access"] == "modify")
                if got is None:
                    continue  # no bit known: the comment names only the register
                data: dict[str, object] = {
                    "site": site,
                    "reg": hx(base),
                    "access": x.data["access"],
                    "write_mode": got.write_mode,
                    "fields": list(got.fields),
                    "text": got.text,
                }
                if base != at:
                    data["mirror_of"] = hx(base)
                    data["at"] = hx(at)
                if got.values:
                    data["values"] = [f"${v:02X}" for v in got.values]
                elif got.known:
                    data["known"] = f"${got.known:02X}"
                    data["bits"] = f"${got.bits:02X}"
                yield self.rec("reg_write", f"reg_write:{site}:{hx(base)}", auth, data, cited)
