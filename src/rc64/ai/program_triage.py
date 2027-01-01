"""Triage of a moved program-level answer: the overview, the brief and the pokes
(the program-level side of `ai/triage.py`).

A static fix moves the whole-program packets (a VIC layout, a data kind, a resolved unknown)
far more often than it changes what the program is. The earlier answer is compared with the
packet it was asked on, section by section (`triage.sections`):

- `own`: the program's own evidence for what the answer says it is: the overview's strings and
  pictures (its identification rests on them), the brief's overview, research and terminology,
  the pokes' game variables and candidate cells. Any change re-asks;
- `cited`: a changed line that names an id the answer cites (a digest section it cites counts
  whole): the cheap question to the `change-judge`;
- `context`: any other line: carried.

An answer that fails today's checks only because a cite no longer resolves (an unknown the fix
resolved, a fact id that moved) is repaired, not re-asked: the dead cite goes, and an open
question or finding left with nothing to cite goes with it (the fix answered it). The repaired
answer must pass every check, else it is re-asked.

Identification is sticky (`sticky`): an overview asked again keeps the earlier identification
when it was stronger and the strings and pictures did not change: answers that flip between
runs are variance, not new information. Nothing here calls a model or writes anything.
"""

from __future__ import annotations

import copy
import re
from collections.abc import Callable
from typing import Any

from rc64.ai import triage, triage_names
from rc64.ai.overview import Finding

# per task: the sections the answer's own evidence is in (prefixes of `triage.sections` names)
OWN: dict[str, tuple[str, ...]] = {
    "overview": ("strings", "pictures"),
    "brief": (),
    "pokes": ("game variables", "candidate cells", "web pokes", "input scripts"),
    # the architect: a routine, state machine or dispatch table that came, went or changed
    "architect": ("routines", "state machines", "dispatch tables"),
    # a doc: a finding of its kinds that came, went or changed; the other docs'
    # claims for the readme; a fix round's refuted tests (a new round, never carried)
    **{f"doc-{d}": ("findings", "fix round") for d in ("workings", "bugs")},
    "doc-interesting": ("findings", "habits", "fix round"),
    "doc-readme": ("written", "open on the pages", "fix round"),
    # a routine's bugs: its signals, code and earlier bug findings
    "bugs": ("signals", "listing", "earlier findings", "fix round"),
}
REWRITE = ("settle",)  # (the final rewrite: a subject that has to be settled came or changed)


def own_of(task: str) -> tuple[str, ...]:
    return REWRITE if task.startswith("rewrite-") else OWN.get(task, ("\0",))


# per task: the sections the answer is drawn from as a whole: any change asks the question
DRAWN: dict[str, tuple[str, ...]] = {"brief": ("overview", "research", "terminology")}
CITE = re.compile(r"^[a-z_.]+:\S+$")
DEAD = re.compile(r"'([^']+)' is not (?:a fact id|an? )")
DROPPABLE = ("open_questions", "findings")
RANK = {"unidentified": 0, "guess": 1, "identified": 2}


def cites(answer: Any) -> set[str]:
    return {s for s in triage._strings(answer) if CITE.match(s)}


def _cited(line: str, ids: set[str]) -> bool:
    return any(i in line for i in ids if len(i) > 4)


STRING = re.compile(r'^\s+"(.*)" \S+(?: \(other\))?\s+\[([^\]]*)\]')
PICTURE = re.compile(r"^\s+(run_picture:\S+) .* sha256 ([0-9a-f]+)")


def _texts(lines: list[str]) -> dict[str, str]:
    """text_value id -> its text."""
    out = {}
    for ln in lines:
        m = STRING.match(ln)
        if m:
            for i in m.group(2).split(", "):
                out[i.strip()] = m.group(1)
    return out


def _shots(lines: list[str]) -> dict[str, str]:
    """run_picture id -> the picture's hash."""
    return {m.group(1): m.group(2) for ln in lines if (m := PICTURE.match(ln))}


def _evidence(name: str, old: list[str], new: list[str], a: list[str], b: list[str],
              ids: set[str]) -> triage.Change:  # fmt: skip
    """The overview's strings or pictures: `own` when a string the answer cites reads otherwise
    or a picture is another picture (the screens changed), else `cited` or `context` (strings
    that came or went or other ids for the same text: no new evidence of what it is)."""
    if name.startswith("pictures"):
        so, sn = _shots(old), _shots(new)
        if any(so.get(k) != v for k, v in sn.items() if k in so) or set(so) - set(sn):
            return triage.Change(name, "own", "the program's screens changed", a, b)
    else:
        to, tn = _texts(old), _texts(new)
        if any(to.get(i) != tn.get(i) and (to.get(i) or "") not in tn.values()
               for i in ids if i.startswith("text_value:")):  # fmt: skip
            return triage.Change(name, "own", "a string the answer cites changed", a, b)
    cls = "cited" if any(_cited(x, ids) for x in a + b) else "context"
    return triage.Change(name, cls, f"the {name.split(':')[0]} lines changed, not the evidence",
                         a, b)  # fmt: skip


