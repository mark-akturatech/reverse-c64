"""Triage of a moved answer: carry, question or re-ask.

A stored answer whose packet key moved (a tool change, a callee's new draft, a reworded overview)
is compared with what it was asked on: the old keyed packet text and the new one, section by
section, line by line. Each changed line is classed:

- `own`: the routine's own facts (its code, ABI, summary, ranges, inputs, outputs, calls), a
  caller's finding, a re-queue by hand, a group's own cell facts that are not context: the
  answer rests on them, so it is asked again (`reask`); an ABI or summary that changed only
  through its callees or branches is `cited` unless the header denies it (`triage_effects`);
- `callee`: a callee's draft whose meaning changed re-asks; one renamed, or only reworded, is
  wording; one renamed and reworded at once is `cited` (`triage_drafts`: a name is no meaning);
- `cited`: context (cells, sides, callers, data neighbours, entry states, runs, KB lines,
  research leads, pictures) about something the answer rests on (an id it cites, an address or
  tool name its text uses, the interrupt side when its text speaks of one): `question`;
- `wording`: wording only (a reworded overview line with the same claim words and ids, a
  callee's reworded header, terminology): carried;
- `context`: context about nothing the answer rests on: carried.

The decision is the strongest class: any `own` or `callee` re-asks, else any `cited` asks the
cheap question (one Opus-low call: does this change your answer?), else the answer is carried.
No model, nothing written."""

from __future__ import annotations

import difflib
import re
from dataclasses import dataclass, field
from typing import Any

from rc64.ai import agreement, triage_drafts, triage_effects, triage_library, triage_names

CARRY, QUESTION, REASK = "carry", "question", "reask"
ORDER = {"wording": 0, "context": 0, "cited": 1, "callee": 2, "own": 2}
LISTING = "listing and context"
# listing subsections (`;   --- <name>`) that are the routine's own; the others are context: what
# others do, what runs saw
OWN_SUBS = ("summary", "known algorithms")
# top-level sections: own facts, context, wording
OWN_SECTIONS = ("computed abi", "callers' findings", "asked again", "second naming at", "answer",
                "names wanted")  # fmt: skip
WORDING_SECTIONS = (
    "terminology",
    "rc64 routine packet",
    "rc64 variable packet",
    "rc64 data packet",
)
# data packets: program-wide context sections, cited when they name what the
# answer cites (a colour store), else context
DATA_CONTEXT = ("colour registers", "vic modes", "command table")
# (what `triage_drafts.judge` says of another routine's draft -> the class)
DRAFT = {"wording": "wording", "question": "cited", "changed": "callee"}
RID = re.compile(r"^(r:\$[0-9A-F]{4})")
INS = re.compile(r"^\s+([0-9A-F]{4})  ((?:[0-9A-F]{2} ?){1,3})\s+(\S+(?: [^\s\[/]+)?)")
ADDR = re.compile(r"\$([0-9A-Fa-f]{4})\b")
TOOLNAME = re.compile(r"\b(?:sub|lbl|dat|zp|ptr|u|irq|smc|txt|tbl|nmi)_[a-z0-9_]*?([0-9a-f]{4})\b")
HEXNAME = re.compile(r"\b[a-z][a-z0-9_]*_([0-9a-f]{4})(?:\+(\d+))?(?![0-9a-z_])")
OWNER = re.compile(r"^\s*in (?:r:\$[0-9A-F]{4}|no routine)\b")
SIDE_WORDS = re.compile(r"\b(?:irq|interrupts?|raster|nmi|main[ -]?line|main loop|handler)\b", re.I)


@dataclass
class Change:
    section: str
    cls: str
    why: str
    old: list[str] = field(default_factory=list)
    new: list[str] = field(default_factory=list)

    def text(self) -> str:
        out = [f"[{self.section}] {self.cls}: {self.why}"]
        out += [f"- {ln}" for ln in self.old] + [f"+ {ln}" for ln in self.new]
        return "\n".join(out)


