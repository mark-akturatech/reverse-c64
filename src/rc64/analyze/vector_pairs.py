"""The words a vector cell's writer pairs give (`pointer` `writers` and `patched_writers`).

The oracle is not relational: where both bytes of a cell hold several values, the words it
gives are the cross product, and `vector_tracking` keeps them as candidates. A word a writer
pair stores (two immediates stored in one block, or the patch writers that replace both of
those immediates in one block) is a real word, not a crossing: it is a value at the authority
of the instructions it rests on.
"""

from __future__ import annotations

from rc64.analyze.base import StoreView
from rc64.analyze.util import hx, parse_hex
from rc64.cpu.state import AState, Env
from rc64.store.records import weakest

MAX = 64


def page_words(
    ws: list[tuple[int, AState]], cell: int, hi: int, env: Env, high: set[int]
) -> list[tuple[int, int]]:
    """(word, its writer) for the stores of a vector's low half alone (`ldx #<next / stx CINV`,
    handlers that lie in one page). The state there does not know the high half, but where the
    stores to it (`high`: the writers of that one cell) all give one page, that is what it
    holds. A store through a pointer nobody knows does not count, as for a whole word."""
    pages: set[int] = set()
    for site, post in ws:
        m = post.cell(hi, env).members(MAX) if hi in post.mem else None
        if m is None and site in high:
            return []
        pages |= set(m or ())
    if len(pages) != 1:
        return []
    page = pages.pop() << 8
    return [
        (page | lo, site)
        for site, post in ws
        if cell in post.mem and (hi not in post.mem or post.cell(hi, env).members(MAX) is None)
        for lo in post.cell(cell, env).members(MAX) or ()
    ]


def paired_words(
    view: StoreView, cell: int, auth: dict[int, str]
) -> dict[int, tuple[str, list[str]]]:
    """Target -> (authority, supporting `ins` ids) for every word a writer pair of `cell` gives.
    A pair's authority is the weakest of its instructions; one proving pair is enough."""
    p = view.get(f"pointer:{hx(cell)}")
    if p is None:
        return {}
    auths: dict[int, list[str]] = {}
    sites: dict[int, set[str]] = {}

    def add(target: str, a: str, at: list[str]) -> None:
        t = parse_hex(target)
        auths.setdefault(t, []).append(a)
        sites.setdefault(t, set()).update(at)

    for w in p.data.get("writers", []):
        at = [w["lo_store"], w["hi_store"]]
        add(w["target"], weakest("derived", *(auth.get(parse_hex(s), "inferred") for s in at)), at)
    for w in p.data.get("patched_writers", []):
        add(w["target"], w["authority"], [w["lo_store"], w["hi_store"], w["lo_imm"], w["hi_imm"]])
    return {
        t: (
            "derived" if "derived" in a else weakest(*a),
            [f"ins:{s}" for s in sorted(sites[t], key=parse_hex)],
        )
        for t, a in auths.items()
    }
