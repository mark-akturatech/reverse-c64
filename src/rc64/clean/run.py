"""The clean version made: found, tested, written.

`make` runs the steps in order and leaves the workspace as it was unless every one passes. The
exact source is not touched but for its place: `exact/` once the root holds the clean one.
"""

from __future__ import annotations

import dataclasses
import hashlib
import json
import shutil
import tempfile
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from rc64 import pipeline, toolchain
from rc64.analyze.util import hx, parse_hex
from rc64.clean import candidates, proof, report, runs, start, view
from rc64.clean.candidates import Unit
from rc64.clean.view import NAME, Clean, applied, cells, end, rows, spans
from rc64.facts import Facts
from rc64.load import crt, roms, vsf
from rc64.render import emitters, layout, manifest, registry
from rc64.semantics import tables
from rc64.store.workspace import Workspace

FORMAT = 5
USE, SIFTED = "use.json", "sifted.json"  # what the runs and the tests said, kept
START = "start.json"  # looked at and nothing removed; what a snapshot needs at its start
WATCHED = ("idle", "play 1")  # the scripts VICE runs too
VICE_FRAMES = 1000
Say = Callable[[str], None]


class CleanError(RuntimeError):
    """The clean version cannot be made; what was there stays."""


@dataclass
class Made:
    done: bool
    why: str = ""
    state: dict[str, Any] = field(default_factory=dict)


def _sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


# ---- the healed program and its analysis --------------------------------------------------------


def _healed(ws: Workspace, exact: Facts) -> tuple[bytes, list[dict[str, Any]]]:
    data, fmt = ws.program_path.read_bytes(), ws.program_format
    new: dict[int, int] = {}
    said = []
    for c in exact.of("earlier_change"):
        s = parse_hex(c.data["start"])
        new |= {s + i: parse_hex(v) for i, v in enumerate(c.data["before"])}
        said.append({k: c.data.get(k) for k in ("start", "end", "before", "after", "was", "now")})
    if new:
        data = proof.patched(data, fmt, new)
        data = vsf.unchanged(data) if fmt == "vsf" else data
    return data, said


def prepare(ws: Workspace, data: bytes, scripts: runs.Scripts, frames: int, say: Say) -> Clean:
    """The healed program analysed in the clean store, with what its runs say about addresses."""
    from rc64 import cli_profile  # noqa: PLC0415
    from rc64.load import formats  # noqa: PLC0415
    from rc64.relocate import evidence  # noqa: PLC0415

    c = Clean(ws, raw=True)
    (c.dir / "input").mkdir(parents=True, exist_ok=True)
    proj = json.loads(json.dumps(ws.project()))
    same = _sha(data) == _sha(ws.program_path.read_bytes())
    name = ws.program_path.name
    path = c.dir / "input" / name
    if not path.is_file() or path.read_bytes() != data:
        path.write_bytes(data)
    if not same:
        (proj.get("provenance") or {}).pop("changes", None)
    proj |= {"input": f"input/{name}", "sha256": _sha(data), "size": len(data),
             "format": ws.program_format}  # fmt: skip
    proj.pop("container", None)
    c.write_json(c.project_path, proj, "project")
    shutil.copyfile(ws.directives_path, c.directives_path)
    c.link()
    for n in ("probes", "profile", "trace"):
        there, here = ws.dir / n, c.dir / n
        if same and there.exists() and not here.exists():
            here.symlink_to(Path("..") / n)
    if not same and not (c.dir / "profile").exists():
        say("running the program with its own bytes back")
        cli_profile.profile_workspace(c)
    got = evidence.load(c.dir / evidence.NAME)
    key = [f"method:{evidence.METHOD}", *(f"{n}:{frames}" for n, _s in scripts)]
    if got is None or got.get("input_sha256") != proj["sha256"] or got.get("key") != key:
        img = formats.load(c.input_path)
        got = evidence.run(data, ws.program_format, roms.locate().images, scripts, frames,
                           lambda a: a >= 0x200 and img.loaded(a), img.read, say)  # fmt: skip
        evidence.save(c.dir / evidence.NAME, got | {"key": key}, proj["sha256"])
    say("analysing it")
    pipeline.analyze(c)
    was = c.dir / view.HOMES
    found = view.homes(Facts.load(ws), Facts.load(c))
    if found != (json.loads(was.read_text(encoding="utf-8")) if was.is_file() else {}):
        runs.save(was, found)
        pipeline.analyze(c)  # (their names are facts of the program too)
    return c


# ---- the source ---------------------------------------------------------------------------------


@dataclass
class Tree:
    prg: bytes
    pieces: list[layout.Piece]


