"""Tables a pointer is loaded from, and what is read through it (a rule of
`accessors`).

`offset_tables` follows a table word into a pointer only for a `(p),Y` read whose length a loop
or a terminator gives. Two facts hold whatever the read:

- **Pointer loads.** A block that stores one table term into the two cells of a pointer the
  program dereferences (`LDA t,Y / STA p / LDA t+1,Y / STA p+1`, or low and high columns
  `LDA lo,X / STA p / LDA hi,X / STA p+1`) shows the table holds addresses, wherever the
  pointer is used (often in another routine). A word table becomes a `word_table` accessor,
  low and high columns two `address_table` accessors (evidence `pointer_table`, with `part` and
  `pair`); each replaces a counter or fallback guess over the same bytes.
- **Pointer reads.** An indirect read (`(p),Y`) whose pointer is set on every path, through
  callers, from such a table reads at the table's entries: a `pointer_read` record with the
  starts, the extents `accessors` found for them (else one byte each) and the tables. `xref`
  cannot say this (the pointer has no single value), so `rc64 xrefs` and the data pass read it
  here; nothing feeds it to `memory_roles`.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from rc64.analyze.data.pointer_stores import _callers, reaching
from rc64.analyze.util import hx, parse_hex
from rc64.store.records import weakest

if TYPE_CHECKING:
    from rc64.analyze.data.offset_tables import OffsetTables

MAX_STARTS = 256
DEREF = ("izy", "izx")


def _derefs(ot: OffsetTables) -> set[int]:
    """The pointer cells some instruction reads or writes through."""
    return {parse_hex(x.data["base"]) for x in ot.xref.values() if x.data["mode"] in DEREF}


def _replace_guesses(ot: OffsetTables, s: int, e: int) -> None:
    """A table of addresses replaces the counter and fallback guesses inside it, and the
    fallback extent of its own base (an index nothing bounds)."""
    for key in [
        k for k, o in ot.out.items()
        if o["evidence"] in ("counter", "fallback") and o["kind"] == "table"
        and (o["evidence"] == "fallback" and o["start"] == s or s <= o["start"] and o["end"] <= e)
    ]:  # fmt: skip
        del ot.out[key]


def loads(ot: OffsetTables) -> dict[int, str]:
    """Address accessors for every table a dereferenced pointer is loaded from; returns table
    start -> accessor key."""
    out: dict[int, str] = {}
    derefs = _derefs(ot)
    for block in sorted(ot.blocks):
        cells = {s[1].base for s in ot.stores(block) if s[1].mode == "cell"}
        for p in sorted(derefs & cells):
            pair = ot._pair(block, p, p + 1, "cell")
            if pair is None:
                continue
            words = ot._words(pair[0][2], pair[1][2])
            if words is None or len(words) != 1 or words[0][0].mode != "idx":
                continue  # (a sum of a base and an offset is `offset_tables`' own)
            t = ot._term(*words[0])
            if t is None:
                continue
            for wlo, whi, idx, wauth, wsup in t.words:
                at = wlo.base + min(idx)
                # (a table `offset_tables` already cut where its entries stop is kept)
                had = [
                    k for k, o in ot.out.items() if o["kind"] == "word_table" and o["start"] == at
                ]
                out[at] = had[0] if had else ot._table(wlo, whi, idx, wauth, wsup)
            lo_o, hi_o = words[0]
            for lo, hi, n in t.cols:
                auth = weakest(t.authority, *([] if t.bounded else ["inferred"]))
                sup = [*t.supports, f"ins:{hx(lo_o.site)}", f"ins:{hx(hi_o.site)}"]
                for part, a, other, site in (("lo", lo, hi, lo_o.site), ("hi", hi, lo, hi_o.site)):
                    _replace_guesses(ot, a, a + n)
                    key = ot.acc._put(
                        ot.out, site, a, a + n, "address_table", "pointer_table", auth, sup
                    )
                    if key:
                        ot.out[key].setdefault("extra", {}).update(part=part, pair=hx(other))
                        out[a] = key
    return out


Rec = tuple[str, str, dict[str, Any], list[str]]


def reads(ot: OffsetTables, tables: dict[int, str]) -> list[Rec]:
    """(id, authority, data, supports) for every indirect read through a table-loaded pointer
    that `xref` could not bound."""
    callers = _callers(ot)
    extents: dict[tuple[str, int], int] = {}
    for o in ot.out.values():
        for s in o["sites"]:
            extents[s, o["start"]] = max(extents.get((s, o["start"]), 0), o["end"])
    out = []
    for site, x in sorted(ot.xref.items()):
        d = x.data
        if d["mode"] != "izy" or d["kind"] != "read" or d.get("ranges"):
            continue
        got = reaching(ot, callers, site, parse_hex(d["base"]))
        if got is None or not got[0] or got[1]:
            continue
        starts: set[int] = set()
        auth = x.authority
        sup = [x.id]
        used: set[str] = set()
        for lo, hi in got[0]:
            words = ot._words(lo[2], hi[2])
            terms = [ot._term(a, b) for a, b in words] if words is not None else [None]
            ts = [t for t in terms if t is not None]
            if len(ts) != len(terms):
                starts = set()
                break
            sums = {0}
            for t in ts:
                sums = {(a + v) & 0xFFFF for a in sums for v in t.values}
                auth = weakest(auth, t.authority, *(["inferred"] if not t.bounded else []))
                sup += t.supports
                for wlo, _whi, idx, _a, _s in t.words:
                    used.add(tables.get(wlo.base + min(idx), ""))
                for clo, chi, _n in t.cols:
                    used |= {tables.get(clo, ""), tables.get(chi, "")}
            starts |= sums
            sup += [f"ins:{hx(lo[0])}", f"ins:{hx(hi[0])}"]
        used.discard("")
        if not starts or not used or len(starts) > MAX_STARTS:
            continue
        ranges, guessed = _extents(ot, sorted(starts), {s: e for (x, s), e in extents.items()
                                                        if x == hx(site)})  # fmt: skip
        data = {
            "site": hx(site),
            "cell": d["base"],
            "starts": [hx(s) for s in sorted(starts)],
            "ranges": ranges,
            "tables": sorted(used),
            **({"guessed": guessed} if guessed else {}),
        }
        out.append((f"pointer_read:{hx(site)}", auth, data, sorted(set(sup))))
    return out


def _extents(
    ot: OffsetTables, starts: list[int], known: dict[int, int]
) -> tuple[list[list[str]], list[str]]:
    """Each start's extent: what `accessors` found, else up to the next start or the end of
    the data there (`_fallback_end`), a guess listed in the second list."""
    out, guessed = [], []
    for i, s in enumerate(starts):
        e = known.get(s)
        if e is None:
            e, _ = ot.acc._fallback_end(s)
            if i + 1 < len(starts) and starts[i + 1] < e:
                e = starts[i + 1]
            e = max(e, s + 1)
            guessed.append(hx(s))
        out.append([hx(s), hx(e)])
    return out, guessed