@dataclass
class Triage:
    decision: str
    changes: list[Change]

    @property
    def reasons(self) -> list[str]:
        top = max((ORDER[c.cls] for c in self.changes), default=0)
        return list(dict.fromkeys(f"{c.section}: {c.why}" for c in self.changes
                                  if ORDER[c.cls] == top))  # fmt: skip

    def diff(self) -> str:
        """Every changed line with its section and class (what a carried record keeps and the
        question shows)."""
        return "\n".join(c.text() for c in self.changes)

    def settled(self, unchanged: set[str]) -> Triage:
        """The triage once the callees (or accessors) in `unchanged` keep the drafts they had:
        their changes dropped (an estimate's view of a round in which they are carried)."""
        keep = [c for c in self.changes if not (
            c.cls in ("callee", "wording") and (m := RID.match(c.why)) and m.group(1) in unchanged
        )]  # fmt: skip
        top = max((ORDER[c.cls] for c in keep), default=0)
        return Triage(REASK if top == 2 else QUESTION if top == 1 else CARRY, keep)

    def summary(self) -> dict[str, Any]:
        n: dict[str, int] = {}
        for c in self.changes:
            n[c.cls] = n.get(c.cls, 0) + 1
        return {"decision": self.decision, "classes": n, "reasons": self.reasons}


# ---- the packet in sections ----------------------------------------------------------------


def _name(head: str) -> str:
    h = head.lstrip("#").strip()
    h = re.split(r" \(|: |\[", h, maxsplit=1)[0]
    return h.strip().lower()


def sections(text: str) -> dict[str, list[str]]:
    """Section name -> lines. The listing is split into `listing/head`, `listing/code` (every
    instruction part joined: part breaks move with the count) and one entry per subsection."""
    out: dict[str, list[str]] = {}
    cur = "head"
    sub = None
    for ln in text.splitlines():
        if ln.startswith(("## ", "# ")):
            cur, sub = _name(ln), None
            if cur == LISTING:
                sub = "head"
            if ln.startswith(("## cell $", "## object $")):  # (a cell or data object: its
                # head line is a fact)
                cur = " ".join(ln[3:].split()[:2]).lower()
                out.setdefault(cur, []).append(ln[3:])
                continue
            out.setdefault(cur, [])
            continue
        if sub is not None:
            if ln.startswith(";   --- "):
                name = re.split(r"  |\(|,", ln[8:], maxsplit=1)[0].strip().lower()
                sub = "code" if name.startswith("part") else name
                if sub not in ("code",):
                    out.setdefault(f"listing/{sub}", []).append(ln)
                continue
            if sub != "code" and not ln.startswith(";") and ln.strip():
                sub = "code"  # (the first label or instruction after the summary)
            out.setdefault(f"listing/{sub}", []).append(ln)
            continue
        out.setdefault(cur, []).append(ln)
    return out


def changed(old: list[str], new: list[str],
            norm: Any = None) -> tuple[list[str], list[str]]:  # fmt: skip
    """The lines that differ (old, new); with `norm`, compared as `norm` gives them (the lines
    returned as they are)."""
    ka = [norm(x) for x in old] if norm else old
    kb = [norm(x) for x in new] if norm else new
    sm = difflib.SequenceMatcher(a=ka, b=kb, autojunk=False)
    a: list[str] = []
    b: list[str] = []
    for op, i1, i2, j1, j2 in sm.get_opcodes():
        if op != "equal":
            a += old[i1:i2]
            b += new[j1:j2]
    return a, b


# ---- what the answer rests on ----------------------------------------------------------------


