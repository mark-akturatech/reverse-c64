"""A workspace's release, made in a temporary directory beside its place and moved in when every
check passes.

`missing` lists what a finished program has and this one has not; `make` fills the directory;
`judge` runs the checks and the proof; `place` puts it where it belongs.
"""

from __future__ import annotations

import fnmatch
import hashlib
import json
import re
import shutil
import tempfile
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from rc64 import toolchain, verify
from rc64.analyze.util import parse_hex
from rc64.publish import (
    check,
    merge,
    pages,
    prove,
    readme,
    resources,
    runnable,
    standard,
    start_state,
)
from rc64.publish import source as tree_source
from rc64.publish.records import Book
from rc64.sound.write import PROOF
from rc64.store.workspace import Workspace

DIR = "release"  # drafts, in the workspace
WORK, OUTPUT = "work", "output"
PLACED = "release/placed.json"  # where the release is and what it held
MAIN = "main.prg"  # what main.asm gives when that is not the file to open
FRAMES = 1000  # of each script the opened file is held against the original
DOCS = {"workings": "docs/WORKINGS.md", "interesting": "docs/INTERESTING.md",
        "bugs": "docs/BUGS.md", "readme": "docs/README.md"}  # fmt: skip


class PublishError(RuntimeError):
    """The release cannot be made."""


@dataclass
class Release:
    root: Path  # where it was made
    name: str
    plan: runnable.Plan
    exact: str  # what main.asm gives
    runs: str
    data: bytes  # its bytes
    left_out: list[str] = field(default_factory=list)  # with the reason
    pictures: list[tuple[str, str]] = field(default_factory=list)
    sheets: list[tuple[str, str]] = field(default_factory=list)
    open: int = 0
    clean: dict[str, Any] = field(default_factory=dict)  # what was removed, and how it was tested
    stays: dict[str, bytes] = field(default_factory=dict)  # pages for the workspace's docs/


def missing(b: Book) -> list[str]:
    """What a finished program has and this one has not, for a reader."""
    from rc64.style import tool_names  # noqa: PLC0415

    ws, p = b.ws, b.program
    out = []
    gate = ws.build_dir / "verify.json"
    got = json.loads(gate.read_text(encoding="utf-8")) if gate.is_file() else {}
    if got.get("status") != "PASS":
        out.append("the source has not been shown to give the program byte for byte (`rc64 build`, "
                   "`rc64 verify`)")  # fmt: skip
    if not p.get("overview"):
        out.append("nobody has said what the program is (/re-overview)")
    all_ = [r.id for r in b.facts.of("routine")]
    left = [r for r in all_ if not tool_names.asked(b.facts.semantics, r)]
    if left:
        out.append(f"{len(left)} of {len(all_)} routines have not been read (/re-routines)")
    for name, page in DOCS.items():
        if not b.doc(name).get("sections") and not (name == "bugs" and b.doc("bugs")):
            out.append(f"{Path(page).name} of the documentation is not written (/re-docs)")
    if not p.get("bugs") and _due(b, "bugs"):
        out.append("nobody has looked for bugs (/re-bugs)")
    if not p.get("sound") and _due(b, "sound"):
        out.append("the program makes sound and its sounds have not been exported (/re-sound)")
    if p.get("sound") and not (ws.dir / PROOF).is_file():
        out.append("the exported sounds have not been compared with the program on an emulator "
                   "(`rc64 ai sound prove`)")  # fmt: skip
    raw = sorted(q.name for q in (ws.root / "unprocessed").glob("*.asm"))
    if raw:
        out.append(
            f"{len(raw)} source file{'s are' if len(raw) > 1 else ' is'} not worked through "
            "(unprocessed/)"
        )
    if not looked(b):
        out.append("what a crack left in the program has not been looked for (`rc64 clean`)")
    parts = _parts(ws)
    if parts:
        out.append("the program loads other parts from its disk or tape that this source does not "
                   f"hold: {', '.join(parts)}")  # fmt: skip
    return out


def looked(b: Book) -> bool:
    """The clean version was made, or nothing was found, or nothing ran before the program."""
    from rc64.clean import candidates, run, view  # noqa: PLC0415

    p = b.ws.clean_dir / run.START
    if view.applied(b.ws) or not candidates.has_stage(b.ws.project(), b.facts):
        return True
    return p.is_file() and json.loads(p.read_text(encoding="utf-8")).get(
        "input_sha256") == b.ws.project()["sha256"]  # fmt: skip


