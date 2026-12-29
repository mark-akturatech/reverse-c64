"""What the analysis takes from the trace records.

The load stage's `trace_*` records say what runs saw. This module turns them into the three
things the analysis passes ask for, each computed once per analysis and kept as an artifact
(the records do not change after the load stage):

- `ran(view)`: the executed instruction starts whose bytes are the image's, so that the image
  decode at the start IS what ran. A start is left out when a run wrote another value into one
  of its bytes (`trace_patch`: generated or self-modified code is not the image's), when its
  bytes are not all loaded and executed, and, in an area the PLA can bank, when `$01` at the
  instruction did not show RAM (or the cartridge) there: the recorders list ROM execution
  under the same addresses. Starts an observed run (VICE) executed are `fixed`: proof. Starts
  only a simulated run executed are `weak`: candidates, the standing of an island promotion.
- `values(view)`: per instruction, the register and `$01` values seen (`trace_value`), at the
  record's authority; `values_simulated(view)`: what simulated runs saw beyond that at an
  instruction an observed record covers (`ins_simulated`), whose authority is `inferred`.
- `check(derived, seen)`: an observed value set against a derived value. Observed values never
  narrow a derived one: they either lie inside it, or are a contradiction to report.

With no trace record every function returns its empty answer after one lookup.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from rc64.analyze.base import StoreView
from rc64.analyze.state.banking import area, layer
from rc64.analyze.util import decoder, image, parse_hex
from rc64.cpu import domain_abstract as d
from rc64.cpu.domain_abstract import AV
from rc64.store.records import Record

ARTIFACT = "trace_ran"
VALUES = "trace_values"
READS = frozenset({"trace_exec", "trace_value", "trace_patch", "trace_transfer", "trace_handler"})
# an executed BIT or NOP with an operand can be a skip over a real instruction that starts at
# its operand (`.byte $2C` before a two-byte instruction): both decodes are code
SKIPS = frozenset({"bit", "nop"})
_PROGRAM = frozenset({"ram", "roml", "romh"})


@dataclass
class Ran:
    fixed: dict[int, tuple[int, str]] = field(default_factory=dict)  # start -> (length, record)
    weak: dict[int, str] = field(default_factory=dict)  # simulated-only start -> record id
    # where indirect transfers and interrupts were seen to arrive
    targets: frozenset[int] = frozenset()
    # byte strictly inside a fixed instruction (and no fixed start itself) -> that instruction
    inside: dict[int, int] = field(default_factory=dict)


NONE = Ran()


def _span(r: Record) -> range:
    return range(parse_hex(r.data["start"]), parse_hex(r.data["end"]))


def _in_ram(a: int, n: int, seen: dict[str, Any] | None) -> bool:
    """Whether the instruction at `a` ran from the image's bytes: always below the banked
    areas; inside one, only when every `$01` value seen there selects RAM or the cartridge."""
    if area(a) is None and area((a + n - 1) & 0xFFFF) is None:
        return True
    port = (seen or {}).get("port")
    if port is None:
        return False
    if isinstance(port, dict):
        if port["known"] & 7 != 7:
            return False
        port = [port["bits"]]
    return all(layer(v, x) in _PROGRAM for v in port for x in (a, (a + n - 1) & 0xFFFF))


def ran(view: StoreView) -> Ran:
    """The executed starts the image decode can be trusted at, and their entry points."""
    recs = view.map("trace_exec")
    if not recs:
        return NONE
    got: Ran | None = view.artifact(ARTIFACT)
    if got is not None:
        return got
    img, dec = image(view), decoder(view)
    seen, more = values(view), values_simulated(view)
    changed: set[int] = set()  # executed bytes a run gave another value than the image's
    for p in view.of("trace_patch"):
        for c in p.data["cells"]:
            a = parse_hex(c["addr"])
            own = [img.read(a)] if img.loaded(a) else None
            if c["values"] != own or c.get("values_simulated", own) != own:
                changed.add(a)
    proven: set[int] = set()
    executed: set[int] = set()
    for r in recs.values():
        executed.update(_span(r))
        if r.authority == "observed":
            proven.update(_span(r))
    out = Ran()
    for rid in sorted(recs):
        r = recs[rid]
        by_vice = r.authority == "observed"
        marked = [(x, by_vice) for x in r.data["starts"]]
        marked += [(x, False) for x in r.data.get("starts_simulated", ())]
        for text, observed in marked:
            a = parse_hex(text)
            if not img.loaded(a):
                continue
            ins = dec.at(a)
            cells = range(a, a + ins.length)
            if not dec.fits(ins, img.mask) or any(c in changed for c in cells):
                continue
            if not all(c in (proven if observed else executed) for c in cells):
                continue
            if not all(_in_ram(a, ins.length, x) for x in _ports(a, seen, more)):
                continue
            if observed:
                out.fixed[a] = (ins.length, rid)
            else:
                out.weak[a] = rid
    for a, (n, _rid) in out.fixed.items():
        skip = dec.at(a).mnemonic in SKIPS
        for b in range(a + 1, a + n):
            if b not in out.fixed and not (skip and b == a + 1):
                out.inside.setdefault(b, a)
    targets: set[int] = set()
    for t in view.of("trace_transfer"):
        targets.update(parse_hex(x) for x in t.data["targets"])
        targets.update(parse_hex(x) for x in t.data.get("targets_simulated", ()))
    targets.update(parse_hex(h.data["handler"]) for h in view.of("trace_handler"))
    out.targets = frozenset(targets)
    view.artifacts[ARTIFACT] = out
    return out


def in_program(view: StoreView, a: int) -> bool:
    """Whether what ran at `a` was the program (RAM or the cartridge) every time a run was
    there: a ROM routine a run passed through, or arrived at, is not the image's code even
    when the image has bytes at its address (a snapshot holds all 64 KB)."""
    if not image(view).loaded(a):
        return False
    return all(_in_ram(a, 1, x) for x in _ports(a, values(view), values_simulated(view)))


def _ports(
    a: int,
    seen: dict[int, tuple[dict[str, Any], Record]],
    more: dict[int, tuple[dict[str, Any], Record]],
) -> list[dict[str, Any] | None]:
    """What each kind of run saw at `a` (the observed record's values, then what simulated runs
    saw beyond them): a start is the image's only when every one of them shows RAM there."""
    if a not in seen:
        return [more[a][0] if a in more else None]
    got: list[dict[str, Any] | None] = [seen[a][0]]
    if a in more and "port" in more[a][0]:
        got.append(more[a][0])
    return got


