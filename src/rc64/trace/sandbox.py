"""The sandbox: run one routine, or a short sequence, of an analysed program on the concrete
core, seeded from one abstract calling context, and report what it read, wrote and jumped to.

Memory starts from the loaded image and the seed. Registers, flags and tracked cells come from
the chosen `entry_state` context; a value that is not one constant is made concrete in a fixed
order (an override, the lowest member of a set, the known bits with unknown bits 0, the image or
seed byte for an unknown cell, else `$00`) and every such choice is in the report, so a run is
never mistaken for "the" behaviour. Nothing here starts an emulator or writes the store.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from typing import Any, Protocol

from rc64.analyze.util import hx, parse_hex
from rc64.load.image import Image
from rc64.store.records import Record
from rc64.trace.machine import Machine, Stop

MAX_STEPS = 1_000_000
PATH_MAX = 400
FLAGS = ("n", "v", "d", "i", "z", "c")


class Records(Protocol):
    def of(self, rtype: str) -> list[Record]: ...


class SandboxError(Exception):
    pass


@dataclass
class Step:
    routine: int
    times: int = 1


@dataclass
class Run:
    routine: int
    exit: str
    pc: int
    steps: int
    before: dict[str, int] = field(default_factory=dict)  # registers and flags in
    after: dict[str, int] = field(default_factory=dict)
    cells_in: dict[int, int] = field(default_factory=dict)  # summary cells before the run
    cells_out: dict[int, int] = field(default_factory=dict)
    detail: str = ""


def parse_value(text: str) -> tuple[str, Any]:
    """An abstract value as records print it: ('const', n), ('set', [n...]), ('tnum', (value,
    unknown mask)) or ('unknown', None)."""
    t = text.strip()
    if re.fullmatch(r"\$[0-9A-Fa-f]+", t) or t.isdigit():
        return "const", int(t[1:], 16) if t.startswith("$") else int(t)
    if t.startswith("{"):
        return "set", sorted(int(x.strip()[1:], 16) for x in t[1:-1].split(","))
    if "/" in t and all(x.isdigit() for x in t.split("/")):
        return "set", sorted(int(x) for x in t.split("/"))
    if t.startswith("%"):
        bits = t[1:]
        value = int(bits.replace("x", "0"), 2)
        return "tnum", (value, int("".join("1" if b == "x" else "0" for b in bits), 2))
    return "unknown", None


def concretise(text: str | None) -> tuple[int | None, str]:
    """(value, reason) for an abstract value's text; value None when nothing is known."""
    if text is None:
        return None, ""
    kind, v = parse_value(text)
    if kind == "const":
        return int(v), "constant"
    if kind == "set":
        return int(v[0]), "lowest member"
    if kind == "tnum":
        return int(v[0]), "known bits, unknown bits 0"
    return None, ""


def contexts(view: Records, routine: int) -> list[Record]:
    rid = f"r:{hx(routine)}"
    return sorted(
        (e for e in view.of("entry_state") if e.data["routine"] == rid), key=lambda e: e.id
    )


def _seed(view: Records) -> dict[int, int]:
    for s in view.of("seed_state"):
        return {parse_hex(k): int(v) for k, v in s.data.get("cells", {}).items()}
    return {}


def _lines(img: Image) -> tuple[int, int]:
    cart = img.cart or {}
    return int(cart.get("game", 1)), int(cart.get("exrom", 1))


