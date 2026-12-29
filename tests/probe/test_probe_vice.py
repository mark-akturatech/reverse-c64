"""The `vice` backend (probe-vice design V3 to V5) against the fake monitor: the program is run
beforehand on rc64's own machine and its CPU history served as VICE's (`fake_monitor.Canned`),
with undump, dump, checkpoints and the display answered here. No emulator, no display."""

from __future__ import annotations

import json
import struct
import sys
from pathlib import Path
from typing import Any

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "trace"))
import fake_monitor as fm  # noqa: E402
from emulator_trap import no_emulator  # noqa: E402, F401
from fake_monitor import Canned, FakeMonitor, reply  # noqa: E402

from conftest import needs_kickass  # noqa: E402
from programs import assembled  # noqa: E402
from rc64.load import vsf  # noqa: E402
from rc64.probe import backends, session, vice_backend  # noqa: E402
from rc64.probe.backends import BackendError, StepRequest  # noqa: E402
from rc64.probe.machine import TIMED, Machine  # noqa: E402
from rc64.store.workspace import Workspace  # noqa: E402
from rc64.trace import inputs  # noqa: E402
from rc64.trace.vice import capture, display  # noqa: E402
from rc64.trace.vice import monitor as m  # noqa: E402

pytestmark = needs_kickass
W, H, XO, YO = 504, 312, 104, 51


