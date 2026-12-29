"""KB enrichment of a routine answer's claims, beyond the
comment-against-KB check of `routine_kbcheck` (which reads only the digest lines of the routine's
own accesses). Deterministic; runs with the free checks.

- `kb_cite_unknown`: a `kb:` citation names no KB entry (an address with no record in that
  space, a topic or snippet id that does not exist, a symbol the KB does not know).
- `kb_cite_unrelated`: a claim cites an entry whose text it does not meet: none of the claim's
  words is in the entry's name, symbol, keywords or summary (a topic's or snippet's title and
  summary), no address the claim names lies in the entry, and no instruction it cites accesses
  it.
- `kb_cite_wrong_entry`: a claim names chip or ROM addresses and cites address entries, but
  none of those entries holds any address it names.
- `kb_address_mismatch`: any text (name, purpose, header, comments, blocks, claims) pairs a KB
  symbol with an address the symbol is not (`CHROUT ($FFE4)`), also for addresses outside the
  routine's digest.
- `kb_no_entry`: a text names a chip register or ROM address the KB has no record for.
"""

from __future__ import annotations

import re
from typing import Any

from rc64.ai.agreement import content_words
from rc64.analyze.util import parse_hex
from rc64.facts import Facts
from rc64.kb.store import KB, KBError, _texts

ADDR = re.compile(r"\$([0-9A-Fa-f]{4})\b")
# a 16-bit number said as a value, not an address ("set to $FFFF", "= $337F", "#$FFFF")
VALUE_BEFORE = re.compile(
    r"(?:[#=]|\b(?:sets?|setting|is|are|was|be|becomes?|equals?|holds?|stays?|values?|latch(?:es)?)"
    r"(?:\s+to)?)\s*$",
    re.I,
)


def addresses(text: str) -> list[int]:
    """The 4-digit hex numbers a text names as addresses (values left out)."""
    return [
        int(m.group(1), 16)
        for m in ADDR.finditer(text)
        if not VALUE_BEFORE.search(text[max(0, m.start() - 24) : m.start()])
    ]


KB_CITE = re.compile(r"\bkb:[\w:/.$-]+")
SYM = r"[A-Z][A-Z0-9]{2,7}"
PAIRS = (
    re.compile(rf"\b({SYM})\s*\(\s*\$([0-9A-Fa-f]{{4}})\s*\)"),  # CHROUT ($FFD2)
    re.compile(rf"\$([0-9A-Fa-f]{{4}})\s*\(\s*({SYM})\s*\)"),  # $FFD2 (CHROUT)
    re.compile(rf"\$([0-9A-Fa-f]{{4}})\s+({SYM})\b"),  # $D016 SCROLX
)
ENTRY_FIELDS = ("name", "symbol", "alt_symbols", "keywords", "summary", "group", "subgroup")


def hardware(a: int, own: list[tuple[int, int]]) -> bool:
    """A chip register or ROM address (the ones the KB is the authority on), unless the program
    keeps code or data there (`own`: its objects' ranges; RAM under the ROM or I/O)."""
    if not (0xD000 <= a <= 0xDFFF or 0xA000 <= a <= 0xBFFF or a >= 0xE000):
        return False
    return not any(lo <= a < hi for lo, hi in own)


def owned(facts: Facts) -> list[tuple[int, int]]:
    return [(parse_hex(o.data["start"]), parse_hex(o.data["end"])) for o in facts.of("object")]


def _entry_words(rec: dict[str, Any]) -> set[str]:
    return content_words(" ".join(s for f in ENTRY_FIELDS for s in _texts(rec.get(f))))


def resolve(kb: KB, cite: str) -> tuple[str, Any] | None:
    """('addr', [(lo, hi, words)]) | ('topic'|'snippet', words) | None for an unknown entry."""
    body = cite[3:]
    kind, _, rest = body.partition(":")
    try:
        if kind == "topic" and rest:
            rec, how = kb.topic(rest)
            if how is not None:
                return None  # a loose match is not the entry cited
            return "topic", content_words(
                " ".join(_texts([rec.get("title"), rec.get("summary"), rec.get("keywords")]))
            )
        if kind == "snippet" and rest:
            return "snippet", content_words(kb.snippet_title(rest) + " " + rest.replace("-", " "))
        if kind in kb.spaces() and rest:
            hits = kb.lookup(rest, kind)
        else:
            hits = [h for s, lo, _hi in kb.resolve_symbol(body) for h in kb.lookup(f"{lo:04X}", s)]
    except (KBError, ValueError):
        return None
    if not hits:
        return None
    return "addr", [(h.lo, h.hi, _entry_words(h.record)) for h in hits]


