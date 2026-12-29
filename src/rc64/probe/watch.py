"""Watches, stop conditions, limits and the step report of the simulated backends.

A watch is `NAME=$A` or `NAME=$A-$B` (inclusive, at most 256 bytes). It reads the chip for
the I/O registers and colour RAM (`$D000-$DDFF`, mirrors folded) and RAM everywhere else.
The backend tells the watcher after each write to a watched address; the watcher compares the
watch's bytes and records a change with its frame, the step's instruction count and the PC of
the writing instruction. `--until` takes `NAME` (the watch changes), `NAME=$VV[,$VV...]` (the
watch becomes these bytes), `pc=$ADDR` (the PC reaches it, before that instruction runs) and
`return` (the routine the session started in returns: an `RTS` or `RTI` met with the stack
pointer at or above the session's starting one). The PC and return conditions are not
checked at a step's first instruction, so a step after such a stop goes on.
"""

from __future__ import annotations

import re
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from typing import Any

from rc64.analyze.util import parse_hex

NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,31}$")
RESERVED = {"pc", "return"}
MAX_WATCH = 256
DEFAULT_TIME_LIMIT = 60.0
TIME_EVERY = 4096  # instructions between looks at the clock


class WatchError(ValueError):
    pass


def chip(addr: int) -> int | None:
    """The register a `$D000-$DDFF` address reaches (mirrors folded); None outside the chips."""
    if 0xD000 <= addr < 0xD400:
        return 0xD000 | addr & 0x3F
    if 0xD400 <= addr < 0xD800:
        return 0xD400 | addr & 0x1F
    if 0xD800 <= addr < 0xDC00:
        return addr
    if 0xDC00 <= addr < 0xDE00:
        return addr & 0xFF00 | addr & 0x0F
    return None


def _addr(text: str, what: str) -> int:
    try:
        a = parse_hex(text.strip()) if text.strip().startswith("$") else int(text.strip(), 0)
    except ValueError:
        raise WatchError(f"{what}: {text!r} is not an address ($hex)") from None
    if not 0 <= a <= 0xFFFF:
        raise WatchError(f"{what}: {text!r} is outside memory")
    return a


def _bytes(text: str, what: str) -> bytes:
    out = []
    for part in text.split(","):
        p = part.strip()
        try:
            v = int(p[1:], 16) if p.startswith("$") else int(p, 0)
        except ValueError:
            raise WatchError(f"{what}: {p!r} is not a byte") from None
        if not 0 <= v <= 0xFF:
            raise WatchError(f"{what}: {p!r} is not a byte")
        out.append(v)
    return bytes(out)


def hexbytes(b: bytes) -> str:
    return ",".join(f"${v:02X}" for v in b)


@dataclass(frozen=True)
class Watch:
    name: str
    start: int
    end: int  # inclusive

    @property
    def size(self) -> int:
        return self.end - self.start + 1

    def text(self) -> str:
        span = f"${self.start:04X}" + (f"-${self.end:04X}" if self.end != self.start else "")
        return f"{self.name}={span}"


def parse_watch(text: str) -> Watch:
    name, eq, span = text.partition("=")
    name = name.strip()
    if not eq or not NAME.match(name) or name in RESERVED:
        raise WatchError(
            f"--watch {text!r}: a watch is NAME=$ADDR or NAME=$FIRST-$LAST "
            "(a name of letters, digits and _, not pc or return)"
        )
    lo, dash, hi = span.partition("-")
    start = _addr(lo, f"--watch {name}")
    end = _addr(hi, f"--watch {name}") if dash else start
    if end < start:
        raise WatchError(f"--watch {name}: ${end:04X} is below ${start:04X}")
    if end - start + 1 > MAX_WATCH:
        raise WatchError(f"--watch {name}: at most {MAX_WATCH} bytes")
    return Watch(name, start, end)


@dataclass(frozen=True)
class Until:
    kind: str  # change, equal, pc, return
    name: str = ""
    value: bytes = b""
    pc: int = 0

    def text(self) -> str:
        if self.kind == "pc":
            return f"pc=${self.pc:04X}"
        if self.kind == "equal":
            return f"{self.name}={hexbytes(self.value)}"
        return self.name or self.kind


