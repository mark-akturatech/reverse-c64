"""Stored prose as it is shown: names in headers,
purposes, comments, review items, drafts and docs are the names the program has now.

Prose is stored as it was written. A routine or cell renamed since (`sub_68b9` became
`reverse_flow_of_time`) keeps its old name in what earlier answers wrote, and a tool name the
analysis derives again differently (`dat_variable_bcca` -> `dat_table_bcca`) matches no label at
all. Every place that shows stored prose (the rendered source, routine, variable and data
packets, the brief, the docs) goes through `Names.text` or `view`, one map for all:

- a label's `tool_name` -> its current name;
- a draft name replaced since (the record's `name_history`: the architect's renames; its
  `ai.history`: what earlier answers called it, a routine's answer naming a cell the variable pass
  names later among them) -> its current name;
- a name a routine's answer gave a cell that kept or got another (`ai.cell_names`) -> that one;
- any other tool-shaped word (`sub_`, `lbl_`, `dat_`, `dat_<kind>_`, `u_`, `zp_`, `snd_` and the
  derived prefixes the facts use, each ending in the address it encodes) that is neither a
  current name nor a tool name: stale. It is mapped through its address to the label there, or
  to `<object label>+N` when the address lies inside a data object; otherwise it stays as
  written and `stale` reports it (the `stale_name` finding of `rc64 style` and the write
  checks), so it is never silently left. So is a word with a role prefix (`temp__x`) that no
  label, web or constant has.

Code operands come from the label records already; this is for prose only."""

from __future__ import annotations

import copy
import re
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Any

from rc64.semantics import tables

WORD = re.compile(r"\b[A-Za-z_][A-Za-z0-9_]*\b")
BASE_PREFIXES = frozenset({"sub", "lbl", "dat", "u", "zp", "snd", "irq"})
SHAPE = re.compile(r"^([a-z][a-z0-9]*(?:_[a-z][a-z0-9]*)*)_([0-9a-f]{4}|[0-9a-f]{2})$")
ROLE = re.compile(r"^[a-z]+__[a-z0-9]")  # a name with a role prefix (house style)
SKIP_KEYS = frozenset({"key", "answer_key", "digest", "label", "tool_name", "id", "object",
                       "cites", "evidence", "from", "status", "by", "kind", "source",
                       "cell_names"})  # fmt: skip