def _renamed(a: list[str], b: list[str]) -> bool:
    """The changed lines are the same once routine drafts and names with an address in them are
    taken out."""
    ua, ub = triage._unnamed(a)[0], triage._unnamed(b)[0]
    return triage._renamed_only(ua, ub) == "names"


ITEM = re.compile(r"^\[([^\]]+)\] ")
NAMED_LINE = re.compile(r"^((?:r|v|d|l):\$[0-9A-F]{4}) ([A-Za-z_][A-Za-z0-9_+]*)")


WORDS = "## words in question"
WORD_LINE = re.compile(r"^(\w+ '[^']+'): \d+ use\(s\): (.+)$")


def own_renames(old_text: str, answer: Any, new_text: str | None = None) -> tuple[str, str]:
    """The architect's earlier packet and today's as its own answer left them (architect D8):
    the names it gave in place of the names it replaced, in both (its renames moved its own
    packet, and stored prose keeps the names it was written with, which is no change); the
    architect-queue items it resolved taken out; and the words in question it settled (gone
    today) taken out of the earlier one. Today's uses of a word the answer itself bans, and
    uses the earlier packet already listed, are taken out of today's: its own doing, no news."""
    new_text = old_text if new_text is None else new_text
    if not isinstance(answer, dict):
        return old_text, new_text
    lines = old_text.split("\n")
    olds = {}
    want = {r["subject"]: r["label"] for r in answer.get("renames") or []
            if isinstance(r, dict) and r.get("subject") and r.get("label")}  # fmt: skip
    want.update({str(r["item"]).split("|", 1)[0]: r["label"] for r in answer.get("resolve") or []
                 if isinstance(r, dict) and r.get("item") and r.get("label")})  # fmt: skip
    for ln in [*lines, *new_text.split("\n")]:  # (today's packet may not show them yet)
        m = NAMED_LINE.match(ln)
        if m and m.group(1) in want and m.group(2) != want[m.group(1)]:
            olds[m.group(2)] = want[m.group(1)]
    done = {r.get("item") for r in answer.get("resolve") or [] if isinstance(r, dict)}
    words_now = set(_section(new_text, WORDS))
    used = {m.group(1): set(m.group(2).split(", ")) for m in
            map(WORD_LINE.match, _section(old_text, WORDS)) if m}  # fmt: skip
    bans = {str(w).lower() for t in answer.get("terms") or [] if isinstance(t, dict)
            for w in t.get("not") or []}  # fmt: skip
    own = {ln for ln in words_now if (m := WORD_LINE.match(ln)) and (
        ln.startswith("banned") and m.group(1).split("'")[1].removesuffix("s") in
        {b.removesuffix("s") for b in bans}
        or set(m.group(2).split(", ")) <= used.get(m.group(1), set()))}  # fmt: skip
    own -= set(_section(old_text, WORDS))

    def norm(text: str, earlier: bool) -> str:
        out, words = [], False
        for ln in text.split("\n"):
            if ln.startswith("## "):
                words = ln.startswith(WORDS)
                if words:
                    ln = WORDS
            elif words and ln.strip() and (ln not in words_now if earlier else ln in own):
                continue
            m = ITEM.match(ln)
            if earlier and m and m.group(1) in done:
                continue
            if olds:
                ln = re.sub(r"\b[A-Za-z_][A-Za-z0-9_]*\b",
                            lambda w: olds.get(w.group(0), w.group(0)), ln)  # fmt: skip
            out.append(ln)
        if earlier and any(ln.startswith("## architect queue") for ln in out):
            i = next(i for i, ln in enumerate(out) if ln.startswith("## architect queue"))
            if i + 1 == len(out) or not out[i + 1].strip():
                out.insert(i + 1, "none")
        return "\n".join(out)

    return norm(old_text, True), norm(new_text, False)


def _section(text: str, head: str) -> list[str]:
    out: list[str] = []
    on = False
    for ln in text.split("\n"):
        if ln.startswith("## "):
            on = ln.startswith(head)
        elif on and ln.strip():
            out.append(ln)
    return out


SPARE = re.compile(r"\s*// (?:purpose not known|(?:a|\d+) spare |\d+ bytes whose)[^/]*$")


