"""The comment-against-KB check: a routine answer's words about chips and techniques against the
KB digest of the routine. Deterministic; runs with the free checks, before the
claim-verifier, which keeps the semantic claims no mechanical check can see.

Mentions are found with the KB's own vocabulary (`kbctx.vocab`): flag labels and the words the
KB's value tables use for one state of a field ("bitmap mode", "hires", "raster IRQ on"), a
field's noun with enable/disable grammar ("enable the raster IRQ"), interrupts in general at an
interrupt-enable or mask register, KERNAL routine names at a ROM call, and technique names (the
KB's topic titles). Each mention is tied to what it annotates: an inline comment to its
instruction, a block comment to the instructions from its address to the next block, the name,
purpose and header to the whole routine.

- `kb_contradicted`: the decoded value at the site says the other state (an inline or block
  comment: every value written there; the routine's name, purpose or header: no write in the
  routine agrees and one disagrees). The finding names the site, the value and the KB entry.
- `kb_value_unknown`: an inline or block comment states a mode of a register whose bits there
  are unknown and is not marked as a hypothesis (`???`).
- `kb_wrong_rom_call`: an inline comment at a ROM call names another KERNAL routine and not
  the one called.
- `technique_uncited`: a technique (a KB topic title) is named while the answer cites neither
  `kb:topic:<id>`, a `kb:snippet:<topic>/...` nor an `algorithm_match` fact, and the text is not
  marked `???`.
- `technique_unsupported`: a cited technique is stated as what the code is while
  the digest's computed match for its topic is weak or absent, no topic trigger fired for it and
  no `algorithm_match` fact is cited; hedged text ("looks like", "probably", `???`) passes.
"""

from __future__ import annotations

import re
from typing import Any

from rc64.ai.kbctx import vocab as kv
from rc64.ai.kbctx.digest import Digest, Line
from rc64.analyze.util import parse_hex
from rc64.facts import Facts

HYPOTHESIS = "???"
HEDGE = re.compile(r"\blooks like\b|\bmay be\b|\bprobably\b|\bpossibly\b|\bperhaps\b", re.I)
_INTERRUPTS = re.compile(r"\b(interrupts?|irqs?|nmis?)\b", re.I)


def _negated(text: str, start: int) -> bool:
    return bool(kv.NEGATION.search(text[:start]))


def _mentions(text: str, voc: kv.Vocab) -> list[tuple[int, str, int, str]]:
    """(register, field, value, phrase) for every state the text claims."""
    out: list[tuple[int, str, int, str]] = []
    seen: list[tuple[int, int]] = []
    for s in voc.states:
        for m in kv.phrase_re(s.phrase).finditer(text):
            if any(a <= m.start() < b for a, b in seen if (a, b) != (m.start(), m.end())):
                continue  # inside a longer phrase already taken
            if _negated(text, m.start()):
                continue
            seen.append((m.start(), m.end()))
            out.append((s.reg, s.field, s.value, s.phrase))
    for reg, fld, noun, on in voc.toggles:
        nouns = {noun, *(noun.replace(k, v) for k, v in kv.ABBREV.items() if k in noun.split())}
        for n in nouns:
            for m in kv.phrase_re(n).finditer(text):
                before = text[max(0, m.start() - 40) : m.start()]
                after = text[m.end() : m.end() + 6].lower().split()
                verb_on = kv.ENABLE.search(before) or (after and after[0] in kv.ON_WORDS)
                verb_off = kv.DISABLE.search(before) or (after and after[0] in kv.OFF_WORDS)
                if bool(verb_on) == bool(verb_off) or _negated(text, m.start()):
                    continue
                out.append(
                    (reg, fld, on if verb_on else 1 - on, f"{n} {'on' if verb_on else 'off'}")
                )
    return out


def _irq_claims(text: str) -> list[bool]:
    """True for "enables interrupts", False for "disables interrupts" (per mention)."""
    out = []
    for m in _INTERRUPTS.finditer(text):
        before = text[max(0, m.start() - 30) : m.start()]
        on, off = kv.ENABLE.search(before), kv.DISABLE.search(before)
        if bool(on) != bool(off) and not _negated(text, m.start()):
            out.append(bool(on))
    return out