def _assembled(root: Path) -> bytes:
    with tempfile.TemporaryDirectory(prefix="rc64-clean-") as tmp:
        b = toolchain.assemble(root / "main.asm", Path(tmp), toolchain.WORKSPACE_IGNORED)
        if not b.ok or b.prg is None or b.warnings:
            raise CleanError("the clean source does not assemble: "
                             + "; ".join((b.errors or b.warnings)[:4]))  # fmt: skip
        return b.prg.read_bytes()


class _At(Clean):
    """The clean version written somewhere else, for its tests."""

    where: Path

    @property
    def source_root(self) -> Path:
        return self.where


def tree(ws: Workspace, state: dict[str, Any]) -> Tree:
    """The clean source as `state` has it, assembled apart from the workspace."""
    with tempfile.TemporaryDirectory(prefix="rc64-clean-tree-") as tmp:
        c = _At(ws, state)
        c.where = Path(tmp)
        ctx = registry.run(emitters.EMITTERS, {"facts": tables.load(c, moves=True),
                           "workspace": c, "title": ws.input_path.name},
                           emitters.GIVEN)  # fmt: skip
        ps = ctx["output"].pieces
        if state["close"]:
            said = ctx["facts"].meta.get("clean") or {}
            ps = layout.close(ps, set(said.get("gone") or ()), set(said.get("unset") or ()))
        return Tree(_assembled(Path(tmp)), ps)


def _in_place(t: Tree, ram: bytes) -> list[int]:
    """The addresses where the clean source, nothing moved, is not the program."""
    load = t.prg[0] | t.prg[1] << 8
    body = t.prg[2:]
    return [a for p in t.pieces if p.kind != "free" for a in range(p.start, p.end)
            if not 0 <= a - load < len(body) or body[a - load] != ram[a]]  # fmt: skip


def _whole(data: bytes, fmt: str, prg: bytes, to: dict[int, int], cells: dict[str, int],
           loaded: Callable[[int], bool], fill: int) -> bytes:  # fmt: skip
    """The clean program where the original's file had it: what it no longer brings is `fill`.
    Memory that was never the program's (earlier stages left it) is as it was in both."""
    if fmt == "prg":
        return prg
    if fmt == "crt":  # (nothing of a cartridge moves: the places of what went are blank)
        rom = bytearray([fill]) * 0x10000
        at = prg[0] | prg[1] << 8
        rom[at : at + len(prg) - 2] = prg[2:]
        return crt.rebuild(crt.parse_crt(data)[0], data, bytes(rom[:0x10000]))
    snap = vsf.parse(data)
    snap_pc = snap.cpu["pc"]
    ram = bytearray(fill if loaded(a) else snap.ram[a] for a in range(0x10000))
    load = prg[0] | prg[1] << 8
    ram[load : load + len(prg) - 2] = prg[2:]
    here = set(to.values())
    for hole in range(load, load + len(prg) - 2):  # (between two pieces: it brings nothing)
        if not loaded(hole) and hole not in here:
            ram[hole] = snap.ram[hole]
    for a, v in cells.items():
        ram[parse_hex(a)] = v
    return proof.with_memory(data, bytes(ram[:0x10000]), to.get(snap_pc, snap_pc))


# ---- the whole ----------------------------------------------------------------------------------


def _apply_deep(units: list[Unit], deep: bool) -> list[Unit]:
    return [u for u in units if u.kind == "crack" or deep]