# a source line after its address: an instruction with a value in it, or a line of bytes
VALUE = re.compile(r"^(\S+\s+(?:[a-z]{3} #|\.(?:byte|word|fill|lohifill|fillword) )).*?(\s*//.*)?$")
FRAME = re.compile(r"^\s*//-{20,}$")


def _bytes_only(line: str) -> str:
    """A packet's source line without how a value in it is spelled: the program's bytes at an
    address never change, so `#$05` that is `#MSG_START` today is no other line."""
    if FRAME.match(line):
        return ""
    m = VALUE.match(line)
    return f"{m[1]}{(m[2] or '').strip()}" if m else line


def _settled_by(sections: dict[str, list[str]], answer: Any) -> dict[str, list[str]]:
    """A rewrite packet's sections without what an answer to it does not rest on: reasons under
    `## settle` that it has met (a name for a tool's name, new text for tool words), and rc64's
    own note on bytes nobody explained."""
    met: dict[str, set[str]] = {}
    for e in answer.get("edits") or []:
        met.setdefault(e["subject"], set()).add(
            "- tool_name:" if e.get("field") == "label" else "- wording:")  # fmt: skip
    out = {}
    for name, body in sections.items():
        rows = [_bytes_only(SPARE.sub("", ln)) for ln in body]
        if name.startswith("settle"):
            name, rows = "settle", _unmet(rows, met)
        out[name] = [ln for ln in rows if ln]
    return out


def _unmet(rows: list[str], met: dict[str, set[str]]) -> list[str]:
    kept: list[str] = []
    block: list[str] = []
    for ln in [*rows, "### "]:
        if not ln.startswith("### "):
            block.append(ln)
            continue
        key = block[0][4:].split(" ")[0] if block and block[0].startswith("### ") else ""
        done = met.get(key, set())
        left = [x for x in block if not any(x.startswith(d) for d in done)]
        if not key or len(left) == len(block) or any(x.startswith("- ") for x in left):
            kept += left
        block = [ln]
    return kept


def decide(task: str, old_text: str, new_text: str, answer: Any) -> triage.Triage:
    if task == "architect":
        old_text, new_text = own_renames(old_text, answer, new_text)
    ids = cites(answer)
    if task.startswith("rewrite-"):  # (its source lines carry the address alone)
        ids |= {i.removeprefix("ins:") + " " for i in ids if i.startswith("ins:")}
    digests = {i.split(":", 1)[1].lower() for i in ids if i.startswith("digest:")}
    so, sn = triage.sections(old_text), triage.sections(new_text)
    if task.startswith("rewrite-"):
        so, sn = (_settled_by(s, answer) for s in (so, sn))
    changes: list[triage.Change] = []
    for name in list(dict.fromkeys([*so, *sn])):
        old, new = so.get(name, []), sn.get(name, [])
        if old == new or (name.startswith("fix round") and old):
            continue  # (the answer it asked for is the one being judged: only a new one asks)
        a, b = triage.changed(old, new)
        if sorted(old) == sorted(new):
            changes.append(triage.Change(name, "context", "the same lines in another order", a, b))
            continue
        if name.startswith("fix round") and not new:
            changes.append(triage.Change(name, "context", "the round the answer settled", a, b))
            continue
        if task == "overview" and name.startswith(("strings", "pictures")):
            changes.append(_evidence(name, old, new, a, b, ids))
            continue
        if name.startswith(DRAWN.get(task, ("\0",))):
            changes.append(triage.Change(name, "cited", "what the answer is drawn from", a, b))
            continue
        if len(a) == len(b) and triage_names.same(a, b) == "names":
            changes.append(triage.Change(name, *triage.NAMES_ONLY["names"], a, b))
            continue
        if name.startswith(own_of(task)) and _renamed(a, b):
            # (only routine drafts or names with addresses in them changed: the code is the
            # same; the change-judge says whether the new names touch the answer)
            changes.append(triage.Change(name, "cited", "only names in its evidence changed", a, b))
        elif (task == "architect" and name.startswith(OWN["architect"])
              and all(x[:1].isspace() for x in a + b)):  # fmt: skip
            # (only drafts' purposes reworded under the same names: the change-judge says
            # whether a module, machine or term rests on the old words)
            changes.append(triage.Change(name, "cited", "routine purposes reworded", a, b))
        elif name.startswith(own_of(task)):
            changes.append(triage.Change(name, "own", "the program's own evidence changed", a, b))
        elif name.split(" ", 1)[0] in digests or any(_cited(x, ids) for x in a + b):
            changes.append(triage.Change(name, "cited", "lines about what the answer cites", a, b))
        else:
            changes.append(triage.Change(name, "context", "context the answer does not cite", a, b))
    top = max((triage.ORDER[c.cls] for c in changes), default=0)
    return triage.Triage(
        triage.REASK if top == 2 else triage.QUESTION if top == 1 else triage.CARRY, changes
    )


