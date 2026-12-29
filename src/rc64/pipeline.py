"""Workspace operations behind the CLI: analyze, build, verify, graph."""

from __future__ import annotations

import json
import tempfile
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from rc64 import __version__, toolchain, verify
from rc64.analyze import cache, passes
from rc64.analyze.base import RunContext, StoreView
from rc64.analyze.runner import Runner, RunResult, held_collector
from rc64.analyze.util import parse_hex
from rc64.facts import Facts
from rc64.gate import (  # (the gate's names, as callers know them)
    WorkspaceVerify as WorkspaceVerify,
)
from rc64.gate import attribute as attribute
from rc64.gate import bad_assets as bad_assets
from rc64.gate import build_static as build_static
from rc64.gate import reference_bytes as reference_bytes
from rc64.gate import source_state as source_state
from rc64.gate import verify_workspace as verify_workspace
from rc64.load import crt, formats, vsf
from rc64.render import emitters, local, manifest, registry, source
from rc64.semantics import tables
from rc64.store.records import Record
from rc64.store.workspace import Workspace


def _packed_stop(settings: dict[str, Any]) -> Callable[[StoreView], str | None] | None:
    """Stop after the load stage on a packer signature match: the rest would describe the
    decruncher. `packed: true` (`rc64 analyze --packed`) analyses the packed bytes anyway."""
    if settings.get("packed"):
        return None

    def stop(view: StoreView) -> str | None:
        for r in view.of("packed_input"):
            if r.authority == "derived":
                return f"packed with {r.data['packer']}"
        return None

    return stop


def analyze(
    ws: Workspace,
    trace: Callable[[str], None] | None = None,
    settings: dict[str, Any] | None = None,
    use_cache: bool = False,
) -> RunResult:
    with held_collector():
        return _analyze(ws, trace, settings, use_cache)


def analyze_container(
    ws: Workspace,
    trace: Callable[[str], None] | None = None,
    settings: dict[str, Any] | None = None,
    use_cache: bool = False,
    before: Callable[[Workspace], None] | None = None,
) -> tuple[RunResult, Any]:
    """A disk or tape image: the boot file, then its parts and the outer rounds
    (`rc64.parts`); (the boot file's last result, the container run). `before` is called with
    each part's workspace before its analysis (`rc64 load` profiles a separate program there)."""
    from rc64 import parts  # noqa: PLC0415

    got = [analyze(ws, trace, settings, use_cache)]

    def run(w: Workspace) -> RunResult:
        if before is not None and w is not ws:
            before(w)
        res = analyze(w, trace, settings, use_cache)
        if w is ws:
            got.append(res)
        return res

    cr = parts.analyze(ws, run, got[0])
    return got[-1], cr


def _analyze(
    ws: Workspace,
    trace: Callable[[str], None] | None = None,
    settings: dict[str, Any] | None = None,
    use_cache: bool = False,
) -> RunResult:
    proj = ws.project()
    data = ws.input_path.read_bytes()
    st = dict(settings or {})
    if proj["format"] == "raw" and proj.get("load_address"):
        st["load"] = parse_hex(proj["load_address"])
    if ws.boot is not None:
        st["boot_file"] = ws.boot  # a disk or tape image's boot file (`rc64 init --boot`)
        if ws.parts_dir.is_dir():
            st["parts_dir"] = str(ws.parts_dir)  # its parts' calls back (`part_entries`)
    if ws.context_path.is_file():
        st["context"] = json.loads(ws.context_path.read_text())  # a part: what loads it
    for k, v in (proj.get("settings") or {}).items():
        st.setdefault(k, v)  # per-workspace settings (project.json), e.g. signatures.sidid_cfg
    ctx = RunContext(data, ws.input_path.name, ws.directives(), ws.semantics(), st)
    ctx.trace_dir = str(ws.trace_dir)
    ctx.probe_dir = str(ws.dir / "probes")
    ctx.profile_dir = str(ws.dir / "profile")
    ctx.origins = str(ws.dir / "origins.json")
    runner = Runner(passes.stages(), ctx, trace=trace, after_load=_packed_stop(st))
    # opt-in warm start (--cache): earlier computations of state_propagation, each kept only
    # where it still holds; without it nothing is read or written
    ckey = cache.key(proj["sha256"], st) if use_cache else None
    how = None
    if ckey is not None:
        memo, how = cache.load(ws.dir, ckey)
        if memo is not None:
            runner.view.artifacts[cache.ARTIFACT] = memo
    res = runner.run()
    for u in res.view.of("unknown.signatures"):
        res.log.append(f"warning: {u.data['why']}")
    if ckey is not None:
        res.log.insert(0, how or "")
        if res.view.artifact(cache.ARTIFACT) is not None:
            cache.save(ws.dir, ckey, res.view.artifact(cache.ARTIFACT))
    recs = res.view.all()
    ws.write_facts(
        recs,
        {
            "rc64": __version__,
            "input_sha256": proj["sha256"],
            "rounds": res.rounds,
            "converged": res.converged,
            "seconds": round(res.seconds, 2),
            "cpu_seconds": round(res.cpu_seconds, 2),
            "pass_seconds": {k: round(v, 3) for k, v in sorted(res.pass_seconds.items())},
            "still_changing": res.still_changing,
            **({"stopped": res.stopped} if res.stopped else {}),
        },
    )
    ws.write_journal(
        res.steps,
        res.journal,
        {
            "rc64": __version__,
            "input_sha256": proj["sha256"],
            "rounds": res.rounds,
            "converged": res.converged,
        },
    )
    unknowns = [
        {
            "id": r.id,
            "kind": r.data["kind"],
            "where": r.data["where"],
            "why": r.data["why"],
            "settle": r.data["settle"],
            "by": r.by,
            "authority": r.authority,
            **({"detail": r.data["detail"]} if "detail" in r.data else {}),
        }
        for r in recs
        if r.type.startswith("unknown.")
    ]
    from rc64 import boot_route  # noqa: PLC0415  (what `rc64 load` left open)

    ws.write_unknowns(unknowns + res.parked + res.unsettled + boot_route.open_questions(ws))
    return res


