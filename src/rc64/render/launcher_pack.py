"""The launcher's packer: byte-aligned LZ, decoded from high addresses to low.

The 6510 depacker in `rc64.render.launcher_asm` reads the stream downwards and writes its
output downwards, so a stream that LOAD put at the bottom of the output area can be unpacked in
place. `pack` returns the stream in memory order (the first token is its last byte) and the
margin the output needs: how far above the stream's first byte the output must start for the
write pointer never to reach a byte that has not been read yet.

Tokens, in reading order:

    $00            end
    $01-$7F        that many literal bytes follow
    %1FLLLLLL      match of L + 2 bytes; L = 63: a count byte (length & $FF) and a page byte
                   ((length + 255) >> 8) follow. Then the offset, one byte, or two when F is set.
                   The source is `offset` bytes above the destination.
"""

from __future__ import annotations

from itertools import chain

DEPTH = 24  # match candidates tried per position
MAX_MATCH = 0xFF00


def _match(d: bytes, c: int, i: int, limit: int) -> int:
    n = 0
    while n + 32 <= limit and d[c + n : c + n + 32] == d[i + n : i + n + 32]:
        n += 32
    while n < limit and d[c + n] == d[i + n]:
        n += 1
    return n


def _parse(d: bytes) -> list[tuple[int, int, int]]:
    """Greedy parse of `d` into (position, match length or 0 for a literal, offset)."""
    out: list[tuple[int, int, int]] = []
    heads: dict[bytes, int] = {}
    prev = [-1] * len(d)
    i, n = 0, len(d)
    while i < n:
        limit = min(n - i, MAX_MATCH)
        best, best_gain, offset = 0, 0, 0
        c, tries = heads.get(d[i : i + 3], -1), DEPTH
        if i and d[i] == d[i - 1]:
            c, tries = i - 1, tries + 1  # a run: always worth a look, then the chain as usual
        while c >= 0 and tries:
            length = _match(d, c, i, limit)
            gain = length - (2 if i - c < 256 else 3) - (2 if length > 64 else 0)
            if gain > best_gain:
                best, best_gain, offset = length, gain, i - c
            c = heads.get(d[i : i + 3], -1) if c == i - 1 and tries > DEPTH else prev[c]
            tries -= 1
        out.append((i, best, offset))
        step = best or 1
        seen = (
            range(i, i + step)
            if step <= 64
            else chain(range(i, i + 32), range(i + step - 32, i + step))
        )
        for j in seen:
            key = d[j : j + 3]
            prev[j] = heads.get(key, -1)
            heads[key] = j
        i += step
    return out


def pack(data: bytes) -> tuple[bytes, int]:
    """Pack `data` (memory order). Returns the stream (memory order) and the in-place margin."""
    d = data[::-1]
    out = bytearray()
    marks: list[tuple[int, int]] = []  # (stream bytes read, output bytes written) after each copy
    done = 0
    literals: list[int] = []

    def flush() -> None:
        nonlocal done
        for k in range(0, len(literals), 127):
            run = literals[k : k + 127]
            out.append(len(run))
            marks.append((len(out), done))  # each literal is read just before it is written
            out.extend(d[p] for p in run)
            done += len(run)
        literals.clear()

    for pos, length, offset in _parse(d):
        if not length:
            literals.append(pos)
            continue
        flush()
        far = 0x40 if offset > 255 else 0
        if length <= 64:
            out.append(0x80 | far | (length - 2))
        else:
            out += bytes((0xBF | far, length & 0xFF, (length + 255) >> 8))
        out += offset.to_bytes(2, "little")[: 2 if far else 1]
        done += length
        marks.append((len(out), done))
    flush()
    out.append(0)
    # Before a copy that leaves `w` output bytes unwritten below it, `r` stream bytes are unread:
    # the output must start at least r - w bytes above the stream.
    margin = max([0] + [(len(out) - read) - (len(d) - written) for read, written in marks])
    return bytes(reversed(out)), margin


def unpack(stream: bytes) -> bytes:
    """The reference decoder: what the 6510 depacker produces, in memory order."""
    out = bytearray()
    r = len(stream)

    def get() -> int:
        nonlocal r
        r -= 1
        return stream[r]

    while token := get():
        if token < 0x80:
            out += bytes(get() for _ in range(token))
            continue
        length = (token & 0x3F) + 2
        if length == 65:
            low = get()
            length = (get() - 1) * 256 + (low or 256)
        offset = get()
        if token & 0x40:
            offset |= get() << 8
        for _ in range(length):
            out.append(out[-offset])
    return bytes(reversed(out))
