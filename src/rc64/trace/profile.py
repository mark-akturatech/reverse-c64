"""Profile runs: what the program did, per instruction start and per writing site, when it ran
on rc64's timed machine under an input script. No
emulator is started. The profile is not a trace: it is saved apart (`.rc64/profile/`,
`rc64.trace.profile_store`) and only the finish pass `run_profile` reads it.

`Profiler` is the machine recorder (`rc64.trace.recorder.Recorder`: the same loading, boot,
stops and input pins) with its own bookkeeping in place of the trace model:

- per executed instruction start outside the ROMs: how often it ran and the frames it ran in
  (as frame ranges);
- per control transfer (`JSR`, `JMP`, `JMP (ind)`, an `RTS`/`RTI` to an address nothing
  pushed, `BRK`, an interrupt entry through its vector): site, target, kind and count. A
  transfer from ROM code into ROM code is not kept (an interrupt entry always is);
- per writing site, the cells it wrote, sorted by what the VIC and SID showed at that moment:
the displayed screen matrix, colour RAM, the displayed bitmap (character cells), the
  sprite pointers and the data blocks of the enabled sprites (by sprite number), the sprite
  registers (by sprite number and group), the other VIC registers, and the SID's voices,
  filter and volume. Other RAM writes are not kept. A write made by ROM code counts for the
  last program instruction that ran before it, marked `via_rom`; an interrupt clears that
  instruction, so the KERNAL's own interrupt work is kept under `rom`, and its `RTI` gives
  back the interrupted one (ROM code the main line called, interrupted, writes for its caller);
- pictures at frame ends: every `INTERVAL` frames, when the display mode changes, and
  at the run's end, rendered by `rc64.probe.picture`. A picture equal to the one before it is
  counted, not saved; at most `CAP` a script. The picture shows the registers at the frame's
  end (no raster effects);
- what the display was made of: per glyph, sprite and screen cell shown
  its mode, its colours and the image address its bytes came from (`rc64.trace.display`).
"""

from __future__ import annotations

from typing import Any

from rc64.analyze.state.banking import layer
from rc64.analyze.util import hx
from rc64.probe import picture
from rc64.render import png
from rc64.trace import display, inputs, keyscan, recorder
from rc64.trace.fold import ANY
from rc64.trace.recorder import Recorder
from rc64.trace.timed import ROM_AREAS, Timed
from rc64.trace.tune import TuneRecorder, record_tune

FORMAT = 2
FRAMES = 500  # default frames per script
SEED = 64  # the joystick script's seed
SCRIPTS = ("idle", "joystick", "fire", "keys")
INTERVAL = 50  # frames between interval pictures
CAP = 24  # pictures saved per script
REACH = 8  # a `keys` run that found tested keys may run this many times the frames asked
PATIENCE = 5  # ... and stops after this many times the frames asked with no new code
LONG_RUN = 1000  # a run allowed more frames spaces its pictures to a twentieth of them

# the RAM class map
SCREEN, POINTER, SPRITE, BITMAP = 1, 2, 3, 4
CLASS_NAMES = {SCREEN: "screen", POINTER: "sprite_pointer", SPRITE: "sprite_data", BITMAP: "bitmap"}
# sprite registers shared by the eight sprites: the bits that changed name the sprites
SHARED = {0x10: "position", 0x15: "enable", 0x17: "expand", 0x1B: "priority", 0x1C: "multicolour",
          0x1D: "expand"}  # fmt: skip
REFRESH = frozenset({0x11, 0x15, 0x16, 0x18})  # VIC registers that move what is displayed
SID_PARTS = ("voice1",) * 7 + ("voice2",) * 7 + ("voice3",) * 7 + ("filter",) * 3 + ("volume",)
CONTROL = frozenset({"jsr", "jmp", "rts", "rti", "brk"})


def script(name: str, frames: int) -> inputs.Script:
    """A profile script by name: `idle`, `joystick` (random port 2, seed `SEED`), `fire` or
    `keys` (SPACE, RETURN, F1, Y and fire pressed in turn: what the run presses when the
    program's memory tests no key, see `Profiler.keys_at`)."""
    if name == "idle":
        return inputs.idle_script()
    if name == "fire":
        return inputs.fire_script()
    if name == "joystick":
        return inputs.random_script(SEED, frames)
    if name == "keys":
        return inputs.keys_script(frames)
    raise ValueError(f"no profile script {name!r} (scripts: {', '.join(SCRIPTS)})")


