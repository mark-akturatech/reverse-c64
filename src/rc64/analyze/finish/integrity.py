"""The `integrity` pass: blocking checks on the finished store. Any failure is a pass bug."""

from __future__ import annotations

from collections.abc import Iterable

from rc64 import encodings
from rc64.analyze.base import Pass, RunContext, StoreView
from rc64.analyze.split.common import size_of
from rc64.analyze.util import hx, image, parse_hex, program_mask
from rc64.store.records import Record


class Integrity(Pass):
    name = "integrity"
    stage = "finish"
    needs = frozenset({"object", "image", "label", "layout", "preview"})
    produces = frozenset({"integrity_error"})

    def run(self, view: StoreView, ctx: RunContext) -> Iterable[Record]:
        mask = program_mask(view)
        img = image(view)
        owner: dict[int, str] = {}
        errs: list[tuple[str, str]] = []
        for o in view.of("object"):
            s, e = parse_hex(o.data["start"]), parse_hex(o.data["end"])
            if not (0 <= s < e <= 0x10000):
                errs.append((o.id, f"{o.id} has an empty or reversed range"))
            for a in range(s, e):
                if not img.loaded(a):
                    errs.append((o.id, f"{o.id} reads {hx(a)}, outside the image"))
                    break
                if a in owner:
                    errs.append(
                        (o.id, f"{hx(a)} belongs to both {owner[a]} and {o.id} (pass resolve)")
                    )
                    break
                owner[a] = o.id
        missing = [a for a in range(0x10000) if mask[a] and a not in owner]
        if missing:
            errs.append(
                (
                    "gap",
                    f"{hx(missing[0])} belongs to no object ({len(missing)} bytes "
                    "unowned; pass resolve)",
                )
            )
        errs += self._layouts(view)
        names: dict[str, str] = {}
        for lab in view.of("label"):
            n = lab.data["name"].upper()
            if n in names:
                errs.append(
                    (lab.id, f"label {lab.data['name']} names {names[n]} and {lab.data['addr']}")
                )
            names[n] = lab.data["addr"]
        ids = {r.id for r in view.all()}
        for r in view.all():
            for sup in r.supports:
                if sup not in ids and not sup.startswith(("seed:", "pinned:")):
                    errs.append((r.id, f"{r.id} (pass {r.by}) rests on missing {sup}"))
                    break
        for i, (where, msg) in enumerate(errs[:200]):
            yield self.rec(
                "integrity_error",
                f"integrity_error:{i:04d}",
                "derived",
                {"where": where, "message": msg},
            )

    @staticmethod
    def _layouts(view: StoreView) -> list[tuple[str, str]]:
        """Every data object has one layout whose rows sum to its extent and whose text rows
        map back through the encoding table; layouts and previews name objects that exist."""
        errs: list[tuple[str, str]] = []
        img = image(view)
        objects = {o.id: o for o in view.of("object")}
        seen: set[str] = set()
        for lay in view.of("layout"):
            oid = lay.data["object"]
            o = objects.get(oid)
            if o is None:
                errs.append((lay.id, f"{lay.id} names {oid}, which is no object (pass layouts)"))
                continue
            seen.add(oid)
            s, e = parse_hex(o.data["start"]), parse_hex(o.data["end"])
            total = size_of(lay.data["rows"])
            if total != e - s:
                errs.append(
                    (oid, f"the layout of {oid} sums to {total} bytes, the object has {e - s}")
                )
                continue
            at = s
            for r in lay.data["rows"]:
                n = int(r["bytes"]) * int(r["repeat"])
                if r["format"] == "text":
                    data = bytes(img.read(a) for a in range(at, at + n))
                    if not encodings.roundtrip(data, str(r.get("encoding"))):
                        errs.append(
                            (oid, f"the text row at {hx(at)} of {oid} does not round-trip "
                             f"through encoding {r.get('encoding')}")
                        )  # fmt: skip
                at += n
        for o in objects.values():
            if o.data.get("class") == "data" and o.id not in seen:
                errs.append((o.id, f"data object {o.id} has no layout (pass layouts)"))
        for p in view.of("preview"):
            if p.data["object"] not in objects:
                errs.append((p.id, f"{p.id} names {p.data['object']}, which is no object"))
        return errs
