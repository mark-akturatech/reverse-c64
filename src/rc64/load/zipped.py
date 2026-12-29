"""A zip as the input: resolved once, up front, to one member.

The workspace then stores that member as its input, as if it had been given directly, so nothing
after `rc64 init` knows about the zip but `project.json`'s `zip` record.

Candidates are the members `formats.detect` recognises. A guess (a size, or a plausible load
address) counts only for a member with a C64 extension or none; a format with a signature counts
under any name. The choice, when there are several, never depends on the zip's order:

1. the kind: PRG, cartridge, disk image, tape image, snapshot, SID tune, monitor dump;
2. the folder: the shallowest;
3. among PRGs, the longest (the others are usually loaders, trainers or parts);
4. the name, numbers read as numbers, so side 1, side A or disk 1 of a set comes first.

Members are read in memory, one at a time, never past `MAX_INPUT`, and no path from the zip is
ever written to. A zip inside the zip is not opened.
"""

from __future__ import annotations

import argparse
import hashlib
import lzma
import re
import struct
import tempfile
import zipfile
import zlib
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any

from rc64.load import formats

MAGIC = (b"PK\x03\x04", b"PK\x05\x06", b"PK\x07\x08")
MAX_INPUT = 32 * 1024 * 1024  # a snapshot with a 16 MB REU, the largest input there is, fits
MAX_TOTAL = 16 * MAX_INPUT  # what all members may unpack to, read one at a time
C64_EXT = frozenset(
    [
        ".prg",
        ".p00",
        ".c64",
        ".bin",
        ".rom",
        ".crt",
        ".d64",
        ".d71",
        ".d81",
        ".t64",
        ".vsf",
        ".sid",
        ".psid",
        ".rsid",
        ".mon",
        ".dmp",
        ".dump",
    ]
)
RANK = {"prg": 0, "p00": 0, "crt": 1, "cartrom": 1, "d64": 2, "d71": 2, "d81": 2, "t64": 3,
        "vsf": 4, "sid": 5, "mondump": 6}  # fmt: skip
SIGNED = ("p00", "vsf", "sid", "crt", "cartrom", "t64")
DAMAGE = (zipfile.BadZipFile, zlib.error, lzma.LZMAError, EOFError, OSError, struct.error,
          NotImplementedError, RuntimeError, ValueError)  # fmt: skip
_EXT = re.compile(r"\.[a-z][a-z0-9]{0,4}$")
_SET_WORDS = frozenset(["disk", "disc", "side", "tape", "part", "of"])


class ZipError(formats.FormatError):
    pass


@dataclass
class Member:
    name: str
    format: str
    size: int
    sha256: str


@dataclass
class Picked:
    """The member the zip stands for, its bytes, and how it was chosen."""

    zip_name: str
    zip_sha256: str
    member: Member
    data: bytes
    lines: list[str]

    def record(self) -> dict[str, str]:
        return {"name": self.zip_name, "sha256": self.zip_sha256, "member": self.member.name}

    def file_name(self) -> str:
        """The member's own name, safe as a file name in the workspace."""
        base = re.split(r"[/\\]", self.member.name)[-1]
        base = re.sub(r"[^\w .,()!&'+\[\]-]", "_", base).strip(" .")
        return base or "input"


def is_zip(path: Path) -> bool:
    """By magic. (`PK` is also the load address $4B50: a .prg must be a whole zip to be one.)"""
    try:
        with path.open("rb") as fh:
            magic = fh.read(4) in MAGIC
    except OSError:
        return False
    return magic and (path.suffix.lower() != ".prg" or zipfile.is_zipfile(path))


def file_sha256(path: Path) -> str:
    with path.open("rb") as fh:
        return hashlib.file_digest(fh, "sha256").hexdigest()


def extension(name: str) -> str:
    """`.d64`; empty when what follows the last dot is no extension (`GAME V1.2`)."""
    m = _EXT.search(PurePosixPath(name).name.lower())
    return m.group(0) if m else ""


def _ours(name: str) -> bool:
    """A name the program may have: a C64 extension or none."""
    return extension(name) in C64_EXT or not extension(name)


def _is_text(data: bytes) -> bool:
    return all(32 <= b < 127 or b in (9, 10, 13, 26) for b in data[:4096])


