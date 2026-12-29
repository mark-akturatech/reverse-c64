"""Technique matching: a routine's code features against the KB's snippet
fingerprints and structured patterns (`kb/tables/techniques.json`).
Deterministic; the strength is computed, never a model's word.

Weights. A feature's weight is `ln(1 + N / df)`: N fingerprinted snippets, df the number holding
the feature (at least 1), so a feature few snippets share (`$D01A` written `$01`) weighs more
than one most share (`$D020` written).

Strength of one snippet or pattern, 0 to 1: `cover * min(1, mass / MASS)`. For a snippet, `mass`
is the weight of the features it shares with the routine and `cover` that mass over the weight of
all its features (how much of the snippet the routine shows). For a pattern, each element counts
once, with the weight of its best alternative: `mass` the satisfied elements, `cover` over all;
then scaled by the square root of `checked`, the share of the signal's code tokens its elements
cover (a pattern that checks two addresses of a ten-step recipe is a link, not the technique).
A snippet may also match by one of its routines alone (`parts`), scaled by the square root of
that routine's share of the snippet's weight. Two pieces of evidence (`features.unit`) are
needed for full strength, one alone counts half; and evidence that only names the registers
touched (no value, bit, stepped field, ROM call or vector: `features.specific`) stays a weak
link, unless it sits at MANY (four) places.
`MASS` is the weight of two features each held by a tenth of the snippets: less evidence than that
scales the strength down, so one common feature never makes a strong match.

Grades: `strong` at STRONG or above (offered as the likely technique), `weak` at WEAK or above
(offered as a link); below WEAK a candidate is not relevant and is left out. Nothing is capped:
every relevant snippet and pattern is kept, each once, ordered by strength. A topic's strength is
its best snippet or topic pattern; a pattern of an address record stands on its own (its text
names the technique).
"""

from __future__ import annotations

import functools
import hashlib
import json
import math
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from . import features as ft

NAME = "techniques"
STRONG = 0.6
WEAK = 0.25
MANY = 4  # pieces of evidence that say how by number alone
NAMES_ONLY = 0.59  # the most a match that only names the registers touched can reach: a link


@dataclass(frozen=True)
class Techniques:
    snippets: dict[str, dict[str, Any]]
    patterns: dict[str, dict[str, Any]]
    df: dict[str, int]
    n: int
    sha: str

    def weight(self, f: str) -> float:
        return math.log(1 + self.n / max(1, self.df.get(f, 0)))

    @property
    def mass(self) -> float:
        return 2 * math.log(1 + self.n / max(1.0, self.n / 10))


@functools.cache
def _load(path: str, mtime: float) -> Techniques | None:
    p = Path(path)
    d = json.loads(p.read_text())
    return Techniques(
        d.get("snippets") or {},
        {x["id"]: x for x in d.get("patterns") or []},
        d.get("df") or {},
        max(1, len(d.get("snippets") or {})),
        hashlib.sha256(p.read_bytes()).hexdigest(),
    )


def load(kb_root: Path) -> Techniques | None:
    """The KB's techniques table, or None when it has none."""
    p = kb_root / "tables" / f"{NAME}.json"
    if not p.is_file():
        return None
    return _load(str(p), p.stat().st_mtime)


@dataclass
class Candidate:
    kind: str  # snippet | pattern
    ref: str
    topics: list[str]
    strength: float
    has: list[str]  # features (snippet) or element texts (pattern) the routine shows
    missing: list[str]
    text: str = ""  # a pattern's signal text
    mass: float = 0.0  # the weight of the shared evidence (orders equal strengths)

    @property
    def grade(self) -> str:
        return "strong" if self.strength >= STRONG else "weak"


@dataclass
class Technique:
    """One topic with the candidates that support it."""

    topic: str
    title: str
    strength: float
    candidates: list[Candidate] = field(default_factory=list)
    mass: float = 0.0

    @property
    def grade(self) -> str:
        return "strong" if self.strength >= STRONG else "weak"


def _strength(t: Techniques, have: float, total: float, places: int, how: bool) -> float:
    """`places`: the pieces of evidence shared (`features.unit`: an address and what was done
    there); one alone is half the evidence (a strong match needs two). `how`: some shared
    feature says what was done (`features.specific`: a value, a bit, a field stepped, a ROM
    call or a vector), not only which registers were touched; without one the match stays a
    link (at most NAMES_ONLY), unless the evidence sits at MANY places (a chip's registers
    written together say how by number)."""
    if total <= 0 or have <= 0:
        return 0.0
    st = (have / total) * min(1.0, have / t.mass) * min(1.0, places / 2)
    return round(st if how or places >= MANY else min(st, NAMES_ONLY), 2)


