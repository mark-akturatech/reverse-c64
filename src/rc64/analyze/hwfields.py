"""Hardware register fields by meaning: the one table from what a pass asks ("the screen base",
"the raster interrupt enable") to the KB register and field that holds it.

Masks, shifts and scales always come from the KB register sheet (`rc64.kbdata`). A field the KB
lacks is an error naming the register and the field, never a built-in fallback, so a KB
regression cannot silently change a layout or an interrupt source.
"""

from __future__ import annotations

from functools import lru_cache

from rc64 import kbdata
from rc64.cpu.domain_abstract import AV, as_tnum

# meaning -> (register, KB field name)
FIELDS: dict[str, tuple[int, str]] = {
    "bank": (0xDD00, "VA14-15"),
    "bank_ddr": (0xDD02, "DDRA"),
    "serial_atn": (0xDD00, "ATN"),  # the serial bus outputs (load-to-run L3)
    "serial_clk": (0xDD00, "CLK"),
    "serial_data": (0xDD00, "DATA"),
    "rst8": (0xD011, "RST8"),
    "ecm": (0xD011, "ECM"),
    "bmm": (0xD011, "BMM"),
    "raster": (0xD012, "RASTER"),
    "sprite_enable": (0xD015, "SE"),
    "mcm": (0xD016, "MCM"),
    "screen": (0xD018, "VM"),
    "charset": (0xD018, "CB"),
    "sprite_multicolour": (0xD01C, "MMC"),
    "irq_raster": (0xD019, "IRST"),
    "irq_sprite_bg": (0xD019, "IMBC"),
    "irq_sprite_sprite": (0xD019, "IMMC"),
    "irq_lightpen": (0xD019, "ILP"),
    "enable_raster": (0xD01A, "ERST"),
    "enable_sprite_bg": (0xD01A, "EMBC"),
    "enable_sprite_sprite": (0xD01A, "EMMC"),
    "enable_lightpen": (0xD01A, "ELP"),
    "cia_timer_a": (0xDC0D, "TA"),
    "cia_timer_b": (0xDC0D, "TB"),
    "cia_alarm": (0xDC0D, "ALRM"),
    "cia_serial": (0xDC0D, "SP"),
    "cia_flag": (0xDC0D, "FLAG"),
    "cia_set": (0xDC0D, "S/C"),
}
# the interrupt sources of each register, as (source name, meaning)
VIC_SOURCES = ("raster", "sprite_bg", "sprite_sprite", "lightpen")
CIA_SOURCES = ("timer_a", "timer_b", "alarm", "serial", "flag")


def field(meaning: str, reg: int | None = None) -> kbdata.Field:
    """The KB field for a meaning. `reg` overrides the register for fields two chips share
    (the CIA 2 interrupt register has CIA 1's layout)."""
    addr, name = FIELDS[meaning]
    addr = reg if reg is not None else addr
    r = kbdata.register(addr)
    if r is None:
        raise kbdata.KBMissing(
            f"KB register ${addr:04X} missing (kb/tables/registers.json; run the KB build)"
        )
    try:
        return r.field(name)
    except (KeyError, kbdata.KBMissing) as exc:
        raise kbdata.KBMissing(
            f"KB register ${addr:04X} has no field {name!r} (needed for {meaning!r}; "
            "kb/tables/registers.json, run the KB build)"
        ) from exc


def check() -> None:
    """Raise when the KB lacks a field this table names."""
    for meaning in FIELDS:
        field(meaning)
    for meaning in ("cia_timer_a", "cia_timer_b", "cia_alarm", "cia_serial", "cia_flag", "cia_set"):
        field(meaning, 0xDD0D)


def mask(*meanings: str) -> int:
    return sum(field(m).mask for m in meanings)


def bank_base(pra: int, ddr: int) -> int:
    """The VIC bank CIA 2 selects: a line set as an input reads as 1."""
    f = field("bank")
    a = f.address(f.value((pra | ~ddr) & 0xFF))
    assert a is not None
    return a


@lru_cache(maxsize=4096)
def base(meaning: str, byte: int) -> int:
    """The offset in the bank an address field selects (`screen`, `charset`)."""
    f = field(meaning)
    return f.address(f.value(byte)) or 0


Pair = tuple[int, int]  # a register value as (known bits, unknown mask)