def _touched(facts: Facts) -> dict[int, list[tuple[int, int]]]:
    """Per instruction address, the address ranges its xrefs access."""
    out: dict[int, list[tuple[int, int]]] = {}
    for x in facts.of("xref"):
        d = x.data
        rs = [(parse_hex(lo), parse_hex(hi) - 1) for lo, hi in d.get("ranges") or []]
        out.setdefault(parse_hex(d["site"]), []).extend(rs)
    return out


def _claims(a: dict[str, Any]) -> list[tuple[str, str, list[str]]]:
    """(path, text, citations) of every claim that may cite the KB."""
    out = []
    for name in ("evidence", "open_questions", "findings"):
        for i, it in enumerate(a.get(name) or []):
            text = it.get("claim") or it.get("question") or it.get("text") or ""
            out.append((f"{name}[{i}]", str(text), list(it.get("cites") or [])))
    for name in ("comments", "blocks"):
        for i, it in enumerate(a.get(name) or []):
            out.append((f"{name}[{i}]", str(it["text"]), KB_CITE.findall(str(it["text"]))))
    for name in ("purpose", "header"):
        out.append((name, str(a.get(name) or ""), KB_CITE.findall(str(a.get(name) or ""))))
    return out


def check(facts: Facts, rid: str, a: dict[str, Any], kb: KB) -> list[tuple[str, str, str]]:
    """(code, path, detail) for every KB citation or address claim the KB does not bear out."""
    del rid  # (every claim is checked, wherever its addresses are)
    out: list[tuple[str, str, str]] = []
    touched: dict[int, list[tuple[int, int]]] | None = None
    own = owned(facts)
    cache: dict[str, tuple[str, Any] | None] = {}
    for path, text, cites in _claims(a):
        named = addresses(text)
        words = content_words(text)
        addr_entries: list[tuple[str, list[tuple[int, int, set[str]]]]] = []
        for c in dict.fromkeys(x for x in cites if x.startswith("kb:")):
            if c not in cache:
                cache[c] = resolve(kb, c)
            got = cache[c]
            if got is None:
                out.append(
                    (
                        "kb_cite_unknown",
                        path,
                        f"{c} names no KB entry (rc64 kb addr, topic or snippet finds none)",
                    )
                )
                continue
            kind, val = got
            if kind != "addr":
                if not words & val and path.startswith("evidence"):
                    out.append(
                        (
                            "kb_cite_unrelated",
                            path,
                            f"the claim shares no word with {c}'s title or summary",
                        )
                    )
                continue
            addr_entries.append((c, val))
            if not path.startswith("evidence"):
                continue
            if any(lo <= n <= hi for lo, hi, _w in val for n in named):
                continue
            if words & set().union(*(w for _lo, _hi, w in val)):
                continue
            if touched is None:
                touched = _touched(facts)
            sites = [parse_hex(x[4:]) for x in cites if re.fullmatch(r"ins:\$[0-9A-Fa-f]{4}", x)]
            if any(
                lo <= t1 and t0 <= hi
                for s in sites
                for t0, t1 in touched.get(s, [])
                for lo, hi, _w in val
            ):
                continue
            out.append(
                (
                    "kb_cite_unrelated",
                    path,
                    f"the claim names nothing {c} is about (no word of its name, symbol or "
                    "summary, no address in it, no cited instruction accessing it)",
                )
            )
        hw = [n for n in named if hardware(n, own)]
        if (
            hw
            and addr_entries
            and not any(lo <= n <= hi for _c, val in addr_entries for lo, hi, _w in val for n in hw)
        ):
            out.append(
                (
                    "kb_cite_wrong_entry",
                    path,
                    f"names {', '.join(f'${n:04X}' for n in hw)} but cites "
                    f"{', '.join(c for c, _v in addr_entries)}, which hold none of them",
                )
            )
        out += _addresses(kb, path, text, own)
    return out


def _addresses(
    kb: KB, path: str, text: str, own: list[tuple[int, int]]
) -> list[tuple[str, str, str]]:
    out: list[tuple[str, str, str]] = []
    for pat in PAIRS:
        for m in pat.finditer(text):
            sym, addr = (m.group(1), m.group(2)) if pat is PAIRS[0] else (m.group(2), m.group(1))
            a = int(addr, 16)
            try:
                where = kb.resolve_symbol(sym)
            except KBError:
                continue
            c64 = [(lo, hi) for s, lo, hi in where if s.startswith("c64")]
            if c64 and not any(lo <= a <= hi for lo, hi in c64):
                at = ", ".join(f"${lo:04X}" for lo, _hi in c64)
                out.append(
                    (
                        "kb_address_mismatch",
                        path,
                        f"pairs {sym} with ${a:04X}, but the KB has {sym} at {at}",
                    )
                )
    for a in addresses(text):
        if not hardware(a, own):
            continue
        try:
            hits = kb.lookup(f"{a:04X}", "c64")
        except KBError:
            hits = []
        if not hits:
            out.append(("kb_no_entry", path, f"${a:04X} has no KB record (rc64 kb addr ${a:04X})"))
    return out
