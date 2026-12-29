"""The trace file: what one run of the program did, as a recorder saw it.

A trace file is a tool-written input under the workspace's `.rc64/trace/` (one run, one file,
named after the run), like the program itself: never edited, and read by nothing but the two
trace passes (`trace_coverage`, `trace_state`). It holds, per named phase of the run:

- the bytes executed (and the instruction starts among them), read and written, as ranges;
- per executed instruction, the values A, X, Y, SP and the `$01` latch held when it started:
  up to `CAP` values each, then only the bits every value agreed on (`Values`);
- every indirect transfer (`JMP (ind)`, an `RTS` or `RTI` to an address no `JSR` or interrupt
  pushed, a `JSR`/`JMP` whose operand the run wrote) with its site and targets;
- every interrupt entry: the hardware vector, the handler it reached (and the RAM vector it
  went through, such as `$0314`), what raised it and the `$01` latch;
- every write into a byte that also executed in the run, with the values and the writers;
- the frames of every write to a tracked configuration cell, by value.

Beside them: the format number, the input's SHA-256, the recorder (`machine` gives a
`simulated` trace, `vice` an `observed` one), the frames asked for and run, why the run ended,
and the input script. The file is gzip'd JSON with sorted keys and no gzip time stamp, so one
model always saves to the same bytes. The run's name is its file name, so two runs of the same
script differ only in their date.

`merge` folds several runs into one `Merged` view with, for every fact, the runs and phases
that support it: what the passes turn into records.
"""

from __future__ import annotations

import gzip
import json
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from rc64.store import schema

FORMAT = 1
CAP = 8  # values kept per register before only the agreed bits are
REGS = ("a", "x", "y", "sp", "port")
RECORDERS = {"machine": "simulated", "vice": "observed"}
SUFFIX = ".trace.json.gz"


class TraceError(ValueError):
    pass


def hx(a: int) -> str:
    return f"${a & 0xFFFF:04X}"


def unhx(text: str) -> int:
    return int(text.lstrip("$"), 16)


class Values:
    """The values one register (or cell) was seen holding: the set while it has at most `CAP`
    members, then only the AND and OR of everything seen (the bits all values agreed on)."""

    __slots__ = ("all_and", "all_or", "vals")

    def __init__(self, vals: Iterable[int] = ()) -> None:
        self.vals: set[int] | None = set()
        self.all_and, self.all_or = 0xFF, 0x00
        for v in vals:
            self.add(v)

    def add(self, v: int) -> None:
        self.all_and &= v
        self.all_or |= v
        if self.vals is not None:
            self.vals.add(v)
            if len(self.vals) > CAP:
                self.vals = None

    def merge(self, other: Values) -> None:
        self.all_and &= other.all_and
        self.all_or |= other.all_or
        if self.vals is not None:
            if other.vals is None:
                self.vals = None
            else:
                self.vals |= other.vals
                if len(self.vals) > CAP:
                    self.vals = None

    def known(self) -> tuple[int, int]:
        """(mask, bits): the bits every value seen had alike, and their values."""
        return (self.all_and | ~self.all_or) & 0xFF, self.all_and

    def copy(self) -> Values:
        out = Values()
        out.merge(self)
        return out

    def to_json(self) -> list[int] | dict[str, int]:
        if self.vals is not None:
            return sorted(self.vals)
        mask, bits = self.known()
        return {"known": mask, "bits": bits}

    @staticmethod
    def from_json(obj: list[int] | dict[str, int]) -> Values:
        if isinstance(obj, list):
            return Values(obj)
        out = Values()
        out.vals = None
        out.all_and = obj["bits"] & obj["known"]
        out.all_or = (obj["bits"] | ~obj["known"]) & 0xFF
        return out

    def __eq__(self, other: object) -> bool:
        return isinstance(other, Values) and self.to_json() == other.to_json()

    def __repr__(self) -> str:
        return f"Values({self.to_json()})"


@dataclass
class Transfer:
    kind: str  # jmp_ind, rts, rti, patched
    cell: int | None = None  # the pointer of a JMP (ind)
    targets: set[int] = field(default_factory=set)