def mode(vic: bytes | bytearray) -> str:
    """The display mode the VIC's registers select."""
    d011, d016 = vic[0x11], vic[0x16]
    if not d011 & 0x10:
        return "blank"
    ecm, bmm, mcm = bool(d011 & 0x40), bool(d011 & 0x20), bool(d016 & 0x10)
    if ecm and (bmm or mcm):
        return "invalid"
    if bmm:
        return "bitmap multicolour" if mcm else "bitmap hires"
    if ecm:
        return "extended colour"
    return "text multicolour" if mcm else "text hires"


class _Screen:
    """The profiler's chips as `rc64.probe.picture` reads them."""

    def __init__(self, m: Profiler) -> None:
        self.ram = m.ram
        self.vic = bytes(m.io[0:0x40])
        self.colour = m.colour
        self.cia2 = bytes(m.io[0xD00:0xD10])


class Profiler(Recorder):
    def __init__(
        self,
        rom: dict[str, bytes],
        script: inputs.Script | None = None,
        cart: dict[int, bytes] | None = None,
        lines: tuple[int, int] = (1, 1),
    ) -> None:
        self.phases: list[tuple[str, int]] = []
        self.counts = [0] * 0x10000
        self.ranges: dict[int, list[list[int]]] = {}
        self.cur: set[int] = set()
        self.cur_frame = 0
        self.transfers: dict[tuple[int, int, str], int] = {}
        self.writes: dict[int, dict[str, Any]] = {}
        self.via_rom: set[int] = set()
        self.wsite = -1  # the program instruction a write counts for (-1: the ROM's own)
        self.via = False
        self.saved: list[tuple[int, bool]] = []  # the write site an interrupt interrupted
        self.rom_steps = 0
        self.cls = bytearray(0x10000)
        self.sprite_of: dict[int, int] = {}  # 64-byte block -> sprites showing it (bits)
        self.screen = self.bitmap = 0
        self.romp = [False] * 16
        self.io_w = True
        self.pictures: list[dict[str, Any]] = []
        self.images: dict[str, bytes] = {}
        self.equal = self.capped = 0
        self.shoot = True
        self.pic_mode = ""
        self.last_pix: list[bytearray] | None = None
        self.label = "run"  # the script's name, for picture files
        # the `keys` run: at frame `keys_at` the program's memory is read
        # for the keys it tests; with any, they are pressed once each and the run may reach on
        self.keys_at: int | None = None
        self.base = self.allowed = 1 << 30  # frames asked, frames allowed
        self.reach = 0  # frames a reaching run may go on to
        self.interval = INTERVAL
        self.used: inputs.Script | None = None  # the script the run switched to
        self.last_new = 0  # the last frame an instruction start ran for the first time
        self.display = display.Display()
        self.hold = False  # an indirect store runs: its pointer reads move no data
        self.line: int | None = None  # the raster line the last raster interrupt came at
        self.raster_frame = -1  # the frame that interrupt was taken in
        super().__init__(rom, script, cart, lines)

    # ---- what the CPU sees ----------------------------------------------------------------------

    def _view(self) -> None:
        super()._view()
        self.romp = [p in ROM_AREAS for p in self.pages]
        self.io_w = layer(self.port, 0xD000, "write") == "io"

    def refresh(self) -> None:
        """Where the displayed screen, bitmap, sprite pointers and data are, from CIA 2's port
        A and the VIC's registers as they are now."""
        cls = self.cls
        cls[:] = bytes(0x10000)
        base = picture.bank(_Screen(self))
        vic = self.io
        self.screen = base + (vic[0x18] >> 4) * 0x400
        self.bitmap = base + (vic[0x18] & 8) * 0x400
        cls[self.screen : self.screen + 1000] = bytes([SCREEN]) * 1000
        cls[self.screen + 0x3F8 : self.screen + 0x400] = bytes([POINTER]) * 8
        if vic[0x11] & 0x20:
            cls[self.bitmap : self.bitmap + 8000] = bytes([BITMAP]) * 8000
        self.sprite_of = {}
        for n in range(8):
            if vic[0x15] >> n & 1:
                blk = base + self.ram[self.screen + 0x3F8 + n] * 64
                self.sprite_of[blk >> 6] = self.sprite_of.get(blk >> 6, 0) | 1 << n
                cls[blk : blk + 63] = bytes([SPRITE]) * 63
        if base in (0x0000, 0x8000):  # the VIC sees the character ROM at $1000-$1FFF here
            cls[base + 0x1000 : base + 0x2000] = bytes(0x1000)

    # ---- writes ---------------------------------------------------------------------------------

    def _put(self, kind: str, item: Any) -> None:
        site = self.wsite
        got = self.writes.get(site)
        if got is None:
            got = self.writes[site] = {}
        got.setdefault(kind, set()).add(item)
        if self.via and site >= 0:
            self.via_rom.add(site)

    def write(self, addr: int, value: int) -> None:
        a = addr & 0xFFFF
        value &= 0xFF
        if 0xD000 <= a < 0xE000 and self.io_w:
            self._io(a, value)
        else:
            Timed.write(self, a, value)  # (no trace bookkeeping)
            self.display.wrote(a, value, self.steps)
            c = self.cls[a]
            if c:
                self._ram(c, a)
        self.written[a] = 1
        if 0x100 <= a < 0x200 and self.ret_slots:
            self.ret_slots.pop(a, None)
            self.ret_slots.pop(a - 1, None)

    def _ram(self, c: int, a: int) -> None:
        if c == SCREEN:
            self._put("screen", a - self.screen)
        elif c == BITMAP:
            off = a - self.bitmap
            self._put("bitmap", off // 320 * 40 + off % 320 // 8)
        elif c == POINTER:
            self._put("sprite_pointer", a - self.screen - 0x3F8)
            self.refresh()
        else:
            bits = self.sprite_of.get(a >> 6, 0)
            for n in range(8):
                if bits >> n & 1:
                    self._put("sprite_data", n)

    def _io(self, a: int, value: int) -> None:
        old = 0
        if a < 0xD400:
            old = self.io[a & 0x3F]
        Timed.write(self, a, value)
        if a < 0xD400:
            r = a & 0x3F
            if r < 0x10:
                self._put("sprite", (r >> 1, "position"))
            elif r in SHARED:
                for n in range(8):
                    if (old ^ value) >> n & 1:
                        self._put("sprite", (n, SHARED[r]))
            elif 0x27 <= r <= 0x2E:
                self._put("sprite", (r - 0x27, "colour"))
            elif r < 0x2F:
                self._put("vic", 0xD000 + r)
            if r in REFRESH:
                self.refresh()
        elif a < 0xD800:
            r = a & 0x1F
            if r < len(SID_PARTS):
                self._put("sid", SID_PARTS[r])
        elif a < 0xDC00:
            off = a - 0xD800 & 0x3FF
            if off < 1000:
                self._put("colour", off)
        elif 0xDD00 <= a < 0xDE00 and (a & 0x0F) in (0, 2):
            self.refresh()

    def read(self, addr: int) -> int:
        v = Timed.read(self, addr)  # (no trace bookkeeping)
        if not self.hold:
            page = self.pages[addr >> 12 & 15]
            if page == "ram":
                self.display.last[v] = (self.display.origin[addr & 0xFFFF], self.steps)
            elif page == "charrom":
                self.display.last[v] = (display.ROM + (addr & 0x0FFF), self.steps)
            elif page in ("roml", "romh"):
                self.display.last[v] = (addr & 0xFFFF, self.steps)
        return v

    # ---- instructions and transfers -------------------------------------------------------------

    def enter(self, name: str) -> None:
        super().enter(name)
        self.phases.append((name, self.frame))

    def note_exec(self, pc: int, n: int, state: tuple[int | None, ...]) -> None:
        if self.frame != self.cur_frame:
            self._flush()
        if self.romp[pc >> 12]:
            self.rom_steps += 1
            self.via = True
            self.hold = self.mem[pc] in display.INDIRECT_STORES
            return
        self.wsite = pc
        self.via = False
        self.hold = self.mem[pc] in display.INDIRECT_STORES
        self.counts[pc] += 1
        self.cur.add(pc)

    def _flush(self) -> None:
        f = self.cur_frame
        known = len(self.ranges)
        for pc in self.cur:
            r = self.ranges.get(pc)
            if r is None:
                self.ranges[pc] = [[f, f]]
            elif r[-1][1] == f - 1:
                r[-1][1] = f
            else:
                r.append([f, f])
        if len(self.ranges) != known:
            self.last_new = f
        self.cur = set()
        self.cur_frame = self.frame

    def _xfer(self, site: int, target: int, kind: str) -> None:
        if kind != "irq" and self.romp[target >> 12] and self.romp[site >> 12]:
            return
        k = (site, target, kind)
        self.transfers[k] = self.transfers.get(k, 0) + 1

    def settle(
        self,
        pc: int,
        mn: str,
        mode: str,
        operand: int | None,
        sp0: int,
        nxt: int | None,
        patched: bool,
        port: int | None,
    ) -> None:
        if mn not in CONTROL or nxt is None:
            return
        if mn == "jsr":
            self.ret_slots[0x100 + (sp0 - 1 & 0xFF)] = pc + 3 & 0xFFFF
            self._xfer(pc, nxt, "jsr")
        elif mn == "jmp":
            self._xfer(pc, nxt, "jmp" if mode == "abs" else "jmp_ind")
        elif mn == "brk":
            self.ret_slots[0x100 + (sp0 - 1 & 0xFF)] = pc + 2 & 0xFFFF
            self._xfer(pc, nxt, "brk")
            self.wsite = -1
        else:
            slot = 0x100 + (sp0 + (1 if mn == "rts" else 2) & 0xFF)
            pushed = self.ret_slots.pop(slot, None)
            if pushed != nxt and pushed != ANY:
                self._xfer(pc, nxt, mn)
            elif mn == "rti" and self.saved:
                self.wsite, self.via = self.saved.pop()  # back in the interrupted code

    def _sample(self, band: display.Band) -> None:
        if self.frame >= display.SETTLE and self.shoot:
            chars = self.frame % display.EVERY < display.BURST
            self.display.sample(self.ram, self.io, self.colour, band, chars)

    def entered(self, vector: int, src: str, port: int | None, target: int) -> None:
        if src == "raster":  # the registers as the handler before left them, for its lines
            line = self.io[0x12] | (self.io[0x11] & 0x80) << 1
            self._sample(None if self.line is None else (self.line, line))
            self.line, self.raster_frame = line, self.frame
        self._xfer(vector, target, "irq")
        self.saved = [*self.saved[-15:], (self.wsite, self.via)]
        self.wsite = -1
        self.via = False

    # ---- frames and pictures --------------------------------------------------------------------

    def _keys(self) -> None:
        """Switch to the keys the program tests, if its memory holds any test."""
        found = keyscan.tested(self.ram)
        if not found:
            return
        self.used = inputs.tested_keys_script(found, self.frame)
        self.player = inputs.Player(self.used)
        self.allowed = self.reach
        self.interval = picture_interval(self.allowed)

    def _tick(self) -> None:
        f = self.frame
        if f >= self.allowed or (f >= self.base and f - self.last_new >= self.base * PATIENCE):
            self.allowed = f
            raise recorder._Stop("frames", self.pc, "")
        if f == self.keys_at:
            self._keys()
        if self.raster_frame < f - 1:  # no raster interrupt in the frame that ended
            self.line = None
            self._sample(None)
        if self.frame == 0:
            self.refresh()
            self.pic_mode = mode(self.io[0:0x40])
        elif self.shoot:
            f = self.frame - 1
            now = mode(self.io[0:0x40])
            if now != self.pic_mode:
                self._picture(f, "mode", now)
            elif f and f % self.interval == 0:
                self._picture(f, "interval", now)
        super()._tick()

    def _picture(self, frame: int, why: str, now: str) -> None:
        self.pic_mode = now
        if len(self.pictures) >= CAP:
            self.capped += 1
            return
        pix, notes = picture.render(_Screen(self), self.rom.get("chargen"))
        if pix == self.last_pix:
            self.equal += 1
            return
        self.last_pix = pix
        name = f"{self.label}-{frame}.png"
        self.images[name] = png.encode(pix)
        pic: dict[str, Any] = {"frame": frame, "why": why, "mode": now, "file": name}
        if notes:
            pic["notes"] = notes
        self.pictures.append(pic)

    def end(self, frames: int) -> None:
        """The run is over: the last frame's starts and its picture."""
        self._flush()
        last = min(self.frame, frames - 1)
        if self.shoot and not any(p["frame"] == last for p in self.pictures):
            self._picture(last, "end", mode(self.io[0:0x40]))

    # ---- the result -----------------------------------------------------------------------------

    def result(self) -> dict[str, Any]:
        """The run as the profile file keeps it, without the script and stop."""
        starts = {hx(pc): [self.counts[pc], r[0][0], r] for pc, r in sorted(self.ranges.items())}
        writes: dict[str, dict[str, Any]] = {}
        for site in sorted(self.writes):
            got = self.writes[site]
            w: dict[str, Any] = {}
            for k in ("screen", "colour", "bitmap", "sprite_pointer", "sprite_data"):
                if k in got:
                    w[k] = sorted(got[k])
            if "sprite" in got:
                spr: dict[str, list[str]] = {}
                for n, g in sorted(got["sprite"]):
                    spr.setdefault(str(n), []).append(g)
                w["sprite"] = {k: sorted(set(v)) for k, v in spr.items()}
            if "vic" in got:
                w["vic"] = [hx(r) for r in sorted(got["vic"])]
            if "sid" in got:
                w["sid"] = sorted(got["sid"])
            if site in self.via_rom:
                w["via_rom"] = True
            writes["rom" if site < 0 else hx(site)] = w
        return {
            "phases": [[n, f] for n, f in self.phases],
            "rom_instructions": self.rom_steps,
            "starts": starts,
            "transfers": [
                [("rom" if s < 0 else hx(s)), hx(t), k, c]
                for (s, t, k), c in sorted(self.transfers.items())
            ],
            "writes": writes,
            "pictures": self.pictures,
            "equal": self.equal,
            "capped": self.capped,
            "display": self.display.result(),
        }


def picture_interval(allowed: int) -> int:
    """Frames between interval pictures: `INTERVAL`, or for a long run a twentieth of its
    allowed frames rounded up to `INTERVAL`, so the pictures cover the run."""
    if allowed <= LONG_RUN:
        return INTERVAL
    return -(-allowed // 20 // INTERVAL) * INTERVAL


class TuneProfiler(Profiler, TuneRecorder):
    """A SID tune on the tune harness (`rc64.trace.tune`), profiled; no pictures."""

    def load_tune(self, data: bytes) -> dict[str, int]:
        tune = super().load_tune(data)
        self.refresh()
        return tune


def run(
    data: bytes,
    fmt: str,
    rom: dict[str, bytes],
    name: str,
    frames: int,
    entry: int | None = None,
) -> tuple[dict[str, Any], dict[str, bytes]]:
    """One profile run of the input (`prg`, `vsf`, `crt` or `sid`) under the script `name`:
    the run's record of the profile file and its pictures by file name."""
    sc = script(name, frames)
    m: Profiler
    reach = name == "keys" and fmt != "sid"
    if fmt == "sid":
        m = TuneProfiler(rom, sc)
        m.shoot = False
        m.label = name
        reason, pc, detail = record_tune(m, data, frames)
    else:
        m = recorder.start(Profiler, data, fmt, rom, sc, entry)
        m.label = name
        m.base = m.allowed = frames
        if reach:
            m.keys_at, m.reach = inputs.KEYS_EVERY, frames * REACH
        reason, pc, detail = m.run_frames(max(frames, m.reach))
    frames = min(m.allowed, max(frames, m.reach))
    m.end(frames)
    stop: dict[str, Any] = {"reason": reason, "pc": hx(pc), "frame": m.frame}
    if detail:
        stop["detail"] = detail
    out = {
        "script": name,
        "events": (m.used or sc).to_json(),
        "frames": frames,
        "ran": frames if fmt == "sid" else min(m.frame, frames),
        "stop": stop,
        "instructions": m.steps,
        **m.result(),
    }
    return out, m.images
