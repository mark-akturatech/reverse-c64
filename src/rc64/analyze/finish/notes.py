"""The `notes` pass: typed notes on instructions from facts only.

One `note` per site and class, `note:$SITE:<class>`, holding the values it states (addresses
as numbers) and a text written from them, at the weakest authority of the records it cites:
- `loop` on a loop header, per induction register: first value, step, and the last value and
  pass count where the header values give them (one first value), else "bound unknown";
- `copy` and `fill` on the lowest store site of a `copy` or `fill` record;
- `selects` at a call site whose `call_arg` reaches objects: the objects, strings quoted;
- the constants in context of `notes_consts` (`colour`, `chip`, `char`, `bound`, `kernal`).
It changes no `annotation` or `reg_write`, and no load or analysis pass reads `note`. The
renderer writes the allow-listed classes as comments.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from rc64.analyze.base import Pass, RunContext, StoreView
from rc64.analyze.finish.notes_consts import Constants
from rc64.analyze.state.banking import seed_port
from rc64.analyze.util import hx, parse_hex
from rc64.store.records import Record, weakest

MAX_LISTED = 3  # copies, fills or objects listed in one note before "(+n more)"
STORE_KINDS = ("write", "modify")


def _more(parts: list[str]) -> str:
    extra = f" (+{len(parts) - MAX_LISTED} more)" if len(parts) > MAX_LISTED else ""
    return "; ".join(parts[:MAX_LISTED]) + extra


def loop_text(ind: dict[str, Any]) -> tuple[dict[str, Any], str]:
    """The values and text of one induction register's summary."""
    reg, step, init = str(ind["reg"]), int(ind["step"]), list(ind["init"])
    values: dict[str, Any] = {"reg": reg, "init": init, "step": step}
    first = ", ".join(f"${v:02X}" for v in init)
    head = f"{reg.upper()} from {first}"
    seen = {v for lo, hi in ind.get("header_values") or [] for v in range(lo, hi + 1)}
    if ind.get("ranged") and len(init) == 1 and seen and init[0] in seen:
        n = len(seen)
        last = (init[0] + step * (n - 1)) & 0xFF
        values |= {"last": last, "count": n}
        way = "down" if step < 0 else "up"
        by = "" if abs(step) == 1 else f" by {abs(step)}"
        return values, f"{head} {way} to ${last:02X}{by}, {n} passes"
    values["bound"] = "unknown"
    return values, f"{head}, step {step:+d}, bound unknown"


def _stepped(view: StoreView) -> set[tuple[int, str]]:
    """(instruction, index register) where a loop round the instruction steps the register."""
    ins = {b.data["start"]: [parse_hex(a) for a in b.data["ins"]] for b in view.of("block")}
    out = set()
    for lp in view.of("loop"):
        regs = [str(i["reg"]) for i in lp.data.get("induction") or []]
        for b in lp.data["blocks"] if regs else []:
            out |= {(a, reg) for a in ins.get(b, []) for reg in regs}
    return out


