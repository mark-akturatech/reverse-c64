"""The KB's vocabulary of chip modes, features and techniques, read from the KB itself.

Nothing here lists chip words by hand. From the register sheet (`kbdata.registers`) and the
address records:

- `states`: a phrase that means one value of one flag field. Every flag label of two or more
  words ("bitmap mode", "raster IRQ on"), and every topic keyword of the register's linked topics
  that the record's `values` list uses only for bytes on which exactly one two-state flag field
  is constant ("hires" in $D016's values: MCM 0 in every byte its meanings name, the other
  fields vary).
- `toggles`: a field whose two labels differ only in a state word ("raster IRQ on"/"... off"),
  with its noun ("raster IRQ"), so "enable the raster IRQ" and "raster IRQ off" are claims.
- `irq_fields`: per register, the flag fields whose labels name an IRQ, and the mask
  registers (write mode `set_clear_mask`), for "enables interrupts" style claims.
- `techniques`: every topic's title (before any parenthesis) and id, as a phrase of two or
  more words, to its topic id.

The words of grammar are fixed English (`ON_WORDS`, `ENABLE`, ...), not chip vocabulary.
"""

from __future__ import annotations

import functools
import json
import re
from dataclasses import dataclass, field
from pathlib import Path

from rc64 import kbdata
from rc64.kb.store import KB

ON_WORDS = {"on", "in", "start", "visible", "enabled"}
OFF_WORDS = {"off", "out", "stop", "blanked", "disabled"}
ENABLE = re.compile(r"\b(enabl\w*|turn\w* on|switch\w* on|start\w*|unmask\w*|allow\w*)\b", re.I)
DISABLE = re.compile(
    r"\b(disabl\w*|turn\w* off|switch\w* off|stop\w*|block\w*|kill\w*|silenc\w*)\b", re.I
)
ABBREV = {"irq": "interrupt"}  # an abbreviation in labels and its spelled-out word
NEGATION = re.compile(r"\b(not|no|never|without|nor)\s+(\w+\s+){0,1}$", re.I)


@dataclass(frozen=True)
class State:
    reg: int
    field: str
    value: int
    phrase: str
    source: str  # label | values


@dataclass
class Vocab:
    states: list[State] = field(default_factory=list)
    toggles: list[tuple[int, str, str, int]] = field(default_factory=list)  # reg, field, noun, on
    irq_fields: dict[int, list[tuple[str, int]]] = field(default_factory=dict)  # reg: (f, on)
    masks: set[int] = field(default_factory=set)  # set_clear_mask registers
    techniques: dict[str, str] = field(default_factory=dict)  # phrase -> topic id


def phrase_re(p: str) -> re.Pattern[str]:
    words = [re.escape(w) for w in p.lower().split()]
    return re.compile(r"(?<![\w$])" + r"[\s-]+".join(words) + r"s?(?![\w])", re.I)


def _two_state(f: kbdata.Field) -> dict[int, str] | None:
    labs = {v: s for v, s in f.labels if s and s != "-"}
    return labs if f.kind == "flag" and len(labs) == 2 else None


def _keywords(kb: KB, topics: list[str]) -> set[str]:
    out: set[str] = set()
    for t in topics:
        row = kb.db.execute("SELECT doc FROM topic WHERE id=?", (t,)).fetchone()
        if row:
            out |= {str(k).lower() for k in json.loads(row[0]).get("keywords") or []}
    return {k for k in out if re.fullmatch(r"[a-z][a-z -]+", k)}


