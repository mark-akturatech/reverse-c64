"""What the bytes of a shape say of how they are drawn: bytes a line, hires or multicolour."""

from __future__ import annotations

FRAME_LINES = 21  # lines of a sprite
PAIRS_FAR = 1.5  # how unlike the changes inside and between bit pairs are in multicolour data
PAIRS_LEAST = 12  # changes needed to say anything


def bytes_a_line(stride: int) -> int:
    """How many bytes a line of a frame of `stride` bytes has: 3 where it fits a sprite, else
    the 2 or 1 a narrower shape is kept in."""
    for wide in (3, 2):
        if (stride == 64 or stride % wide == 0) and stride // wide <= FRAME_LINES:
            return wide
    return 3 if stride % 3 == 0 or stride > 2 * FRAME_LINES else 1


def pair_changes(data: bytes) -> tuple[int, int]:
    """How often neighbouring bits differ inside a bit pair and between two pairs. Shapes drawn
    in single pixels change alike at both; pairs that stand for a colour do not."""
    inside = between = 0
    for b in data:
        d = b ^ b >> 1
        inside += (d & 0x55).bit_count()
        between += (d & 0x2A).bit_count()
    return inside, between


def likely(data: bytes) -> tuple[str, str]:
    inside, between = pair_changes(data)
    # (four places inside the pairs of a byte, three between them)
    a, b = inside / 4, between / 3
    why = f"bits change {inside} times inside pairs and {between} times between them"
    if inside + between < PAIRS_LEAST:
        return "hires", why + " (too few to tell)"
    far = a > b * PAIRS_FAR or b > a * PAIRS_FAR
    return ("multicolour" if far else "hires"), why