def kind_of(name: str, data: bytes) -> str | None:
    """The member's format when it is recognised confidently, else None."""
    if data[:4] in MAGIC:
        return None
    try:
        fmt = formats.detect(Path(PurePosixPath(name).name), data)
    except formats.FormatError:
        return None
    if fmt in SIGNED:
        return fmt
    if not _ours(name):
        return None
    if fmt == "prg":
        if len(data) < 3 or (data[0] | data[1] << 8) + len(data) - 2 > 0x10000:
            return None  # (named .prg, but nothing a C64 could load)
        if extension(name) != ".prg" and _is_text(data):
            return None  # (a README without an extension has a "plausible load address" too)
    return fmt


def _natural(name: str) -> list[tuple[int, int, str]]:
    return [(0, int(p), "") if p.isdigit() else (1, 0, p)
            for p in re.findall(r"[0-9]+|[^0-9]+", name.casefold())]  # fmt: skip


def order_key(m: Member) -> tuple[Any, ...]:
    path = PurePosixPath(m.name)
    stem = path.name[: len(path.name) - len(extension(m.name))]
    return (RANK[m.format], len(path.parts), -m.size if m.format in ("prg", "p00") else 0,
            _natural(str(path.parent)), _natural(stem), m.name, m.sha256)  # fmt: skip


def _set_key(m: Member) -> tuple[str, ...]:
    """What the names of one disk set share: the words but the side, disk and part marks."""
    stem = PurePosixPath(m.name).name.lower().removesuffix(extension(m.name))
    words = re.findall(r"[a-z]+", stem)
    return tuple(w for w in words if len(w) > 1 and w not in _SET_WORDS)


def _read(z: zipfile.ZipFile, i: zipfile.ZipInfo) -> bytes:
    if i.file_size > MAX_INPUT:
        raise ZipError(f"{i.filename!r} is {i.file_size:,} bytes: larger than any C64 input "
                       f"({MAX_INPUT:,})")  # fmt: skip
    if i.flag_bits & 1:
        raise ZipError(f"{i.filename!r} is encrypted: rc64 has no password to open it with")
    try:
        with z.open(i) as fh:
            data = fh.read(MAX_INPUT + 1)
    except DAMAGE as exc:
        raise ZipError(f"{i.filename!r} cannot be read, the zip is damaged ({exc})") from exc
    if len(data) != i.file_size:
        raise ZipError(f"{i.filename!r} is not the size the zip states")
    return data


def _named(infos: list[zipfile.ZipInfo], want: str) -> list[zipfile.ZipInfo]:
    """The members `--member` means: the full name, else ignoring case, else the bare name."""
    low = want.casefold()
    for same in (
        lambda i: i.filename == want,
        lambda i: i.filename.casefold() == low,
        lambda i: PurePosixPath(i.filename).name.casefold() == low,
    ):
        got = [i for i in infos if same(i)]
        if got:
            return got
    return []


def _line(m: Member, chosen: bool) -> str:
    return f"  {'->' if chosen else '  '} {m.name}  {m.format}  {m.size:,} bytes"


def pick(path: Path, member: str | None = None) -> Picked:
    """The member of the zip at `path` that is the program (`member` names it), or ZipError."""
    try:
        with zipfile.ZipFile(path) as z:
            return _pick(z, path, member)
    except ZipError as exc:
        raise ZipError(f"{path.name}: {exc}") from None
    except DAMAGE as exc:
        raise ZipError(f"{path.name}: damaged zip ({exc})") from exc