def pairs(av: AV, limit: int = 8) -> list[Pair]:
    """An abstract register value as known-bits values: one per member of a set, else one with
    its unknown bits."""
    m = av.members(limit)
    if m is not None:
        return [(x & 0xFF, 0) for x in sorted(m)]
    tv, tm = as_tnum(av)
    return [(tv & ~tm & 0xFF, tm & 0xFF)]


def of(meaning: str, pair: Pair, reg: int | None = None) -> int | None:
    """The field's value in a known-bits register value, None when a bit of it is unknown."""
    f = field(meaning, reg)
    return None if pair[1] & f.mask else f.value(pair[0])


def flag(meaning: str, pair: Pair, bit: int = 0) -> bool | None:
    """Bit `bit` of a field (a mode bit, or one sprite's bit of an eight-sprite field)."""
    f = field(meaning)
    m = 1 << (f.lo + bit)
    return None if pair[1] & m else bool(pair[0] & m)


def bank(pra: Pair, ddr: Pair) -> int | None:
    """The bank base from CIA 2 port A and its direction register, None when a bank line is
    not known. A line set as an input reads as 1."""
    f = field("bank")
    value, unknown = 0, 0
    for b in range(f.lo, f.hi + 1):
        m = 1 << b
        if not ddr[1] & m and not ddr[0] & m:
            value |= m  # an input
        elif not pra[1] & m and pra[0] & m:
            value |= m  # driven or pulled high either way
        elif pra[1] & m or ddr[1] & m:
            unknown |= m
    if unknown:
        return None
    a = f.address(f.value(value))
    assert a is not None
    return a


def banks() -> list[int]:
    """Every bank base the bank field can select."""
    f = field("bank")
    return sorted({f.address(v) or 0 for v in range(1 << (f.hi - f.lo + 1))})


def compose(meaning: str, value: int) -> int:
    """A register byte with only this field set to `value`."""
    return value << field(meaning).lo


# interrupt sources: (source, flag meaning, enable meaning) per chip
VIC_IRQ = tuple((s, f"irq_{s}", f"enable_{s}") for s in VIC_SOURCES)
CIA_IRQ = tuple((s, f"cia_{s}") for s in CIA_SOURCES)
IRQ_REGS = {0xD019: "vic", 0xD01A: "vic", 0xDC0D: "cia1", 0xDD0D: "cia2"}


def source_names() -> list[str]:
    return [f"vic.{s}" for s in VIC_SOURCES] + [
        f"{chip}.{s}" for chip in ("cia1", "cia2") for s in CIA_SOURCES
    ]


def write_mode(reg: int) -> str:
    r = kbdata.register(reg)
    if r is None:
        raise kbdata.KBMissing(f"KB register ${reg:04X} missing (kb/tables/registers.json)")
    return r.write_mode


def source_write(reg: int, pair: Pair) -> dict[str, str]:
    """What a store of `pair` to an interrupt register does per source, by the register's KB
    write mode: `enable`, `disable`, `ack`, or `unknown` (a bit that decides is not known).
    Sources the store leaves alone are absent."""
    chip, mode = IRQ_REGS[reg], write_mode(reg)
    out: dict[str, str] = {}
    if mode == "set_clear_mask":
        setting = of("cia_set", pair, reg)
        for s, meaning in CIA_IRQ:
            bit = of(meaning, pair, reg)
            if bit == 0:
                continue
            out[f"{chip}.{s}"] = (
                "unknown" if bit is None or setting is None else "enable" if setting else "disable"
            )
        return out
    for s, flag_m, enable_m in VIC_IRQ:
        bit = of(flag_m if mode == "ack_on_1" else enable_m, pair, reg)
        if mode == "ack_on_1":
            if bit != 0:
                out[f"{chip}.{s}"] = "unknown" if bit is None else "ack"
        else:
            out[f"{chip}.{s}"] = "unknown" if bit is None else "enable" if bit else "disable"
    return out


def chip_sources(reg: int) -> list[str]:
    chip = IRQ_REGS[reg]
    return [f"{chip}.{s}" for s in (VIC_SOURCES if chip == "vic" else CIA_SOURCES)]


def raster_line(d012: Pair, d011: Pair) -> int | None:
    """The 9-bit raster compare line, None when a bit of it is not known."""
    low, high = of("raster", d012), flag("rst8", d011)
    return None if low is None or high is None else low + (256 if high else 0)