@dataclass
class Basis:
    """What an answer rests on: the addresses its cites and text name, the research leads and KB
    entries it cites, whether it speaks of the interrupt side."""

    addrs: set[int]
    research: bool
    kb: set[str]
    side: bool
    pictures: bool
    overview: bool = False
    strings: list[str] = field(default_factory=list)

    @classmethod
    def of(cls, answer: Any) -> Basis:
        blob = _strings(answer)
        cites = [s for s in blob if re.fullmatch(r"[a-z_]+:\S+", s)]
        text = " ".join(blob)
        addrs = {int(m, 16) for m in ADDR.findall(text)}
        addrs |= {int(m, 16) for m in TOOLNAME.findall(text)}
        return cls(
            addrs=addrs,
            research=any(c.startswith("research:") for c in cites),
            kb={c[3:].lower() for c in cites if c.startswith("kb:")},
            side=bool(SIDE_WORDS.search(text)),
            pictures=any(c.startswith("run_picture:") for c in cites),
            overview="overview" in blob,
            strings=blob,
        )

    def touches(self, lines: list[str]) -> bool:
        for ln in lines:
            subj = _subject(ln)
            if subj is not None and subj in self.addrs:
                return True
        return False


def _strings(x: Any) -> list[str]:
    if isinstance(x, str):
        return [x]
    if isinstance(x, dict):
        return [s for v in x.values() for s in _strings(v)]
    if isinstance(x, list):
        return [s for v in x for s in _strings(v)]
    return []


def _subject(ln: str) -> int | None:
    """The address a context line is about: the first `$XXXX` (a cell, a site, a data item) or
    tool name in it."""
    m = INS.match(ln)
    if m:
        return int(m.group(1), 16)
    a = ADDR.search(ln)
    t = TOOLNAME.search(ln)
    if a and (t is None or a.start() < t.start()):
        return int(a.group(1), 16)
    return int(t.group(1), 16) if t else None


# ---- classes ---------------------------------------------------------------------------------


def _ins_core(ln: str) -> str | None:
    """An instruction line without its annotations (authority, run marks, comments)."""
    m = INS.match(ln)
    return f"{m.group(1)} {m.group(2).strip()}" if m else None


def _code(old: list[str], new: list[str], basis: Basis) -> list[Change]:
    a, b = changed(old, new)
    core_a = sorted(x for x in map(_ins_core, a) if x)
    core_b = sorted(x for x in map(_ins_core, b) if x)
    labels_a = sorted(x for x in a if not x.startswith((" ", ";")))
    labels_b = sorted(x for x in b if not x.startswith((" ", ";")))
    if core_a != core_b:
        return [Change("listing/code", "own", "the routine's instructions changed", a, b)]
    if not a and not b:
        return []
    cls = "cited" if basis.touches(a + b) else "context"
    why = "instruction annotations changed" + (" (labels too)" if labels_a != labels_b else "")
    return [Change("listing/code", cls, why, a, b)]


def _callees(old: list[str], new: list[str]) -> list[Change]:
    from rc64.ai.routine_write import meaning  # noqa: PLC0415

    ob, nb = triage_drafts.blocks(old), triage_drafts.blocks(new)
    out = []
    for rid in sorted(set(ob) | set(nb)):
        o, n = ob.get(rid), nb.get(rid)
        if o == n:
            continue
        if o is None or n is None:
            out.append(Change("callees", "own", f"{rid} is no longer, or newly, a callee"))
            continue
        if not o[0] and n[0]:
            # (named since: callees are asked first, so it is one of a cycle, or the pass was
            # run on a part; more is known now, nothing the answer was told has changed)
            out.append(Change("callees", "cited", f"{rid}: got its first draft ({n[0]})"))
            continue
        if not n[0]:
            out.append(Change("callees", "callee", f"{rid}: its draft {o[0]} went"))  # fmt: skip
            continue
        mo = meaning({"header": o[2], "purpose": o[1]})
        mn = meaning({"header": n[2], "purpose": n[1]})
        v = triage_drafts.judge(o[:2], n[:2], triage_drafts.contract(mo, mn))
        if v.how != triage_drafts.WORDING:
            more = {"differ": ", registers or exit differ", "more": ", more or fewer registers"}
            out.append(Change("callees", DRAFT[v.how], f"{rid}: {o[0]} -> {n[0]} ({v.level}"
                              f"{more.get(v.contract, '')})",
                              [o[0], *o[2].splitlines()], [n[0], *n[2].splitlines()]))  # fmt: skip
        elif o[0] != n[0] and (o[1:] == n[1:] or v.level != "same"):
            out.append(Change("callees", "wording", f"{rid}: renamed {o[0]} -> {n[0]}"))
        else:
            out.append(Change("callees", "wording", f"{rid} {n[0]}: its draft was reworded"))
    return out


