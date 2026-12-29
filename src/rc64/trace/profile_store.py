"""The profile file, its cache key and the cache.

A workspace's profile is `.rc64/profile/profile.json.gz` (schema `profile`) with its pictures
in `.rc64/profile/pictures/<script>-<frame>.png`. The same input, scripts and machine give
the same bytes (sorted JSON, gzip with `mtime=0`).

The key is not all of rc64's source (`rc64.analyze.cache.source_hash`, which any edit
changes): a profile costs seconds per script, and only the machine decides what it holds. It is
the SHA-256 of the program, its format and entry, the ROM images, the scripts, the frames,
the source of every `rc64` module in `rc64.trace.profile`'s import closure (read from the
modules' imports with `ast`, function-level imports included, so a new import joins the key
by itself) and the KB files those modules read (every `table("...")` they name, and the
record files when one calls `records(`). The cache keeps one gzipped JSON per key, the profile
and its pictures, under `$RC64_CACHE_DIR` (default `~/.cache/rc64`), as the boot cache does.
"""

from __future__ import annotations

import ast
import base64
import functools
import gzip
import hashlib
import json
import os
import shutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from rc64 import kbdata
from rc64.store import schema

FILE = "profile.json.gz"
PICTURES = "pictures"
ROOT_MODULE = "rc64.trace.profile"
PACKAGE = Path(__file__).resolve().parents[1]  # src/rc64


class ProfileError(ValueError):
    """A profile file that cannot be read."""


# ---- the key ------------------------------------------------------------------------------------


def _module_file(mod: str, package: Path) -> Path | None:
    parts = mod.split(".")
    if parts[0] != "rc64":
        return None
    p = package.joinpath(*parts[1:])
    if (p / "__init__.py").is_file():
        return p / "__init__.py"
    if p.with_suffix(".py").is_file():
        return p.with_suffix(".py")
    return None


def closure(start: str = ROOT_MODULE, package: Path = PACKAGE) -> dict[str, Path]:
    """Every `rc64` module `start` imports, at any depth and at any level of the code (a
    function's own imports too), with the packages that hold them: name -> file."""
    seen: dict[str, Path] = {}
    todo = [start]
    while todo:
        mod = todo.pop()
        if mod in seen:
            continue
        path = _module_file(mod, package)
        if path is None:
            continue
        seen[mod] = path
        parts = mod.split(".")
        todo += [".".join(parts[:i]) for i in range(1, len(parts))]
        for n in ast.walk(ast.parse(path.read_text())):
            if isinstance(n, ast.Import):
                todo += [a.name for a in n.names]
            elif isinstance(n, ast.ImportFrom) and n.module and n.level == 0:
                todo.append(n.module)
                todo += [f"{n.module}.{a.name}" for a in n.names]
    return seen


def kb_reads(files: dict[str, Path]) -> tuple[set[str], bool, list[str]]:
    """The KB tables the modules name in `table("...")` calls, whether one calls `records(`,
    and the calls whose table name is not a literal (the key could not hold them)."""
    tables: set[str] = set()
    records = False
    loose: list[str] = []
    for mod, path in sorted(files.items()):
        for n in ast.walk(ast.parse(path.read_text())):
            if not isinstance(n, ast.Call):
                continue
            f = n.func
            name = (
                f.attr if isinstance(f, ast.Attribute) else f.id if isinstance(f, ast.Name) else ""
            )
            if name == "records":
                records = True
            if name != "table" or not n.args:  # (a module's own `table()` takes none)
                continue
            arg = n.args[0] if n.args else None
            if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
                tables.add(arg.value)
            elif mod != "rc64.kbdata":
                loose.append(f"{mod}:{n.lineno}")
    return tables, records, loose


@functools.cache
def machine_hash(package: Path = PACKAGE) -> str:
    """The SHA-256 of the machine's source and the KB files it reads."""
    files = closure(ROOT_MODULE, package)
    h = hashlib.sha256()
    for mod, path in sorted(files.items()):
        h.update(f"{mod}\0".encode() + path.read_bytes() + b"\0")
    tables, records, _loose = kb_reads(files)
    root = kbdata.kb_root()
    for t in sorted(tables):
        p = root / "tables" / f"{t}.json"
        h.update(f"table {t}\0".encode() + (p.read_bytes() if p.is_file() else b"-") + b"\0")
    if records:
        index = root / "index.json"
        h.update(index.read_bytes())
        for f in json.loads(index.read_text())["spaces"]["c64"]["files"]:
            h.update((root / f["path"]).read_bytes())
    return h.hexdigest()


