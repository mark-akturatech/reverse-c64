"""Load evidence beyond named files, for `part_loads` (load-to-run design L3): the sites where a
program talks to the drive's command channel (`drive_command`) and the stores that drive the
serial bus itself (`serial_bus`). Either says the program loads in a way static analysis does
not follow (a fast loader, drive code), so `rc64 load` boots it in VICE when a disk is given.

**Drive commands.** A KERNAL `OPEN` with secondary address 15 is the command channel: a
`derived` record at the site when the address is a known value there (`inferred` when it is one
of a set). The command is the name `SETNAM` gives when that is a known value starting with a
DOS command that runs or writes drive code (`M-W`, `M-E`, `B-E`, `U3`-`U9`, `&`), else the
start of a table a proven instruction reads (`LDA cmd,X` before a `CHROUT` loop). A text value
of the program that starts with `M-W`, `M-E` or `B-E`, with no channel-15 site, gives an
`inferred` record citing it (two letters or one begin too much ordinary text). `M-W` and `M-E`
name the drive address in the two bytes after the command.

**The serial bus.** A store to CIA 2 port A (`$DD00` or a mirror) can drive the bus when it can
change the ATN, CLK or DATA output bits (the KB's `$DD00` fields) from the value the store's
state gives the port: both known and different, or either unknown there (`asserts` names the
lines it can pull, `sets` those every value it can store pulls, a known 1, that the KERNAL does
not hold pulled when idle: the post-boot `$97` pulls CLK, so `lda #$97 / sta $dd00` sets none).
A register that was read from the port and only masked by immediates that keep those bits
(`LDA $DD00 / AND #$FC / ORA #$02`, a VIC bank switch) keeps them, whatever the port holds.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from rc64 import kbdata
from rc64.analyze import hwfields
from rc64.analyze.util import hx, parse_hex
from rc64.store.records import Record, weakest

COMMANDS = (b"M-W", b"M-E", b"B-E", *(b"U%d" % d for d in range(3, 10)), b"&")
TEXT_COMMANDS = ("M-W", "M-E", "B-E")  # from a text value alone (`U3`, `&` begin too much text)
PORT_A = 0xDD00  # CIA 2 port A; its 16 registers repeat through the page
MIRRORS = frozenset(PORT_A + 16 * k for k in range(16))
# the instructions that write each register (an illegal one included); anything else leaves it
WRITERS = {
    "A": {"lda", "and", "ora", "eor", "adc", "sbc", "asl", "lsr", "rol", "ror", "txa", "tya",
          "pla", "lax", "las", "anc", "alr", "arr", "xaa", "rla", "sre", "rra", "slo", "isc"},
    "X": {"ldx", "tax", "tsx", "inx", "dex", "lax", "las", "sbx"},
    "Y": {"ldy", "tay", "iny", "dey"},
}  # fmt: skip
STORE_REG = {"sta": "A", "stx": "X", "sty": "Y"}


def command(data: bytes) -> str | None:
    """The DOS command `data` starts with (one that runs or writes drive code), or None."""
    for c in COMMANDS:
        if data.startswith(c):
            return c.decode()
    return None


def pairs(text: str | None) -> list[tuple[int, int]] | None:
    """A printed abstract value as (known bits, unknown mask) pairs; None when unknown."""
    if not text:
        return None
    if text.startswith("$"):
        return [(int(text[1:], 16), 0)]
    if text.startswith("{"):
        return [(int(x.strip().lstrip("$"), 16), 0) for x in text.strip("{}").split(",")]
    if text.startswith("%") and len(text) == 9:
        v = sum(1 << (7 - i) for i, c in enumerate(text[1:]) if c == "1")
        u = sum(1 << (7 - i) for i, c in enumerate(text[1:]) if c not in "01")
        return [(v, u)]
    return None


class Evidence:
    """Collects the drive-command evidence while `part_loads` walks its sites."""

    def __init__(self, pl: Any) -> None:
        self.pl = pl  # the pass: its image, states, instructions, flow and `rec`
        self.sites: list[Record] = []

    def channel(
        self, site: int, secondary: list[int] | None, base: dict[str, Any], auth: str,
        supports: list[str], names: list[tuple[int, bytes]] | None,
    ) -> bool:  # fmt: skip
        """A drive command at an `OPEN` site; whether it was one (then it opens no file)."""
        named = [(at, n) for at, n in names or [] if command(n)]
        if not (secondary and 15 in secondary) and not named:
            return False
        if not named and len(secondary or []) != 1:
            auth = weakest(auth, "inferred")
        data = {
            "site": hx(site),
            "secondary": base["secondary"],
            "setnam": base["setnam"],
            "setlfs": base["setlfs"],
            "command": None,
            "from": None,
            "at": None,
            "address": None,
        }
        if named:
            at, name = named[0]
            data.update(self._what(name, at, "setnam"))
        elif names and len(names) == 1 and names[0][1]:
            data["name"] = names[0][1].decode("latin-1")  # (a known name, not a code command)
        rec = self.pl.rec("drive_command", f"drive_command:{hx(site)}", auth, data, supports)
        self.sites.append(rec)
        return True

    def _what(self, raw: bytes, at: int, how: str) -> dict[str, Any]:
        c = command(raw)
        out: dict[str, Any] = {"command": c, "from": how, "at": hx(at), "address": None}
        if c in ("M-W", "M-E") and len(raw) >= 5:
            out["address"] = hx(raw[3] | raw[4] << 8)
        return out

    def _bytes(self, at: int, n: int) -> bytes:
        img = self.pl.img
        return bytes(img.read(a) for a in range(at, at + n) if img.loaded(a))

    def records(self, view: Any) -> Iterable[Record]:
        """The channel-15 sites with the command a read table gives, and the text values that
        start with a command where no such site is found."""
        tables = []
        for r in view.of("xref"):
            if (
                r.data.get("kind") != "read"
                or r.authority == "inferred"
                or r.data["mn"] in ("jsr", "jmp")
            ):
                continue
            for s, _e in r.data.get("ranges") or []:
                raw = self._bytes(parse_hex(s), 5)
                if command(raw) and len(command(raw) or "") > 1:
                    tables.append((parse_hex(s), raw, r.id))
        for rec in self.sites:
            if rec.data["command"] is None and tables:
                at, raw, rid = min(tables)
                rec = Record(rec.id, rec.type, rec.authority,
                             {**rec.data, **self._what(raw, at, "read")},
                             tuple(sorted({*rec.supports, rid})), rec.by)  # fmt: skip
            yield rec
        if self.sites:
            return
        for t in view.of("text_value"):
            for s in t.data["strings"]:
                at = parse_hex(s["start"])
                raw = self._bytes(at, parse_hex(s["end"]) - at + 2)
                if command(raw) in TEXT_COMMANDS:
                    yield self.pl.rec(
                        "drive_command", f"drive_command:{hx(at)}", "inferred",
                        {"site": None, "secondary": None, "setnam": [], "setlfs": [],
                         **self._what(raw, at, "text_value")},
                        [t.id],
                    )  # fmt: skip


def serial_bus(pl: Any, view: Any) -> Iterable[Record]:
    """A `serial_bus` record per store that can change the bus outputs of CIA 2 port A."""
    bits = hwfields.mask("serial_atn", "serial_clk", "serial_data")
    idle = parse_hex(kbdata.table("post_boot")["cells"][hx(PORT_A)])  # the KERNAL's idle bus
    names = {hwfields.field(m).mask: m.split("_")[1].upper()
             for m in ("serial_atn", "serial_clk", "serial_data")}  # fmt: skip
    done: set[str] = set()
    for x in view.of("xref"):
        if x.data.get("kind") not in ("write", "rmw") or x.data["site"] in done:
            continue
        hit = [a for a in MIRRORS for s, e in x.data.get("ranges") or []
               if parse_hex(s) <= a < parse_hex(e)]  # fmt: skip
        if not hit:
            continue
        site = parse_hex(x.data["site"])
        ins = pl.ins.get(x.data["site"])
        state = pl.states.get(x.data["site"], {})
        reg = STORE_REG.get(x.data["mn"])
        port = pairs(state.get(hx(min(hit))))
        value = pairs(state.get(reg)) if reg else None
        if reg and _kept(pl, site, reg, bits):
            continue
        can = up = sets = 0
        known = value or [(0, 0xFF)]
        for sv, su in known:
            up |= (sv | su) & bits  # the lines it can assert (a 1 written)
            sets |= sv & ~su & bits  # (a known 1)
            for pv, pu in port or [(0, 0xFF)]:
                can |= (pu | su | (pv ^ sv)) & bits
        if not can:
            continue
        sets = sets if value and all(sv & ~su & bits == sets for sv, su in value) else 0
        sets &= ~idle  # (a line the KERNAL holds pulled when idle, CLK, is no signal)
        done.add(x.data["site"])
        auth = ins.authority if ins is not None else "inferred"
        yield pl.rec(
            "serial_bus",
            f"serial_bus:{x.data['site']}",
            weakest(auth, x.authority),
            {
                "site": x.data["site"],
                "mn": x.data["mn"],
                "mode": x.data.get("mode"),
                "port": hx(min(hit)),
                "value": state.get(reg) if reg else None,
                "port_value": state.get(hx(min(hit))),
                "bits": [n for m, n in sorted(names.items()) if can & m],
                "asserts": [n for m, n in sorted(names.items()) if up & m],
                "sets": [n for m, n in sorted(names.items()) if sets & m],
            },
            [x.id, *([ins.id] if ins is not None else [])],
        )


def _kept(pl: Any, site: int, reg: str, bits: int) -> bool:
    """Whether `reg` at `site` holds the port's own bus bits: read from the port and since then
    only masked by immediates that leave those bits as they are (one path back, no join)."""
    at = site
    for _ in range(32):
        back = pl.preds.get(at, set())
        if len(back) != 1:
            return False
        (at,) = back
        r = pl.ins.get(hx(at))
        if r is None:
            return False
        mn, mode = r.data["mn"], r.data["mode"]
        if mn not in WRITERS[reg]:
            continue
        if mn in ("lda", "ldx", "ldy") and mode == "abs":
            return int(r.data.get("op") or 0) in MIRRORS
        if mode != "imm" or mn not in ("and", "ora", "eor"):
            return False
        v = int(r.data.get("op") or 0)
        keeps = (v & bits) == bits if mn == "and" else not v & bits
        if not keeps:
            return False
    return False
