"""VIC-II geometry, and readers of the `vic_layout` pass's records.

`VicConfig` is one layout's known part: the bank, `$D018` and the bitmap mode, giving a screen
(1,000 bytes plus the eight sprite pointer slots at `screen+$3F8`), a character set (2K) or a
bitmap (8K). The character ROM shadows `$1000-$1FFF` and `$9000-$9FFF` in banks 0 and 2: a
charset there is the ROM, not program data. Which configurations occur is decided only by
`vic_layout` (`data/vic_layout.py`); `configs`, `sprite_shapes` and `unresolved_sprite_banks`
read its records.

In Ultimax mode (a cartridge with EXROM 1, GAME 0) the VIC-II reads the cartridge's ROMH at
`$3000-$3FFF` of every bank, so graphics there are the cartridge's `$F000-$FFFF` bytes:
`cpu_ranges` turns a VIC address range into the CPU addresses that hold it.
"""

from __future__ import annotations

from dataclasses import dataclass

from rc64.analyze import hwfields as hw
from rc64.analyze.base import StoreView
from rc64.analyze.state import banking
from rc64.analyze.util import parse_hex


@dataclass(frozen=True)
class VicConfig:
    bank: int  # $0000, $4000, $8000 or $C000
    d018: int
    bitmap_mode: bool = False  # $D011 BMM
    has_screen: bool = True  # the screen base is known
    has_chars: bool = True  # the character/bitmap base and the bitmap mode are known

    @property
    def screen(self) -> int:
        return self.bank + hw.base("screen", self.d018)

    @property
    def charset(self) -> int:
        return self.bank + hw.base("charset", self.d018)

    @property
    def bitmap(self) -> int:
        # in bitmap mode only the top bit of CB counts: the bitmap is the lower or upper 8K
        return self.bank + hw.base("charset", self.d018) // 0x2000 * 0x2000

    @property
    def sprite_slots(self) -> range:
        return range(self.screen + 0x3F8, self.screen + 0x400)

    def charset_is_rom(self) -> bool:
        if banking.LINES["exrom"] == 1 and banking.LINES["game"] == 0:
            return False  # no character ROM for the VIC-II in Ultimax mode
        return self.bank in (0x0000, 0x8000) and 0x1000 <= self.charset - self.bank < 0x2000

    @staticmethod
    def cpu_ranges(start: int, length: int) -> list[tuple[int, int]]:
        """CPU address ranges holding the VIC-II's `start`..`start+length` (VIC addresses)."""
        ultimax = banking.LINES["exrom"] == 1 and banking.LINES["game"] == 0
        out: list[tuple[int, int]] = []
        for a in range(start, min(start + length, 0x10000)):
            c = 0xF000 + (a & 0x0FFF) if ultimax and (a & 0x3FFF) >= 0x3000 else a
            if out and out[-1][1] == c:
                out[-1] = (out[-1][0], c + 1)
            else:
                out.append((c, c + 1))
        return out


def configs(view: StoreView, firm: bool = False) -> list[VicConfig]:
    """The known part of every layout: those with a bank and a screen or character base.
    With `firm`, only layouts that do not hang on an early interrupt (`weak`) or on the values
    a run saw at a store (`seen`)."""
    found: set[VicConfig] = set()
    for f in view.of("vic_layout_fact"):
        d = f.data
        if d["bank"] is None or (firm and (d.get("weak") or d.get("seen"))):
            continue
        chars = d["cb"] is not None and d["bitmap_mode"] is not None
        if d["vm"] is None and not chars:
            continue
        d018 = hw.compose("screen", d["vm"] or 0) | hw.compose("charset", d["cb"] or 0)
        found.add(
            VicConfig(
                parse_hex(d["bank"]), d018, bool(d["bitmap_mode"]), d["vm"] is not None, chars
            )
        )
    return sorted(found, key=lambda c: (c.bank, c.d018, c.bitmap_mode, c.has_screen, c.has_chars))


def sprite_shapes(view: StoreView) -> dict[int, set[int]]:
    """Shape start -> sprite pointer store sites, from values stored to the pointer slots."""
    out: dict[int, set[int]] = {}
    for s in view.of("vic_sprite"):
        for shape in s.data["shapes"] or []:
            out.setdefault(parse_hex(shape), set()).add(parse_hex(s.data["site"]))
    return out


def unresolved_sprite_banks(view: StoreView) -> list[int]:
    """Banks where some store to a sprite pointer slot has an unknown value: the sprite can
    then be any 64-byte block of the bank."""
    return sorted(
        {parse_hex(s.data["bank"]) for s in view.of("vic_sprite") if s.data["shapes"] is None}
    )