def make(ws: Workspace, deep: bool, frames: int = runs.FRAMES, vice: bool = True,
         again: bool = False, say: Say = lambda _s: None) -> Made:  # fmt: skip
    if ws.program_format not in ("prg", "vsf", "crt"):
        return Made(False, f"a {ws.program_format} input is left as it is")
    exact = Facts.load(ws, moves=True)
    staged = candidates.has_stage(ws.project(), exact)
    if not deep and not staged and ws.program_format != "vsf":
        revert(ws)
        return Made(False, "nothing ran before the program: there is nothing of a crack in it")
    v = ws.build_dir / "verify.json"
    if not v.is_file() or json.loads(v.read_text(encoding="utf-8")).get("status") != "PASS":
        raise CleanError("the exact source has not passed the gate: run `rc64 build` and "
                         "`rc64 verify` first")  # fmt: skip
    rom, fmt = roms.locate().images, ws.program_format
    data, changed = _healed(ws, exact)
    todo = runs.scripts(ws, frames)
    raw = prepare(ws, data, todo[:6], frames, say)
    facts = tables.load(raw, moves=True)
    more = runs.forced(ws)
    say(f"looking what the program uses: {len(todo)} scripts of {frames} frames"
        + (f", {len(more)} scenes the documents' tests reach" if more else ""))  # fmt: skip
    use = runs.kept_use(ws.clean_dir / USE, data, fmt, rom, todo, frames, more)
    find = candidates.Finder(facts, tables.joined(exact), ws.project(), use)
    crack = find.crack_units() if staged else []
    took: set[int] = set().union(*(u.cells for u in crack)) if crack else set()
    units = crack + [u for u in find.rest(took) if fmt == "vsf" or u.kind != "start value"]
    if fmt == "prg":  # (BASIC reads its line, before the program's first instruction)
        line = {a for o in facts.of("object")
                if o.data.get("kind") in ("basic_stub", "basic_program")
                for a in range(parse_hex(o.data["start"]), end(o.data["end"]))}  # fmt: skip
        units = [u for u in units if not u.cells & line]
    refused = [u for u in units if u.refused]
    open_ = [u for u in units if not u.refused]
    found = [(u.kind, rows(u.cells), u.refused) for u in units]
    names = [n for n, _s in todo]
    names += [x.name for x in more]
    key = _sha(json.dumps([FORMAT, _sha(data), deep, frames, names, found]).encode())
    old = Clean(ws).state if applied(ws) else {}
    highs = {parse_hex(x.data["hi"]) for x in facts.of("pointer")}
    tests: list[dict[str, Any]] = []
    sites: dict[int, list[int]] = {}  # a unit that failed alone -> where the run first differed

    def good(us: list[Unit]) -> bool:
        over = set().union(*(u.cells for u in us)) if us else set()
        got = proof.held(data, fmt, rom, todo, frames, proof.fills(data, fmt, over), highs)
        if len(us) == 1:
            sites[us[0].start] = [parse_hex(r.at.split()[0]) for r in got if r.at.startswith("$")]
        for r in got:
            tests.append(dataclasses.asdict(r) | {"cells": len(over)})
        say(f"{len(us)} pieces, {len(over)} bytes overwritten: "
            + ("in step" if all(r.same for r in got) else "; ".join(
                f"{r.script}: {r.at}" for r in got if not r.same)))  # fmt: skip
        return all(r.same for r in got)

    p = ws.clean_dir / SIFTED
    kept = json.loads(p.read_text(encoding="utf-8")) if p.is_file() and not again else {}
    if kept.get("key") != key:
        _ok, bad_ = proof.sift(open_, good)
        kept = {"key": key, "tests": tests, "failed": [
            [open_.index(u), find.used_by(u, sites.get(u.start, []))] for u in bad_]}  # fmt: skip
        runs.save(p, kept)
    tests = kept["tests"]
    failed = dict(kept["failed"])
    passed = [u for i, u in enumerate(open_) if i not in failed]
    for i, why in failed.items():
        open_[i].refused = why
        refused.append(open_[i])
    state = dict(old) if old.get("key") == key else {}
    go = _apply_deep(passed, deep)
    if not go and not changed:
        revert(ws)
        live = find.standing()
        _started(
            ws,
            start.needed(data, rom, use, todo, live, facts.image.loaded) if fmt == "vsf" else {},
            refused,
            set().union(*(u.cells for u in passed)) if passed else set(),
        )
        return Made(False, "nothing was found that can go")
    state = _state(ws, state, key, deep, data, changed, go, passed, refused, find, use, fmt)
    if fmt == "vsf":
        live = find.standing()
        got_ = start.needed(data, rom, use, todo, live, facts.image.loaded)
        state["start"] = got_
        state["low"] = rows({a for a in live if a < candidates.LOW})
        if deep:
            low = {a for a in range(candidates.LOW) if facts.image.loaded(a) and a not in live}
            state["unset"] = rows(cells(state["unset"]) | (low - took))
    ram = proof.memory(data, fmt)
    first = tree(ws, state | {"close": False})
    bad = _in_place(first, ram)
    if bad:
        raise CleanError(f"the clean source changes {len(bad)} bytes that stay, first {hx(bad[0])}")
    state["close"] = True
    closed = tree(ws, state)
    was = closed if old.get("close", True) else first  # (the one of the two that passed)
    same_program = old.get("key") == key and old.get("program", {}).get("sha256") == \
        _sha(was.prg) and not again  # fmt: skip
    if same_program:
        state |= {k: old[k] for k in ("tests", "vice", "close", "program", "opened") if k in old}
    else:
        state["tests"], state["vice"] = tests, []
        _prove(ws, state, first, closed, data, fmt, rom, todo, runs.telling(more, use), frames,
               highs, vice, facts, say)  # fmt: skip
    _write(ws, state, say)
    return Made(True, "", state)


