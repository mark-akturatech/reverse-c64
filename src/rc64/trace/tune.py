"""A SID tune on the machine recorder: the player harness a PSID or RSID file does not hold.

Per song (1 to the tune's `songs`), from the tune loaded into the post-boot machine afresh,
as a player loads it: `init` is called with the song number less one in A (phase `init.N`),
then `play` once a frame for `frames` frames (phase `play.N`), as the player's interrupt
would. A tune without a play address installs its own interrupt: after its init the machine
runs `frames` frames with its interrupts. Calls run with I set; a call that does not return in
`CALL_STEPS` steps ends the song (named in the trace's stop detail).

The return into the harness is a stack slot the recorder knows it pushed, so the RTS that
ends a call is no transfer; the harness itself executes nothing, so the trace holds only what
the tune ran, read and wrote: a memory map of the player (code, work cells, music data).
"""

from __future__ import annotations

import copy

from rc64.load import sid
from rc64.trace.recorder import Recorder, RecordError, _Stop
from rc64.trace.timed import FRAME

CALL_STEPS = 200_000  # one init or play call (a long init builds tables)
HARNESS = (0x0334, 0x02A7, 0xCFF0, 0xFFF0)  # where calls return to: the first one not loaded


class TuneRecorder(Recorder):
    def _boot(self, prg: bytes, start: int, basic: bool) -> None:
        """A player loads the tune into the machine as it is: no `RUN`."""

    def load_tune(self, data: bytes) -> dict[str, int]:
        try:
            tune, load, body = sid.parse(data)
        except sid.SidError as exc:
            raise RecordError(str(exc)) from exc
        prg = bytes([load & 0xFF, load >> 8]) + body
        self.load_prg(prg, int(tune["init"]))
        self.flags["i"] = 1
        return tune

    def _call(self, addr: int, a: int, home: int) -> str:
        """Run `addr` as a subroutine with A = `a` until it returns to `home`; '' or why not."""
        self.a, self.pc = a & 0xFF, addr
        self.flags["i"] = 1
        ret = home - 1
        self.ram[0x100 + self.sp] = ret >> 8
        self.ram[0x100 + (self.sp - 1 & 0xFF)] = ret & 0xFF
        self.mem[0x100 + self.sp] = ret >> 8
        self.mem[0x100 + (self.sp - 1 & 0xFF)] = ret & 0xFF
        self.ret_slots[0x100 + (self.sp - 1 & 0xFF)] = home
        self.sp = self.sp - 2 & 0xFF
        prev = self.pc
        try:
            for _ in range(CALL_STEPS):
                pc = self.pc
                if pc == home:
                    return ""
                self._check(pc, prev)
                ins = self.fetch()
                self.note_exec(pc, ins.length, (self.a, self.x, self.y, self.sp, self.ram[1]))
                self.site = prev = pc
                info = ins.info
                sp0 = self.sp
                if info.mnemonic == "jsr":
                    self.jsr_fetch = pc + 2 & 0xFFFF
                patched = self.patched(pc, info.mnemonic, info.mode)
                self.step()
                self.jsr_fetch = -1
                if info.jam:
                    return f"jam at ${pc:04X}"
                self.settle(
                    pc, info.mnemonic, info.mode, ins.operand, sp0, self.pc, patched, self.ram[1]
                )
        except _Stop as stop:
            return f"{stop.reason}: {stop.detail}"
        return f"${addr:04X} did not return in {CALL_STEPS:,} steps"


def record_tune(m: TuneRecorder, data: bytes, frames: int) -> tuple[str, int, str]:
    """Every song's init and play on `m`; (reason, pc, detail) as `run_frames` gives them."""
    tune = m.load_tune(data)
    home = next((h for h in HARNESS if not m.loaded[h]), None)
    if home is None:
        raise RecordError("the tune leaves no free address for the harness to return to")
    start = {k: copy.copy(getattr(m, k)) for k in ("ram", "mem", "io", "colour", "flags")}
    regs = (m.sp, m.port, m.cia1_mask)
    notes: list[str] = []
    for song in range(1, max(1, int(tune["songs"])) + 1):
        for k, v in start.items():
            setattr(m, k, copy.copy(v))
        m.sp, m.port, m.cia1_mask = regs
        m.ret_slots.clear()
        m.enter(f"init.{song}")
        why = m._call(int(tune["init"]), song - 1, home)
        if why:
            notes.append(f"song {song} init: {why}")
            continue
        m.enter(f"play.{song}")
        if not tune["play"]:
            m.flags["i"] = 0
            m.frame = m.steps // FRAME
            reason, _pc, detail = m.run_frames(m.frame + frames)
            if reason != "frames":
                notes.append(f"song {song} play: {reason} {detail}")
            continue
        for _ in range(frames):
            m.frame += 1
            why = m._call(int(tune["play"]), 0, home)
            if why:
                notes.append(f"song {song} play: {why}")
                break
    return "frames", m.pc, "; ".join(notes)