def candidates(t: Techniques, feats: set[str]) -> list[Candidate]:
    """Every snippet and pattern relevant to the features, strongest first."""
    out: list[Candidate] = []
    if not feats:
        return out
    for ref, s in t.snippets.items():
        st, mine, shared, mass = 0.0, set(), set(), 0.0
        # the whole snippet, or one of its routines (an install routine without its handler),
        # a routine scaled by the square root of its share of the snippet's weight
        whole = sum(t.weight(f) for f in s["features"])
        for part in [s["features"], *(s.get("parts") or [])]:
            m = set(part)
            sh = m & feats
            if not sh:
                continue
            wm = sum(t.weight(f) for f in m)
            got = _strength(t, sum(t.weight(f) for f in sh), wm, len({ft.unit(f) for f in sh}),
                            any(ft.specific(f) for f in sh))  # fmt: skip
            got = round(got * math.sqrt(wm / whole), 2) if whole else got
            if got > st:
                st, mine, shared = got, m, sh
                mass = sum(t.weight(f) for f in sh)
        if st >= WEAK:
            out.append(Candidate("snippet", ref, list(s["topics"]), st,
                                 sorted(shared, key=lambda f: (-t.weight(f), f)),
                                 sorted(mine - shared, key=lambda f: (-t.weight(f), f)),
                                 mass=round(mass, 2)))  # fmt: skip
    for pid, p in t.patterns.items():
        have = total = 0.0
        has: list[str] = []
        missing: list[str] = []
        places: set[tuple[int, str]] = set()
        how = False
        for el in p["elements"]:
            alts = el["alts"]
            # an element naming many registers (a range) is as strong as its commonest one
            wide = len({ft.address(f) for f in alts}) > 2
            each = [t.weight(f) for f in alts]
            total += min(each) if wide else max(each)
            hit = [f for f in alts if f in feats]
            if hit:
                have += min(each) if wide else max(t.weight(f) for f in hit)
                has.append(el["text"])
                places.add(ft.unit(hit[0]))
                how = how or any(ft.specific(f) for f in hit)
            else:
                missing.append(el["text"])
        # what the text says beyond the elements is not checked: scale by the share checked
        st = _strength(t, have, total, len(places), how)
        st = round(st * math.sqrt(p.get("checked", 1.0)), 2)
        if st >= WEAK:
            out.append(Candidate("pattern", pid, list(p["topics"]), st, has, missing, p["text"],
                                 round(have, 2)))  # fmt: skip
    out.sort(key=lambda c: (-c.strength, -c.mass, c.kind, c.ref))
    return out


def techniques(cands: list[Candidate], titles: Callable[[str], str]) -> list[Technique]:
    """Topics with their snippets and topic patterns, strongest first (a candidate under each
    topic it belongs to; address-record patterns are not folded into topics)."""
    got: dict[str, Technique] = {}
    for c in cands:
        if c.kind == "pattern" and not c.ref.startswith("topic:"):
            continue
        for tid in c.topics[:1] if c.kind == "snippet" else c.topics:
            if tid not in got:
                got[tid] = Technique(tid, titles(tid), 0.0)
            tq = got[tid]
            tq.candidates.append(c)
            if (c.strength, c.mass) > (tq.strength, tq.mass):
                tq.strength, tq.mass = c.strength, c.mass
    return sorted(got.values(), key=lambda x: (-x.strength, -x.mass, x.topic))


def signal_patterns(cands: list[Candidate]) -> list[Candidate]:
    return [c for c in cands if c.kind == "pattern" and not c.ref.startswith("topic:")]


def _grouped(t: Techniques, feats: list[str], symbols: dict[int, str]) -> list[str]:
    """Features in words, the values written to one register on one line."""
    out: list[str] = []
    values: dict[str, list[str]] = {}
    for f in feats:
        if f.startswith("W:") and "=" in f:
            values.setdefault(f[:6], []).append(f)
    done: set[str] = set()
    for f in feats:
        key = f[:6]
        if f.startswith("W:") and "=" in f and len(values[key]) > 1:
            if key in done:
                continue
            done.add(key)
            vs = values[key]
            sym = symbols.get(ft.address(f), "")
            dfs = sorted({t.df.get(x, 0) for x in vs})
            rare = f"{dfs[0]}" + (f"-{dfs[-1]}" if len(dfs) > 1 else "")
            vals = ",".join(x.split("=")[1] for x in sorted(vs))
            name = f" {sym}" if sym else ""
            out.append(f"${key[2:]}{name} written {vals} ({rare} of {t.n} each)")
            continue
        out.append(describe(t, f, symbols))
    return out


def describe(t: Techniques, f: str, symbols: dict[int, str]) -> str:
    """A feature in words with how rare it is among the snippets."""
    return f"{ft.describe(f, symbols.get(ft.address(f), ''))} ({t.df.get(f, 0)} of {t.n})"


# ---- the digest's techniques section --------------------------------------------------------