def _state(ws: Workspace, state: dict[str, Any], key: str, deep: bool, data: bytes,
           changed: list[dict[str, Any]], go: list[Unit], passed: list[Unit],
           refused: list[Unit], find: candidates.Finder, use: runs.Use,
           fmt: str) -> dict[str, Any]:  # fmt: skip
    gone = set().union(*(u.cells for u in go if u.kind != "start value")) if go else set()
    unset = set().union(*(u.cells for u in go if u.kind == "start value")) if go else set()
    idle = set().union(*(u.cells for u in passed)) if passed else set()
    names = {n for a, n in find.names.items() if a in gone}
    names |= {str(r.data["name"]) for r in find.exact.of("label")
              if r.data["internal"] and r.data["tier"] != "kb"  # (a ROM entry's name stays)
              and parse_hex(r.data["addr"]) in gone}  # fmt: skip
    ins = find.ins
    pc = (find.f.image.seed or {}).get("cpu", {}).get("pc")
    return state | {
        "format": FORMAT, "key": key, "deep": deep, "input_sha256": ws.project()["sha256"],
        "healed_sha256": _sha(data), "crack": find.crack, "changed": changed,
        "gone": rows(gone), "unset": rows(unset - gone),
        # (bytes the program never uses at the start, gone from the source or not)
        "idle": rows(idle), "names": sorted(names), "entry": hx(pc) if pc is not None else None,
        "units": [u.row() | {"cells": len(u.cells), "bytes": _hex(find, u)} for u in go],
        "kept": _joined([u for u in refused if deep or u.kind == "crack"]),
        "stuck": [u.row() for u in refused if u.kind == "crack"],
        "runs": use.runs,
        "code": {"stays": sum(1 for a in ins if find._stored(a) not in gone),  # noqa: SLF001
                 "ran": sum(1 for a in ins if a in use.ran or find._stored(a) in use.ran)},  # noqa: SLF001
    }  # fmt: skip


def _hex(find: candidates.Finder, u: Unit) -> str:
    img = find.exact.image
    return bytes(img.read(a) for a in range(u.start, min(u.end, u.start + 16))).hex(" ")


def _joined(us: list[Unit]) -> list[dict[str, Any]]:
    """Neighbours that stay, as one row."""
    out: list[dict[str, Any]] = []
    for u in sorted(us, key=lambda u: u.start):
        if out and end(out[-1]["end"]) == u.start:
            out[-1]["end"] = hx(u.end)
            if u.refused not in out[-1]["why"]:
                out[-1]["why"] += " " + u.refused
            continue
        out.append({"start": hx(u.start), "end": hx(u.end), "why": u.refused, "kind": u.kind})
    return out


def _span(ps: list[layout.Piece], at: dict[str, int], low: set[int]) -> list[str]:
    """Where the program itself lies, the cells below it left out. `low`: its own code and tables
    down there."""
    own = [
        p
        for p in ps
        if p.kind != "free" and (p.start >= candidates.LOW or low & set(range(p.start, p.end)))
    ]
    return [hx(min(at[p.name] for p in own)), hx(max(at[p.name] + p.length for p in own))]


def _started(ws: Workspace, needs: dict[str, Any], refused: list[Unit], idle: set[int]) -> None:
    ws.clean_dir.mkdir(parents=True, exist_ok=True)
    runs.save(
        ws.clean_dir / START,
        {
            "input_sha256": ws.project()["sha256"],
            "start": needs,
            "idle": rows(idle),
            "stuck": [u.row() for u in refused if u.kind == "crack"],
        },
    )