@dataclass
class BuildReport:
    files: list[Path] = field(default_factory=list)
    lines: int = 0
    removed: list[str] = field(default_factory=list)
    digest: str = ""
    orig_files: int = 0  # files of the orig tree under build/orig/
    raw_left: list[str] = field(default_factory=list)  # addresses no label names, in comments
    local: list[str] = field(default_factory=list)  # what became of the labels inside routines
    named: int = 0  # immediates and data bytes written as named constants
    wanted: int = 0  # entries the code selects that nothing names (they stay numbers)
    unused_constants: list[str] = field(default_factory=list)  # `_constants` with no such entry


def build(ws: Workspace) -> BuildReport:
    ctx = registry.run(
        emitters.EMITTERS,
        {"facts": tables.load(ws, moves=True), "workspace": ws, "title": ws.input_path.name},
        emitters.GIVEN,
    )
    out, w = ctx["output"], ctx["written"]
    c = out.constants
    named = (len(c.at) + len(c.data), len(c.wanted), c.unused)
    notes = [
        *local.summary(out.local),
        *(out.languages.report() if out.languages else []),
        *out.repeats.report(),
    ]
    return BuildReport(w.files, out.lines(), w.removed, w.digest, len(ctx["orig"].files),
                       out.raw_left, notes, *named)  # fmt: skip


def docs(ws: Workspace) -> tuple[list[Path], list[str]]:
    """Write the generated docs, and draw the pages of the AI passes again with today's names;
    (files written, notes about absent inputs)."""
    from rc64.ai import pages  # noqa: PLC0415
    from rc64.clean import view  # noqa: PLC0415
    from rc64.render import copies  # noqa: PLC0415
    from rc64.render import docs as generators  # noqa: PLC0415
    from rc64.semantics.shown import shown  # noqa: PLC0415
    from rc64.style import wording  # noqa: PLC0415

    ws = view.shown(ws)  # (the pages go with the source at the root)
    facts = tables.load(ws, moves=True)
    f = facts.with_semantics(shown(facts))  # (stored prose with today's names)
    ctx = registry.run(
        generators.GENERATORS,
        {"facts": f, "workspace": ws, "title": ws.input_path.name},
        generators.GIVEN,
    )
    for p in ctx.get("written", []):
        if p.suffix == ".md":
            p.write_text(wording.page(p.read_text(encoding="utf-8")), encoding="utf-8")
    if (ws.docs_dir / "graph.json").is_file():
        graph(ws, facts)
    written = [*ctx.get("written", []), *pages.redraw(ws, facts)]
    copies.write(ws.root, [*written, ws.docs_dir / "DEPENDENCY_GRAPH.md"])
    return written, ctx.get("notes", [])