HEAD = (
    "techniques (computed from the routine's code features against the KB's snippet "
    f"fingerprints and re_signals patterns; strength 0-1, strong >= {STRONG}, weak >= {WEAK}; "
    "rc64 kb topic <id> | rc64 kb snippet <ref> | rc64 kb addr <addr>):"
)
LOOKUP = (
    "  none: no KB technique matches this code; before naming a technique look it up "
    "(rc64 kb search <words> | rc64 kb topic <words>) and cite what you used, or mark it ???"
)


@dataclass
class Result:
    """The matches of one routine, as the digest carries them."""

    features: list[str]
    topics: list[Technique]
    signals: list[Candidate]
    table: Techniques | None

    def entries(self, strong_only: bool = True) -> dict[str, str]:
        """The KB entries the matches rest on, with their grades. The routine key records the
        strong ones (the leads offered as the likely technique): a weak link appearing or going
        does not ask a routine again, a strong match does."""
        out: dict[str, str] = {}
        for tq in self.topics:
            if strong_only and tq.grade != "strong":
                continue
            out[f"kb:topic:{tq.topic}"] = tq.grade
            for c in tq.candidates:
                if strong_only and c.grade != "strong":
                    continue
                key = f"kb:snippet:{c.ref}" if c.kind == "snippet" else f"kb:pattern:{c.ref}"
                out[key] = c.grade
        for c in self.signals:
            if not strong_only or c.grade == "strong":
                out[f"kb:pattern:{c.ref}"] = c.grade
        return dict(sorted(out.items()))

    def lines(self, symbols: dict[int, str]) -> list[str]:
        if self.table is None:
            return ["techniques: no techniques table in this KB"]
        out = [HEAD]
        if not self.topics and not self.signals:
            return [*out, LOOKUP]
        t = self.table
        strong = [x for x in self.topics if x.grade == "strong"]
        weak = [x for x in self.topics if x.grade != "strong"]
        if not strong:
            out.append("  no strong match: the topics below are links only; name a technique "
                       "only after reading its topic or snippet, or mark it ???")  # fmt: skip
        for tq in strong:
            out.append(f"  strong {tq.strength:.2f} {tq.topic}: {tq.title} (likely technique; "
                       f"rc64 kb topic {tq.topic})")  # fmt: skip
            out += [_render(t, c, symbols) for c in tq.candidates if c.grade == "strong"]
            rest = [c for c in tq.candidates if c.grade != "strong"]
            if rest:
                out.append("    also weak: " + ", ".join(f"{c.ref} {c.strength:.2f}" for c in rest))
        for tq in weak:
            refs = ", ".join(f"{c.ref} {c.strength:.2f}" for c in tq.candidates)
            out.append(f"  weak {tq.strength:.2f} {tq.topic}: {tq.title} (link: {refs})")
        if self.signals:
            out.append("  address signals (re_signals of the records touched; the text names the "
                       "technique):")  # fmt: skip
            for c in self.signals:
                if c.grade == "strong":
                    out.append(_render(t, c, symbols))
                else:
                    out.append(f'    weak {c.strength:.2f} {c.ref} "{c.text}"')
        return out

    def to_json(self) -> dict[str, Any]:
        return {
            "features": self.features,
            "topics": [
                {
                    "topic": x.topic,
                    "title": x.title,
                    "strength": x.strength,
                    "grade": x.grade,
                    "candidates": [_cjson(c) for c in x.candidates],
                }  # fmt: skip
                for x in self.topics
            ],
            "signals": [_cjson(c) for c in self.signals],
        }


def _cjson(c: Candidate) -> dict[str, Any]:
    return {"kind": c.kind, "ref": c.ref, "topics": c.topics, "strength": c.strength,
            "grade": c.grade, "has": c.has, "missing": c.missing,
            **({"text": c.text} if c.text else {})}  # fmt: skip


def _render(t: Techniques, c: Candidate, symbols: dict[int, str]) -> str:
    if c.kind == "snippet":
        has = ", ".join(_grouped(t, c.has, symbols))
        miss = f"; not here: {', '.join(ft.describe(f) for f in c.missing)}" if c.missing else ""
        return f"    {c.strength:.2f} snippet {c.ref}: shares {has}{miss}"
    has = "; ".join(repr(x) for x in c.has)
    miss = f"; not here: {'; '.join(repr(x) for x in c.missing)}" if c.missing else ""
    return f'    {c.strength:.2f} pattern {c.ref} "{c.text}": has {has}{miss}'


def run(kb_root: Path, feats: set[str], titles: Callable[[str], str]) -> Result:
    t = load(kb_root)
    if t is None:
        return Result(sorted(feats), [], [], None)
    cands = candidates(t, feats)
    return Result(sorted(feats), techniques(cands, titles), signal_patterns(cands), t)