def _enables(ln: Line, voc: kv.Vocab) -> bool | None:
    """Whether the write turns some interrupt source on (None: not known)."""
    f = dict(ln.fields)
    if ln.address in voc.masks:
        masks = [n for n, v in f.items() if n not in ("S/C", "-") and v]
        if "S/C" not in f or not ln.value:
            return None
        return bool(f["S/C"]) and bool(masks)
    flds = voc.irq_fields.get(ln.address, [])
    if not flds or any(n not in f for n, _on in flds):
        return None
    return any(f[n] == on for n, on in flds)


def _sites(a: dict[str, Any], facts: Facts, rid: str) -> tuple[list[int], dict[int, list[int]]]:
    """The routine's instructions, and each block comment's instructions."""
    d = next(r.data for r in facts.of("routine") if r.id == rid)
    blocks = {b.data["start"]: b.data for b in facts.of("block")}
    ins = sorted({parse_hex(x) for b in d["blocks"] for x in blocks.get(b, {}).get("ins", [])})
    starts = sorted({parse_hex(str(b["at"])) for b in a["blocks"]})
    span: dict[int, list[int]] = {}
    for i, s in enumerate(starts):
        end = starts[i + 1] if i + 1 < len(starts) else 0x10000
        span[s] = [x for x in ins if s <= x < end]
    return ins, span


def _cites(a: dict[str, Any]) -> set[str]:
    out = {c for e in a.get("evidence") or [] for c in e.get("cites") or []}
    texts = [a.get("purpose") or "", a.get("header") or ""]
    texts += [c["text"] for c in [*a.get("comments", []), *a.get("blocks", [])]]
    for t in texts:
        out |= set(re.findall(r"\b(?:kb:[\w:/.$-]+|algorithm_match:[\w:$]+)", t))
    return out


def _technique_ok(tid: str, cites: set[str]) -> bool:
    return (
        f"kb:topic:{tid}" in cites
        or any(c.startswith(f"kb:snippet:{tid}/") for c in cites)
        or any(c.startswith("algorithm_match:") for c in cites)
    )


def _grade(tid: str, dg: Digest) -> str:
    for tq in dg.matched.topics if dg.matched is not None else []:
        if tq.topic == tid:
            return f"{tq.grade} ({tq.strength:.2f})"
    return "none"


def _supported(tid: str, dg: Digest, cites: set[str]) -> bool:
    """A technique may be stated as what the code is when the digest matches it strongly, a
    topic trigger fired for it (a concept), or a known-algorithm fact is cited.
    Without a techniques table (an old KB) every cited technique stands, as before."""
    if dg.matched is None or dg.matched.table is None:
        return True
    if any(c.startswith("algorithm_match:") for c in cites):
        return True
    if any(t == tid for t, _n, _w in dg.concepts):
        return True
    return any(tq.topic == tid and tq.grade == "strong" for tq in dg.matched.topics)


def _value_text(lines: list[Line]) -> str:
    return ", ".join(dict.fromkeys(ln.value or "unknown" for ln in lines))