@dataclass
class Names:
    renames: dict[str, str] = field(default_factory=dict)  # tool name -> current name
    current: set[str] = field(default_factory=set)  # every name a label has now
    given: set[str] = field(default_factory=set)  # names the semantics hold (labels, webs)
    tools: set[str] = field(default_factory=set)  # every tool name
    at: dict[int, str] = field(default_factory=dict)  # address -> current label
    objects: list[tuple[int, int, str]] = field(default_factory=list)  # data objects, labelled
    prefixes: frozenset[str] = BASE_PREFIXES

    @staticmethod
    def of(facts: Any) -> Names:
        n = Names()
        pre = set(BASE_PREFIXES)
        for lab in facts.of("label"):
            d = lab.data
            name, old = str(d.get("name") or ""), str(d.get("tool_name") or "")
            if not name:
                continue
            n.current.add(name)
            tool = old or (name if d.get("tier") in ("auto", "derived") else "")
            m = SHAPE.match(tool)
            if m and "_to_" not in tool:  # (the prefixes the tools name things with)
                pre.add(m.group(1).split("_")[0])
            if old:
                n.tools.add(old)
                if old != name:
                    n.renames[old] = name
            a = d.get("addr")
            if isinstance(a, str) and a.startswith("$"):
                n.at.setdefault(int(a[1:], 16), name)
        # a draft name replaced since (`name_history`, architect D5; `ai.history`, run-hardening
        # 5a.3): prose written under the old name shows the new one, as a tool name does
        sem = getattr(facts, "semantics", None) or {}
        given = {str(rec["label"]) for rec in sem.values()
                 if isinstance(rec, dict) and rec.get("label")}  # fmt: skip
        for key, rec in sem.items():
            for w in (rec.get("web") or []) if isinstance(rec, dict) else []:
                if key[:2] in ("v:", "d:") and rec.get("label") and _whole(facts, key, w):
                    n.renames.setdefault(str(w.get("label") or ""), str(rec["label"]))
                else:
                    given.add(str(w.get("label") or ""))
        n.given = given | set(sem.get("_constants") or {})
        for key, rec in sem.items():
            if key.startswith("_") or not isinstance(rec, dict) or not rec.get("label"):
                continue
            ai = rec.get("ai")
            for h in [*(rec.get("name_history") or []),
                      *((ai.get("history") or []) if isinstance(ai, dict) else [])]:  # fmt: skip
                old = str(h.get("label") or "") if isinstance(h, dict) else ""
                if old and old != rec["label"] and old not in n.current | n.given:
                    n.renames.setdefault(old, str(rec["label"]))
        n._proposed(sem)
        if hasattr(facts, "memo"):
            n.renames |= tables.names(facts)  # (pieces of a joined table: places in it)
        for o in facts.of("object"):
            d = o.data
            if d.get("class") != "data":
                continue
            s, e = int(d["start"][1:], 16), int(d["end"][1:], 16)
            if s in n.at:
                n.objects.append((s, e, n.at[s]))
        n.objects.sort()
        n._absorbed(facts, sem)
        n.prefixes = frozenset(pre)
        return n

    def _absorbed(self, facts: Any, sem: dict[str, Any]) -> None:
        """A named object that is part of another by now: prose says the place in that one."""
        for r in facts.of("semantic_status"):
            key = str(r.data["key"])
            old = str((sem.get(key) or {}).get("label") or "")
            if r.data["status"] != "absorbed" or not old or old in self.current:
                continue
            a = int(key[3:7], 16)
            now = self.at.get(a) or next(
                (f"{name}+{a - s}" for s, e, name in self.objects if s < a < e), None)  # fmt: skip
            if now:
                self.renames.setdefault(old, now)

    def _proposed(self, sem: dict[str, Any]) -> None:
        """The names routine answers gave cells that have or got another one: their prose uses
        them (`ai.cell_names`). One given to two cells says neither."""
        to: dict[str, set[str]] = {}
        for rec in sem.values():
            ai = rec.get("ai") if isinstance(rec, dict) else None
            for key, said in ((ai.get("cell_names") or {}) if isinstance(ai, dict) else {}).items():
                now = str((sem.get(key) or {}).get("label") or "") or self.at.get(int(key[3:], 16))
                if now and said != now and said not in self.current | self.given:
                    to.setdefault(str(said), set()).add(now)
        for said, names in to.items():
            if len(names) == 1:
                self.renames.setdefault(said, names.pop())

    def _encoded(self, word: str) -> int | None:
        m = SHAPE.match(word)
        if m is None or "_to_" in word or m.group(1).split("_")[0] not in self.prefixes:
            return None
        return int(m.group(2), 16)

    def resolve(self, word: str) -> str | None:
        """The name to show for `word`, None when it stays (a current name, any other word, or
        a stale tool-shaped name with nothing at its address)."""
        if word in self.renames:
            return self.renames[word]
        if word in self.current or word in self.tools:
            return None
        a = self._encoded(word)
        if a is None:
            return None
        if a in self.at:
            return self.at[a]
        for s, e, name in self.objects:
            if s < a < e:
                return f"{name}+{a - s}"
        return None

    def text(self, s: str) -> str:
        def sub(m: re.Match[str]) -> str:
            return self.resolve(m.group(0)) or m.group(0)

        return WORD.sub(sub, s)

    def stale(self, s: str, roles: bool = False) -> list[str]:
        """Tool-shaped words in `s` that name nothing now and map to nothing; with `roles`, words
        with a role prefix that nothing is called too (not for an answer being written: it may
        name what it has just named)."""
        out = []
        for m in WORD.finditer(s):
            w = m.group(0)
            if w in self.current or w in self.given or w in self.tools or w in out:
                continue
            if f"{w}_lo" in self.current | self.given:
                continue  # (the stem of a 16-bit pair: both halves)
            shaped = self._encoded(w) is not None or (roles and ROLE.match(w) is not None)
            if shaped and self.resolve(w) is None:
                out.append(w)
        return out