def _due(b: Book, kind: str) -> bool:
    from rc64.ai import plan  # noqa: PLC0415

    return bool(plan.build(b.ws, plan.load_tiers(None), [kind], b.facts))


def _parts(ws: Workspace) -> list[str]:
    """The code parts of a disk or tape, and what the program loads once it runs."""
    out = [d.name for d in sorted(ws.parts_dir.iterdir()) if (d / ".rc64").is_dir()] \
        if ws.parts_dir.is_dir() else []  # fmt: skip
    out += (ws.project().get("provenance") or {}).get("loads_after_start") or []
    return [str(x) for x in dict.fromkeys(out)]


def state_of(ws: Workspace) -> dict[str, Any]:
    """What the clean version removed and kept ({}: there is none)."""
    from rc64.clean import view  # noqa: PLC0415

    c = view.shown(ws)
    return c.state if isinstance(c, view.Clean) else {}


def start_of(ws: Workspace, built: bytes, clean: dict[str, Any], pc: int) -> dict[str, Any]:
    """Where a program taken from a running machine starts and lies, and what it needs."""
    from rc64.clean import run  # noqa: PLC0415

    if clean:
        prog = clean["program"]
        lo, hi = (parse_hex(x) for x in prog["span"])
        lo, hi = _trimmed(lo, hi or 0x10000, clean)
        return {"entry": parse_hex(prog["entry"]), "first": lo, "last": hi,
                "start": clean["start"]}  # fmt: skip
    p = ws.clean_dir / run.START
    rec = json.loads(p.read_text(encoding="utf-8")) if p.is_file() else {}
    if rec.get("input_sha256") != ws.project()["sha256"]:
        raise PublishError("nobody has looked what the program needs when it starts: run "
                           "`rc64 clean`")  # fmt: skip
    load = built[0] | built[1] << 8
    lo, hi = _trimmed(max(load, 0x400), load + len(built) - 2, rec)
    return {"entry": pc, "first": lo, "last": hi, "start": rec["start"]}


def _trimmed(lo: int, hi: int, rec: dict[str, Any]) -> tuple[int, int]:
    """Without the bytes at both ends that the tests showed the program never uses: the file that
    is opened need not bring them, and has no room for a program that reaches the last byte."""
    from rc64.clean import view  # noqa: PLC0415

    idle = view.cells(rec.get("idle") or [])
    was = {t: a for a, t in moved(rec).items()}
    while lo < hi and was.get(lo, lo) in idle:
        lo += 1
    while lo < hi and was.get(hi - 1, hi - 1) in idle:
        hi -= 1
    return lo, hi


def stuck(ws: Workspace) -> list[str]:
    """What a crack left that could not be shown to be free to go."""
    from rc64.clean import run  # noqa: PLC0415

    clean = state_of(ws)
    p = ws.clean_dir / run.START
    if not clean and p.is_file():
        clean = json.loads(p.read_text(encoding="utf-8"))
    return [f"{u['start']}-{u['end']}: {u['what']} ({u['refused']})"
            for u in clean.get("stuck") or []]  # fmt: skip


LEFT_OUT = " (This source leaves out {}: nothing uses {}.)"
CELL = re.compile(r"^\.label [\w.]+ = \$([0-9A-F]{4})\b", re.MULTILINE)
SOUND_FILE = re.compile(r"^Kind: .*\binit \$")  # (addresses of the .sid's own code)
PLACE = re.compile(r"\$([0-9A-F]{4})\b")


def cells(root: Path) -> set[int]:
    """The memory the source names without giving it a value: still the program's, also where the
    bytes somebody left there are gone."""
    return {int(m[1], 16) for p in sorted((root / "src").glob("*.asm"))
            for m in CELL.finditer(p.read_text(encoding="utf-8"))}  # fmt: skip