def own_overview(lines: list[str]) -> dict[str, tuple[set[str], set[str], set[int]]]:
    """Subsystem name -> (name words, claim words, addresses) of a routine's own overview lines."""
    out = {}
    for ln in lines:
        m = re.match(r"^subsystem naming this routine: (.*?): (.*)$", ln)
        if m:
            name, claim = m.group(1), m.group(2)
            words = re.sub(r"\S*[_$:]\S*", " ", claim)  # (names and ids are not claim words)
            out[name] = (agreement.content_words(name), agreement.content_words(words),
                         {int(x, 16) for x in ADDR.findall(claim)})  # fmt: skip
    return out


def _overview(old: list[str], new: list[str]) -> list[Change]:
    """Own overview lines compared by their claims and the ids they name, not their text:
    the same subsystems with the same claim words carry."""
    a, b = changed(old, new)
    if not a and not b:
        return []
    oo, nn = own_overview(old), own_overview(new)
    if bool(oo) != bool(nn):
        return [Change("overview", "cited", "a subsystem now names this routine, or none does",
                       a, b)]  # fmt: skip
    left = dict(nn)
    for _name_o, (ow, oc, oa) in oo.items():
        hit = next((k for k, (nw, _nc, _na) in left.items()
                    if nw == ow or _dice(nw, ow) >= 0.5), None)  # fmt: skip
        if hit is None:
            return [Change("overview", "cited", "a subsystem naming this routine changed", a, b)]
        _nw, nc, na = left.pop(hit)
        if _dice(oc, nc) < 0.5 or (oa and na and oa != na):
            return [Change("overview", "cited", "the subsystem's claim changed", a, b)]
    if left:
        return [Change("overview", "cited", "another subsystem names this routine", a, b)]
    return [Change("overview", "wording", "the routine's overview lines were reworded", a, b)]


def _dice(x: set[str], y: set[str]) -> float:
    return 2 * len(x & y) / (len(x) + len(y)) if x and y else float(x == y)


NAMES = re.compile(r"\b[A-Za-z][A-Za-z0-9]*_[A-Za-z0-9_]*\b")
SURE = re.compile(r"\s*\[(?:inferred|derived|observed)\]")


def _head(old: list[str], new: list[str], basis: Basis) -> list[Change]:
    """The routine's head lines. Its callees' names there are drafts (the callee section judges
    them): lines that differ only in those, or in how sure rc64 is, are not its own facts."""
    a, b = changed(old, new, lambda x: SURE.sub("", NAMES.sub("#", x)))
    own_a = [x for x in a if "called from" not in x]
    own_b = [x for x in b if "called from" not in x]
    out = []
    if own_a or own_b:
        out.append(Change("listing/head", "own", "the routine's ranges, registers or calls "
                          "changed", own_a, own_b))  # fmt: skip
    rest_a = [x for x in a if "called from" in x]
    rest_b = [x for x in b if "called from" in x]
    if rest_a or rest_b:
        out.append(Change("listing/head", "context", "its callers changed", rest_a, rest_b))
    return out


def _context(name: str, old: list[str], new: list[str], basis: Basis) -> list[Change]:
    a, b = changed(old, new)
    if not a and not b:
        return []
    side = name in ("listing/context", "listing/callers") and any(
        re.search(r"\b(?:side|phase)\b|steady|irq|mainline", x) for x in a + b
    )
    if basis.touches(a + b):
        return [Change(name, "cited", "context about what the answer cites or names", a, b)]
    if side and basis.side:
        return [Change(name, "cited", "the routine's side or phase, which the answer speaks of",
                       a, b)]  # fmt: skip
    return [Change(name, "context", "context the answer does not rest on", a, b)]


