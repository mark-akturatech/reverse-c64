"""Interleaved record arrays as the naming packets show them and the naming checks hold them to
(run-hardening 5a.1): a field's base is read for every record, so its name says what the field
holds, never which record the first one is."""

from __future__ import annotations

from collections.abc import Iterable

from rc64.ai.overview import Finding
from rc64.analyze.data.record_arrays import ENTRY
from rc64.analyze.util import hx, parse_hex
from rc64.facts import Facts

HOW = (
    "Name a field for what it holds in every record (`note_duration`, never "
    "`voice_1_note_duration`): the code reads each record through the field's one label, with the "
    "index choosing the record. Where the later records are one object, name it for the whole "
    "(`later_voice_states`) and say the layout once, in the first field's header."
)


def lines(facts: Facts, spans: Iterable[tuple[int, int]]) -> list[str]:
    """The packet's section on every record array that lies in the spans a group holds."""
    held = list(spans)
    out: list[str] = []
    for r in facts.of("record_array"):
        d = r.data
        s, e = parse_hex(d["base"]), parse_hex(d["end"])
        if not any(a < e and s < b for a, b in held):
            continue
        n = f"at most {d['count']}" if d.get("count_max") else str(d["count"])
        out.append(f"{d['base']}-{hx(e - 1)}: {n} records of {d['stride']} bytes, indexed in steps "
                   f"of {d['stride']} [{r.id}]")  # fmt: skip
        out += [f"  field +{f['offset']} at {f['at']}, accessed at "
                + " ".join(f"ins:{x}" for x in f["sites"]) for f in d["fields"]]  # fmt: skip
        if d["whole"]:
            out.append(f"  the later records: {hx(s + d['stride'])}-{hx(e - 1)}, one object")
    return ["## interleaved record arrays", HOW, *out, ""] if out else []


def entry_names(facts: Facts, given: Iterable[tuple[str, int, str]]) -> list[Finding]:
    """`entry_in_field_name` for (answer path, address, label): a field named after one record."""
    at = {f["at"]: r.id for r in facts.of("record_array") for f in r.data["fields"]}
    return [Finding("entry_in_field_name", path,
                    f"{label!r} names one record, {at[hx(a)]} reads this field in all of them")
            for path, a, label in given
            if hx(a) in at and ENTRY.search(label.split("__")[-1])]  # fmt: skip