def _value_states(kb: KB, r: kbdata.Register, rec: dict[str, object]) -> list[State]:
    entries = []
    for v in rec.get("values") or []:  # type: ignore[attr-defined]
        if isinstance(v, dict) and v.get("bytes"):
            bs = [int(str(b).lstrip("$"), 16) for b in v["bytes"]]
            entries.append((str(v.get("meaning", "")), bs))
    flags = [f for f in r.write if _two_state(f)]
    every = [b for _m, bs in entries for b in bs]
    out = []
    own = {str(k).lower() for k in rec.get("keywords") or []}  # type: ignore[attr-defined]
    cands = _keywords(kb, list(rec.get("topics") or [])) | {  # type: ignore[call-overload]
        k for k in own if re.fullmatch(r"[a-z][a-z -]+", k)
    }
    for kw in sorted(cands):
        rx = phrase_re(kw)
        hits = [bs for m, bs in entries if rx.search(m)]
        if len(hits) < 2:  # one value entry fixes every field: nothing singles one out
            continue
        bytes_ = [b for bs in hits for b in bs]
        const = [
            (f, f.value(bytes_[0]))
            for f in flags
            if len({f.value(b) for b in bytes_}) == 1
            and any(f.value(b) != f.value(bytes_[0]) for b in every)
        ]
        if len(const) == 1:
            f, v = const[0]
            others = " ".join(lab for g in r.write if g is not f for _v, lab in g.labels).lower()
            if rx.search(others):  # the word names another field of the register
                continue
            out.append(State(r.addr, f.name, v, kw, "values"))
    # a field is named by values only through a pair of words for its two states ("hires" /
    # "multicolor"); a lone word consistent with one state is an accident of the examples
    # and one of the pair is the field's own word: in its labels or its `bits` meaning
    pairs = {(s.field, s.value) for s in out}
    own_text = {
        str(b.get("name")): str(b.get("meaning", "")).lower()
        for b in rec.get("bits") or []  # type: ignore[attr-defined]
        if isinstance(b, dict)
    }
    for f in r.write:
        own_text[f.name] = own_text.get(f.name, "") + " " + " ".join(s for _v, s in f.labels)
    named = {s.field for s in out if phrase_re(s.phrase).search(own_text.get(s.field, ""))}
    return [s for s in out if (s.field, 1 - s.value) in pairs and s.field in named]


@functools.lru_cache(maxsize=4)
def _build(root: Path) -> Vocab:
    kb = KB(root)
    voc = Vocab()
    for a, r in sorted(kbdata.registers().items()):
        row = kb.db.execute("SELECT doc FROM rec WHERE space='c64' AND lo=?", (a,)).fetchone()
        rec = json.loads(row[0]) if row else {}
        if r.write_mode == "set_clear_mask":
            voc.masks.add(a)
        for f in r.write:
            labs = _two_state(f)
            if not labs:
                continue
            labs = {v: lab.split(" (")[0].strip() for v, lab in labs.items()}
            for v, lab in labs.items():
                if len(lab.split()) >= 2:
                    voc.states.append(State(a, f.name, v, lab.lower(), "label"))
                if "irq" in lab.lower().split() and lab.split()[-1].lower() in ON_WORDS:
                    voc.irq_fields.setdefault(a, []).append((f.name, v))
            w = {v: lab.lower().split() for v, lab in labs.items()}
            (v0, a0), (v1, a1) = sorted(w.items())
            if len(a0) >= 2 and a0[:-1] == a1[:-1] and {a0[-1], a1[-1]} <= ON_WORDS | OFF_WORDS:
                on = v0 if a0[-1] in ON_WORDS else v1
                voc.toggles.append((a, f.name, " ".join(a0[:-1]), on))
        voc.states += _value_states(kb, r, rec)
    # a topic phrase that is also a chip's own word (a field's noun, a label, an address
    # record's name) is hardware vocabulary, not the name of a technique
    hardware = {n for _a, _f, n, _o in voc.toggles} | {s.phrase for s in voc.states}
    for (doc,) in kb.db.execute("SELECT doc FROM rec WHERE space='c64'"):
        d = json.loads(doc)
        hardware |= {str(d.get(k) or "").split(" (")[0].lower() for k in ("name", "symbol")}
    for short, word in ABBREV.items():
        hardware |= {h.replace(short, word) for h in hardware if short in h.split()}
        hardware |= {h + "s" for h in hardware if word in h.split()}
    # and so is a phrase made only of the words the address records' names use ("CIA timers")
    chip_words = set()
    for (doc,) in kb.db.execute("SELECT doc FROM rec WHERE space='c64'"):
        chip_words |= set(re.findall(r"[a-z0-9]+", str(json.loads(doc).get("name") or "").lower()))

    def chip_only(p: str) -> bool:
        return all(
            w in chip_words or w.rstrip("s") in chip_words for w in re.findall(r"[a-z0-9]+", p)
        )

    for tid, doc in kb.db.execute("SELECT id, doc FROM topic"):
        d = json.loads(doc)
        title = str(d.get("title") or "").split(" (")[0].strip().lower()
        for p in (title, tid.replace("-", " ")):
            ok = len(p.split()) >= 2 and re.fullmatch(r"[a-z0-9][a-z0-9 /-]+", p)
            hw = p in hardware or chip_only(p) or any(p in h for h in hardware if " " in h)
            if ok and not hw:
                voc.techniques.setdefault(p, tid)
    voc.states.sort(key=lambda s: -len(s.phrase))
    return voc


def vocab() -> Vocab | None:
    from rc64.style.terms import _kb_dir  # noqa: PLC0415

    root = _kb_dir()
    return _build(root) if root is not None else None