def _formats_in(lines: list[str]) -> set[str]:
    """The KB topics a data packet's `kb entries` line marks as documenting a byte format."""
    return {m for ln in lines for m in re.findall(r"(kb:topic:[\w-]+) format #", ln)}


def _kb(name: str, old: list[str], new: list[str], basis: Basis) -> list[Change]:
    a, b = changed(old, new)
    if not a and not b:
        return []
    blob = " ".join(a + b).lower()
    fresh = _formats_in(b) - _formats_in(a)
    if fresh:  # (ai-data: the KB layer now documents a byte format for these objects)
        return [Change(name, "own", "the KB now documents a format of these bytes: "
                       + ", ".join(sorted(fresh)), a, b)]  # fmt: skip
    if any(k in blob for k in basis.kb) or basis.touches(a + b):
        return [Change(name, "cited", "a KB entry the answer cites changed", a, b)]
    return [Change(name, "context", "KB lines the answer does not cite", a, b)]


def _leads(old: list[str], new: list[str], basis: Basis) -> list[Change]:
    a, b = changed(old, new)
    if not a and not b:
        return []
    if basis.research:
        return [Change("research leads", "cited", "the leads changed and the answer cites one",
                       a, b)]  # fmt: skip
    ow = [agreement.content_words(re.sub(r"^\[research:\d+\] ", "", x)) for x in a]
    fresh = [x for x in b if x.startswith("[research:") and not any(
        _dice(agreement.content_words(re.sub(r"^\[research:\d+\] ", "", x)), w) >= 0.5
        for w in ow)]  # fmt: skip
    if fresh:
        return [Change("research leads", "cited", "a new lead meets this routine's words", a, b)]
    return [Change("research leads", "wording", "the leads were renumbered or reworded", a, b)]


NAMED = re.compile(r'(r:\$[0-9A-F]{4}) ([A-Za-z_][A-Za-z0-9_]*)(?: "((?:[^"\\]|\\.)*)")?')
COUNTS = re.compile(r"\s+readers \d+ writers \d+")


def _unnamed(lines: list[str]) -> tuple[list[str], dict[str, tuple[str, str]]]:
    """Lines with routine names and purposes taken out (`r:$XXXX` only), and the names."""
    names: dict[str, tuple[str, str]] = {}
    out = []
    for ln in lines:
        for m in NAMED.finditer(ln):
            was = names.get(m.group(1))
            if was is None or (m.group(3) and not was[1]):  # (a site line has no purpose)
                names[m.group(1)] = (m.group(2), m.group(3) or "")
        out.append(NAMED.sub(r"\1", ln))
    return out, names


def _place(m: re.Match[str]) -> str:
    return f"${int(m.group(1), 16) + int(m.group(2) or 0):04X}"


def _renamed_only(a: list[str], b: list[str]) -> str | None:
    """`names` when the changed lines are the same once every name with an address in it is
    taken down to its address (`dat_table_95f9` and `dat_word_table_95f8+1` are both `$95F9`):
    a tool name that followed a corrected kind, another object's new name in an operand;
    `owners` when the routines the sites sit in changed too; else None."""

    def norm(x: str) -> str:
        return " ".join(HEXNAME.sub(_place, x).split())

    na, nb = sorted(map(norm, a)), sorted(map(norm, b))
    if na == nb:
        return "names"
    if [x for x in na if not OWNER.match(x)] == [x for x in nb if not OWNER.match(x)]:
        return "owners"
    return None