class Sandbox:
    def __init__(self, view: Records, img: Image, max_steps: int = MAX_STEPS) -> None:
        self.view, self.img, self.max_steps = view, img, max_steps
        self.ins = {parse_hex(r.data["addr"]) for r in view.of("ins")}
        self.block_of: dict[int, int] = {}
        for b in view.of("block"):
            for a in b.data["ins"]:
                self.block_of[parse_hex(a)] = parse_hex(b.data["start"])
        self.routines = {parse_hex(r.data["entry"]) for r in view.of("routine")}
        game, exrom = _lines(img)
        self.m = Machine(img, _seed(view), game, exrom)
        self.choices: list[dict[str, Any]] = []
        self.path: list[list[int]] = []  # [block, count], immediate repeats counted
        self.block_counts: dict[int, int] = {}
        self.indirect: dict[tuple[int, int, int], list[Any]] = {}  # -> [count, assumed]
        self.unwalked: dict[int, int] = {}
        self.via: dict[int, int] = {}  # unwalked address -> the walked instruction before it
        self.last_walked = 0
        # cells some walked instruction writes: their image bytes are not what a run starts with
        self.program_writes: set[int] = set()
        for x in view.of("xref"):
            if x.data["kind"] != "read" and x.data.get("bounded"):
                for lo, hi in x.data["ranges"]:
                    if parse_hex(hi) - parse_hex(lo) <= 0x400:
                        self.program_writes.update(range(parse_hex(lo), parse_hex(hi)))
        self.known: set[int] = set()  # cells the context or the command line gave a value
        self.taken: dict[tuple[int, str], int] = {}  # (branch site, arm) -> count
        self.runs: list[Run] = []
        self.truncated = False

    # ---- seeding ------------------------------------------------------------------------------

    def seed(self, routine: int, context: str | None, sets: dict[str, int]) -> str:
        """Set registers, flags and tracked cells from one entry context; returns its id."""
        ctxs = contexts(self.view, routine)
        sets = {(hx(parse_hex(k)) if k.startswith("$") else k.upper()): v for k, v in sets.items()}
        if routine not in self.routines:
            raise SandboxError(f"{hx(routine)} is not a routine entry")
        chosen: Record | None = None
        if context is not None:
            for e in ctxs:
                if context in (e.id, e.id.split(":", 2)[-1], e.id.removeprefix("entry_state:")):
                    chosen = e
            if chosen is None:
                have = ", ".join(e.id.removeprefix("entry_state:") for e in ctxs) or "none"
                raise SandboxError(f"{hx(routine)} has no context {context}; its contexts: {have}")
        elif ctxs:
            chosen = ctxs[0]
        state: dict[str, str] = dict(chosen.data["state"]) if chosen is not None else {}
        m = self.m
        used: set[str] = set()

        def pick(name: str, default: int, why: str) -> int:
            key = next((k for k in sets if k.upper() == name.upper()), None)
            if key is not None:
                used.add(key)
                self._choice(name, state.get(name), sets[key], "command line")
                return sets[key]
            v, reason = concretise(state.get(name))
            if v is None:
                if name in state or not name.startswith("$"):
                    self._choice(name, state.get(name, "?"), default, why)
                return default
            if reason != "constant":
                self._choice(name, state[name], v, reason)
            return v

        m.a, m.x, m.y = (pick(r, 0, "unknown register: $00") for r in ("A", "X", "Y"))
        for f in FLAGS:
            m.flags[f] = pick(f.upper(), 0, "unknown flag: 0") & 1
        m.sp = pick("SP", 0xFD, "unknown stack pointer: $FD") & 0xFF
        for name in sorted(k for k in state if k.startswith("$")):
            a = parse_hex(name)
            if concretise(state[name])[0] is not None or name in sets:
                self.known.add(a)
            m.poke(a, pick(name, m.cell(a), "unknown cell: its image or seed byte"))
        for key, v in sets.items():
            if key in used:
                continue
            if not key.startswith("$"):
                raise SandboxError(f"--set {key}: not a register, flag or cell")
            self._choice(key.upper(), None, v, "command line")
            self.known.add(parse_hex(key))
            m.poke(parse_hex(key), v)
        return chosen.id if chosen is not None else ""

    def defined(self, a: int) -> bool:
        """The run really knows this cell: it wrote it, the context or the command line gave
        it, or it is an image byte no walked instruction ever writes."""
        m = self.m
        if a in m.log.written or a in self.known:
            return True
        return a in m.loaded and a not in self.program_writes

    def _choice(self, name: str, abstract: str | None, value: int, reason: str) -> None:
        self.choices.append(
            {"what": name, "abstract": abstract, "value": f"${value:02X}", "reason": reason}
        )

    # ---- running ------------------------------------------------------------------------------

    def call(self, routine: int, cells: list[int]) -> Run:
        """Run `routine` until it returns or the run must stop."""
        m = self.m
        m.pc, m.halted = routine, False
        depth = m.sp
        run = Run(routine, "", routine, 0, self._regs())
        run.cells_in = {c: self._cell(c) for c in cells}
        steps = 0
        reason, detail = "step_budget", ""
        try:
            while steps < self.max_steps:
                pc = m.pc
                if not m.executable(pc):
                    reason, detail = "no_byte", "no loaded byte and no ROM here"
                    break
                ins = m.fetch()
                mn = ins.mnemonic
                if mn in ("rts", "rti") and m.sp >= depth:
                    reason = "returned"
                    break
                self._note(pc)  # a JAM or BRK the walk never saw is worth knowing too
                if ins.info.jam:
                    reason = "jam"
                    break
                if mn == "brk":
                    reason = "brk"
                    break
                m.site = pc
                if mn == "jmp" and ins.mode == "ind" and ins.operand is not None:
                    cell = ins.operand
                    hi = (cell & 0xFF00) | ((cell + 1) & 0xFF)  # the 6502 page-wrap
                    t = m.peek(cell)[0] | m.peek(hi)[0] << 8
                    got = self.indirect.setdefault((pc, cell, t), [0, False])
                    got[0] += 1
                    got[1] = got[1] or not (self.defined(cell) and self.defined(hi))
                m.step()
                steps += 1
                if mn == "txs":
                    depth = max(depth, m.sp)  # (a stack reset: an RTS of its own calls is none)
                if ins.mode == "rel":
                    arm = "taken" if m.pc != ins.next else "fallthrough"
                    self.taken[pc, arm] = self.taken.get((pc, arm), 0) + 1
        except Stop as stop:
            reason, detail = stop.reason, stop.detail
            m.pc = stop.pc if stop.reason == "rom_missing" else m.pc
        run.exit, run.pc, run.steps, run.detail = reason, m.pc, steps, detail
        run.after = self._regs()
        run.cells_out = {c: self._cell(c) for c in cells}
        self.runs.append(run)
        return run

    def _cell(self, a: int) -> int:
        return self.m.cell(a)

    def decoded(self, a: int) -> Any:
        """The walked instruction at `a` as the image holds it, None when there is none."""
        if a not in self.ins:
            return None
        from rc64.cpu.decode import decode  # noqa: PLC0415

        return decode(self.img.read, a)

    def _regs(self) -> dict[str, int]:
        m = self.m
        return {"A": m.a, "X": m.x, "Y": m.y, "SP": m.sp, **{f.upper(): m.flags[f] for f in FLAGS}}

    def _note(self, pc: int) -> None:
        if pc in self.ins:
            self.last_walked = pc
        elif self.m.layer(pc) == "ram":
            self.unwalked[pc] = self.unwalked.get(pc, 0) + 1
            self.via.setdefault(pc, self.last_walked)
        b = self.block_of.get(pc)
        if b != pc:
            return
        self.block_counts[b] = self.block_counts.get(b, 0) + 1
        if self.path and self.path[-1][0] == b:
            self.path[-1][1] += 1
        elif len(self.path) < PATH_MAX:
            self.path.append([b, 1])
        else:
            self.truncated = True

    # ---- the report ---------------------------------------------------------------------------

    def report(self, sequence: list[Step], context_id: str) -> dict[str, Any]:
        log = self.m.log
        diff = [
            {
                "addr": hx(a),
                "before": f"${b:02X}",
                "after": f"${v:02X}",
                "sites": [hx(s) for s in sorted(sites)],
            }
            for a, (b, v, sites) in sorted(log.writes.items())
            if b != v
        ]
        reads: list[dict[str, Any]] = []
        for a in sorted(log.reads):
            assumed = log.reads[a]
            if reads and reads[-1]["_end"] == a and reads[-1]["assumed"] == assumed:
                reads[-1]["_end"] = a + 1
            else:
                reads.append({"start": hx(a), "_end": a + 1, "assumed": assumed})
        for r in reads:
            r["end"] = hx(r.pop("_end"))
        last = self.runs[-1]
        out: dict[str, Any] = {
            "authority": "observed",
            "source": "sandbox",
            "sequence": [{"routine": f"r:{hx(s.routine)}", "times": s.times} for s in sequence],
            "context": context_id.removeprefix("entry_state:"),
            "seeding": self.choices,
            "exit": {
                "reason": last.exit,
                "pc": hx(last.pc),
                "steps": sum(r.steps for r in self.runs),
            },
            "runs": [
                {
                    "routine": f"r:{hx(r.routine)}",
                    "exit": r.exit,
                    "pc": hx(r.pc),
                    "steps": r.steps,
                    **({"detail": r.detail} if r.detail else {}),
                }
                for r in self.runs
            ],
            "registers": {
                k: (f"${v:02X}" if k in ("A", "X", "Y", "SP") else v) for k, v in last.after.items()
            },
            "memory": diff,
            "reads": reads,
            "path": [{"block": hx(b), "count": n} for b, n in self.path],
            "indirect": [
                {
                    "site": hx(s),
                    "cell": hx(c),
                    "target": hx(t),
                    "count": n,
                    **({"assumed": True} if assumed else {}),
                }
                for (s, c, t), (n, assumed) in sorted(self.indirect.items())
            ],
            "unwalked": [hx(a) for a in sorted(self.unwalked)],
        }
        if self.truncated:
            out["path_truncated"] = True
        if last.exit == "step_budget" and self.block_counts:
            hot = max(sorted(self.block_counts), key=lambda b: self.block_counts[b])
            out["exit"]["hottest_block"] = hx(hot)
            out["exit"]["hottest_count"] = self.block_counts[hot]
        return out