def graph(ws: Workspace, facts: Facts) -> Any:
    """Write `docs/DEPENDENCY_GRAPH.md`, `graph.json` and `graph.dot`; the graph."""
    from rc64.graph import model, render  # noqa: PLC0415
    from rc64.render import reader  # noqa: PLC0415
    from rc64.semantics.shown import names_of, shown  # noqa: PLC0415
    from rc64.style import wording  # noqa: PLC0415

    g = model.build(facts.with_semantics(shown(facts)))
    reader.graph(facts, source.Renderer(facts).render(ws.input_path.name), g)
    text = names_of(facts).text
    ws.docs_dir.mkdir(exist_ok=True)
    page = wording.page(text(render.markdown(g, ws.input_path.stem)))
    (ws.docs_dir / "DEPENDENCY_GRAPH.md").write_text(page)
    (ws.docs_dir / "graph.json").write_text(text(render.to_json(g)))
    (ws.docs_dir / "graph.dot").write_text(text(render.dot(g)))
    return g


@dataclass
class PrunedReport:
    output: Path
    kept: int
    dropped: list[tuple[int, int, str]]  # (start, end, extent class)
    source: Path
    notes: list[str] = field(default_factory=list)


class TargetError(RuntimeError):
    pass


# Classes the pruned build keeps. `unexplained` is kept too unless the caller asks to drop it:
# no evidence says those bytes are used, but none says they are not (a sound stream walked by an
# advanced pointer, sprite data reached through a computed address), and dropping a used byte
# breaks the program while keeping an unused one costs only space.
KEEP = ("program", "referenced", "state", "unexplained")


def keep_set(
    ws: Workspace, drop_unexplained: bool = False
) -> tuple[set[int], list[tuple[int, int, str]], list[Record]]:
    """(kept addresses, dropped (start, end, class) runs, extent records) from `extent`."""
    facts = Facts.load(ws, moves=True)
    ext = list(facts.of("extent"))
    if not ext:
        raise TargetError(
            "no extent records: run `rc64 analyze` (pruning applies to snapshots and cartridges)"
        )
    keep: set[int] = set()
    dropped: list[tuple[int, int, str]] = []
    for r in ext:
        s, e = parse_hex(r.data["start"]), parse_hex(r.data["end"])
        cls = r.data["class"]
        if cls in KEEP and not (drop_unexplained and cls == "unexplained"):
            keep.update(range(s, e))
        else:
            dropped.append((s, e, r.data["class"]))
    return keep, dropped, ext


def _gate_passed(ws: Workspace) -> bool:
    p = ws.build_dir / "verify.json"
    return p.is_file() and json.loads(p.read_text()).get("status") == "PASS"


def build_pruned_source(ws: Workspace, keep: set[int], fill: int) -> Path:
    """Render the source with every object outside `keep` as one `.fill` into `pruned/`."""
    facts = tables.load(ws, moves=True)
    img = facts.image
    drop = {a for a in range(0x10000) if img.loaded(a) and a not in keep}
    out = source.Renderer(facts, drop=drop, fill=fill).render(ws.input_path.name + " (pruned)")
    root = ws.root / "pruned"  # (the orig form, drift assertions included: checked, not read)
    manifest.write(root, out.orig, manifest.source_blobs(out.binaries), out.orig_linemap)
    return root / "main.asm"


def _assemble(main: Path) -> bytes:
    with tempfile.TemporaryDirectory(prefix="rc64-target-") as tmp:
        b = toolchain.assemble(main, Path(tmp), toolchain.WORKSPACE_IGNORED)
        if not b.ok or b.prg is None:
            raise TargetError(f"the pruned source does not assemble: {b.errors[:3]}")
        return b.prg.read_bytes()


def _memory(built: bytes) -> bytearray:
    mem = bytearray(0x10000)
    base = built[0] | built[1] << 8
    body = built[2 : 2 + 0x10000 - base]
    mem[base : base + len(body)] = body
    return mem


def _record_target(
    ws: Workspace, target: str, out: Path, keep: set[int], clobbered: list[int], drop: bool
) -> None:
    """`build/<target>.json`: what a runnable build keeps and cannot restore, and the source
    it was made from (`rc64 verify --run` compares the kept bytes and refuses another source's
    build)."""
    mask = bytearray(0x10000)
    for a in keep:
        mask[a] = 1
    runs, a = [], 0
    while (s := mask.find(1, a)) >= 0:
        a = mask.find(0, s)
        a = 0x10000 if a < 0 else a
        runs.append([s, a])
    rec = {
        "target": target,
        "output": out.name,
        "sha256": verify.sha256(out.read_bytes()),
        "source_digest": manifest.current(ws.source_root)[0],
        "drop_unexplained": drop,
        "keep": runs,
        "clobbered": clobbered,
    }
    (ws.build_dir / f"{target}.json").write_text(json.dumps(rec) + "\n")


