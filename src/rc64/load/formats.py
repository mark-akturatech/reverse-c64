"""Input formats as an explicit registry: VSF, SID, CRT, P00 and T64 by magic, a raw cartridge
dump by size and its CBM80 signature, a D64, D71 or D81 disk image by size, a monitor dump by size
(65,536 bytes) or by the text of the monitor's `m` command, PRG by extension or by a plausible load
address with a fitting length, raw binary only with a user load address.

A disk or tape image (`CONTAINERS`) is analysed as its boot file: the image is that PRG, loaded at
its own address, with the container's directory in `Image.container`. A P00 file is the PRG behind
its header (`rc64 init` stores that PRG)."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from rc64.load import crt, disk, mondump, p00, sid, tape, vsf
from rc64.load.image import Image, sha256


class FormatError(ValueError):
    pass


def load_prg(data: bytes, load: int | None = None) -> Image:
    if len(data) < 3:
        raise FormatError("PRG is shorter than its load address and one byte")
    start = data[0] | data[1] << 8
    payload = data[2:]
    if start + len(payload) > 0x10000:
        raise FormatError(f"PRG at ${start:04X} with {len(payload)} bytes runs past $FFFF")
    img = Image(format="prg", load_address=start, source_sha256=sha256(data), raw=data)
    img.put(start, payload)
    return img


def load_p00(data: bytes, load: int | None = None) -> Image:
    return load_prg(p00.read("the file", data).prg)


def load_raw(data: bytes, load: int | None = None) -> Image:
    if load is None:
        raise FormatError("raw binary input needs a load address (--load)")
    if load + len(data) > 0x10000:
        raise FormatError("raw binary runs past $FFFF")
    img = Image(format="raw", load_address=load, source_sha256=sha256(data), raw=data)
    img.put(load, data)
    return img


def load_vsf(data: bytes, load: int | None = None) -> Image:
    snap = vsf.parse(data)
    img = Image(format="vsf", source_sha256=sha256(data), raw=data, seed=snap.seed())
    img.put(0, snap.ram)
    for a, b in (img.seed or {}).get("origin", {}).get("left") or []:
        # memory the stages before the program left behind (`rc64 start`): not the program's,
        # so not loaded, as a monitor dump's gaps are not
        lo, hi = int(a[1:], 16), int(b[1:], 16)
        img.data[lo:hi] = bytes(hi - lo)
        img.unload(lo, hi)
    return img


CONTAINERS = ("d64", "d71", "d81", "t64")


def container(data: bytes) -> disk.Container:
    """The directory and files of a disk or tape image."""
    if tape.is_t64(data):
        return tape.read(data)
    if disk.layout_of(data) is not None:
        return disk.read(data)
    raise FormatError("not a D64, D71, D81 or T64 image")


def load_container(data: bytes, boot: int | str | None = None) -> Image:
    """The boot file (`LOAD"*",8,1`'s, or `boot`: a directory index or a name) as a PRG image,
    the directory beside it."""
    try:
        c = container(data)
        e = c.entries[boot] if isinstance(boot, int) else c.boot(boot)
    except (disk.DiskError, IndexError) as exc:
        raise FormatError(str(exc) or "no such directory entry") from exc
    prg = e.program()
    if e.type != "PRG" or prg is None:
        raise FormatError(f"{e.text!r} cannot boot: {e.error or f'it is a {e.type} file'}")
    img = load_prg(prg)
    img.source_sha256 = sha256(data)
    img.container = c.to_json(e)
    return img


def listing(data: bytes, boot: int | None = None) -> list[str]:
    """A disk or tape image's directory as `rc64 init` prints it, the boot file marked."""
    c = container(data)
    return disk.listing(c, c.entries[boot] if boot is not None else None)


LOADERS: dict[str, Callable[[bytes, int | None], Image]] = {
    "vsf": load_vsf,
    "crt": crt.load_crt,
    "cartrom": crt.load_cartrom,
    "sid": sid.load_sid,
    "mondump": mondump.load_mondump,
    "prg": load_prg,
    "p00": load_p00,
    "raw": load_raw,
}


def detect(path: Path, data: bytes, load: int | None = None) -> str:
    """The format of `data`: magic first, then extension, then a plausible PRG."""
    if data.startswith(vsf.MAGIC):
        return "vsf"
    if data[:4] in (b"PSID", b"RSID"):
        return "sid"
    if p00.is_p00(path.name, data):
        try:
            p00.read(path.name, data)
        except p00.P00Error as exc:
            raise FormatError(str(exc)) from exc
        return "p00"
    if data.startswith(crt.MAGIC):
        return "crt"
    if data[:4] == b"PK\x03\x04" and path.suffix.lower() != ".prg":
        raise FormatError(f"{path.name} is a zip: only `rc64 init` and `rc64 pipeline` take one")
    if crt.is_raw_dump(data) and path.suffix.lower() != ".prg":
        return "cartrom"
    if tape.is_t64(data):
        return "t64"
    lay = disk.layout_of(data)
    if lay is not None:
        return lay.format
    if load is not None:
        return "raw"
    ext = path.suffix.lower()
    if ext == ".prg":
        return "prg"
    if mondump.is_dump(data):
        return "mondump"
    if len(data) >= 3:
        start = data[0] | data[1] << 8
        if start + len(data) - 2 <= 0x10000 and start >= 0x0100:
            return "prg"
    raise FormatError(f"cannot tell the format of {path.name} (give --load for raw binary)")


def load(
    path: Path, data: bytes | None = None, load: int | None = None, boot: int | str | None = None
) -> Image:
    """The image of the input at `path`; for a disk or tape image, its boot file (`boot`)."""
    data = path.read_bytes() if data is None else data
    try:
        fmt = detect(path, data, load)
        if fmt in CONTAINERS:
            return load_container(data, boot)
        return LOADERS[fmt](data, load)
    except (crt.CartError, sid.SidError, mondump.DumpError) as exc:
        raise FormatError(str(exc)) from exc