def _prove(ws: Workspace, state: dict[str, Any], first: Tree, closed: Tree, data: bytes, fmt: str,
           rom: dict[str, bytes], todo: runs.Scripts, more: list[runs.Forced], frames: int,
           highs: set[int], vice: bool, facts: Facts, say: Say) -> None:  # fmt: skip
    """The assembled program: closed up; when that differs, with every piece in its old place."""
    cells = (state.get("start") or {}).get("cells", {})
    gone = {a for k in ("gone", "unset", "idle") for s, e in state[k]
            for a in range(parse_hex(s), end(e))}  # fmt: skip
    cells_gone = {a for s, e in state["gone"] for a in range(parse_hex(s), end(e))}
    watched = [(n, s) for n, s in todo if n in WATCHED]
    for t, shut in ((closed, True), (first, False)):
        at = layout.order(t.pieces, {}, {})
        to = {a: at[p.name] + a - p.start for p in t.pieces for a in range(p.start, p.end)
              if at[p.name] != p.start}  # fmt: skip
        other = _whole(data, fmt, t.prg, to, cells, facts.image.loaded, 0x5A)
        name = "the clean source" + (", its pieces closed up" if shut else ", nothing moved")
        got = proof.held(data, fmt, rom, todo, frames, [proof.Version(name, other, to)], highs)
        if all(r.same for r in got):
            stay = [x for x in more if not cells_gone & {a for a, _v in x.sets}]
            got += proof.held_forced(data, other, fmt, rom, stay, to, highs, facts.ins())
        state["tests"] += [dataclasses.asdict(r) for r in got]
        ok = all(r.same for r in got)
        say(f"{name}: " + ("in step" if ok else "; ".join(r.at for r in got if not r.same)))
        seen = []
        if ok and vice:
            seen = proof.on_vice(data, other, fmt, rom, watched, min(frames, VICE_FRAMES), facts,
                                 t.pieces, at, gone, say)  # fmt: skip
            state.setdefault("vice", []).extend({"version": name, **v} for v in seen)
            ok = all(v["ok"] for v in seen)
        if ok:
            state["close"] = shut
            state["program"] = {"sha256": _sha(t.prg), "bytes": sum(p.length for p in t.pieces),
                                "load": hx(t.prg[0] | t.prg[1] << 8), "file": len(t.prg) - 2,
                                "was": sum(facts.image.mask), "moved": len(to),
                                "span": _span(t.pieces, at, view.cells(state.get("low") or [])),
                                "moves": [[hx(p.start), hx(p.end), hx(at[p.name])]
                                          for p in t.pieces if at[p.name] != p.start],
                                "entry": hx(to.get(parse_hex(state["entry"] or "0"),
                                                   parse_hex(state["entry"] or "0")))}  # fmt: skip
            return
    raise CleanError("the clean program does not run as the original does; nothing was changed")


# ---- into the workspace -------------------------------------------------------------------------


def _write(ws: Workspace, state: dict[str, Any], say: Say) -> None:
    was = applied(ws)
    if not was:
        _take_out(ws.root)
    ws.clean_dir.mkdir(parents=True, exist_ok=True)
    (ws.clean_dir / START).unlink(missing_ok=True)
    runs.save(ws.clean_dir / NAME, state)
    pipeline.build(ws)  # (the exact source, in its own directory now)
    wv = pipeline.verify_workspace(ws)
    if wv.result.status.name != "PASS":
        raise CleanError("the exact source in exact/ does not pass the gate")
    (ws.source_root / "README.md").write_text(EXACT, encoding="utf-8")
    c = Clean(ws)
    c.link()
    pipeline.build(c)
    got = _assembled(ws.root)
    if _sha(got) != state["program"]["sha256"]:
        raise CleanError("the clean source in the workspace is not the one that was tested")
    (ws.root / "build").mkdir(exist_ok=True)
    (ws.root / "build" / "main.prg").write_bytes(got)
    pipeline.docs(ws)
    ws.docs_dir.mkdir(exist_ok=True)
    (ws.docs_dir / report.PAGE).write_text(report.page(state), encoding="utf-8")
    say(f"the clean source is {ws.root}/main.asm, the exact one {ws.source_root}/main.asm")


EXACT = """# The exact source

This source assembles to the original program byte for byte, with everything that was found in it.
The source one directory up is the one to read: `docs/REMOVED.md` there lists what it leaves out.
"""


def _take_out(root: Path) -> None:
    """The files of the last build at `root`, by its manifest."""
    man = manifest.load(root)
    for f in (man or {}).get("files", []):
        p = root / f["path"]
        p.unlink(missing_ok=True)
        if p.parent != root and p.parent.is_dir() and not any(p.parent.iterdir()):
            p.parent.rmdir()
    shutil.rmtree(root / manifest.ORIG, ignore_errors=True)
    for n in (manifest.NAME, "linemap.json", "verify.json"):
        (root / "build" / n).unlink(missing_ok=True)


def tested(ws: Workspace) -> bool:
    return bool(_sha(_assembled(ws.root)) == Clean(ws).state["program"]["sha256"])


def revert(ws: Workspace) -> None:
    """The exact source at the root again."""
    if not applied(ws):
        return
    _take_out(ws.root)
    (ws.clean_dir / NAME).unlink()
    shutil.rmtree(ws.root / "exact", ignore_errors=True)
    (ws.docs_dir / report.PAGE).unlink(missing_ok=True)
    pipeline.build(ws)
    pipeline.verify_workspace(ws)
    pipeline.docs(ws)


__all__ = ["CleanError", "Made", "make", "revert", "spans", "tested"]