def _whole(facts: Any, key: str, w: Any) -> bool:
    """A second name for every use of a cell: prose says the cell's own (`aliases.whole`)."""
    from rc64.render.aliases import whole  # noqa: PLC0415

    return isinstance(w, dict) and hasattr(facts, "ins") and whole(facts, int(key[3:7], 16), w)


def view(sem: dict[str, Any], names: Names) -> dict[str, Any]:
    """A copy of `sem` (or one record) with every stored prose string shown with today's names;
    ids, keys, labels and cites are left as they are."""

    def walk(v: Any, k: str | None) -> Any:
        if isinstance(v, str):
            return v if k in SKIP_KEYS else names.text(v)
        if isinstance(v, dict):
            if v.get("kind") == "CANDIDATES":
                return dict(v)  # (it offers a name: another name is another offer)
            return {kk: walk(vv, kk) for kk, vv in v.items()}
        if isinstance(v, list):
            return [walk(x, k) for x in v]
        return v

    return walk(copy.deepcopy(sem), None)  # type: ignore[no-any-return]


_CACHE: dict[int, tuple[Any, Names]] = {}


def names_of(facts: Any) -> Names:
    """`Names.of(facts)`, kept per facts object (packets for many groups share one)."""
    hit = _CACHE.get(id(facts))
    if hit is not None and hit[0] is facts:
        return hit[1]
    if len(_CACHE) > 64:
        _CACHE.clear()
    n = Names.of(facts)
    _CACHE[id(facts)] = (facts, n)
    return n


_SHOWN: dict[int, tuple[Any, dict[str, Any]]] = {}


def shown(facts: Any, sem: dict[str, Any] | None = None) -> dict[str, Any]:
    """The semantics (default the facts' own, computed once per facts object: do not change
    the result) as packets and docs show them."""
    if sem is not None:
        return view(sem, names_of(facts))
    hit = _SHOWN.get(id(facts))
    if hit is not None and hit[0] is facts:
        return hit[1]
    if len(_SHOWN) > 8:
        _SHOWN.clear()
    got = view(facts.semantics, names_of(facts))
    _SHOWN[id(facts)] = (facts, got)
    return got


# Packets: the answer key, the triage and the archive read a packet as its records were stored
# (a rename alone never moves a key: the names are wording); only the file the agent reads
# shows today's names, built again under `packet_names()`.
_PACKET_NAMES: ContextVar[bool] = ContextVar("packet_names", default=False)


@contextmanager
def packet_names() -> Iterator[None]:
    tok = _PACKET_NAMES.set(True)
    try:
        yield
    finally:
        _PACKET_NAMES.reset(tok)


def for_packet(facts: Any) -> dict[str, Any]:
    """The semantics a packet builder shows: today's names inside `packet_names()` (the file
    the agent reads), the stored text otherwise (the key)."""
    return shown(facts) if _PACKET_NAMES.get() else dict(facts.semantics)


def in_packet_file() -> bool:
    """Whether the text being built is the file the agent reads, not the one its key is made of."""
    return _PACKET_NAMES.get()


def view_for_packet(sem: dict[str, Any], facts: Any) -> dict[str, Any]:
    return view(sem, names_of(facts)) if _PACKET_NAMES.get() else sem


def packet_text(build: Any) -> str:
    """The packet file the agent reads: `build()` with today's names."""
    with packet_names():
        return str(build())


def standing(sem: dict[str, Any], edits: list[Any]) -> list[Any]:
    """Label edits that would take back a name the architect replaced (the record's
    `name_history`) keep today's name: an earlier answer written again (carried, replayed,
    re-asked on an unchanged meaning) does not undo a consistency rename (architect D5)."""
    out = []
    for e in edits:
        if e[0] == "label" and e[2]:
            rec = sem.get(e[1]) or {}
            now = rec.get("label")
            old = {h.get("label") for h in rec.get("name_history") or [] if isinstance(h, dict)}
            if now and e[2] != now and e[2] in old:
                e = (e[0], e[1], now, e[3])
        out.append(e)
    return out