@dataclass
class Handler:
    handler: int
    vector: int  # the hardware vector ($FFFE IRQ/BRK, $FFFA NMI)
    via: int | None  # the RAM vector the ROM jumped through ($0314), if any
    sources: set[str] = field(default_factory=set)  # raster, cia1, brk, ...
    port: Values = field(default_factory=Values)

    @property
    def key(self) -> tuple[int, int, int]:
        return self.handler, self.vector, -1 if self.via is None else self.via


@dataclass
class Patch:
    values: Values = field(default_factory=Values)
    sites: set[int] = field(default_factory=set)


@dataclass
class Phase:
    name: str
    frame: int = 0  # the first frame of the run in this phase
    starts: set[int] = field(default_factory=set)
    exec: set[int] = field(default_factory=set)
    read: set[int] = field(default_factory=set)
    write: set[int] = field(default_factory=set)
    values: dict[int, dict[str, Values]] = field(default_factory=dict)
    transfers: dict[int, Transfer] = field(default_factory=dict)
    handlers: dict[tuple[int, int, int], Handler] = field(default_factory=dict)
    patches: dict[int, Patch] = field(default_factory=dict)
    config: dict[tuple[int, int], set[int]] = field(default_factory=dict)  # (cell, value)

    def to_json(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "frame": self.frame,
            "exec": ranges(self.exec),
            "starts": [hx(a) for a in sorted(self.starts)],
            "read": ranges(self.read),
            "write": ranges(self.write),
            "values": {
                hx(a): {r: v.to_json() for r, v in sorted(regs.items())}
                for a, regs in sorted(self.values.items())
            },
            "transfers": [
                {
                    "site": hx(a),
                    "kind": t.kind,
                    **({"cell": hx(t.cell)} if t.cell is not None else {}),
                    "targets": [hx(x) for x in sorted(t.targets)],
                }
                for a, t in sorted(self.transfers.items())
            ],
            "handlers": [
                {
                    "handler": hx(h.handler),
                    "vector": hx(h.vector),
                    "via": None if h.via is None else hx(h.via),
                    "sources": sorted(h.sources),
                    "port": h.port.to_json(),
                }
                for _k, h in sorted(self.handlers.items())
            ],
            "patches": [
                {
                    "addr": hx(a),
                    "values": p.values.to_json(),
                    "sites": [hx(s) for s in sorted(p.sites)],
                }
                for a, p in sorted(self.patches.items())
            ],
            "config": [
                {"cell": hx(c), "value": v, "frames": spans(fr)}
                for (c, v), fr in sorted(self.config.items())
            ],
        }

    @staticmethod
    def from_json(obj: dict[str, Any]) -> Phase:
        ph = Phase(obj["name"], obj["frame"])
        ph.exec = unranges(obj["exec"])
        ph.starts = {unhx(a) for a in obj["starts"]}
        ph.read = unranges(obj["read"])
        ph.write = unranges(obj["write"])
        ph.values = {
            unhx(a): {r: Values.from_json(v) for r, v in regs.items()}
            for a, regs in obj["values"].items()
        }
        for t in obj["transfers"]:
            cell = t.get("cell")
            ph.transfers[unhx(t["site"])] = Transfer(
                t["kind"], None if cell is None else unhx(cell), {unhx(x) for x in t["targets"]}
            )
        for h in obj["handlers"]:
            via = h["via"]
            hd = Handler(
                unhx(h["handler"]),
                unhx(h["vector"]),
                None if via is None else unhx(via),
                set(h["sources"]),
                Values.from_json(h["port"]),
            )
            ph.handlers[hd.key] = hd
        for p in obj["patches"]:
            ph.patches[unhx(p["addr"])] = Patch(
                Values.from_json(p["values"]), {unhx(s) for s in p["sites"]}
            )
        for c in obj["config"]:
            ph.config[(unhx(c["cell"]), c["value"])] = {
                f for a, b in c["frames"] for f in range(a, b + 1)
            }
        return ph


