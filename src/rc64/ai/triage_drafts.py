"""When another routine's draft has changed, what that means for an answer that was shown it:
a name is no meaning.

A draft is judged by what it says the routine does (its purpose, with every name of the same
subject written the same way) and by the contract its header states (registers per section, an
abnormal exit), never by its label alone:

- `wording`: the purpose is word for word the same and the contract is the same, whatever the label
  went through (analyst to analyst to architect), or the label's words are the same and only the
  text was reworded;
- `question`: renamed and reworded at once, with at least half the purpose's words kept; renamed
  where the packet shows no purpose; or a header that only says more, or less, than the earlier
  one did about the registers it changes or how it exits: one cheap question settles whether the
  answer rests on it;
- `changed`: under another name, the purpose shares less than half its words or opens with another
  act (`Sets` now `Clears`), or the contract
  contradicts the earlier one (a register preserved then changed, other inputs required): the
  answer is asked again.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from rc64.ai import agreement
from rc64.semantics import shown

WORDING, QUESTION, CHANGED = "wording", "question", "changed"
CALLEES = "callees now"
SITE = re.compile(r"^\s*>?\s*([0-9A-F]{4})  (?:[0-9A-F]{2} )")
OWNER = re.compile(r"^\s*in (r:\$[0-9A-F]{4})\b")


@dataclass
class Verdict:
    how: str
    level: str
    contract: str  # `same`, `more` (one side says more), `differ`


def blocks(lines: list[str]) -> dict[str, tuple[str, str, str]]:
    """`r:$XXXX` -> (label, purpose, header) from a callees section."""
    rows: dict[str, tuple[str, list[str]]] = {}
    cur = None
    for ln in lines:
        m = re.match(r"^(\S+) (r:\$[0-9A-F]{4})(?: \(|:|$)", ln)
        if m:
            cur = m.group(2)
            rows[cur] = (m.group(1) if "no draft yet" not in ln else "", [])
        elif cur is not None and ln.startswith("    "):
            rows[cur][1].append(ln[4:])
    out = {}
    for rid, (lab, head) in rows.items():
        purpose: list[str] = []
        for h in head:
            if re.match(r"^(Requires|Preserves|Mutates|Sets|Notes):", h):
                break
            purpose.append(h)
        out[rid] = (lab, " ".join(purpose), "\n".join(head))
    return out


def follow(old: dict[str, list[str]], new: dict[str, list[str]]) -> None:
    """Write the callees' names of today in every other section of the earlier packet (in place):
    the callee section judges a new name once, and the listing, the calls and the neighbours
    that print it are no change of their own."""
    was = blocks(next((v for k, v in old.items() if k.startswith(CALLEES)), []))
    now = blocks(next((v for k, v in new.items() if k.startswith(CALLEES)), []))
    names = {b[0]: now[r][0] for r, b in was.items()
             if b[0] and r in now and now[r][0] and b[0] != now[r][0]}  # fmt: skip
    for name, lines in old.items():
        if names and not name.startswith(CALLEES):
            old[name] = shown.unretire("\n".join(lines), names).split("\n") if lines else lines


def contract(old: dict[str, Any], new: dict[str, Any]) -> str:
    """How two headers' contracts compare (`routine_write.meaning` of each)."""
    if all(old[k] == new[k] for k in old if k != "verb"):
        return "same"
    if old["Requires"] != new["Requires"]:
        return "differ"
    for a, b in ((old, new), (new, old)):
        if set(a["Preserves"]) & set(b["Mutates"]):
            return "differ"
    return "more"


def _words(text: str) -> list[str]:
    return [w.lower() for w in re.findall(r"[$#]?[A-Za-z0-9_]+", text)]


def _other_act(old: str, new: str) -> bool:
    """The purposes open with verbs known to be different acts (`Sets the state`, `Clears the
    state`): most of the words are the same and the meaning is not."""
    a, b = (agreement.stem((_words(x) or [""])[0]) for x in (old, new))
    known = set(agreement.CANON.values())
    return a != b and a in known and b in known


def judge(old: tuple[str, str], new: tuple[str, str], stated: str = "same") -> Verdict:
    """`old` and `new`: (label, purpose), names of the same subjects already written alike;
    `stated`: how the contracts compare."""
    lv = agreement.compare({"label": old[0], "purpose": old[1]},
                           {"label": new[0], "purpose": new[1]})  # fmt: skip
    level = str(lv["level"])
    said = bool(old[1]) and _words(old[1]) == _words(new[1])
    if stated == "differ":
        return Verdict(CHANGED, level, stated)
    if not old[1] and not new[1]:  # (the packet shows the name alone)
        return Verdict(WORDING if level == "same" else QUESTION, level, stated)
    if said or level == "same":
        return Verdict(WORDING if stated == "same" else QUESTION, level, stated)
    if lv["purpose_dice"] >= 0.5 and not _other_act(old[1], new[1]):
        return Verdict(QUESTION, level, stated)
    return Verdict(CHANGED, level, stated)


def sites(lines: list[str]) -> dict[str, set[int]]:
    """`r:$XXXX` -> the addresses a group's packet lists under it (the access and its
    neighbours): an answer that cites one of them rests on that routine."""
    out: dict[str, set[int]] = {}
    cur = None
    for ln in lines:
        if m := OWNER.match(ln):
            cur = out.setdefault(m.group(1), set())
        elif (m := SITE.match(ln)) and cur is not None:
            cur.add(int(m.group(1), 16))
    return out


def rests_on(rid: str, labels: tuple[str, str], at: set[int], strings: list[str],
             addrs: set[int]) -> bool:  # fmt: skip
    """The answer names the routine (its address or a label of it) or cites one of its sites."""
    if int(rid[3:], 16) in addrs or at & addrs:
        return True
    text = " ".join(strings)
    return any(x and re.search(rf"\b{re.escape(x)}\b", text) for x in labels)