def _drop(x: Any, dead: set[str], key: str = "") -> tuple[Any, list[str]]:
    """`x` without the dead cites; an open question or finding left citing nothing dropped."""
    notes: list[str] = []
    if isinstance(x, dict):
        out = {}
        for k, v in x.items():
            if k == "cites" and isinstance(v, list):
                kept = [c for c in v if c not in dead]
                notes += [f"cite {c} dropped (no longer a fact)" for c in v if c in dead]
                out[k] = kept
            else:
                out[k], n = _drop(v, dead, k)
                notes += n
        return out, notes
    if isinstance(x, list):
        items = []
        for i, v in enumerate(x):
            got, n = _drop(v, dead, key)
            notes += n
            if (key in DROPPABLE and isinstance(v, dict) and v.get("cites")
                    and isinstance(got, dict) and not got.get("cites")):  # fmt: skip
                notes.append(f"{key}[{i}] dropped: what it asked about is settled")
                continue
            items.append(got)
        return items, notes
    return x, notes


def repair(
    answer: Any, check: Callable[[Any], list[Finding]]
) -> tuple[Any, list[str], list[Finding]]:
    """(the answer with its dead cites dropped, what was dropped, today's findings on it). With
    no finding at first the answer comes back as it is."""
    found = check(answer)
    if not found:
        return answer, [], []
    if not all(DEAD.search(f.text()) for f in found):
        return answer, [], found  # (a finding that is not a dead cite: no repair)
    dead = {m.group(1) for f in found if (m := DEAD.search(f.text()))}
    fixed, notes = _drop(copy.deepcopy(answer), dead)
    return fixed, notes, check(fixed)


PART = re.compile(r"^(?:[a-z_]+\.)*(open_questions|findings)\[(\d+)\]$")


def _lists(x: Any, name: str) -> list[list[Any]]:
    """Every list called `name` in the answer."""
    out: list[list[Any]] = []
    if isinstance(x, dict):
        for k, v in x.items():
            if k == name and isinstance(v, list):
                out.append(v)
            else:
                out += _lists(v, name)
    elif isinstance(x, list):
        for v in x:
            out += _lists(v, name)
    return out


def settle(answer: Any, parts: list[str]) -> tuple[Any, list[str]] | None:
    """The answer without the open questions and findings the change-judge named as changed
    (the change settled them: they go, the rest carries); None when a part is anything else or
    cannot be found (then the answer is asked again)."""
    out = copy.deepcopy(answer)
    drop: dict[str, set[int]] = {}
    for part in parts:
        m = PART.match(part.strip())
        if m is None:
            return None
        drop.setdefault(m.group(1), set()).add(int(m.group(2)))
    notes = []
    for name, idx in drop.items():
        lists = _lists(out, name)
        if len(lists) != 1 or max(idx) >= len(lists[0]):
            return None
        for i in sorted(idx, reverse=True):
            notes.append(f"{name}[{i}] dropped: the change-judge found the change settles it")
            del lists[0][i]
    return out, notes


def sticky(prev: Any, new: Any, old_text: str | None, new_text: str) -> tuple[Any, str | None]:
    """The new overview with the earlier identification kept when that was stronger and the
    program's strings and pictures are what they were; (answer, why) or (new, None)."""
    if old_text is None or not isinstance(prev, dict) or not isinstance(new, dict):
        return new, None
    pi, ni = prev.get("identification") or {}, new.get("identification") or {}
    if RANK.get(str(ni.get("status")), 0) >= RANK.get(str(pi.get("status")), 0):
        return new, None
    so, sn = triage.sections(old_text), triage.sections(new_text)

    def seen(lines: list[str] | None) -> list[str]:
        # (a picture is its hash; the routines that ran before it are listed under the names
        # of the day, which is no change to what the program shows)
        return [ln.split("  ran since the last:", 1)[0] for ln in lines or []]

    if any(seen(so.get(k)) != seen(sn.get(k)) for k in set(so) | set(sn)
           if k.startswith(OWN["overview"])):  # fmt: skip
        return new, None
    out = copy.deepcopy(new)
    out["identification"] = copy.deepcopy(pi)
    return out, (
        f"identification kept from the earlier answer ({pi.get('status')} {pi.get('title')!r}"
        f" over {ni.get('status')}): the strings and pictures did not change"
    )
