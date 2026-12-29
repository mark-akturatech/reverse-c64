"""`rc64 explain` (why a finding is what it is) and `rc64 why` (the journal of a range)."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from rc64.store.workspace import Workspace


def _ws(arg: str | None) -> Workspace:
    return Workspace.find(Path(arg) if arg else Path.cwd())


def _hex(text: str) -> int:
    t = text.strip().lstrip("$")
    return int(t[2:], 16) if t.lower().startswith("0x") else int(t, 16)


def cmd_why(args: argparse.Namespace) -> int:
    from rc64.analyze.util import parse_hex  # noqa: PLC0415
    from rc64.store import journal  # noqa: PLC0415

    ws = _ws(args.workspace)
    lo_s, _, hi_s = args.where.partition("-")
    lo = _hex(lo_s)
    hi = _hex(hi_s) if hi_s else lo
    text = ws.read_journal_text()
    heads = {h.get("run", 0): h for h in journal.headers(text)}
    shown, run = 0, None
    for e in journal.changes(text, args.all):
        try:
            a = parse_hex(e["id"].split(":", 1)[1].split(">")[0].split(":")[0])
        except (ValueError, IndexError):
            continue
        if not lo <= a <= hi:
            continue
        if args.all and e["run"] != run:
            run = e["run"]
            print(_run_line(heads.get(run, {"run": run})))
        cause = ", ".join(e["cause"]) if e.get("cause") else "inputs " + ", ".join(e["after"])
        print(f"round {e['round']:2} {e['pass']:18} {e['op']:6} {e['id']}  (after {cause})")
        shown += 1
    if not shown:
        print("no journal entries for that range")
    return 0


def _run_line(h: dict[str, Any]) -> str:
    bits = [f"run {h.get('run', 0)}"]
    if h.get("at"):
        bits.append(str(h["at"]))
    if h.get("directives_changed"):
        bits.append("after directives " + ", ".join(h["directives_changed"]))
    if h.get("same_as"):
        bits.append(f"same as run {h['same_as']}")
    if h.get("dropped"):
        bits.append("body dropped")
    if h.get("legacy"):
        bits.append("older journal format")
    return "== " + ", ".join(bits)


def cmd_explain(args: argparse.Namespace) -> int:
    from rc64 import explain  # noqa: PLC0415

    ws = _ws(args.workspace)
    ex = explain.Explainer(ws)
    rep = ex.report(args.what, args.depth)
    if args.json:
        print(json.dumps(rep, indent=1))
        return 0 if rep["records"] else 1
    if not rep["records"]:
        print(f"nothing in the facts at or named {args.what}")
        return 1
    for r in rep["records"]:
        _print_record(r)
    if rep["runs"]:
        print("journal runs: " + "; ".join(_run_line(h)[3:] for h in rep["runs"]))
    return 0


def _print_record(r: dict[str, Any]) -> None:
    p = r["prov"]
    print(f"{r['id']}  {r['type']}  {r['authority']}  by {r['by']}")
    data = json.dumps(r["data"])
    print(f"  data: {data[:300]}{'...' if len(data) > 300 else ''}")
    if r["supports"]:
        print("  supports: " + ", ".join(r["supports"][:12]))
    for k in ("root", "via", "capped_by", "score", "threshold", "runner_up"):
        if k in p:
            v = p[k]
            print(f"  {k}: {', '.join(v) if isinstance(v, list) else json.dumps(v)}")
    if "rejected" in p:
        print(f"  rejected by {p['rejected']['by']}: {p['rejected']['why']}")
    for t in p.get("tried", []):
        extra = f" (score {t['score']}, threshold {t['threshold']})" if "score" in t else ""
        print(f"  tried by {t['by']}: {t['why']}{extra}")
    if r["chain"]:
        steps = (f"{c['id']} [{c['authority']}]" for c in reversed(r["chain"]))
        print("  chain: " + " <- ".join(steps))
    print("  tree:")
    _print_tree(r["tree"], 2)
    for b in r["rivals"]:
        if "by" in b:
            lost = f" lost to {b['lost_to']}" if "lost_to" in b else ""
            print(f"  beat {b['by']} ({b.get('kind')}){lost}")
    for j in r["journal"]:
        cause = ", ".join(j["cause"]) or "inputs " + ", ".join(j["after"])
        print(f"  run {j['run']} round {j['round']} {j['pass']} {j['op']}  (after {cause})")
    for u in r["unknowns"]:
        print(f"  question {u['kind']} ({u.get('by', '')}): {u['why']}")
    for c in r["contradictions"]:
        print(f"  contradiction {c['id']}: {c['resolution']}")
    for s in dict.fromkeys(r["settle"]):
        print(f"  settle: {s}")
    print()


def _print_tree(n: dict[str, Any], ind: int) -> None:
    tag = f" root {n['root']}" if "root" in n else ""
    tag += " (above)" if n.get("seen") else ""
    tag += " (not in the facts)" if n.get("missing") else ""
    tag += f" +{n['more']} more" if n.get("more") else ""
    print(" " * ind + f"{n['id']} [{n.get('authority', '?')}]{tag}")
    for k in n.get("from", []):
        _print_tree(k, ind + 2)


def add(sub: argparse._SubParsersAction) -> None:  # type: ignore[type-arg]
    p = sub.add_parser("why", help="the journal entries for an address or range")
    p.add_argument("where", help="$C000 or $C000-$C0FF")
    p.add_argument("-w", "--workspace")
    p.add_argument("--all", action="store_true", help="every kept run, under its header")
    p.set_defaults(func=cmd_why)
    p = sub.add_parser(
        "explain",
        help="why a finding is what it is: provenance, supports, the chain to a root, rivals, "
        "journal, questions and the directives that would settle it",
    )
    p.add_argument("what", help="an address ($C000 or C000) or a record id (ins:$C000, d:$2000)")
    p.add_argument("-w", "--workspace")
    p.add_argument("--json", action="store_true", help="the report as one JSON object")
    p.add_argument("--depth", type=int, default=3, help="supports tree depth (3)")
    p.set_defaults(func=cmd_explain)
