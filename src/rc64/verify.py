"""The verify gate: assemble a source and prove it reproduces a reference PRG byte for byte."""

from __future__ import annotations

import hashlib
import tempfile
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path

from rc64 import toolchain
from rc64.render import raw

MAX_DIFFS = 10


class Status(Enum):
    PASS = 0
    FAIL = 1
    ERROR = 2

    @property
    def exit_code(self) -> int:
        return self.value


@dataclass(frozen=True)
class Diff:
    offset: int  # offset in the PRG file, load address bytes included
    address: str  # absolute C64 address, or `load+0`/`load+1` for the header
    expected: int | None  # None when the reference is shorter
    actual: int | None  # None when the built file is shorter


@dataclass
class VerifyResult:
    status: Status
    sha256: str | None = None
    expected_size: int | None = None
    actual_size: int | None = None
    diffs: list[Diff] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    build: toolchain.BuildResult | None = None


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def diff(expected: bytes, actual: bytes, limit: int = MAX_DIFFS) -> list[Diff]:
    """The first `limit` differing offsets, mapped to C64 addresses via the reference's load."""
    load = expected[0] | expected[1] << 8 if len(expected) >= 2 else 0
    out: list[Diff] = []
    for off in range(max(len(expected), len(actual))):
        e = expected[off] if off < len(expected) else None
        a = actual[off] if off < len(actual) else None
        if e == a:
            continue
        addr = f"load+{off}" if off < 2 else f"${(load + off - 2) & 0xFFFF:04X}"
        out.append(Diff(off, addr, e, a))
        if len(out) == limit:
            break
    return out


def compare(expected: bytes, actual: bytes) -> VerifyResult:
    if expected == actual:
        return VerifyResult(Status.PASS, sha256(actual), len(expected), len(actual))
    return VerifyResult(
        Status.FAIL, sha256(actual), len(expected), len(actual), diff(expected, actual)
    )


def verify(source: Path, reference: Path) -> VerifyResult:
    """Assemble `source` with the pinned invocation and compare with `reference`."""
    if not reference.is_file():
        return VerifyResult(Status.ERROR, errors=[f"reference not found: {reference}"])
    expected = reference.read_bytes()
    with tempfile.TemporaryDirectory(prefix="rc64-verify-") as tmp:
        try:
            build = toolchain.assemble(source, Path(tmp))
        except toolchain.ToolchainError as exc:
            return VerifyResult(Status.ERROR, errors=[str(exc)])
        if not build.ok or build.prg is None:
            return VerifyResult(Status.ERROR, errors=build.errors, build=build)
        result = compare(expected, build.prg.read_bytes())
    result.build = build
    return result


def verify_raw(prg: Path) -> VerifyResult:
    """Render `prg` raw, assemble it and compare it with the original."""
    if not prg.is_file():
        return VerifyResult(Status.ERROR, errors=[f"PRG not found: {prg}"])
    try:
        text = raw.render(prg.read_bytes(), prg.name)
    except raw.RawRenderError as exc:
        return VerifyResult(Status.ERROR, errors=[f"{prg}: {exc}"])
    with tempfile.TemporaryDirectory(prefix="rc64-raw-") as tmp:
        src = Path(tmp) / "src" / f"{prg.stem}.asm"
        src.parent.mkdir()
        src.write_text(text, encoding="ascii")
        return verify(src, prg)


def report(result: VerifyResult) -> str:
    """Human-readable gate output: PASS, FAIL or ERROR on the first line."""
    if result.status is Status.PASS:
        return f"PASS  sha256 {result.sha256}  ({result.actual_size} bytes)"
    if result.status is Status.ERROR:
        return "\n".join(["ERROR", *(f"  {ln}" for ln in result.errors)])

    def byte(b: int | None) -> str:
        return "--" if b is None else f"{b:02X}"

    lines = [
        f"FAIL  expected {result.expected_size} bytes, got {result.actual_size} bytes",
        f"  built sha256 {result.sha256}",
        f"  first {len(result.diffs)} differing addresses (expected -> actual):",
    ]
    lines += [f"    {d.address:>7}  {byte(d.expected)} -> {byte(d.actual)}" for d in result.diffs]
    return "\n".join(lines)