def key(
    program: bytes,
    fmt: str,
    entry: int | None,
    rom: dict[str, bytes],
    scripts: list[str],
    frames: int,
) -> str:
    from rc64.trace import profile  # noqa: PLC0415

    h = hashlib.sha256(f"rc64-profile {profile.FORMAT}\0{fmt}\0{entry}\0".encode())
    h.update(hashlib.sha256(program).digest())
    for kind in sorted(rom):
        h.update(f"{kind}\0".encode() + hashlib.sha256(rom[kind]).digest())
    scs = [profile.script(s, frames).to_json() for s in scripts]
    h.update(json.dumps([scripts, scs, frames], sort_keys=True).encode())
    h.update(machine_hash().encode())
    return h.hexdigest()


# ---- the file -----------------------------------------------------------------------------------


@dataclass
class Profile:
    obj: dict[str, Any]
    images: dict[str, bytes] = field(default_factory=dict)


def _bytes(obj: dict[str, Any]) -> bytes:
    text = json.dumps(obj, sort_keys=True, separators=(",", ":"))
    return gzip.compress(text.encode(), mtime=0)


def save(prof: Profile, out: Path) -> None:
    """Replace the profile in `out` (`.rc64/profile/`) with `prof`."""
    schema.validate(prof.obj, "profile")
    if out.exists():
        shutil.rmtree(out)
    (out / PICTURES).mkdir(parents=True)
    (out / FILE).write_bytes(_bytes(prof.obj))
    for name, data in sorted(prof.images.items()):
        (out / PICTURES / name).write_bytes(data)


def load(out: Path) -> dict[str, Any] | None:
    """The profile in `out`, None when there is none; `ProfileError` when it is unreadable."""
    p = out / FILE
    if not p.is_file():
        return None
    try:
        obj = json.loads(gzip.decompress(p.read_bytes()))
        schema.validate(obj, "profile")
    except (OSError, ValueError, schema.SchemaError) as exc:
        raise ProfileError(f"{p.name}: {exc}") from exc
    return dict(obj)


# ---- the cache ----------------------------------------------------------------------------------


def cache_root() -> Path:
    root = os.environ.get("RC64_CACHE_DIR") or os.path.join(
        os.environ.get("XDG_CACHE_HOME") or os.path.expanduser("~/.cache"), "rc64"
    )
    return Path(root)


def _cache_file(k: str) -> Path:
    return cache_root() / f"profile-{k[:24]}.json.gz"


def cached(k: str) -> Profile | None:
    try:
        obj = json.loads(gzip.decompress(_cache_file(k).read_bytes()))
        if obj["profile"]["key"] != k:
            return None
        return Profile(obj["profile"], {n: base64.b64decode(v) for n, v in obj["pictures"].items()})
    except (OSError, ValueError, KeyError, TypeError):
        return None


def keep(prof: Profile) -> None:
    obj = {
        "profile": prof.obj,
        "pictures": {n: base64.b64encode(v).decode() for n, v in sorted(prof.images.items())},
    }
    path = _cache_file(prof.obj["key"])
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(f".{os.getpid()}.tmp")
        tmp.write_bytes(_bytes(obj))
        tmp.replace(path)
    except OSError:
        pass  # (no cache: the next profile runs again)


def profile(
    program: bytes,
    fmt: str,
    entry: int | None,
    rom: dict[str, bytes],
    sha256: str,
    scripts: list[str],
    frames: int,
) -> tuple[Profile, bool]:
    """The profile of the program (`sha256`: the workspace's input) and whether the cache
    answered; every script runs on a miss."""
    from rc64.trace import profile as prof_mod  # noqa: PLC0415

    k = key(program, fmt, entry, rom, scripts, frames)
    got = cached(k)
    if got is not None:
        got.obj["input_sha256"] = sha256
        return got, True
    runs = []
    images: dict[str, bytes] = {}
    for name in scripts:
        run, imgs = prof_mod.run(program, fmt, rom, name, frames, entry)
        runs.append(run)
        images.update(imgs)
    out = Profile(
        {"format": prof_mod.FORMAT, "input_sha256": sha256, "key": k, "runs": runs}, images
    )
    keep(out)
    return out, False