def _cell(name: str, old: list[str], new: list[str], basis: Basis) -> list[Change]:
    """One cell of a variable group: its profile, webs, sites and its accessors' sets are the
    group's own facts; its accessors' names are compared like callees; the readers and writers
    counts and the KB lines are context."""
    uo, no = _unnamed(old)
    un, nn = _unnamed(new)
    at = triage_drafts.sites(old)
    out: list[Change] = []
    so = [COUNTS.sub("", x) for x in uo if not x.startswith("kb ")]
    sn = [COUNTS.sub("", x) for x in un if not x.startswith("kb ")]
    a, b = changed(so, sn)
    acc = [x for x in a + b if x.startswith(("readers:", "writers:"))]
    rest_a = [x for x in a if not x.startswith(("readers:", "writers:"))]
    rest_b = [x for x in b if not x.startswith(("readers:", "writers:"))]
    how = _renamed_only(rest_a, rest_b) if rest_a or rest_b else None
    if how is None and (rest_a or rest_b):
        kb = triage_names.same(rest_a, rest_b)
        if kb is not None:
            out.append(Change(name, *NAMES_ONLY[kb], rest_a, rest_b))
            rest_a, rest_b = [], []
    if how is not None:
        # (only names changed, or the routines the same sites sit in: a question when the answer
        # names one of those places or the sites moved between routines)
        hit = {int(h, 16) for x in rest_a + rest_b for h, _ in HEXNAME.findall(x)} & basis.addrs
        why = ("only names with addresses in them changed" if how == "names"
               else "the routines its sites sit in changed")  # fmt: skip
        cls = "cited" if hit or how == "owners" else "context"
        out.append(Change(name, cls, why, rest_a, rest_b))
    elif rest_a or rest_b:
        out.append(Change(name, "own", "the cell's profile, webs or sites changed", rest_a, rest_b))
    if acc:
        out.append(Change(name, "cited", "its readers or writers changed", acc, []))
    for rid in sorted(set(no) & set(nn)):
        o, n = no[rid], nn[rid]
        if o == n:
            continue
        v = triage_drafts.judge(o, n)
        cls = DRAFT[v.how]
        if cls == "cited" and not triage_drafts.rests_on(
                rid, (o[0], n[0]), at.get(rid, set()), basis.strings, basis.addrs):  # fmt: skip
            cls = "context"  # (an accessor among others: nothing the answer says is about it)
        said = ([o[1]], [n[1]]) if cls == "cited" else ([], [])  # (what the question shows)
        out.append(Change(name, cls, f"{rid}: {o[0]} -> {n[0]} ({v.level})", *said))
    if not out:
        out.append(Change(name, "context", "counts or KB lines changed", *changed(old, new)))
    return out


# a routine or cell name in a summary line (callees appear under their drafts, which the callee
# lines already judge); a `(from ...)` line says where a callee's unknown pointer came from
SUMMARY_NAME = re.compile(r"\b[a-z][a-z0-9]*_[a-z0-9_]+\b")


def _summary(name: str, old: list[str], new: list[str]) -> list[Change]:
    """The routine's summary, compared with every name taken out (a callee's draft coming or
    going is a callee change, judged there); a changed `(from ...)` provenance line under a
    callee's pointer write is context; any other change is the routine's own."""
    a, b = changed(old, new, norm=lambda x: SUMMARY_NAME.sub("_", x))
    if not a and not b:
        return [Change(name, "context", "only names in the summary changed", *changed(old, new))]
    prov = all(x.strip(" ;").startswith("(from ") for x in a + b)
    if prov:
        return [Change(name, "context", "where a callee's pointer came from changed", a, b)]
    return [Change(name, "own", "the routine's summary changed", a, b)]


# (what `triage_names.same` says -> the class and the reason)
NAMES_ONLY = {
    "names": ("context", "only the names of the same places changed"),
    "chips": ("cited", "places it was shown as memory are chip registers"),
}