def retired(sem: dict[str, Any]) -> dict[str, str]:
    """Name the architect replaced (a record's `name_history`) -> the record's name today."""
    out: dict[str, str] = {}
    for rec in sem.values():
        if not isinstance(rec, dict) or not rec.get("label"):
            continue
        for h in rec.get("name_history") or []:
            old = str(h.get("label") or "") if isinstance(h, dict) else ""
            if old and old != rec["label"]:
                out.setdefault(old, str(rec["label"]))
    return out


NAME_WORD = re.compile(r"\b[A-Za-z_][A-Za-z0-9_]*\b")


def unretire(text: str, names: dict[str, str]) -> str:
    """`text` with every retired name written as today's: what the triage compares, so the
    architect's consistency renames are no change to an answer (revision rule 4)."""
    if not names:
        return text
    return NAME_WORD.sub(lambda w: names.get(w.group(0), w.group(0)), text)


NAMED_ADDR = re.compile(r"\b[A-Za-z_][A-Za-z0-9_]* \((\$[0-9A-F]{4})\)")


def named_cells(text: str, names: dict[str, str]) -> str:
    """`unretire`, with `name ($XXXX)` taken down to `$XXXX`: digest lines print a cell's name
    in front of its address once it has one, which is a name given, not a change."""
    return NAMED_ADDR.sub(r"\1", unretire(text, names))


def as_today(answer: Any, sem: dict[str, Any]) -> Any:
    """`answer` with every name the architect retired written as today's: what a write checks,
    so a word banned since in a retired name is no fault of an answer carried over it (the
    write keeps today's name through `standing`)."""
    import json  # noqa: PLC0415

    names = retired(sem)
    return json.loads(unretire(json.dumps(answer), names)) if names else answer


def retired_in(ws_root: Any) -> dict[str, str]:
    """`retired` of the workspace's semantics.json (empty when there is none)."""
    import json  # noqa: PLC0415
    from pathlib import Path  # noqa: PLC0415

    p = Path(ws_root) / ".rc64" / "semantics.json"
    try:
        sem = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return retired(sem) if isinstance(sem, dict) else {}


def today_in(ws_root: Any) -> dict[str, str]:
    """`retired_in` with every tool name that has a name today (`Names.renames`) and every
    earlier draft name of a routine (its `ai.history`): what a program-level triage compares,
    where the digest lines name routines and objects by their labels of the day (a name given
    is wording, revision rule 4; what a re-asked routine does now is in its purpose line)."""
    from pathlib import Path  # noqa: PLC0415

    from rc64.facts import Facts  # noqa: PLC0415
    from rc64.store.workspace import Workspace, WorkspaceError  # noqa: PLC0415

    out = retired_in(ws_root)
    try:
        facts = Facts.load(Workspace(Path(ws_root)))
    except (WorkspaceError, OSError, ValueError):
        return out
    for old, new in names_of(facts).renames.items():
        out.setdefault(old, out.get(new, new))
    labels = {str(r["label"]) for r in facts.semantics.values()
              if isinstance(r, dict) and r.get("label")}  # fmt: skip
    for rec in facts.semantics.values():
        ai = rec.get("ai") if isinstance(rec, dict) else None
        if not rec or not isinstance(ai, dict) or not rec.get("label"):
            continue
        for h in ai.get("history") or []:
            old = str(h.get("label") or "") if isinstance(h, dict) else ""
            if old and old != rec["label"] and old not in labels:
                out.setdefault(old, str(rec["label"]))
    return out


def stands(rec: dict[str, Any], label: str) -> bool:
    """`label` is a name the architect took from `rec` (its write keeps today's name)."""
    return any(isinstance(h, dict) and h.get("label") == label and label != rec.get("label")
               for h in rec.get("name_history") or [])  # fmt: skip