def check(facts: Facts, rid: str, answer: dict[str, Any], dg: Digest) -> list[tuple[str, str, str]]:
    """(code, path, detail) for every claim the KB digest contradicts."""
    voc = kv.vocab()
    if voc is None:
        return []
    out: list[tuple[str, str, str]] = []
    ins, span = _sites(answer, facts, rid)
    by_site: dict[int, list[Line]] = {}
    for ln in dg.lines:
        if ln.site is not None:
            by_site.setdefault(ln.site, []).append(ln)
    texts: list[tuple[str, str, list[int] | None]] = [
        ("label", str(answer.get("label") or "").replace("_", " "), None),
        ("purpose", answer.get("purpose") or "", None),
        ("header", answer.get("header") or "", None),
    ]
    for i, c in enumerate(answer["comments"]):
        texts.append((f"comments[{i}]", c["text"], [parse_hex(str(c["at"]))]))
    for i, c in enumerate(answer["blocks"]):
        texts.append((f"blocks[{i}]", c["text"], span.get(parse_hex(str(c["at"])), [])))
    cites = _cites(answer)
    every_call = {
        str(ln.text.split(":")[0].split(" (")[0].split(" ", 1)[-1])
        for ln in dg.lines
        if ln.access in ("call", "jump")
    }
    for path, text, sites in texts:
        hyp = HYPOTHESIS in text
        lines = [ln for s in (ins if sites is None else sites) for ln in by_site.get(s, [])]
        for reg, fld, val, phrase in _mentions(text, voc):
            regl = [ln for ln in lines if ln.address == reg and ln.access in ("write", "rmw")]
            if not regl:
                continue
            known = [ln for ln in regl if fld in dict(ln.fields)]
            agree = [ln for ln in known if dict(ln.fields)[fld] == val]
            other = [ln for ln in known if dict(ln.fields)[fld] != val]
            where = ", ".join(f"${ln.site:04X}" for ln in (other or regl) if ln.site is not None)
            if other and not agree and (sites is None or len(other) == len(regl)) and not hyp:
                said = f"{_value_text(other)}: {other[0].text} [kb:{other[0].entry}]"
                why = f"'{phrase}' but at {where} {regl[0].entry} is written {said}"
                out.append(("kb_contradicted", path, why))
            elif sites is not None and len(known) < len(regl) and not agree and not hyp:
                out.append(("kb_value_unknown", path,
                            f"'{phrase}' but {fld} of kb:{regl[0].entry} is not known at {where}"
                            f"; mark the comment as a hypothesis (???) or drop it"))  # fmt: skip
        for on in _irq_claims(text):
            regl = [ln for ln in lines if ln.address in voc.masks or ln.address in voc.irq_fields]
            got = [(_enables(ln, voc), ln) for ln in regl if ln.access in ("write", "rmw")]
            if not got or hyp:
                continue
            if any(e is None for e, _ in got):
                if sites is not None:
                    at = got[0][1].site or 0
                    out.append(("kb_value_unknown", path,
                                f"'{'enables' if on else 'disables'} interrupts' but the value "
                                f"at ${at:04X} is not known; mark it ???"))  # fmt: skip
                continue
            if all(e != on for e, _ in got):
                ln = got[0][1]
                out.append(("kb_contradicted", path,
                            f"'{'enables' if on else 'disables'} interrupts' but at "
                            f"${ln.site or 0:04X} kb:{ln.entry} is written {ln.value}: "
                            f"{ln.text}"))  # fmt: skip
        if sites is not None and len(sites) == 1:
            calls = [ln for ln in lines if ln.access in ("call", "jump")]
            if calls:
                names = {
                    str(ln.text.split(":")[0].split(" (")[0].split(" ", 1)[-1]) for ln in calls
                }
                named = {w for w in re.findall(r"\b[A-Z][A-Z0-9]{3,}\b", text) if w in _rom()}
                # (a comment may name what follows: only a routine called nowhere is wrong)
                if named and not named & names and not named <= every_call:
                    out.append(("kb_wrong_rom_call", path,
                                f"names {', '.join(sorted(named))} but ${sites[0]:04X} calls "
                                f"{', '.join(sorted(names))} [kb:{calls[0].entry}]"))  # fmt: skip
        if not hyp:
            told: set[str] = set()
            for phrase, tid in voc.techniques.items():
                if tid in told or not kv.phrase_re(phrase).search(text):
                    continue
                if not _technique_ok(tid, cites):
                    told.add(tid)
                    out.append(("technique_uncited", path,
                                f"names the technique '{phrase}': cite kb:topic:{tid} (or a "
                                f"snippet or algorithm_match fact), or mark it ???"))  # fmt: skip
                elif not _supported(tid, dg, cites) and not HEDGE.search(text):
                    told.add(tid)
                    grade = _grade(tid, dg)
                    out.append(("technique_unsupported", path,
                                f"states the technique '{phrase}' (kb:topic:{tid}) but the "
                                f"digest's computed match for it is {grade}: say 'looks like', "
                                f"mark it ???, or cite an algorithm_match fact"))  # fmt: skip
    return out


def _rom() -> set[str]:
    from rc64.ai.routine_claims import kb_symbols  # noqa: PLC0415

    return set(kb_symbols())