def left_out(text: str, clean: dict[str, Any], held: set[int]) -> str:
    """A page whose paragraphs about something the clean source no longer holds say so. `held`:
    the cells it does."""
    from rc64.clean import view  # noqa: PLC0415

    # (an address of a chip is the chip's, not that of the memory beneath it)
    gone = {a for a in view.cells(clean.get("gone") or []) if not 0xD000 <= a < 0xE000} - held
    out = []
    for ln in text.split("\n"):
        about = list(dict.fromkeys(m[0] for m in PLACE.finditer(ln) if int(m[1], 16) in gone))
        prose = ln.strip() and not ln.lstrip().startswith(("|", "#", "```", "<!--"))
        if about and prose and not SOUND_FILE.match(ln):
            what = " and ".join(f"`{a}`" for a in about)
            ln += LEFT_OUT.format(what, "it" if len(about) == 1 else "them")
        out.append(ln)
    return "\n".join(out)


def gives(removed: set[str]) -> str:
    if not removed:
        return "Assembles to the original program byte for byte."
    return "Assembles to the program without the bytes it does not need; README.md says more."


def _how(b: Book, built: bytes, clean: dict[str, Any]) -> tuple[runnable.Plan, str]:
    """How the program is started, and the name of the file that is opened."""
    ws, fmt = b.ws, b.ws.program_format
    if fmt == "vsf":
        pc = ((b.facts.image.seed or {}).get("cpu") or {}).get("pc") or 0
        how = runnable.plan(fmt, built, start_of(ws, built, clean, pc))
    else:
        how = runnable.plan(fmt, built if fmt == "prg" else ws.program_path.read_bytes())
    return how, b.name + {"crt": ".crt", "cartrom": ".bin"}.get(fmt, ".prg")


def opened(b: Book, root: Path, program: bytes) -> Release:
    """A release that is there, as far as running it needs."""
    clean = state_of(b.ws)
    how, runs = _how(b, program, clean)
    return Release(root, b.name, how, MAIN, runs, program, clean=clean)


def keep(rel: Release, ws: Workspace) -> None:
    """The pages a reader does not get, in the workspace."""
    ws.docs_dir.mkdir(exist_ok=True)
    for name, body in rel.stays.items():
        (ws.docs_dir / name).write_bytes(body)


def make(b: Book, root: Path, lacks: list[str], seen: bool) -> Release:
    """Fill `root`. `b`: the program as it is shown, the clean one when there is one. `lacks`:
    what a draft's README names as missing."""
    ws, fmt = b.ws, b.ws.program_format
    clean = state_of(ws)
    removed = {"crack" if u["kind"] == "crack" else "other" for u in clean.get("units") or []}
    removed |= {"crack"} if clean.get("changed") else set()
    built = (ws.root / "build" / "main.prg").read_bytes()
    how, runs = _how(b, built, clean)
    exact = MAIN if how.two or how.kind == "cartridge" else runs
    names = {ws.input_path.name, ws.program_path.name}
    tree = tree_source.tree(ws.root, b.kinds(), b.title, b.says(), gives(removed),
                            "run.asm" if how.two else None, names)  # fmt: skip
    if tree.unprocessed and not lacks:
        raise PublishError("the source still holds files nobody has worked through")
    tree_source.write(tree, root)
    got = runnable.assemble(root, "main.asm", root.parent / "work")
    rel = Release(root, b.name, how, exact, runs, got, clean=clean)
    _gate(ws, got, built, clean)
    _runs(rel, b, tree, fmt)
    said = _resources(rel, b)
    pg = pages.build(
        b,
        tree,
        next((f for f in said if f.endswith(".sid")), None),
        resources.tracks(b),
    )
    to = moved(clean)
    held = cells(root)
    for path, body in pg.files.items():
        text = left_out(body.decode("utf-8"), clean, held)
        _put(root, path, merge.follow(text, to, got).encode())
    rel.stays = pg.stays
    rel.open = pages.count_open(pg.stays.get("OPEN-QUESTIONS.md", b"").decode("utf-8"))
    _put(root, ".gitignore", standard.ignore(runs).encode())
    facts = readme.Facts(
        how, exact, runs, verify.sha256(got), verify.sha256(_original(ws)), len(_original(ws)),
        check.files_of(root), rel.pictures, rel.sheets, seen, removed, lacks,
        crt=_cartconv(runs, b.facts.image.cart or {}))  # fmt: skip
    from rc64.style import wording  # noqa: PLC0415

    _put(root, "README.md", wording.page(readme.build(b, facts)).encode())
    return rel