class Notes(Pass):
    name = "notes"
    stage = "finish"
    needs = frozenset({"ins", "block", "loop", "annotation"})
    uses = frozenset(
        {
            "copy", "fill", "xref", "routine", "state", "state_port", "role", "cell_profile",
            "call_arg", "text_value",
        }
    )  # fmt: skip
    produces = frozenset({"note"})

    def run(self, view: StoreView, ctx: RunContext) -> Iterable[Record]:
        self.auth: dict[str, str] = {}
        self.out: dict[tuple[int, str], tuple[dict[str, Any], str, list[str], str | None]] = {}
        ins = {parse_hex(r.data["addr"]): r for r in view.of("ins")}
        self.auth |= {r.id: r.authority for r in ins.values()}
        xref = {parse_hex(x.data["site"]): x.data for x in view.of("xref")}
        self._loops(view)
        self._moves(view, xref)
        self._selects(view)
        self._constants(view, ins, xref)
        for (site, cls), (values, text, cited, floor) in sorted(self.out.items()):
            cited = sorted(set(cited))
            auth = weakest(
                *(self.auth.get(c, "derived") for c in cited), *([floor] if floor else [])
            )
            yield self.rec(
                "note",
                f"note:{hx(site)}:{cls}",
                auth,
                {"site": hx(site), "class": cls, "values": values, "text": text},
                cited,
            )

    def _cite(self, recs: Iterable[Record]) -> None:
        self.auth |= {r.id: r.authority for r in recs}

    def _loops(self, view: StoreView) -> None:
        loops = view.of("loop")
        self._cite(loops)
        for lp in sorted(loops, key=lambda r: r.id):
            site = parse_hex(lp.data["header"])
            for ind in lp.data.get("induction") or []:
                values, text = loop_text(ind)
                key = (site, "loop")
                old = self.out.get(key)
                if old is None:
                    self.out[key] = ({"registers": [values]}, text, [lp.id], None)
                elif text not in old[1].split("; "):
                    old[0]["registers"].append(values)
                    self.out[key] = (old[0], f"{old[1]}; {text}", [*old[2], lp.id], None)

    def _moves(self, view: StoreView, xref: dict[int, dict[str, Any]]) -> None:
        per: dict[tuple[int, str], list[tuple[dict[str, Any], str, str]]] = {}
        stepped = _stepped(view)
        for rtype in ("copy", "fill"):
            recs = view.of(rtype)
            self._cite(recs)
            for r in recs:
                stores = [
                    parse_hex(s)
                    for s in r.data["sites"]
                    if xref.get(parse_hex(s), {}).get("kind") in STORE_KINDS
                ]
                if not stores:
                    continue
                dd = r.data
                if dd["form"] in ("indexed", "pointer") and not all(
                    (s, xref[s].get("index")) in stepped for s in stores
                ):
                    continue  # (one byte a pass, whatever index the caller brings)
                if rtype == "copy":
                    n = int(dd["len"])
                    src, dst = parse_hex(dd["src"]), parse_hex(dd["dst"])
                    values = {"len": n, "src": src, "dst": dst}
                    text = f"copies {n} bytes from {hx(src)} to {hx(dst)}"
                else:
                    s, e, v = parse_hex(dd["start"]), parse_hex(dd["end"]), int(dd["value"])
                    values = {"len": e - s, "dst": s, "value": v}
                    text = f"fills {e - s} bytes at {hx(s)} with ${v:02X}"
                per.setdefault((min(stores), rtype), []).append((values, text, r.id))
        for key, got in per.items():
            got.sort(key=lambda g: g[1])
            texts = list(dict.fromkeys(t for _v, t, _i in got))
            self.out[key] = (
                {"moves": [v for v, _t, _i in got]},
                _more(texts),
                [i for _v, _t, i in got],
                None,
            )

    def _selects(self, view: StoreView) -> None:
        args = view.of("call_arg")
        self._cite(args)
        for a in args:
            reaches = a.data.get("reaches") or []
            if not reaches:
                continue
            parts, objs = [], []
            for x in reaches:
                word = parse_hex(x["word"])
                obj = {"word": word, "object": x["object"], "kind": x.get("kind")}
                objs.append(obj | ({"text": x["text"]} if x.get("text") is not None else {}))
                parts.append(f'"{x["text"]}"' if x.get("text") is not None else hx(word))
            parts = list(dict.fromkeys(parts))
            self.out[(parse_hex(a.data["site"]), "selects")] = (
                {"reaches": objs},
                "selects " + _more(parts).replace("; ", ", "),
                [a.id],
                None,
            )

    def _constants(
        self, view: StoreView, ins: dict[int, Record], xref: dict[int, dict[str, Any]]
    ) -> None:
        roles: dict[int, list[Record]] = {}
        for r in view.of("role"):
            roles.setdefault(parse_hex(r.data["site"]), []).append(r)
        profiles = {parse_hex(p.data["cell"]): p for p in view.of("cell_profile")}
        ports = {parse_hex(p.data["addr"]): p for p in view.of("state_port")}
        states = view.map("state")
        seed = view.artifact("seed")
        for t in ("role", "cell_profile", "state_port", "state"):
            self._cite(view.of(t))
        blocks = {
            parse_hex(b.data["start"]): [parse_hex(a) for a in b.data["ins"]]
            for b in view.of("block")
        }
        loop_blocks: dict[int, list[set[int]]] = {}
        for lp in view.of("loop"):
            body = {parse_hex(b) for b in lp.data["blocks"]}
            for b in body:
                loop_blocks.setdefault(b, []).append(body)
        c = Constants(
            {a: r.data for a, r in ins.items()},
            xref,
            states,
            roles,
            profiles,
            ports,
            loop_blocks,
            blocks,
            f"${seed_port(seed['cells']):02X}" if seed and "cells" in seed else None,
            {parse_hex(r.data["entry"]) for r in view.of("routine")},
        )
        for b, sites in sorted(blocks.items()):
            c.block(sites, b)
        for (site, cls), note in c.notes.items():
            if cls == "char" and (site, "fill") in self.out:
                continue  # (the fill gives the value; a character on top says it twice)
            self.out.setdefault((site, cls), note)
