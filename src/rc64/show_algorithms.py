"""The `known algorithms` section of the context packet (known-algorithms spec, workspace-cli).

Per `algorithm_match` of the routine: the algorithm and variant, where it is (the routine or a
loop header), the KB snippets whose shape the code holds, then the rules that fired with their
sites and the inputs and outputs. A last line names the callees with a match. The matches are
`inferred`: a rule's reading of the data flow, not a name.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from rc64.analyze.util import parse_hex
from rc64.facts import Facts

HEAD = "known algorithms (inferred)"


def place_text(p: dict[str, Any], name: Callable[[int], str]) -> str:
    parts = [name(parse_hex(a)) for a in p.get("cells", [])]
    parts += [r.upper() for r in p.get("registers", [])]
    if p.get("pointer"):
        parts.append(f"({name(parse_hex(p['pointer'][0]))}),Y")
    parts += [lo if lo == hi else f"{lo}-{hi}" for lo, hi in p.get("ranges", [])]
    parts += list(p.get("constants", []))
    if p.get("kernal"):
        parts.append(p["kernal"])
    if p.get("chip"):
        parts.append(f"{p['chip']} {p.get('name', '')}".rstrip())
    parts += [f"call {name(parse_hex(a))}" for a in p.get("calls", [])]
    base = p.get("base")
    parts += [f"table {b}" for b in (base if isinstance(base, list) else [base] if base else [])]
    return ",".join(parts) or "?"


def _roles(xs: list[dict[str, Any]], name: Callable[[int], str]) -> str:
    out = []
    for x in xs:
        flags = "".join(f" [{k}]" for k in ("also_written", "patched") if x.get(k)) + (
            " [written first]" if x.get("read_first") is False else ""
        )
        out.append(f"{x['role']} {place_text(x['place'], name)}{flags}")
    return "  ".join(out) or "-"


def section(facts: Facts, rid: str, callees: list[str], name: Callable[[int], str]) -> list[str]:
    ms = sorted(
        (m for m in facts.of("algorithm_match") if m.data["routine"] == rid),
        key=lambda m: parse_hex(m.data["at"]),
    )
    body: list[str] = []
    for m in ms:
        d = m.data
        where = f"loop {d['at']}" if d.get("loop") else "routine"
        refs = d["shape"]["references"]
        ref = f"shape of {', '.join(refs)}" if refs else "no catalogue shape"
        body.append(f";     {d['algorithm']} {d['variant']}  at {where}  {ref}")
        for r in d["rules"]:
            body.append(f";       {r['rule']}: {' '.join(r['sites'])}")
        body.append(f";       in {_roles(d['inputs'], name)}  out {_roles(d['outputs'], name)}")
    found = []
    for c in callees:
        algos = sorted(
            {m.data["algorithm"] for m in facts.of("algorithm_match") if m.data["routine"] == c}
        )
        if algos:
            found.append(f"{name(parse_hex(c[2:]))} {'/'.join(algos)}")
    if found:
        body.append(f";     callees: {', '.join(found)}")
    return [f";   --- {HEAD}", *body] if body else [f";   --- {HEAD}  -"]