class ProbeCanned(Canned):
    """Canned, with what the probe asks beyond the recorder: undump, dump (a snapshot of the
    canned memory and registers), exec and store checkpoints (an advance stops at them), the
    banks and the display."""

    def __init__(self, *a: Any, **kw: Any) -> None:
        super().__init__(*a, **kw)
        self.undumped: list[str] = []
        self.execs: set[int] = set()
        self.stores: list[tuple[int, int]] = []

    def _stop(self, count: int) -> int:
        """The instructions an advance of `count` runs before a checkpoint stops it."""
        hits = {n for n, a, _v in self.log for lo, hi in self.stores if lo <= a <= hi}
        end = min(len(self.items) - 1, self.at + count)
        for i in range(self.at + 1, end + 1):
            if self.items[i][1] in self.execs or i in hits:
                return i - self.at
        return count

    def __call__(self, ctype: int, body: bytes) -> list[Any]:
        if ctype == m.UNDUMP:
            self.undumped.append(body[1:].decode())
        if ctype == m.CHECKPOINT_SET:
            lo, hi, _st, _en, op, _tm = struct.unpack("<HHBBBB", body[:8])
            if op == m.EXEC:
                self.execs.add(lo)
            else:
                self.stores.append((lo, hi))
            return [reply(m.CHECKPOINT_INFO, struct.pack("<I", len(self.stores) + 1) + bytes(20))]
        if ctype == m.BANKS_AVAILABLE:
            out = struct.pack("<H", 2)
            for bid, name in ((0, b"cpu"), (1, b"ram")):
                out += bytes([3 + len(name)]) + struct.pack("<H", bid) + bytes([len(name)]) + name
            return [reply(m.BANKS_AVAILABLE, out)]
        if ctype == m.DISPLAY_GET:
            pix = bytes((x // 8) & 15 for _y in range(H) for x in range(W))
            fields = struct.pack("<HHHHHHB", W, H, XO, YO, 320, 200, 8)
            body_out = struct.pack("<I", 13) + fields + struct.pack("<I", len(pix)) + pix
            return [reply(m.DISPLAY_GET, body_out)]
        if ctype == m.ADVANCE:
            (count,) = struct.unpack_from("<H", body, 1)
            body = body[:1] + struct.pack("<H", self._stop(count))
        return list(super().__call__(ctype, body))


def kernal() -> dict[str, bytes]:
    from test_machine_recorder import standin_kernal  # noqa: PLC0415

    return standin_kernal()


def canned(frames: int = 45, **kw: Any) -> tuple[ProbeCanned, dict[str, int], Machine]:
    prg, syms = assembled("probe_frames")
    can = ProbeCanned(prg, kernal(), frames, **kw)
    r = can._regs(0)
    cpu = {"a": r[0], "x": r[1], "y": r[2], "pc": r[3], "sp": r[4], "p": r[5]}
    start = Machine.from_snapshot(vsf.build(can.start_memory, cpu))
    start.timed = b"\x00" * 12
    return can, syms, start


def step(can: ProbeCanned, start: Machine, req: StepRequest, tmp: Path) -> backends.StepOutcome:
    with FakeMonitor(handler=can) as fake:
        return vice_backend.run(fake.connect(), start, req, {}, tmp, cycles=fm.CYCLES)


def test_a_step_watches_frames_and_saves_the_machine_vice_left(tmp_path: Path) -> None:
    can, syms, start = canned()
    lives = syms["lives"]
    req = StepRequest(frames=45, options={"watch": [f"lives=${lives:04X}"]})
    out = step(can, start, req, tmp_path)
    res = out.result
    assert res["stop"]["reason"] == "frames" and res["frames"] == 45
    # VICE got the machine without the module only rc64's timed machine reads
    assert can.undumped == [str(tmp_path / "in.vsf")]
    assert TIMED not in vsf.parse((tmp_path / "in.vsf").read_bytes()).modules
    assert out.machine.timed is None and out.machine.ram[lives] == 2
    (tl,) = res["timeline"]
    (f,) = tl["frames"]
    assert (f["old"], f["new"]) == ("$03", "$02") and f["frame"] == 41
    assert res["watch_mode"] == {"lives": "frame_end"}
    # what ran: the loop and the handler, and the handler's RTI back into the loop
    starts = set(res["starts"])
    assert f"${syms['loop']:04X}" in starts and f"${syms['irq']:04X}" in starts
    (rti,) = [t for t in res["transfers"] if t["kind"] == "rti"]
    assert rti["targets"] and all(
        syms["loop"] <= int(t[1:], 16) < syms["irq"] for t in rti["targets"]
    )
    assert any(int(r["start"][1:], 16) <= lives <= int(r["end"][1:], 16) for r in res["written"])
    assert res["start_pc"] == f"${start.cpu['pc']:04X}" and res["assumed"] == []
    # the picture is VICE's display, cropped to the rendered picture's size
    assert out.picture is not None and out.picture.startswith(b"\x89PNG")
    from rc64.render import png  # noqa: PLC0415

    w, h, _pix = png.read(out.picture)
    assert (w, h) == (384, 272)


def test_an_exact_watch_stops_at_the_write(tmp_path: Path) -> None:
    can, syms, start = canned()
    lives = syms["lives"]
    req = StepRequest(
        frames=45,
        options={"watch": [f"lives=${lives:04X}"], "until": ["lives"], "exact": ["lives"]},
    )
    res = step(can, start, req, tmp_path).result
    assert can.stores == [(lives, lives)]
    assert res["stop"]["reason"] == "watch lives" and res["watch_mode"] == {"lives": "exact"}
    (f,) = res["timeline"][0]["frames"]
    assert f["frame"] == 41  # (as the machine backend counts it: spec "A watch stops the step")
    dec = next(a for a in range(syms["irq"], syms["done"]) if can.start_memory[a] == 0xCE)
    assert f["pc"] == f"${dec:04X}"  # the writing instruction, not a frame end


def test_a_pc_condition_sets_a_checkpoint(tmp_path: Path) -> None:
    can, syms, start = canned()
    irq = syms["irq"]
    res = step(can, start, StepRequest(frames=5, options={"until": [f"pc=${irq:04X}"]}), tmp_path)
    assert can.execs == {irq}
    assert res.result["stop"]["reason"] == f"pc ${irq:04X}" and res.machine.cpu["pc"] == irq


class Undumped(ProbeCanned):
    """VICE after an undump: the history still holds what ran before it, and the snapshot's
    clock is far ahead of those items' (owner run: a 300-frame step stopped at "frame 648")."""

    SHIFT = 648 * fm.CYCLES
    STALE = [({0: 0, 1: 0, 2: 0, 3: 0x8064 + i % 2, 4: 0xF0, 5: 0x20}, 314_488 + 2 * i, b"\xea")
             for i in range(4)]  # fmt: skip

    def _history(self, count: int) -> bytes:
        n = min(count, self.size, self.at)
        out = []
        for i in range(self.at - n, self.at):
            clock, pc, _a, _x, _y, _sp, raw = self.items[i]
            regs = dict(self._regs(i))
            regs[3] = pc
            out.append((regs, clock + self.SHIFT, raw))
        return fm.history_body((self.STALE + out)[-count:] if count > n else out)


def test_frames_count_from_the_steps_first_instruction_after_the_undump(tmp_path: Path) -> None:
    can, syms, start = canned()
    lives = syms["lives"]
    req = StepRequest(frames=45, options={"watch": [f"lives=${lives:04X}"]})
    want = step(can, start, req, tmp_path).result
    late = Undumped(assembled("probe_frames")[0], kernal(), 45)
    got = step(late, start, req, tmp_path).result
    assert got["frames"] == 45 and got["stop"] == want["stop"]
    assert got["timeline"] == want["timeline"]  # (lives drops at frame 41, as without the jump)


def test_keys_and_port_2_are_held_in_the_machine(tmp_path: Path) -> None:
    """Keys and port 2's stick are held in the machine VICE loads back at their frame (its
    KEYBOARD and JOYSTICK0 modules): no key event, nothing typed, no joyport command."""
    can, syms, start = canned(8)
    script = {
        "format": 1,
        "events": [
            {"frame": 1, "keys_down": ["lshift", "a"], "joy2": ["right"]},
            {"frame": 3, "keys_up": ["a"], "joy2": ["right", "fire"]},
            {"frame": 4, "joy2": []},
        ],
    }
    step(can, start, StepRequest(frames=6, input=script), tmp_path)
    k = inputs.KEYS
    assert can.held == [
        (0, frozenset(), 0),  # (the step's machine, nothing held: `vsf.released`)
        (0, frozenset({k["lshift"], k["a"]}), 8),
        (2, frozenset({k["lshift"]}), 0x18),
        (3, frozenset({k["lshift"]}), 0),
    ]
    assert can.joy == [] and can.keys == []
    assert not [d for d in can.devices if d[1].startswith("JoyPort")]


def test_return_and_unknown_exact_watches_are_refused(tmp_path: Path) -> None:
    can, _syms, start = canned(2)
    with pytest.raises(BackendError, match="--until return needs the stack pointer"):
        step(can, start, StepRequest(frames=1, options={"until": ["return"]}), tmp_path)
    with pytest.raises(BackendError, match="--exact x: not a watch"):
        step(can, start, StepRequest(frames=1, options={"exact": ["x"]}), tmp_path)


# ---- through the session ------------------------------------------------------------------


class FakeDisplay:
    def __init__(self, can: ProbeCanned) -> None:
        self.fake = FakeMonitor(handler=can)
        self.timed_out = False
        self.sent: list[Any] = []

    def __call__(self, limit: float) -> FakeDisplay:
        self.limit = limit
        return self

    def __enter__(self) -> FakeDisplay:
        return self

    def __exit__(self, *exc: object) -> None:
        self.fake.close()

    def start(self) -> int:
        return 77

    def start_vice(self, argv: list[str], port: int) -> m.Monitor:
        self.argv = argv
        return self.fake.connect()


def test_a_vice_session_steps_and_its_result_is_observed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    can, syms, _start = canned(4)
    fake = FakeDisplay(can)
    monkeypatch.setattr(display, "missing", list)
    monkeypatch.setattr(display, "Display", fake)
    monkeypatch.setattr(capture, "find", lambda: "/usr/bin/x64sc")
    monkeypatch.setattr(capture, "CYCLES", fm.CYCLES)
    monkeypatch.setattr(vice_backend.run, "__defaults__", (fm.CYCLES,))
    prg = tmp_path / "p.prg"
    prg.write_bytes(assembled("probe_frames")[0])
    ws = Workspace(tmp_path / "ws")
    ws.init(prg, "prg", 0x0801, [])
    st = tmp_path / "s.json"
    st.write_text(json.dumps({"base": {"kind": "post_boot"}, "overrides": []}))
    s = session.start(ws, st, "vice", "v")
    res = session.step(s, StepRequest(frames=3, time_limit=30.0))
    assert (res["backend"], res["authority"]) == ("vice", "observed")
    (v,) = res["variants"]
    assert v["picture"] == {"file": "steps/0001-0.png", "kind": "captured"}
    assert v["stop"]["reason"] == "frames" and v["starts"]
    assert fake.limit == 30.0 and "-warp" in fake.argv and "+sound" in fake.argv
    assert (s.dir / "steps" / "0001-0.png").read_bytes().startswith(b"\x89PNG")
    assert not list(tmp_path.glob("rc64-probe-*"))


class Lagging(ProbeCanned):
    """VICE with one stop event more than the backend waited for: every wait gives the event of
    the slice before, so the event's address is not where the machine is."""

    def __call__(self, ctype: int, body: bytes) -> list[Any]:
        out = super().__call__(ctype, body)
        if ctype == m.CHECKPOINT_SET:
            return [fm.event(m.STOPPED, fm.pc_body(0x0800)), *out]
        return out


def test_a_pc_condition_stops_the_machine_there(tmp_path: Path) -> None:
    """The stop, the machine and the watches are the ones of the address asked for, not of the
    slice after it or the frame end before it."""
    _can, syms, start = canned()
    after = syms["irq"] + 4  # (after PHA and INC frames, in the middle of a frame)
    prg, _syms = assembled("probe_frames")
    lag = Lagging(prg, kernal(), 45)
    opts = {"until": [f"pc=${after:04X}"], "watch": [f"frames=${syms['frames']:04X}"]}
    out = step(lag, start, StepRequest(frames=45, options=opts), tmp_path)
    assert out.result["stop"]["reason"] == f"pc ${after:04X}"
    assert out.machine.cpu["pc"] == after
    assert out.result["timeline"][0]["value"] == "$01"  # (counted in this very frame)


class Stuck(ProbeCanned):
    """A CPU that hit a jam opcode in the middle of a frame, with no jam event for it."""

    def _stop(self, count: int) -> int:
        return min(count, max(0, 700 - self.at))

    def __call__(self, ctype: int, body: bytes) -> list[Any]:
        out = super().__call__(ctype, body)
        if ctype == m.MEM_GET and body[1:3] == body[3:5]:
            return [reply(m.MEM_GET, struct.pack("<H", 1) + b"\x12")]
        return out


def test_a_stuck_cpu_is_a_jam(tmp_path: Path) -> None:
    prg, _syms = assembled("probe_frames")
    can, start = Stuck(prg, kernal(), 45), canned()[2]
    stop = step(can, start, StepRequest(frames=45), tmp_path).result["stop"]
    assert stop["reason"] == "jam" and stop["detail"].startswith("at $")