def build_target(ws: Workspace, target: str, drop_unexplained: bool = False) -> PrunedReport:
    """`restore` or `pruned`: a runnable build of a snapshot, or a pruned cartridge."""
    fmt = ws.program_format
    if fmt == "prg":
        raise TargetError("pruning applies to snapshot and cartridge inputs; a PRG is the program")
    if target == "restore" and fmt != "vsf":
        raise TargetError("--target restore applies to snapshots (a cartridge is already runnable)")
    if not _gate_passed(ws):
        raise TargetError("the byte gate has not passed: run `rc64 build` and `rc64 verify` first")
    if drop_unexplained and target != "pruned":
        raise TargetError("--drop-unexplained applies to --target pruned")
    keep, dropped, _ext = keep_set(ws, drop_unexplained)
    data = ws.input_path.read_bytes()
    img = formats.load(ws.input_path, data)
    if target == "restore":
        # everything the program can see; only RAM it never sees (under a ROM or I/O it never
        # banks out) is left out, and fill runs are regenerated rather than stored
        keep |= {a for s, e, c in dropped if c != "stale" for a in range(s, e)}
        dropped = [d for d in dropped if d[2] == "stale"]
    if fmt in ("crt", "cartrom"):
        assert img.cart is not None
        vals = [img.read(a) for s, e, _c in dropped for a in range(s, e)]
        fill = max(set(vals), key=vals.count) if vals else 0xFF
        main = build_pruned_source(ws, keep, fill)
        mem = _memory(_assemble(main))
        for a in keep:
            if img.loaded(a) and mem[a] != img.read(a):
                raise TargetError(f"the pruned source changes kept byte ${a:04X}")
        out = ws.build_dir / ("pruned.crt" if fmt == "crt" else "pruned.bin")
        out.write_bytes(crt.rebuild(img.cart, data, bytes(mem)))
        kept = sum(1 for a in keep if img.loaded(a))
        _record_target(ws, target, out, {a for a in keep if img.loaded(a)}, [], drop_unexplained)
        return PrunedReport(out, kept, dropped, main, [f"dropped bytes filled with ${fill:02X}"])
    from rc64.render import launcher  # noqa: PLC0415

    seed = img.seed or {}
    main = build_pruned_source(ws, keep, 0) if target == "pruned" else ws.main_asm
    mem = _memory(_assemble(main))
    fills = [
        (parse_hex(r.data["start"]), parse_hex(r.data["end"]), img.read(parse_hex(r.data["start"])))
        for r in _ext
        if r.data["class"] == "fill"
    ]
    # fill runs cost nothing to regenerate, and the program may read them (a zeroed table), so
    # the runnable build puts every one back whether or not it is in the keep set (the launcher
    # also regenerates any other long run of one value it finds among the kept bytes)
    keep = keep | {a for s, e, _v in fills for a in range(s, e)}
    for s, e, _v in fills:
        # the pruned source left the run out (filled with 0), and the launcher takes the bytes
        # it puts back from `mem`: they are the input's (a fill extent is what a fill loop
        # wrote, not always one value throughout)
        mem[s:e] = bytes(img.read(a) for a in range(s, e))
    keep_fills = fills
    restore = dict(seed.get("restore") or {})
    # all 1024 cells of colour RAM: the seed keeps the 1000 the screen shows, but the last 24
    # are RAM a program can use too
    colour = vsf.parse(data).colour or bytes(seed.get("colour") or [])
    if colour:
        restore["colour"] = list(colour)
    try:
        prg, plan = launcher.build_runnable(
            bytes(mem), keep, keep_fills, restore, seed.get("cpu") or {}, ws.build_dir
        )
    except launcher.LauncherError as exc:
        raise TargetError(str(exc)) from exc
    out = ws.build_dir / f"{target}.prg"
    out.write_bytes(prg)
    _record_target(ws, target, out, keep, plan.clobbered, drop_unexplained)
    regen = sum(e - s for s, e, _v in fills)
    dropped = [d for d in dropped if d[2] != "fill"]  # regenerated, so not dropped
    notes = [
        f"{len(fills)} fill runs ({regen} bytes) are regenerated by the launcher, not stored",
        "the restore is not cycle exact: raster position, CIA timer phase and SID internals "
        "start fresh",
        f"PRG ${0x0801:04X}-${0x0801 + len(prg) - 3:04X}: LOAD it, then RUN",
    ]
    return PrunedReport(out, len(keep) - regen, dropped, main, notes)
