"""T64 tape containers: the header, the entries and each file's bytes.

The header (64 bytes): a magic starting `C64 tape image file` or `C64S tape`, the version, the
entry slots and the used count (little-endian words at $22 and $24), and a 24-byte tape name.
Each 32-byte entry from $40: the entry type (0 free), the C64 file type, start and end
addresses, the offset of the data in the file and a 16-byte name padded with spaces or `$A0`.

Old tools often wrote a wrong end address (commonly `$C3C6`). Where an entry's length does not
fit the bytes before the next entry's offset (or the end of the file), the length comes from the
offsets and the correction is noted. A T64 file's data holds no load address: the entry's start
is it, and `Entry.program` puts it back.
"""

from __future__ import annotations

from rc64.load.disk import PAD, Container, DiskError, Entry

MAGICS = (b"C64 tape image file", b"C64S tape")


def is_t64(data: bytes) -> bool:
    return len(data) >= 64 and data.startswith(MAGICS)


def read(data: bytes) -> Container:
    if not is_t64(data):
        raise DiskError("not a T64 file (magic `C64 tape image file` or `C64S tape`)")
    slots = data[0x22] | data[0x23] << 8
    if 0x40 + 32 * slots > len(data):
        raise DiskError(f"the T64 directory of {slots} entries runs past the end of the file")
    raw = []
    for i in range(slots):
        e = data[0x40 + 32 * i : 0x60 + 32 * i]
        if e[0] == 0:
            continue
        start, end = e[2] | e[3] << 8, e[4] | e[5] << 8
        offset = int.from_bytes(e[8:12], "little")
        raw.append((i, e, start, end, offset))
    notes: list[str] = []
    entries: list[Entry] = []
    offsets = sorted({r[4] for r in raw})
    for index, (i, e, start, end, offset) in enumerate(raw):
        name = bytes(e[16:32]).rstrip(b" " + bytes([PAD]))
        later = [o for o in offsets if o > offset]
        room = (later[0] if later else len(data)) - offset
        length = (end - start) & 0xFFFF
        if end == 0 or length > room or offset >= len(data):
            got = max(0, min(room, len(data) - offset))
            if offset < len(data):
                notes.append(
                    f"entry {i} ({name.decode('latin-1')}): end ${end:04X} does not fit the file; "
                    f"read as {got} bytes from ${start:04X} (end ${(start + got) & 0xFFFF:04X})"
                )
            length = got
        ent = Entry(
            index=index,
            type="SEQ" if e[1] == 0x81 else "PRG",  # (1 and $82 are both used for a PRG)
            closed=True,
            locked=False,
            name=name,
            track=0,
            sector=0,
            blocks=(length + 253) // 254,
            load=start,
            offset=offset,
        )
        if offset + length > len(data) or length == 0:
            ent.error = f"no data at offset {offset}"
        else:
            ent.data = bytes(data[offset : offset + length])
        entries.append(ent)
    tape_name = bytes(data[0x28:0x40]).rstrip(b" \0" + bytes([PAD]))
    return Container("t64", tape_name, b"", entries, [], notes)
