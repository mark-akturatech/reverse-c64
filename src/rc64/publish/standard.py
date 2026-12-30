"""What a release looks like: the tree of `docs/RELEASE-LAYOUT.md` as code (release-layout).

That page is the standard, this the one place in the code that knows it; a test holds the two
against each other. `differs` lists what a directory has too much or too little; `git` is the proof
that what a person commits is the source and never the program.
"""

from __future__ import annotations

import os
import re
import shlex
import shutil
import subprocess
from pathlib import Path

from rc64 import toolchain

DOCS = ("WORKINGS.md", "INTERESTING.md", "BUGS.md", "CHEATS.md", "TERMINOLOGY.md")
REQUIRED = ("README.md", ".gitignore", "main.asm")
SOURCE = ("common", "resources", "variables", "const", "io", "layout")  # beside the modules
SHOTS = 3
# every path a release may have; `{name}` is the release's own
ALLOWED = (
    "README.md", "main.asm", "run.asm", ".gitignore", "{name}.(?:prg|crt|bin)",
    r"src/[a-z][a-z0-9_]*\.asm",
    r"assets/[a-z]+(?:-[a-z0-9-]+)?\.(?:bin|asm)",
    *(f"docs/{d}" for d in DOCS),
    r"resources/{name}\.sid", r"resources/{name}\.songlengths", r"resources/sprites\.png",
    r"resources/charset\.png", r"resources/screenshots/[a-z0-9-]+\.png",
)  # fmt: skip
IMAGES = (".prg", ".d64", ".d71", ".d81", ".crt", ".t64", ".tap", ".p00", ".vsf", ".zip")
DISKS = (174848, 175531, 196608, 349696, 351062, 819200, 822400)
HEADS = (b"C64S tape", b"C64-TAPE-RAW", b"C64 CARTRIDGE", b"C64File", b"VICE Snapshot File",
         b"PK\x03\x04")  # fmt: skip
WRITTEN = ("*.sym", "*.dbg", "*.vs", "*.source.txt", "*.class", "*.log", "ByteDump.txt")
TOOL = ("*.jar", "KickAss.cfg", ".source.txt")
UNKEPT = (*(f"*{e}" for e in IMAGES), *WRITTEN, *TOOL)  # files nobody has to keep


class GitError(RuntimeError):
    """git could not be asked."""


ROM = "main.bin"  # a cartridge's memory, on the way to its `.crt`
CARTCONV = "cartconv"


def ignore(runs: str) -> str:
    """The release's `.gitignore`. `runs`: the file that is opened."""
    out = ["# The program itself: the build lines in README.md make it."]
    out += [f"*{e}" for e in IMAGES]
    if Path(runs).suffix not in IMAGES:
        out.append(f"/{runs}")
    out += ["", "# What else KickAssembler writes, and KickAssembler.", *WRITTEN, *TOOL]
    if Path(runs).suffix == ".crt":
        out.append(f"/{ROM}")
    return "\n".join(out) + "\n"


def differs(files: list[str], name: str) -> list[tuple[str, str]]:
    """(path, what is wrong with it) of the files of a release called `name`."""
    pats = [re.compile(p.replace("{name}", re.escape(name))) for p in ALLOWED]
    out = [(f, "has no place in a release (docs/RELEASE-LAYOUT.md)") for f in files
           if not any(p.fullmatch(f) for p in pats)]  # fmt: skip
    out += [(f, "is missing") for f in REQUIRED if f not in files]
    if not any(re.fullmatch(rf"{re.escape(name)}\.(prg|crt|bin)", f) for f in files):
        out.append((f"{name}.prg", "is missing"))
    shots = [f for f in files if f.startswith("resources/screenshots/")]
    out += [(f, f"is one screenshot too many: at most {SHOTS}") for f in shots[SHOTS:]]
    return out


def lines_of(readme: str) -> list[str]:
    """The build lines a README gives."""
    return re.findall(r"^(?:java -jar KickAss\.jar|cartconv) .+$", readme, flags=re.M)


def is_program(path: str, body: bytes, programs: list[bytes]) -> bool:
    """A program image, by its name, its size, its head or because it holds the program."""
    if path.endswith(".sid"):
        return False
    return (Path(path).suffix.lower() in IMAGES or len(body) in DISKS or body.startswith(HEADS)
            or any(len(p) > 2 and p[2:] in body for p in programs))  # fmt: skip


def _git(root: Path, *args: str) -> str:
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env |= {"GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_SYSTEM": os.devnull}
    try:
        r = subprocess.run(["git", *args], cwd=root, env=env, capture_output=True, text=True,
                           check=True, timeout=60)  # fmt: skip
    except (OSError, subprocess.SubprocessError) as exc:
        raise GitError(f"git {args[0]}: {exc}") from exc
    return r.stdout


def git(root: Path, tmp: Path, name: str) -> list[tuple[str, str]]:
    """What a person would push: a copy of the release, built with README's own lines, everything
    added. Wrong are a program or a build product among it, and a file that is left behind."""
    copy = tmp / "pushed"
    shutil.copytree(root, copy)
    there = {str(p.relative_to(copy)) for p in copy.rglob("*") if p.is_file()}
    _git(copy, "init", "-q")
    out: list[tuple[str, str]] = []
    for line in lines_of((copy / "README.md").read_text(encoding="utf-8")):
        said = shlex.split(line)
        if said[0] == CARTCONV and shutil.which(CARTCONV) is None:
            continue
        run = said if said[0] == CARTCONV else [toolchain.kickass_path(), *said[3:]]
        got = subprocess.run(run, cwd=copy,
                             capture_output=True, text=True, timeout=600, check=False)  # fmt: skip
        if got.returncode:
            out.append(("README.md", f"the build line `{line}` fails"))
    made = [p.read_bytes() for p in copy.glob("*.prg")]
    _git(copy, "add", "-A")
    staged = set(_git(copy, "ls-files", "-z").split("\0")) - {""}
    for f in sorted(staged):
        if is_program(f, (copy / f).read_bytes(), made):
            out.append((f, "is the program itself: git would push it"))
        elif f not in there:
            out.append((f, "is written by the build: git would push it"))
    keep = {f for f in there if not re.fullmatch(rf"{re.escape(name)}\.\w+", f)}
    out += [(f, "is ignored by .gitignore: git would leave it behind") for f in keep - staged]
    return out
