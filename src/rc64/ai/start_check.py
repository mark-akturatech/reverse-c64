"""The free checks on an answer to the program-start question."""

from __future__ import annotations

from typing import Any

from rc64.ai.overview import Finding
from rc64.start import path as pathmod
from rc64.start.search import Search, SearchError

DO = ("press", "wait", "start", "none")
WHAT = ("decruncher", "intro", "trainer", "page", "loader", "program", "other")
FIELDS: dict[str, tuple[set[str], set[str]]] = {  # per `do`: (required, optional)
    "press": ({"do", "keys", "asks", "why", "cites"}, {"opposite"}),
    "wait": ({"do", "why", "cites"}, {"frames"}),
    "start": ({"do", "start", "stages", "evidence", "why", "cites"}, set()),
    "none": ({"do", "why", "cites"}, set()),
}
MAX_WAIT = 5000


def _text(v: Any) -> bool:
    return isinstance(v, str) and bool(v.strip())


def check(a: Any, s: Search) -> list[Finding]:
    out: list[Finding] = []

    def bad(kind: str, where: str, why: str) -> None:
        out.append(Finding(kind, where, why))

    if not isinstance(a, dict) or a.get("do") not in DO:
        bad("schema", "do", f"the answer is an object whose `do` is one of {', '.join(DO)}")
        return out
    need, may = FIELDS[a["do"]]
    for k in sorted(need - set(a)):
        bad("schema", k, "missing")
    for k in sorted(set(a) - need - may):
        bad("schema", k, "unknown field")
    for k in ("why", "asks", "start"):
        if k in a and not _text(a[k]):
            bad("schema", k, "a non-empty text")
    if out:
        return out
    path = s.path()
    ids = {x["id"]: x for x in [*path["handovers"], *path["rests"]]}
    _cites(a["cites"], ids, "cites", bad)
    if a["do"] == "press":
        _press(a, s, bad)
    elif a["do"] == "wait":
        n = a.get("frames", 1)
        if not isinstance(n, int) or isinstance(n, bool) or not 1 <= n <= MAX_WAIT:
            bad("schema", "frames", f"a whole number from 1 to {MAX_WAIT}")
    elif a["do"] == "start":
        _start(a, s, path, ids, bad)
    return out


def _cites(v: Any, ids: dict[str, Any], where: str, bad: Any) -> None:
    if not isinstance(v, list) or not v or not all(isinstance(x, str) for x in v):
        bad("schema", where, "a non-empty list of ids of the path (h1, s1, ...)")
        return
    for x in v:
        if x not in ids:
            bad("citation", where, f"the path has no {x}")


def _press(a: dict[str, Any], s: Search, bad: Any) -> None:
    for f in ("keys", "opposite"):
        if a.get(f) is None:
            continue
        if not isinstance(a[f], list) or not a[f]:
            bad("schema", f, "a non-empty list of inputs, pressed in turn")
            continue
        for why in pathmod.check_answers(a[f]):
            bad("input", f, why)
    wants = set(s.route.rests[-1]["wants"])
    said = {str(k) for k in a["keys"]} if isinstance(a["keys"], list) else set()
    # (a page that asked yes or no before may ask for a number now: its code still tests both)
    if {"y", "n"} <= wants and said & {"y", "n"} and not a.get("opposite"):
        bad("opposite", "opposite", "the code tests Y and N: give the opposite answer's keys, so "
            "rc64 can compare what each does to the program")  # fmt: skip


def _start(a: dict[str, Any], s: Search, path: dict[str, Any], ids: dict[str, Any],
           bad: Any) -> None:  # fmt: skip
    try:
        _pc, step, _c = s.candidate(a["start"])
    except SearchError as exc:
        bad("start", "start", str(exc))
        return
    if step == 0 and a["start"].startswith("$"):
        first = s.route.m.intervals() if s.route.m is not None else []
        step = min((f for f, _l, _s, x, _sd in first if x == _pc), default=1) - 1
    later = {r["id"] for r in path["rests"] if r["step"] > step}
    if not later:
        bad("start", "start", "the path shows no screen after it: go on until the program's own "
            "screen is seen, then name the start")  # fmt: skip
    late = s.too_early(step)
    if late is not None:
        bad("start", "start", f"too early: after {late} nothing that was in memory at "
            f"{a['start']} is run or read, so the program was not there yet")  # fmt: skip
    else:
        placed = s.moves_on(step)
        if placed is not None:
            bad("start", "start", f"too early: the stage at {a['start']} only copies the program "
                f"into place and never runs again; the start is {placed}")  # fmt: skip
    ev = a["evidence"]
    if not isinstance(ev, list) or not ev:
        bad("schema", "evidence", "at least one claim about the program, with cites")
        return
    seen: set[str] = set()
    for i, e in enumerate(ev):
        if not isinstance(e, dict) or set(e) != {"claim", "cites"} or not _text(e["claim"]):
            bad("schema", f"evidence[{i}]", "an object with `claim` and `cites`")
            continue
        _cites(e["cites"], ids, f"evidence[{i}].cites", bad)
        seen |= set(e["cites"]) if isinstance(e["cites"], list) else set()
    if later and not seen & later:
        bad("evidence", "evidence", "no claim cites a screen the program shows after its start "
            f"({', '.join(sorted(later))})")  # fmt: skip
    st = a["stages"]
    told: set[str] = set()
    if not isinstance(st, list):
        bad("schema", "stages", "a list of {id, what, why}")
        return
    for i, x in enumerate(st):
        if not isinstance(x, dict) or set(x) != {"id", "what", "why"} or not _text(x["why"]):
            bad("schema", f"stages[{i}]", "an object with `id`, `what` and `why`")
        elif x["id"] not in ids:
            bad("citation", f"stages[{i}]", f"the path has no {x['id']}")
        elif x["what"] not in WHAT:
            bad("schema", f"stages[{i}]", f"`what` is one of {', '.join(WHAT)}")
        else:
            told.add(x["id"])
    left = [i for i, x in ids.items() if x["step"] < step and i not in told]
    if left:
        bad("stages", "stages", "say what each part before the start is: " + ", ".join(left))
