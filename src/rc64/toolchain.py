"""External tools the harness depends on, and the single place KickAssembler is invoked.

Required tools are KickAssembler, a Java runtime and VICE (`x64sc`, `c1541`). The other
assemblers are optional: only hand-built fixtures use them, never rc64 itself. Xvfb and xdotool
are optional too: only `rc64 probe`'s `vice` backend needs them (`HINTS`).

`assemble()` is the only code that builds a KickAssembler command line. It copies the source
directory into a fresh temporary directory, assembles there with fixed options that do not alter
emitted bytes, and copies out only the PRG and the symbol file, so stale outputs can never
satisfy the verify gate.
"""

from __future__ import annotations

import re
import shutil
import subprocess
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

# Tool name -> (required, arguments that make it print a version or banner).
TOOLS: dict[str, tuple[bool, list[str]]] = {
    "kickass": (True, []),
    "java": (True, ["--version"]),
    "x64sc": (True, ["--version"]),
    "c1541": (True, ["-version"]),
    "64tass": (False, ["--version"]),
    "acme": (False, ["--version"]),
    "dasm": (False, []),
    "ca65": (False, ["--version"]),
    "ld65": (False, ["--version"]),
    "Xvfb": (False, ["-version"]),
    "xdotool": (False, ["version"]),
}
# what an optional tool is for, and how to get it (printed by `rc64 doctor` when it is missing)
HINTS: dict[str, str] = {
    "Xvfb": "the probe's vice backend (a virtual display): install xorg-server-xvfb (Arch) or "
    "xvfb (Debian, Ubuntu)",
    "xdotool": "the probe's vice backend (key events on that display): install xdotool",
}

_VERSION_LINE = re.compile(r"\d+\.\d+")
_KICKASS_VERSION = re.compile(r"Kick Assembler (v\S+)")
ERROR_LINES = 5
OUT_DIR = "rc64-out"

# KickAssembler progress chatter, dropped when collecting error lines.
_CHATTER = re.compile(
    r"^(//|Output dir:|parsing|flex pass|Output pass|Writing |Got |Made |Preprocessing|"
    r"Assembling|Using )"
)


# never read by the assembler: not copied into the build directory
IGNORED = (".git", "__pycache__", ".rc64")
# a workspace's own output directories, which its source never reads either: the exports for
# people live under `docs/assets/`, so a hand-written tree that keeps what it imports in a
# directory called `assets` is copied like any other
WORKSPACE_IGNORED = ("docs", "build", "pruned", "release")


class ToolchainError(Exception):
    """A required external tool is missing or cannot be run."""


@dataclass(frozen=True)
class ToolStatus:
    name: str
    required: bool
    present: bool
    path: str | None
    version: str | None

    def as_json(self) -> dict[str, object]:
        return {
            "present": self.present,
            "required": self.required,
            "path": self.path,
            "version": self.version,
        }


def _version_from(output: str) -> str | None:
    for line in output.splitlines():
        if _VERSION_LINE.search(line):
            return line.strip().strip("/").strip()[:70]
    return None


def probe(name: str) -> ToolStatus:
    """Find a tool on PATH and ask it for its version."""
    required, args = TOOLS[name]
    path = shutil.which(name)
    if path is None:
        return ToolStatus(name, required, False, None, None)
    try:
        proc = subprocess.run(
            [path, *args],
            capture_output=True,
            text=True,
            timeout=20,
            check=False,
            stdin=subprocess.DEVNULL,
        )
        version = _version_from(proc.stdout + "\n" + proc.stderr)
    except (OSError, subprocess.TimeoutExpired) as exc:
        version = f"probe failed: {exc}"
    return ToolStatus(name, required, True, path, version)


def inventory() -> list[ToolStatus]:
    return [probe(name) for name in TOOLS]


def kickass_path() -> str:
    path = shutil.which("kickass")
    if path is None:
        raise ToolchainError("kickass not found on PATH (run `rc64 doctor`)")
    return path


def version() -> str:
    """The KickAssembler version string, for example `v5.25`."""
    proc = subprocess.run(
        [kickass_path()],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
        stdin=subprocess.DEVNULL,
    )
    m = _KICKASS_VERSION.search(proc.stdout + proc.stderr)
    if m is None:
        raise ToolchainError("kickass did not report a version")
    return m.group(1)