def _pick(z: zipfile.ZipFile, path: Path, member: str | None) -> Picked:
    # (a Mac's zip holds a "._name" twin of every file: its attributes, not the file)
    infos = [i for i in z.infolist() if not i.is_dir() and "__MACOSX/" not in i.filename
             and not PurePosixPath(i.filename).name.startswith("._")]  # fmt: skip
    if sum(i.file_size for i in infos) > MAX_TOTAL:
        raise ZipError(f"its members unpack to more than {MAX_TOTAL:,} bytes")
    if member is not None:
        named = _named(infos, member)
        if not named:
            names = ", ".join(sorted(i.filename for i in infos)) or "nothing"
            raise ZipError(f"no member {member!r}; it holds {names}")
        if len(named) > 1:
            raise ZipError(f"{member!r} names {len(named)} members: "
                           + ", ".join(sorted(i.filename for i in named)))  # fmt: skip
        data = _read(z, named[0])
        if data[:4] in MAGIC:
            raise ZipError(f"{named[0].filename!r} is a zip inside the zip, which is not opened: "
                           "unpack it and give rc64 what it holds")  # fmt: skip
    found: list[tuple[Member, zipfile.ZipInfo]] = []
    nested = 0
    for i in infos:
        try:
            got = _read(z, i)
        except ZipError:
            # not passed over when it may be the program: the choice would be another file
            if member is None and _ours(i.filename):
                raise
            continue
        nested += got[:4] in MAGIC
        fmt = kind_of(i.filename, got)
        if fmt is not None:
            sha = hashlib.sha256(got).hexdigest()
            found.append((Member(i.filename, fmt, len(got), sha), i))
    found.sort(key=lambda f: order_key(f[0]))
    if member is not None:
        info = named[0]
        chosen = next((m for m, i in found if i is info), None) or Member(
            info.filename, "as named", len(data), hashlib.sha256(data).hexdigest()
        )
    elif found:
        chosen, info = found[0]
        data = _read(z, info)
    else:
        why = (f"; the {nested} zip(s) inside it are not opened: unpack them and give rc64 what "
               "they hold" if nested else "")  # fmt: skip
        raise ZipError(f"no C64 program among its {len(infos)} member(s){why}")
    lines = _report(path, chosen, [m for m, _i in found], len(infos), member)
    return Picked(path.name, file_sha256(path), chosen, data, lines)


def _report(path: Path, chosen: Member, found: list[Member], n: int,
            member: str | None) -> list[str]:  # fmt: skip
    shown = found if any(m is chosen for m in found) else [chosen, *found]
    out = [f"zip {path.name}: {len(found)} C64 program(s) among {n} member(s)"]
    out += [_line(m, m is chosen) for m in shown]
    if len(shown) > 1 and member is None:
        out.append(
            "chosen by the fixed rule: PRG, cartridge, disk, tape, snapshot, tune, dump; then the "
            "shallowest folder, the longest PRG, the first name; --member NAME picks another"
        )
    disks = ("d64", "d71", "d81", "t64")
    sides = [m.name for m in found if m is not chosen and m.format in disks
             and chosen.format in disks and _set_key(m) == _set_key(chosen)]  # fmt: skip
    if sides:
        out.append("NOT READ, the other sides or disks of the same set: " + ", ".join(sides))
    return out


def same_input(proj: dict[str, Any], path: Path, member: str | None) -> bool:
    """Whether a workspace (its project record) was made from `path`: the same file, the same
    zip (when no other member is asked for), or a zip that resolves to the same member. A
    workspace whose input was since replaced by a snapshot of it (the program start) still counts
    as made from the file it began with (`provenance.original`)."""
    sha = file_sha256(path)
    original = (proj.get("provenance") or {}).get("original")
    ours = {proj.get("sha256"), original.get("sha256") if isinstance(original, dict) else None}
    if not is_zip(path):
        return sha in ours
    if member is None and (proj.get("zip") or {}).get("sha256") == sha:
        return True
    return pick(path, member).member.sha256 in ours


def init(args: argparse.Namespace, direct: Callable[[argparse.Namespace], int]) -> int:
    """`rc64 init` on a zip: the member under a safe name in a private directory, taken from
    there by the direct init, and the zip recorded in `project.json`."""
    from rc64.store.workspace import Workspace  # noqa: PLC0415

    got = pick(Path(args.input), getattr(args, "member", None))
    print("\n".join(got.lines))
    with tempfile.TemporaryDirectory(prefix="rc64-zip-") as tmp:
        src = Path(tmp) / got.file_name()
        src.write_bytes(got.data)
        code = direct(argparse.Namespace(**{**vars(args), "input": str(src), "member": None}))
    if code == 0:
        ws = Workspace(Path(args.workspace))
        ws.write_json(ws.project_path, {**ws.project(), "zip": got.record()}, "project")
    return code
