"""The provenance step: every record's `prov`, after the fixpoint.

`prov` says where a record comes from and why it was classified as it was, for whoever reviews
the finding (the AI stage, a person, `rc64 explain`):

- `via`: the records it follows from when its pass gives no `supports` (`prov_rules`), with
  `via_more` counting those past the cap; `root`: where its chain starts;
- `capped_by`: an inferred record's first inferred link (why it is not derived);
- `score`, `threshold`, `runner_up`: the rule's score, its bar and the best rival
  (`prov_scores`);
- `rejected`: a candidate no object adopted, with the pass and the reason;
- `tried`: an unknown object's bytes, what looked at them and why each failed.

It runs once on the final records and is outside the content hash, so it changes no fact, no
round and no decision: no pass ever sees it.
"""

from __future__ import annotations

from typing import Any

from rc64.analyze.base import StoreView
from rc64.analyze.prov_rules import VIA_CAP, Index, via_and_root
from rc64.analyze.prov_scores import Scores
from rc64.store.records import Record


def annotate(view: StoreView, notes: dict[str, Any]) -> dict[str, int]:
    """Set `prov` on every record in the view; the count of records per root."""
    recs = view.all()
    ix = Index(recs)
    sc = Scores(ix, recs, notes)
    roots: dict[str, int] = {}
    # candidates first: an unknown object's `tried` lists the rejections over it
    order = sorted(recs, key=lambda r: (r.type == "object", r.type, r.id))
    for r in order:
        try:
            prov = _prov(ix, sc, r)
        except (KeyError, ValueError, TypeError, IndexError):
            # (a record without the fields its type's rule reads, as a synthetic pass may
            # write: provenance never stops an analysis, and the record is counted unlinked)
            prov = {} if r.supports else {"root": "unlinked"}
        root = prov.get("root")
        if root is not None:
            roots[root] = roots.get(root, 0) + 1
        # (set in place: `prov` is outside the content hash and no pass reads it, so the record
        # stays the same fact; a record kept from an earlier run gets its prov anew here)
        object.__setattr__(r, "prov", prov or None)
    return roots


def _prov(ix: Index, sc: Scores, r: Record) -> dict[str, Any]:
    prov: dict[str, Any] = {}
    if not r.supports:
        via, root = via_and_root(ix, r)
        if via:
            prov["via"] = via[:VIA_CAP]
            if len(via) > VIA_CAP:
                prov["via_more"] = len(via) - VIA_CAP
        if root is None and not via:
            root = "unlinked"
        if root is not None:
            prov["root"] = root
    if r.authority == "inferred":
        cap = _capped_by(ix, r, prov.get("via", ()))
        if cap is not None:
            prov["capped_by"] = cap
    sc.score(r, prov)
    rej = sc.rejected(r)
    if rej is not None:
        prov["rejected"] = rej
    if r.type == "object" and r.data.get("class") == "unknown":
        prov["tried"] = sc.tried(r)
    return prov


def _capped_by(ix: Index, r: Record, via: Any) -> str | None:
    link: str
    for link in (*r.supports, *via):
        got = ix.by_id.get(link)
        if got is not None and got.authority == "inferred":
            return link
    return None