@dataclass
class BuildResult:
    """The outcome of one assembly.

    `command` is relative to a copy of the source directory, so running it again in such a copy
    reproduces the PRG. `errors` holds at most the first five lines of assembler error output.
    """

    ok: bool
    command: list[str]
    version: str | None
    source: Path
    prg: Path | None
    sym: Path | None
    returncode: int
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    dbg: Path | None = None  # KickAssembler's debug dump, source paths rewritten
    vs: Path | None = None  # VICE label file


def _error_lines(output: str) -> list[str]:
    lines = [ln.rstrip() for ln in output.splitlines()]
    kept = [ln for ln in lines if ln.strip() and not _CHATTER.match(ln)]
    return kept[:ERROR_LINES]


def command_for(main: str, kickass: str = "kickass") -> list[str]:
    """The pinned command line, run from the root of a copy of the source directory.

    Options: CBM PRG output with the two-byte load address (KickAssembler's default), written to
    `rc64-out/<stem>.prg`, with a symbol file, the debug dump (`.dbg`) and VICE labels (`.vs`)
    beside it. Nothing here changes emitted bytes.
    """
    stem = Path(main).stem
    return [
        kickass,
        main,
        "-o",
        f"{OUT_DIR}/{stem}.prg",
        "-symbolfile",
        "-symbolfiledir",
        OUT_DIR,
        "-debugdump",
        "-vicesymbols",
    ]


def assemble(main: Path, workdir: Path, skip: tuple[str, ...] = ()) -> BuildResult:
    """Assemble `main` and copy `<stem>.prg` and `<stem>.sym` into `workdir`.

    The source's directory is copied to a temporary directory and built there (without the
    directories named in `skip`). On failure no `.prg` is left in `workdir`.
    """
    main = main.resolve()
    workdir.mkdir(parents=True, exist_ok=True)
    stem = main.stem
    dest_prg, dest_sym = workdir / f"{stem}.prg", workdir / f"{stem}.sym"
    for stale in (dest_prg, dest_sym, workdir / f"{stem}.dbg", workdir / f"{stem}.vs"):
        stale.unlink(missing_ok=True)

    command = command_for(main.name, kickass_path())

    def failed(returncode: int, errors: list[str], ver: str | None) -> BuildResult:
        return BuildResult(False, command, ver, main, None, None, returncode, errors)

    if not main.is_file():
        return failed(-1, [f"source not found: {main}"], None)

    with tempfile.TemporaryDirectory(prefix="rc64-kick-") as tmp:
        tree = Path(tmp) / "src"
        shutil.copytree(main.parent, tree, ignore=shutil.ignore_patterns(*IGNORED, *skip))
        out = tree / OUT_DIR
        shutil.rmtree(out, ignore_errors=True)
        out.mkdir()
        try:
            proc = subprocess.run(
                command,
                cwd=tree,
                capture_output=True,
                text=True,
                timeout=300,
                check=False,
                stdin=subprocess.DEVNULL,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            return failed(-1, [f"kickass could not run: {exc}"], None)
        output = proc.stdout + "\n" + proc.stderr
        m = _KICKASS_VERSION.search(output)
        ver = m.group(1) if m else None
        built_prg, built_sym = out / f"{stem}.prg", out / f"{stem}.sym"
        if proc.returncode != 0:
            # Report paths in the caller's source tree, not the temporary copy.
            errors = [ln.replace(str(tree), str(main.parent)) for ln in _error_lines(output)]
            return failed(proc.returncode, errors or ["kickass failed"], ver)
        if not built_prg.is_file():
            return failed(proc.returncode, ["kickass wrote no output file"], ver)
        shutil.copyfile(built_prg, dest_prg)
        sym = None
        if built_sym.is_file():
            shutil.copyfile(built_sym, dest_sym)
            sym = dest_sym
        warnings = [
            ln.strip().replace(str(tree), str(main.parent))
            for ln in output.splitlines()
            if "Warning:" in ln
        ]
        # debugger files: the dump names source files by absolute path, so the temporary
        # directory is rewritten to the directory the source really lives in
        dbg = vs = None
        if (out / f"{stem}.dbg").is_file():
            text = (out / f"{stem}.dbg").read_text()
            if str(tree) not in text:
                raise ToolchainError(
                    f"the debug dump names no source under {tree}: its format has changed"
                )
            dbg = workdir / f"{stem}.dbg"
            dbg.write_text(text.replace(str(tree), str(main.parent)))
        if (out / f"{stem}.vs").is_file():
            vs = workdir / f"{stem}.vs"
            shutil.copyfile(out / f"{stem}.vs", vs)
    return BuildResult(
        True, command, ver, main, dest_prg, sym, proc.returncode, warnings=warnings, dbg=dbg, vs=vs
    )