@dataclass
class Trace:
    recorder: str  # machine or vice
    input_sha256: str
    input_name: str = ""
    frames: int = 0  # asked for
    ran: int = 0  # frames run before the stop
    steps: int = 0
    stop: dict[str, Any] = field(default_factory=dict)  # reason, pc, frame, detail
    script: dict[str, Any] | None = None
    date: str = ""
    phases: list[Phase] = field(default_factory=list)

    @property
    def evidence(self) -> str:
        return RECORDERS[self.recorder]

    def phase(self, name: str, frame: int = 0) -> Phase:
        """The phase called `name`, made (starting at `frame`) the first time it is asked for."""
        for ph in self.phases:
            if ph.name == name:
                return ph
        ph = Phase(name, frame)
        self.phases.append(ph)
        return ph

    def to_json(self) -> dict[str, Any]:
        return {
            "format": FORMAT,
            "recorder": self.recorder,
            "evidence": self.evidence,
            "input": {"name": self.input_name, "sha256": self.input_sha256},
            "frames": self.frames,
            "ran": self.ran,
            "steps": self.steps,
            "stop": self.stop,
            "script": self.script,
            "date": self.date,
            "phases": [ph.to_json() for ph in self.phases],
        }

    @staticmethod
    def from_json(obj: dict[str, Any]) -> Trace:
        return Trace(
            obj["recorder"],
            obj["input"]["sha256"],
            obj["input"]["name"],
            obj["frames"],
            obj["ran"],
            obj["steps"],
            obj["stop"],
            obj["script"],
            obj["date"],
            [Phase.from_json(p) for p in obj["phases"]],
        )


# ---- ranges -----------------------------------------------------------------------------------


def spans(items: Iterable[int]) -> list[list[int]]:
    """Sorted integers as inclusive [first, last] runs."""
    out: list[list[int]] = []
    for a in sorted(set(items)):
        if out and a == out[-1][1] + 1:
            out[-1][1] = a
        else:
            out.append([a, a])
    return out


def ranges(addrs: Iterable[int]) -> list[list[str]]:
    """Addresses as `[start, end)` hex ranges (an end of `$10000` is written `$10000`)."""
    return [[hx(a), f"${b + 1:04X}"] for a, b in spans(addrs)]


def unranges(rs: Iterable[list[str]]) -> set[int]:
    return {a for s, e in rs for a in range(unhx(s), unhx(e))}


# ---- files ------------------------------------------------------------------------------------


def dumps(tr: Trace) -> bytes:
    """The file's bytes: sorted, compact JSON, gzip'd with no time stamp (stable)."""
    obj = tr.to_json()
    schema.validate(obj, "trace")
    text = json.dumps(obj, sort_keys=True, separators=(",", ":"))
    return gzip.compress(text.encode(), compresslevel=9, mtime=0)


