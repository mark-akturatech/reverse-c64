"""The lookups the `program_digest` sections share: the authority of every record a row may
cite, labels, the routine that holds a site, KB names."""

from __future__ import annotations

import functools
from collections.abc import Iterable
from typing import Any

from rc64 import kbdata
from rc64.analyze.base import StoreView
from rc64.analyze.util import parse_hex
from rc64.store.records import weakest

# record types whose authority a row may cite (looked up once per run)
CITED = (
    "image", "cart", "seed_state", "rom_set", "disk", "disk_file", "part_context", "part_load",
    "basic_program", "sys_entry", "entry", "packed_input", "signature_match", "profile_run",
    "object", "vic_layout_fact", "vic_sprite", "irq_handler", "irq_chain", "irq_sources",
    "irq_cells", "xref", "reg_write", "text_value", "loop", "routine_context", "state_machine",
    "cell_profile", "run_profile", "run_picture", "routine", "edge",
)  # fmt: skip


@functools.cache
def _kb_names() -> dict[int, str]:
    out: dict[int, str] = {}
    for r in kbdata.records():
        key, sym = str(r.get("key", "")), r.get("symbol")
        if sym and "-" not in key:
            try:
                out.setdefault(int(key, 16), str(sym))
            except ValueError:
                continue
    return out


def kb_name(addr: int) -> str | None:
    """The KB symbol of one address (zero page included), or None."""
    return _kb_names().get(addr)


class Facts:
    """The lookups every section shares: authorities, labels, which routine holds a site."""

    def __init__(self, view: StoreView) -> None:
        self.view = view
        self.auth: dict[str, str] = {}
        for t in CITED:
            for rid, r in view.map(t).items():
                self.auth[rid] = r.authority
        self.labels = {parse_hex(r.data["addr"]): r.data["name"] for r in view.of("label")}
        self.routines = {r.id: r for r in view.of("routine")}
        blocks = {b.data["start"]: b.data for b in view.of("block")}
        self.blocks = blocks
        self.holder: dict[int, str] = {}  # instruction start -> the routine whose blocks own it
        for r in self.routines.values():
            for b in r.data["blocks"]:
                for a in blocks.get(b, {}).get("ins", []):
                    self.holder.setdefault(parse_hex(a), r.id)
        self.contexts = {c.data["routine"]: c for c in view.of("routine_context")}

    def name(self, addr: int) -> str | None:
        return self.labels.get(addr)

    def routine_of(self, site: int) -> str | None:
        return self.holder.get(site)

    def row(
        self, kind: str, data: dict[str, Any], supports: Iterable[str], rule: bool = False
    ) -> dict[str, Any]:
        """A row resting on `supports`: their weakest authority, `inferred` for a rule's own."""
        sup = sorted(set(supports))
        auth = "inferred" if rule else weakest(*(self.auth.get(s, "observed") for s in sup))
        return {"row": kind, **data, "authority": auth, "supports": sup}