def run(
    view: Records,
    img: Image,
    sequence: list[Step],
    context: str | None = None,
    sets: dict[str, int] | None = None,
    max_steps: int = MAX_STEPS,
    check: bool = False,
) -> dict[str, Any]:
    """Run the sequence on one machine and return the report (a JSON-ready dict). With `check`
    the report carries `check`: the disagreements with the analysis, empty when it agrees."""
    from rc64.trace.check import disagreements, summary_cells  # noqa: PLC0415

    if not sequence:
        raise SandboxError("nothing to run")
    box = Sandbox(view, img, max_steps)
    ctx_id = box.seed(sequence[0].routine, context, dict(sets or {}))
    done = False
    for step in sequence:
        if step.routine not in box.routines:
            raise SandboxError(f"{hx(step.routine)} is not a routine entry")
        for _ in range(step.times):
            got = box.call(step.routine, summary_cells(view, step.routine))
            if got.exit != "returned":
                done = True
                break
        if done:
            break
    rep = box.report(sequence, ctx_id)
    if check:
        rep["check"] = disagreements(view, box)
    return rep


def run_key(sha256: str, report: dict[str, Any]) -> str:
    """The digest a saved run is filed under: the input, the routines, the context and the
    seeding choices."""
    blob = json.dumps(
        [sha256, report["sequence"], report["context"], report["seeding"]],
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(blob.encode()).hexdigest()[:12]