def parse_until(text: str, watches: Iterable[Watch]) -> Until:
    by = {w.name: w for w in watches}
    t = text.strip()
    if t == "return":
        return Until("return")
    name, eq, rest = t.partition("=")
    name = name.strip()
    if name == "pc":
        if not eq:
            raise WatchError("--until pc: give the address, pc=$ADDR")
        return Until("pc", pc=_addr(rest, "--until pc"))
    if name not in by:
        have = ", ".join(sorted(by)) or "none"
        raise WatchError(f"--until {text!r}: not a watch, pc=$ADDR or return (watches: {have})")
    if not eq:
        return Until("change", name)
    value = _bytes(rest, f"--until {name}")
    if len(value) != by[name].size:
        raise WatchError(f"--until {name}: {len(value)} bytes for a {by[name].size}-byte watch")
    return Until("equal", name, value)


@dataclass
class Watcher:
    """The watches of one step. `peek(space, addr)` reads a byte: space `io` for a chip register
    (its folded address) and `ram` for RAM."""

    watches: list[Watch]
    until: list[Until]
    peek: Callable[[str, int], int]
    io: dict[int, list[Watch]] = field(default_factory=dict)
    ram: dict[int, list[Watch]] = field(default_factory=dict)
    cur: dict[str, bytes] = field(default_factory=dict)
    changes: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    hit: str | None = None  # the stop reason a watch condition met

    def __post_init__(self) -> None:
        for w in self.watches:
            for a in range(w.start, w.end + 1):
                c = chip(a)
                table, key = (self.io, c) if c is not None else (self.ram, a)
                table.setdefault(key, []).append(w)
            self.cur[w.name] = self.read(w)
            self.changes[w.name] = []
        self.pc_stops = {u.pc for u in self.until if u.kind == "pc"}
        self.on_return = any(u.kind == "return" for u in self.until)
        self.conds: dict[str, list[Until]] = {}
        for u in self.until:
            if u.kind in ("change", "equal"):
                self.conds.setdefault(u.name, []).append(u)

    def read(self, w: Watch) -> bytes:
        out = bytearray()
        for a in range(w.start, w.end + 1):
            c = chip(a)
            out.append(self.peek("io", c) if c is not None else self.peek("ram", a))
        return bytes(out)

    def wrote(self, space: str, addr: int, frame: int, steps: int, pc: int) -> None:
        """A write landed at `addr` (`io`: its folded register; `ram`)."""
        for w in (self.io if space == "io" else self.ram).get(addr, ()):
            new = self.read(w)
            old = self.cur[w.name]
            if new == old:
                continue
            self.cur[w.name] = new
            self.changes[w.name].append(
                {"frame": frame, "steps": steps, "pc": pc, "old": old, "new": new}
            )
            for u in self.conds.get(w.name, ()):
                if self.hit is None and (u.kind == "change" or new == u.value):
                    self.hit = f"watch {w.name}"

    def timeline(self) -> list[dict[str, Any]]:
        """Per watch, one entry per frame in which it changed: the bytes before the frame's
        first change and after its last."""
        out = []
        for w in self.watches:
            frames: list[dict[str, Any]] = []
            for ch in self.changes[w.name]:
                if frames and frames[-1]["frame"] == ch["frame"]:
                    f = frames[-1]
                    f["new"], f["changes"], f["pc"] = (
                        hexbytes(ch["new"]),
                        f["changes"] + 1,
                        ch["pc"],
                    )
                    f["pcs"].add(ch["pc"])  # (every writer of the frame: a claim's `write`)
                    continue
                frames.append(
                    {
                        "frame": ch["frame"],
                        "steps": ch["steps"],
                        "old": hexbytes(ch["old"]),
                        "new": hexbytes(ch["new"]),
                        "changes": 1,
                        "pc": ch["pc"],
                        "pcs": {ch["pc"]},
                    }
                )
            for f in frames:
                f["pc"] = f"${f['pc']:04X}"
                f["pcs"] = [f"${p:04X}" for p in sorted(f["pcs"])]
            out.append(
                {
                    "watch": w.name,
                    "range": w.text().split("=", 1)[1],
                    "frames": frames,
                    "value": hexbytes(self.cur[w.name]),
                }
            )
        return out


@dataclass
class Limits:
    """The step budget (instructions) and the time limit (wall clock seconds)."""

    max_steps: int | None
    time_limit: float
    started: float = field(default_factory=time.monotonic)

    def over(self, n: int) -> str | None:
        if self.max_steps is not None and n >= self.max_steps:
            return "step_budget"
        if n % TIME_EVERY == 0 and time.monotonic() - self.started > self.time_limit:
            return "time_limit"
        return None


def from_request(options: dict[str, Any]) -> tuple[list[Watch], list[Until]]:
    """The watches and conditions a step request carries (`watch`, `until` option lists)."""
    watches = [parse_watch(t) for t in options.get("watch", [])]
    seen: set[str] = set()
    for w in watches:
        if w.name in seen:
            raise WatchError(f"--watch {w.name}: named twice")
        seen.add(w.name)
    until = [parse_until(t, watches) for t in options.get("until", [])]
    return watches, until


