"""The operand of an immediate instruction: half of an address (`#<handler`), a named constant
(`#MSG_SELECT_SPELL`), else the number."""

from __future__ import annotations

from typing import Any

from rc64 import kickexpr
from rc64.analyze.data import io_view
from rc64.analyze.util import hx, parse_hex
from rc64.render import addresses
from rc64.render.tree import PlanError


def halves(r: Any) -> dict[int, dict[str, Any]]:
    """The `address_half` records the source writes by name: for `render()` only, so that no
    question to a model changes with them."""
    return {parse_hex(x.data["site"]): x.data for x in r.f.of("address_half")}


def text(r: Any, site: int, value: int) -> str:
    link = r.imm_links.get(site)
    if link is not None and (name := _name(r, link)) is not None:
        said = f"{'<' if link['half'] == 'lo' else '>'}{name}"
        if "how" in link:  # (an `address_half`: checked before a line is written, rule 14)
            got = kickexpr.evaluate(said, 0, {name: parse_hex(link["target"])}, {})[0]
            if got != value:
                raise PlanError(f"{hx(site)}: the image holds ${value:02X}, {said!r} gives {got:g}")
        return f"#{said}"
    # (what a run or a table proved: `address_byte`)
    at = parse_hex(r.ins.get(site, {}).get("stored_at") or hx(site)) + 1
    if (half := addresses.half(r, at)) is not None:
        return f"#{half}"
    if r.constants is not None and (got := r.constants.operand(site, value)) is not None:
        for a in r.constants.refs.get(site, ()):
            if a not in r.labels and (reg := io_view.register_name(a)) is not None:
                r.labels[a] = reg[1]  # (a chip's register no instruction names)
        r.used_external |= {a for a in r.constants.refs.get(site, ()) if a not in r.named}
        return f"#{got}"
    return f"#${value:02X}"


def _name(r: Any, link: dict[str, Any]) -> str | None:
    target = parse_hex(link["target"])
    if link.get("io"):
        got = io_view.register_name(target)
        if got is None:
            return None
        r.used_external.add(got[0])
        name = io_view.operand_text(r.labels.get(got[0], got[1]), got[2])
        return f"({name})" if got[2] else name
    if target in r.internal:
        return str(r.q(target))
    if target in r.inside:
        at, off = r.inside[target]
        return f"({r.q(at)}{off:+d})"
    if "how" not in link and not r.packet and r.obj_at(target) is None:
        name, _known = r.ref(target)  # (a memory area outside the program)
        return None if name.startswith("$") else f"({name})" if "+" in name else name
    if link.get("how") == "page" and target in r.labels:  # (the colour RAM)
        r.used_external.add(target)
        return str(r.labels[target])
    return None