def _cartconv(runs: str, cart: dict[str, Any]) -> str:
    """What `cartconv` calls the kind of cartridge a `.crt` is ("" for another file)."""
    if not runs.endswith(".crt"):
        return ""
    return "ultimax" if cart.get("exrom") and not cart.get("game") else "normal"


def _original(ws: Workspace) -> bytes:
    from rc64.clean.view import Clean  # noqa: PLC0415

    return (ws.exact if isinstance(ws, Clean) else ws).program_path.read_bytes()


def _hash(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def _put(root: Path, path: str, body: bytes) -> None:
    p = root / path
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(body)


def _gate(ws: Workspace, got: bytes, built: bytes, clean: dict[str, Any]) -> None:
    """The release's own build gives the bytes the workspace's gate, or its tests, proved."""
    want = built
    if clean:
        if verify.sha256(built) != clean["program"]["sha256"]:
            raise PublishError("the clean source is not the one that was tested: run `rc64 clean`")
    elif ws.program_format == "prg":
        want = ws.program_path.read_bytes()
    if got != want:
        d = verify.diff(want, got, 1)
        raise PublishError("the release's source does not give the program byte for byte"
                           + (f": first difference at {d[0].address}" if d else ""))  # fmt: skip


def _runs(rel: Release, b: Book, tree: tree_source.Tree, fmt: str) -> None:
    """The file that is opened."""
    root, how = rel.root, rel.plan
    if how.kind == "packed":
        text = runnable.source(how, b.title, rel.exact, rel.runs, _entry(b, tree, rel),
                               start_state.names(tree.files))  # fmt: skip
        _put(root, "run.asm", text.encode())
        prg = runnable.packed(root, rel.data, root.parent / "work")
        bad = runnable.check_packed(prg, rel.data, how)
        if bad:
            raise PublishError("the packed program is not the program: " + "; ".join(bad))
        _put(root, rel.runs, prg)
    elif how.kind == "cartridge":
        from rc64.load import crt  # noqa: PLC0415

        img = b.facts.image
        load = rel.data[0] | rel.data[1] << 8
        mem = bytearray(0x10000)
        mem[load : load + len(rel.data) - 2] = rel.data[2:]
        _put(root, rel.runs,
             crt.rebuild(img.cart or {}, b.ws.program_path.read_bytes(), bytes(mem)))  # fmt: skip
    else:
        _put(root, rel.runs, rel.data)


def _entry(b: Book, tree: tree_source.Tree, rel: Release) -> str:
    """The label the program starts at, its address when it has none."""
    was = {t: a for a, t in moved(rel.clean).items()}
    at = was.get(rel.plan.entry, rel.plan.entry)
    name = str(b.names.at.get(at) or "")
    for f, body in tree.files.items():
        text = body.decode("utf-8") if f.endswith(".asm") else ""
        if name and name in tree_source.LABEL_LINE.findall(text):
            space = re.search(r"^\.filenamespace (\w+)", text, flags=re.M)
            return f"{space.group(1)}.{name}" if space else name
    return f"${rel.plan.entry:04x}"


def _resources(rel: Release, b: Book) -> list[str]:
    """The pictures and the sound file; the paths of the latter."""
    said = readme.editor(b)
    keep = {r["resource"]: r for r in said.get("resources") or []}
    kept, gone = resources.sheets(b)
    rel.left_out = [f"{g.label}: {g.why}" for g in gone]
    by: dict[str, list[resources.Sheet]] = {}
    for s in kept:
        word = keep.get(s.ref)
        if word and word["use"] == "leave":
            rel.left_out.append(f"{s.label}: {word['why']}")
        elif s.kind not in resources.SHEETS:
            rel.left_out.append(f"{s.label}: a release has pictures of sprites and characters only")
        else:
            s.caption = b.text(word["caption"]) if word else ""
            by.setdefault(s.kind, []).append(s)
    if "charset" not in by and (plain := resources.tables(b, kept)):
        by["charset"] = plain
    if built := resources.built(b, by.get("charset") or []):
        by["charset"] = built
    if moved := resources.running(b, by.get("sprites") or []):
        by["sprites"] = moved
    for kind, sheets in sorted(by.items(), reverse=True):
        path = resources.SHEETS[kind]
        _put(rel.root, path, resources.together([s.png for s in sheets]))
        rel.sheets.append((path, _alt(" ".join(s.caption or s.purpose for s in sheets).strip()
                                      or "the program's characters")))  # fmt: skip
    taken: set[str] = set()
    shots = {s.id: s for s in resources.shots(b)}
    rows = [(shots[r["picture"]], b.text(r["caption"])) for r in said.get("screens") or []
            if r["picture"] in shots]  # fmt: skip
    if not said:
        rows = [(s, s.seen[0] if s.seen else f"{b.title}: {s.moments[0]}") for s in shots.values()]
    for shot, caption in rows[: standard.SHOTS]:
        name = resources.shot_name(shot, caption, taken)
        _put(rel.root, name, shot.png)
        rel.pictures.append((name, _alt(caption)))
    sounds = resources.sound(b)
    for name, body in sounds.items():
        _put(rel.root, name, body)
    return list(sounds)


def _alt(text: str) -> str:
    return text.replace("[", "(").replace("]", ")").replace("`", "").replace("\n", " ")


# ---- the checks and the place -------------------------------------------------------------------


def still_open(rel: Release, b: Book) -> list[Any]:
    """The questions a deep rewritten program still has: its release has none (RELEASE-LAYOUT.md).
    A program that was not rewritten so deep keeps them in the workspace."""
    from rc64.ai import questions  # noqa: PLC0415
    from rc64.fullrun import state as run_state  # noqa: PLC0415

    if not rel.open or not (run_state.option(run_state.events(b.ws.root), "deep")
                            or questions.written(b.facts.semantics)):  # fmt: skip
        return []
    page = rel.stays["OPEN-QUESTIONS.md"].decode("utf-8")
    head = page.split("\n## Readings that were considered", 1)[0]
    return [check.Problem("the workspace's OPEN-QUESTIONS.md", 0, "open", f"no answer: {ln[2:]}")
            for ln in head.split("\n") if ln.startswith("- ")]  # fmt: skip


def judge(rel: Release, b: Book, draft: bool) -> list[check.Problem]:
    from rc64.clean import words  # noqa: PLC0415

    out = (check.directory(rel.root, b.facts, draft) + check.rebuilt(rel.root, rel.data)
           + check.standing(rel.root, rel.name))  # fmt: skip
    out += still_open(rel, b)
    if draft:  # (its README names the pages that are missing)
        out = [p for p in out if not (p.file == "README.md" and p.text.startswith("names "))]
    return out + [check.Problem(f, n, "removed", text)
                  for f, n, text in words.found(rel.root, rel.clean)]  # fmt: skip


def in_step(rel: Release, b: Book, frames: int = FRAMES) -> str:
    """The file that is opened held against the original on rc64's machine, from the program's
    first instruction on, for a program that was taken from a running machine: "" when they stay
    in step with every script, else what differs."""
    from rc64.clean import proof as steps  # noqa: PLC0415
    from rc64.clean import runs, start, view  # noqa: PLC0415
    from rc64.load import roms  # noqa: PLC0415
    from rc64.trace import recorder  # noqa: PLC0415

    ws = b.ws
    rom = roms.locate().images
    highs = {parse_hex(x.data["hi"]) for x in b.facts.of("pointer")}
    try:
        m = start.opened((rel.root / rel.runs).read_bytes(), rel.plan.entry, rom)
        was = steps.memory(ws.program_path.read_bytes(), "vsf")
        own = {parse_hex(a) for a in (rel.plan.state or {}).get("cells", {})}
        own |= {a for k in ("gone", "unset", "idle") for a in view.cells(rel.clean.get(k) or [])}
        own |= set(moved(rel.clean).values())
        for a in range(0x0400, 0x10000):  # (what earlier stages left there, shown for a moment)
            if not (b.facts.image.loaded(a) or a in own):
                m.ram[a] = was[a]
    except recorder.RecordError as exc:
        return str(exc)
    got = steps.started(ws.program_path.read_bytes(), "vsf", rom, runs.scripts(ws, frames), frames,
                        m, moved(rel.clean), highs)  # fmt: skip
    return "; ".join(f"{r.script}: {r.at}" for r in got if not r.same)


def moved(clean: dict[str, Any]) -> dict[int, int]:
    """Where each byte of the original lies in the clean program, for those that moved."""
    out: dict[int, int] = {}
    for s, e, t in (clean.get("program") or {}).get("moves") or []:
        lo = parse_hex(s)
        out |= {a: parse_hex(t) + a - lo for a in range(lo, parse_hex(e) or 0x10000)}
    return out


def proof(rel: Release, b: Book) -> prove.Proof:
    """VICE shows the original's first screen when the file is opened as a person would."""
    ws = b.ws
    off = 2 + rel.plan.entry - (rel.data[0] | rel.data[1] << 8)
    code = rel.data[off : off + 3] if rel.plan.kind != "cartridge" else b""
    return prove.prove(ws.program_path, ws.program_format, rel.plan, rel.root / rel.runs, code)


def dest_of(ws: Workspace, name: str, draft: bool, given: Path | None = None) -> Path:
    """`output/<name>/` beside the directory of the workspaces; a draft stays in the workspace."""
    if given:
        return given
    if draft:
        return ws.root / DIR / f"{name}-draft"
    up = ws.root.resolve().parent
    return (up.parent if up.name in (WORK, OUTPUT) else up) / OUTPUT / name


def place(rel: Release, ws: Workspace, dest: Path, draft: bool = False) -> None:
    """Move the release to `dest`; one that was there stays until the new one is in, and its git
    history goes along."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    files = {f: _hash(rel.root / f) for f in check.files_of(rel.root)}
    old = ws.dir / "release" / "before"
    shutil.rmtree(old, ignore_errors=True)
    if dest.exists():
        shutil.move(str(dest), str(old))
    try:
        shutil.move(str(rel.root), str(dest))
        if (old / ".git").exists():
            shutil.move(str(old / ".git"), str(dest / ".git"))
    except OSError:
        if old.exists() and not dest.exists():
            shutil.move(str(old), str(dest))
        raise
    shutil.rmtree(old, ignore_errors=True)
    if draft:
        return
    rec = {"dest": str(dest.resolve()), "files": files}
    (ws.dir / PLACED).write_text(json.dumps(rec, indent=1) + "\n", encoding="utf-8")


def placed(ws: Workspace) -> dict[str, Any]:
    p = ws.dir / PLACED
    return dict(json.loads(p.read_text(encoding="utf-8"))) if p.is_file() else {}


def foreign(ws: Workspace, dest: Path) -> str | None:
    """Why `dest` may not be replaced: only what publish made there, as it made it, ever is."""
    if not dest.exists() or dest.is_dir() and not any(dest.iterdir()):
        return None
    if (dest / ".rc64").exists():
        return (f"{dest} is a workspace: move it out of the way first (`rc64 workspace move "
                f"{dest} {dest.resolve().parent.parent / WORK / dest.name}`)")  # fmt: skip
    rec = placed(ws)
    if rec.get("dest") != str(dest.resolve()) or not dest.is_dir():
        return f"{dest} was not made by `rc64 publish` from this workspace"
    mine = [f for f in check.files_of(dest) if not f.startswith(".git/")
            and not any(fnmatch.fnmatch(Path(f).name, w) for w in standard.UNKEPT)]  # fmt: skip
    edited = [f for f in mine if rec["files"].get(f) != _hash(dest / f)]
    if edited:
        return (f"{len(edited)} file(s) in {dest} were changed or added since it was published "
                f"({', '.join(edited[:3])}): move them away first")  # fmt: skip
    return None


def workspace_of(root: Path) -> Workspace:
    """The workspace a release was made from: around it, or among `work/` beside `output/`."""
    root = root.resolve()
    for p in sorted((root.parent.parent / WORK).glob(f"*/.rc64/{PLACED}")):
        ws = Workspace(p.parents[len(Path(PLACED).parts)])
        if placed(ws).get("dest") == str(root):
            return ws
    return Workspace.find(root.parent)


def workspace_tmp(ws: Workspace) -> tempfile.TemporaryDirectory[str]:
    (ws.dir / "release").mkdir(parents=True, exist_ok=True)
    return tempfile.TemporaryDirectory(prefix="made-", dir=ws.dir / "release")


Say = Callable[[str], Any]
ToolchainError = toolchain.ToolchainError