def classify(name: str, old: list[str], new: list[str], basis: Basis) -> list[Change]:
    if old == new:
        return []
    if not name.startswith(("callees now", "cell ", "object ")):
        a, b = changed(old, new)
        how = triage_names.same(a, b) if len(a) == len(b) else None
        if how == "chips" and not basis.touches(a + b):
            return [Change(name, "context", NAMES_ONLY[how][1] + ", none the answer names", a, b)]
        if how is not None:
            return [Change(name, *NAMES_ONLY[how], a, b)]
    if name == "listing/code":
        return _code(old, new, basis)
    if name == "listing/head":
        return _head(old, new, basis)
    if name.startswith("listing/"):
        sub = name.split("/", 1)[1]
        if sub == "summary":
            return _summary(name, old, new)
        if sub == "chip registers others use":  # (who else does decides no claim on its own)
            return [Change(name, "context", "which routines share its chip registers changed",
                           *changed(old, new))]  # fmt: skip
        if sub == "data neighbours":
            uo, un = triage_names.beneath_io(old), triage_names.beneath_io(new)
            if not any(changed(uo, un)):
                return [Change(name, "context", "only the bytes beneath its chip registers",
                               *changed(old, new))]  # fmt: skip
            old, new = uo, un
        if sub in OWN_SUBS:
            a, b = changed(old, new)
            return [Change(name, "own", f"the routine's {sub} changed", a, b)]
        return _context(name, old, new, basis)
    if name.startswith("callees now"):
        return _callees(old, new)
    if name == "the overview on this routine":
        got = _overview(old, new)
        if basis.overview and got and got[0].cls == "wording":  # (the answer cites the overview)
            got[0].cls, got[0].why = "cited", "the overview lines it cites were reworded"
        return got
    if name in ("kb digest", "kb entries", "ids"):
        return _kb(name, old, new, basis) if name != "ids" else _context(name, old, new, basis)
    if name in ("research leads", "library leads"):
        return _leads(old, new, basis) if name[0] == "r" else triage_library.classify(old, new)
    a, b = changed(old, new)
    if name == "name against purpose":  # (`semantics/name_against.py`)
        return [Change(name, "cited", "a name contradicts the purpose you gave", a, b)]
    if name == "asked again" and not any(x.strip() for x in new):
        # (the earlier packet said why it was asked again; today's is a plain ask: nothing the
        # answer was asked for is new)
        return [Change(name, "context", "the note on an earlier re-ask is gone", a, b)]
    if name.startswith(OWN_SECTIONS):
        return [Change(name, "own", "what the answer was asked for changed", a, b)]
    if name.startswith(WORDING_SECTIONS):
        return [Change(name, "wording", "wording the answer does not rest on", a, b)]
    if name == "pictures":
        return [Change(name, "cited" if basis.pictures else "context", "the pictures changed",
                       a, b)]  # fmt: skip
    if name.startswith(("cell ", "object ")):
        return _cell(name, old, new, basis)
    if name.startswith(DATA_CONTEXT):
        return _context(name, old, new, basis)
    return [Change(name, "cited", "a section the triage does not know changed", a, b)]


def _effects(so: dict[str, list[str]], sn: dict[str, list[str]], changes: list[Change],
             answer: Any) -> list[Change]:  # fmt: skip
    """The ABI and summary changes as one when they came through callees (`triage_effects`)."""
    mine = [c for c in changes if c.cls == "own"]
    if not mine or any(c.section not in triage_effects.SECTIONS for c in mine):
        return changes
    v = triage_effects.judge(so, sn, str(answer.get("header") or ""))
    if v is None:
        return changes
    one = Change(triage_effects.SECTION, "cited" if v.question else "own", v.why, v.old, v.new)
    return [one, *(c for c in changes if c not in mine)]


def decide(old_text: str, new_text: str, answer: Any) -> Triage:
    """The triage of `answer` (asked on `old_text`) for the packet now keyed as `new_text` (both
    the keyed texts the answer keys cover)."""
    basis = Basis.of(answer)
    so, sn = sections(old_text), sections(new_text)
    triage_drafts.follow(so, sn)
    changes: list[Change] = []
    for name in list(dict.fromkeys([*so, *sn])):
        changes += classify(name, so.get(name, []), sn.get(name, []), basis)
    changes = _effects(so, sn, changes, answer)
    top = max((ORDER[c.cls] for c in changes), default=0)
    decision = REASK if top == 2 else QUESTION if top == 1 else CARRY
    return Triage(decision, changes)