def values_simulated(view: StoreView) -> dict[int, tuple[dict[str, Any], Record]]:
    """Instruction -> (the values only simulated runs saw there, inside an observed record)."""
    got: dict[int, tuple[dict[str, Any], Record]] | None = view.artifact(VALUES + "_simulated")
    if got is None:
        got = {}
        recs = view.map("trace_value")
        for rid in sorted(recs):
            for a, regs in recs[rid].data.get("ins_simulated", {}).items():
                got[parse_hex(a)] = (regs, recs[rid])
        view.artifacts[VALUES + "_simulated"] = got
    return got


def values(view: StoreView) -> dict[int, tuple[dict[str, Any], Record]]:
    """Instruction -> (the values seen in `a`, `x`, `y`, `sp` and `port`, their record)."""
    recs = view.map("trace_value")
    if not recs:
        return {}
    got: dict[int, tuple[dict[str, Any], Record]] | None = view.artifact(VALUES)
    if got is None:
        got = {}
        for rid in sorted(recs):
            for a, regs in recs[rid].data["ins"].items():
                got[parse_hex(a)] = (regs, recs[rid])
        view.artifacts[VALUES] = got
    return got


def seen_value(obs: list[int] | dict[str, int]) -> AV:
    """A trace's value set as an abstract value: the set, or the bits every value agreed on."""
    if isinstance(obs, list):
        return d.of(set(obs))
    return d.tnum(obs["bits"] & obs["known"], ~obs["known"] & 0xFF)


def check(derived: AV, obs: list[int] | dict[str, int]) -> str | None:
    """None when the derived value allows everything a run saw (or says nothing: a symbolic or
    unknown value); else the observed values it excludes, as text."""
    if derived.kind not in ("set", "tnum"):
        return None
    if isinstance(obs, list):
        out = sorted(v for v in obs if not derived.contains(v))
        return str(d.of(set(out))) if out else None
    # more values than a trace keeps: only the bits they all agreed on are known. A bit the
    # derived value fixes must be one of those, with the same value
    if derived.kind == "set":
        fixed = ~(_or(derived.vals) ^ _and(derived.vals)) & 0xFF
        bits = _and(derived.vals)
    else:
        fixed, bits = ~derived.tm & 0xFF, derived.tv
    wrong = fixed & ~obs["known"] | fixed & obs["known"] & (bits ^ obs["bits"])
    return str(seen_value(obs)) if wrong & 0xFF else None


def _and(vals: Any) -> int:
    out = 0xFF
    for v in vals:
        out &= v
    return out


def _or(vals: Any) -> int:
    out = 0
    for v in vals:
        out |= v
    return out


def about(r: Record) -> dict[str, Any]:
    """The runs behind a trace record, for the record made from it."""
    return {"runs": r.data["runs"], "evidence": r.data["evidence"]}