# ---- the report -------------------------------------------------------------------------------


def ranges(addrs: Iterable[int]) -> list[dict[str, str]]:
    out: list[list[int]] = []
    for a in sorted(set(addrs)):
        if out and out[-1][1] == a - 1:
            out[-1][1] = a
        else:
            out.append([a, a])
    return [{"start": f"${lo:04X}", "end": f"${hi:04X}"} for lo, hi in out]


def assumed_ranges(why: dict[int, str]) -> list[dict[str, str]]:
    """Read addresses the machine answered without knowing, as ranges of one reason."""
    out: list[list[Any]] = []
    for a in sorted(why):
        if out and out[-1][1] == a - 1 and out[-1][2] == why[a]:
            out[-1][1] = a
        else:
            out.append([a, a, why[a]])
    return [{"start": f"${lo:04X}", "end": f"${hi:04X}", "why": w} for lo, hi, w in out]


def registers(cpu: dict[str, int]) -> dict[str, str]:
    out = {k.upper(): f"${cpu[k]:02X}" for k in ("a", "x", "y", "sp", "p")}
    out["PC"] = f"${cpu['pc']:04X}"
    p = cpu["p"]
    out["flags"] = "".join(
        c if p >> b & 1 else c.lower() for c, b in zip("NV-BDIZC", range(7, -1, -1), strict=True)
    )
    return out


def text(result: dict[str, Any], variant: dict[str, Any]) -> list[str]:
    """The printed report of one variant of a step result."""
    tag = f" [{variant['label']}]" if variant.get("label") else ""
    stop = variant.get("stop", {})
    lines = []
    where = f"at {stop.get('pc', '?')}"
    if stop.get("frame") is not None:
        where += f", frame {stop['frame']}"
    if stop.get("steps") is not None:
        where += f", {stop['steps']} instructions"
    detail = f" ({stop['detail']})" if stop.get("detail") else ""
    lines.append(f"  stop{tag}: {stop.get('reason', '?')} {where}{detail}")
    regs = variant.get("registers") or {}
    if regs:
        lines.append(
            "  registers: "
            + " ".join(f"{k} {v}" for k, v in regs.items() if k != "flags")
            + (f" ({regs['flags']})" if "flags" in regs else "")
        )
    for w in variant.get("timeline", []):
        if not w["frames"]:
            lines.append(f"  {w['watch']}: {w['value']}, no change")
        for f in w["frames"]:
            more = f", {f['changes']} changes" if f["changes"] > 1 else ""
            lines.append(
                f"  {w['watch']}: {f['old']} -> {f['new']} (frame {f['frame']}, pc {f['pc']}{more})"
            )
    written = variant.get("written") or []
    if written:
        spans = [r["start"] + ("" if r["end"] == r["start"] else "-" + r["end"]) for r in written]
        lines.append(f"  written: {_cut(spans)}")
    io = variant.get("io_written") or []
    if io:
        lines.append("  io: " + _cut([f"{r['addr']}={r['last']} x{r['writes']}" for r in io]))
    for r in variant.get("assumed") or []:
        span = r["start"] + ("" if r["end"] == r["start"] else "-" + r["end"])
        lines.append(f"  assumed: {span} {r.get('why', '')}".rstrip())
    pic = variant.get("picture")
    if pic:
        lines.append(f"  picture: {pic['file']} ({pic['kind']})")
    return lines


def result(
    reason: str,
    detail: str,
    cpu: dict[str, int],
    frame: int | None,
    steps: int,
    watcher: Watcher,
    written: Iterable[int],
    io_written: dict[int, tuple[int, int]],
    assumed: dict[int, str],
) -> dict[str, Any]:
    """One variant's result; the session adds `origins` and `picture`."""
    stop: dict[str, Any] = {"reason": reason, "pc": f"${cpu['pc']:04X}", "steps": steps}
    if frame is not None:
        stop["frame"] = frame
    if detail:
        stop["detail"] = detail
    return {
        "stop": stop,
        "registers": registers(cpu),
        "timeline": watcher.timeline(),
        "until": [u.text() for u in watcher.until],
        "written": ranges(written),
        "io_written": [
            {"addr": f"${a:04X}", "writes": n, "last": f"${v:02X}"}
            for a, (n, v) in sorted(io_written.items())
        ],
        "assumed": assumed_ranges(assumed),
    }


def _cut(items: list[str], most: int = 12) -> str:
    more = f" (+{len(items) - most} more)" if len(items) > most else ""
    return ", ".join(items[:most]) + more