def save(tr: Trace, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_bytes(dumps(tr))
    tmp.replace(path)


def load(path: Path) -> Trace:
    """The trace in `path`; a file of another format, or one the schema refuses, is a
    `TraceError` naming the file."""
    try:
        obj = json.loads(gzip.decompress(path.read_bytes()))
    except (OSError, EOFError, ValueError) as exc:
        raise TraceError(f"{path.name}: not a trace file ({exc})") from exc
    if not isinstance(obj, dict):
        raise TraceError(f"{path.name}: not a trace file")
    if obj.get("format") != FORMAT:
        raise TraceError(
            f"{path.name}: trace format {obj.get('format')!r}; this rc64 reads format {FORMAT}"
        )
    try:
        schema.validate(obj, "trace")
    except schema.SchemaError as exc:
        raise TraceError(f"{path.name}: {exc}") from exc
    if obj["evidence"] != RECORDERS[obj["recorder"]]:
        raise TraceError(f"{path.name}: a {obj['recorder']} trace marked {obj['evidence']}")
    return Trace.from_json(obj)


def run_name(path: Path) -> str:
    return path.name[: -len(SUFFIX)] if path.name.endswith(SUFFIX) else path.stem


def files(trace_dir: Path) -> list[Path]:
    """The trace files of a workspace's trace directory, by name."""
    if not trace_dir.is_dir():
        return []
    return sorted(p for p in trace_dir.iterdir() if p.name.endswith(SUFFIX))


# ---- merging runs -----------------------------------------------------------------------------

Support = frozenset[tuple[str, str]]  # (run, phase)


@dataclass
class Merged:
    """Several runs folded together; each fact carries the (run, phase) pairs behind it."""

    runs: dict[str, str] = field(default_factory=dict)  # run -> simulated / observed
    exec: dict[int, set[tuple[str, str]]] = field(default_factory=dict)
    starts: dict[int, set[tuple[str, str]]] = field(default_factory=dict)
    read: dict[int, set[tuple[str, str]]] = field(default_factory=dict)
    write: dict[int, set[tuple[str, str]]] = field(default_factory=dict)
    values: dict[int, dict[str, Values]] = field(default_factory=dict)
    transfers: dict[int, tuple[Transfer, set[tuple[str, str]]]] = field(default_factory=dict)
    handlers: dict[tuple[int, int, int], tuple[Handler, set[tuple[str, str]]]] = field(
        default_factory=dict
    )
    patches: dict[int, tuple[Patch, set[tuple[str, str]]]] = field(default_factory=dict)

    def evidence(self, support: Iterable[tuple[str, str]]) -> str:
        """`observed` when any supporting run is, else `simulated`."""
        got = {self.runs[r] for r, _ in support}
        return "observed" if "observed" in got else "simulated"


def _mark(
    into: dict[int, set[tuple[str, str]]], addrs: Iterable[int], key: tuple[str, str]
) -> None:
    for a in addrs:
        into.setdefault(a, set()).add(key)


def merge(runs: Iterable[tuple[str, Trace]]) -> Merged:
    m = Merged()
    for name, tr in runs:
        m.runs[name] = tr.evidence
        for ph in tr.phases:
            key = (name, ph.name)
            _mark(m.exec, ph.exec, key)
            _mark(m.starts, ph.starts, key)
            _mark(m.read, ph.read, key)
            _mark(m.write, ph.write, key)
            for a, regs in ph.values.items():
                into = m.values.setdefault(a, {})
                for r, v in regs.items():
                    if r in into:
                        into[r].merge(v)
                    else:
                        into[r] = v.copy()
            for a, t in ph.transfers.items():
                got = m.transfers.get(a)
                if got is None:
                    m.transfers[a] = (Transfer(t.kind, t.cell, set(t.targets)), {key})
                else:
                    got[0].targets |= t.targets
                    got[1].add(key)
            for k, h in ph.handlers.items():
                hg = m.handlers.get(k)
                if hg is None:
                    m.handlers[k] = (
                        Handler(h.handler, h.vector, h.via, set(h.sources), h.port.copy()),
                        {key},
                    )
                else:
                    hg[0].sources |= h.sources
                    hg[0].port.merge(h.port)
                    hg[1].add(key)
            for a, p in ph.patches.items():
                pg = m.patches.get(a)
                if pg is None:
                    m.patches[a] = (Patch(p.values.copy(), set(p.sites)), {key})
                else:
                    pg[0].values.merge(p.values)
                    pg[0].sites |= p.sites
                    pg[1].add(key)
    return m


def runs_of(support: Iterable[tuple[str, str]]) -> dict[str, list[str]]:
    """{"runs": [...], "phases": [...]} of a support set, for a record."""
    sup = list(support)
    return {"runs": sorted({r for r, _ in sup}), "phases": sorted({p for _, p in sup})}


def grouped(by_addr: dict[int, set[tuple[str, str]]]) -> Iterator[tuple[int, int, Support]]:
    """(start, end exclusive, support) of each run of consecutive addresses with the same
    supporting runs and phases."""
    start = prev = -2
    cur: Support = frozenset()
    for a in sorted(by_addr):
        sup = frozenset(by_addr[a])
        if a == prev + 1 and sup == cur:
            prev = a
            continue
        if start >= 0:
            yield start, prev + 1, cur
        start = prev = a
        cur = sup
    if start >= 0:
        yield start, prev + 1, cur
