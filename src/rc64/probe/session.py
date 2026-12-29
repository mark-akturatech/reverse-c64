"""Probe sessions under a workspace's `.rc64/probes/`.

    .rc64/probes/<name>/session.json      name, backend, base, variants, steps, parent
                        state.json        the state file as given
                        origins.json      per variant: the origin map and the analysis choices
                        start/<i>.vsf     the starting machine of variant i
                        current/<i>.vsf   where the last step left it
                        checkpoints/<n>/  checkpoint.json and <i>.vsf
                        steps/<k>.json    one result per step, every variant in it

                        steps/<k>-<i>.png the picture at variant i's stop
                        requests/<k>.json a step the backend could not run here (design V6)

Nothing here writes `facts.json`, `semantics.json` or `unknowns.json`: probe results are tool
output the load-stage pass `probe_records` reads.
"""

from __future__ import annotations

import datetime
import hashlib
import json
import os
import re
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from rc64.analyze.util import parse_hex
from rc64.probe import backends, picture, state
from rc64.probe.machine import Machine
from rc64.store.workspace import Workspace

NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")


class ProbeError(RuntimeError):
    pass


def root(ws: Workspace) -> Path:
    return ws.dir / "probes"


def _now() -> str:
    return datetime.datetime.now(datetime.UTC).isoformat(timespec="seconds")


def _write(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    tmp.write_bytes(data)
    tmp.replace(path)


def _write_json(path: Path, obj: Any) -> None:
    _write(path, (json.dumps(obj, indent=1, sort_keys=True) + "\n").encode())


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


@dataclass
class Session:
    ws: Workspace
    name: str

    @property
    def dir(self) -> Path:
        return root(self.ws) / self.name

    @property
    def meta(self) -> dict[str, Any]:
        obj: dict[str, Any] = json.loads((self.dir / "session.json").read_text())
        return obj

    def save_meta(self, meta: dict[str, Any]) -> None:
        _write_json(self.dir / "session.json", meta)

    def variants(self) -> list[dict[str, Any]]:
        return list(self.meta["variants"])

    def machine(self, i: int, which: str = "current") -> Machine:
        return Machine.from_snapshot((self.dir / which / f"{i}.vsf").read_bytes())

    def checkpoints(self) -> list[str]:
        d = self.dir / "checkpoints"
        return sorted(p.name for p in d.iterdir() if p.is_dir()) if d.is_dir() else []

    def steps(self) -> list[Path]:
        d = self.dir / "steps"
        return sorted(d.glob("*.json")) if d.is_dir() else []

    def origins(self) -> list[dict[str, Any]]:
        got: list[dict[str, Any]] = json.loads((self.dir / "origins.json").read_text())
        return got


def get(ws: Workspace, name: str) -> Session:
    s = Session(ws, name)
    if not NAME.match(name) or not (s.dir / "session.json").is_file():
        have = ", ".join(x.name for x in sessions(ws)) or "none"
        raise ProbeError(f"no probe session {name!r} (sessions: {have})")
    return s


def sessions(ws: Workspace) -> list[Session]:
    d = root(ws)
    if not d.is_dir():
        return []
    return [
        Session(ws, p.name)
        for p in sorted(d.iterdir())
        if not p.name.startswith(".") and (p / "session.json").is_file()
    ]


def _new_name(ws: Workspace, name: str | None) -> str:
    if name is not None:
        if not NAME.match(name):
            raise ProbeError(f"{name!r} is not a session name (letters, digits, _ . -)")
        if (root(ws) / name).exists():
            raise ProbeError(f"a probe session {name!r} exists already (drop it first)")
        return name
    n = 1
    while (root(ws) / f"p{n}").exists():
        n += 1
    return f"p{n}"


def find_checkpoint(ws: Workspace, ref: str) -> tuple[Session, str]:
    """A checkpoint by `NAME` or `SESSION/NAME`; a bare name two sessions use is ambiguous."""
    sess, _, name = ref.rpartition("/")
    if sess:
        s = get(ws, sess)
        if name not in s.checkpoints():
            raise ProbeError(f"session {sess} has no checkpoint {name!r}")
        return s, name
    found = [s for s in sessions(ws) if name in s.checkpoints()]
    if not found:
        raise ProbeError(f"no checkpoint {name!r} in any session")
    if len(found) > 1:
        both = ", ".join(f"{s.name}/{name}" for s in found)
        raise ProbeError(f"checkpoint {name!r} is ambiguous: {both}")
    return found[0], name


def _checkpoint_bytes(ws: Workspace, ref: str, variant: int) -> tuple[bytes, str]:
    s, name = find_checkpoint(ws, ref)
    p = s.dir / "checkpoints" / name / f"{variant}.vsf"
    if not p.is_file():
        raise ProbeError(f"checkpoint {s.name}/{name} has no variant {variant}")
    return p.read_bytes(), f"{s.name}/{name}"


def sources(ws: Workspace, base_dir: Path) -> state.Sources:
    def input_bytes() -> tuple[str, bytes]:
        return ws.program_format, ws.program_path.read_bytes()

    def entries() -> list[int]:
        return [parse_hex(e) for e in ws.directives().get("entries", [])]

    def checkpoint(ref: str, variant: int) -> tuple[bytes, str]:
        try:
            return _checkpoint_bytes(ws, ref, variant)
        except ProbeError as exc:
            raise state.StateError(str(exc)) from None

    def facts() -> Any:
        from rc64.facts import Facts  # noqa: PLC0415

        why = ws.facts_stale()
        if why:
            raise state.StateError(f"routine: {why}")
        return Facts.load(ws)

    def power_on() -> bytes:
        from rc64.probe import vice_backend  # noqa: PLC0415

        try:
            return vice_backend.power_on(ws.program_path)
        except backends.BackendError as exc:
            raise state.StateError(f"base: {exc}") from None

    return state.Sources(base_dir, input_bytes, entries, checkpoint, facts, power_on)


def _make(
    ws: Workspace,
    name: str,
    backend: str,
    obj: dict[str, Any],
    variants: list[state.Variant],
    parent: str | None,
) -> Session:
    s = Session(ws, name)
    tmp = root(ws) / f".{name}.{os.getpid()}.new"
    if tmp.exists():
        shutil.rmtree(tmp)
    tmp.mkdir(parents=True)
    try:
        metas, origins = [], []
        for i, v in enumerate(variants):
            data = v.machine.to_snapshot()
            _write(tmp / "start" / f"{i}.vsf", data)
            _write(tmp / "current" / f"{i}.vsf", data)
            metas.append({"label": v.label, "each": v.each, "context": v.context})
            origins.append(
                {"variant": i, "label": v.label, **v.origins.to_json(), "choices": v.choices}
            )
        _write_json(tmp / "state.json", obj)
        _write_json(tmp / "origins.json", origins)
        meta = {
            "name": name,
            "backend": backend,
            "created": _now(),
            "input_sha256": ws.project()["sha256"],
            "base": obj["base"],
            "variants": metas,
            "steps": 0,
            "parent": parent,
        }
        for k in ("routine", "context"):
            if k in obj:
                meta[k] = obj[k]
        _write_json(tmp / "session.json", meta)
        tmp.replace(s.dir)
    except BaseException:
        shutil.rmtree(tmp, ignore_errors=True)
        raise
    return s


def _backend_name(name: str) -> str:
    if name not in backends.NAMES:
        raise ProbeError(f"no backend {name!r} (backends: {', '.join(backends.NAMES)})")
    return name


def start(
    ws: Workspace,
    state_path: Path,
    backend: str = "machine",
    name: str | None = None,
    each: list[str] | None = None,
) -> Session:
    """A new session from a state file. Runs nothing."""
    _backend_name(backend)
    obj = state.load(state_path)
    name = _new_name(ws, name)
    variants = state.build(obj, sources(ws, state_path.resolve().parent), each)
    return _make(ws, name, backend, obj, variants, None)


def branch(ws: Workspace, ref: str, backend: str | None = None, name: str | None = None) -> Session:
    """A new session whose base is a checkpoint, every variant of it."""
    parent, ck = find_checkpoint(ws, ref)
    backend = _backend_name(backend or parent.meta["backend"])
    name = _new_name(ws, name)
    info = json.loads((parent.dir / "checkpoints" / ck / "checkpoint.json").read_text())
    variants = []
    for i, label in enumerate(info["variants"]):
        obj = {"base": {"kind": "checkpoint", "name": f"{parent.name}/{ck}", "variant": i}}
        (v,) = state.build(obj, sources(ws, ws.root))
        v.label = label
        variants.append(v)
    obj = {"base": {"kind": "checkpoint", "name": f"{parent.name}/{ck}"}}
    return _make(ws, name, backend, obj, variants, f"{parent.name}/{ck}")


def checkpoint(s: Session, name: str) -> Path:
    """Save the session's current machines under `name`."""
    if not NAME.match(name):
        raise ProbeError(f"{name!r} is not a checkpoint name (letters, digits, _ . -)")
    d = s.dir / "checkpoints" / name
    if d.exists():
        raise ProbeError(f"session {s.name} has a checkpoint {name!r} already")
    meta = s.meta
    for i in range(len(meta["variants"])):
        _write(d / f"{i}.vsf", (s.dir / "current" / f"{i}.vsf").read_bytes())
    _write_json(
        d / "checkpoint.json",
        {
            "name": name,
            "session": s.name,
            "step": meta["steps"],
            "created": _now(),
            "variants": [v["label"] for v in meta["variants"]],
        },
    )
    return d


def drop(ws: Workspace, name: str) -> None:
    shutil.rmtree(get(ws, name).dir)


def step(s: Session, request: backends.StepRequest) -> dict[str, Any]:
    """Run every variant on from its current machine, save the new machines and the result."""
    meta = s.meta
    try:
        b = backends.get(meta["backend"])
    except backends.BackendError as exc:
        raise ProbeError(str(exc)) from None
    ok, why = b.available()
    n = meta["steps"] + 1
    if not ok:
        path = write_request(s, n, request, why)
        raise ProbeError(
            f"the {b.name} backend cannot run here: {why}; the step is saved as a request a "
            f"person can run: {path}"
        )
    origins = s.origins()
    done: list[tuple[int, bytes, dict[str, Any], bytes, str]] = []
    for i, v in enumerate(meta["variants"]):
        info = {
            "workspace": str(s.ws.root),
            "session": s.name,
            "variant": i,
            "label": v["label"],
            "routine": meta.get("routine"),
            "start_sp": s.machine(i, "start").cpu["sp"],
        }
        try:
            out = b.step(s.machine(i), request, info)
        except backends.BackendError as exc:
            raise ProbeError(f"{b.name}: {exc}") from None
        data = out.machine.to_snapshot()
        res = dict(out.result)
        if out.picture is not None:
            png, kind = out.picture, "captured"
        else:
            png, notes = picture.render_png(out.machine)
            kind = "rendered"
            if notes:
                res["picture_notes"] = notes
        res["picture"] = {"file": f"steps/{n:04d}-{i}.png", "kind": kind}
        got = next((o for o in origins if o["variant"] == i), None)
        if got is not None:
            res["origins"] = {k: got[k] for k in ("ranges", "registers", "choices") if k in got}
        done.append((i, data, res, png, kind))
    result = {
        "step": n,
        "session": s.name,
        "backend": b.name,
        "authority": b.authority,
        "input_sha256": meta["input_sha256"],
        "request": request.to_json(),
        "variants": [
            {"variant": i, "label": meta["variants"][i]["label"], **res, "machine": _sha(data)}
            for i, data, res, _png, _kind in done
        ],
    }
    for i, data, _res, png, _kind in done:
        _write(s.dir / "current" / f"{i}.vsf", data)
        _write(s.dir / "steps" / f"{n:04d}-{i}.png", png)
    _write_json(s.dir / "steps" / f"{n:04d}.json", result)
    meta["steps"] = n
    s.save_meta(meta)
    return result


def request_command(s: Session, request: backends.StepRequest, input_file: Path | None) -> str:
    """The `rc64 probe step` command line that repeats `request` on `s`."""
    import shlex  # noqa: PLC0415

    argv = ["rc64", "probe", "step", s.name, "-w", str(s.ws.root)]
    if request.frames is not None:
        argv += ["--frames", str(request.frames)]
    if input_file is not None:
        argv += ["--input", str(input_file)]
    for k in ("watch", "until", "exact"):
        for v in request.options.get(k, []):
            argv += [f"--{k}", str(v)]
    if request.max_steps is not None:
        argv += ["--max-steps", str(request.max_steps)]
    if request.time_limit is not None:
        argv += ["--time-limit", f"{request.time_limit:g}"]
    return shlex.join(argv)


def write_request(s: Session, n: int, request: backends.StepRequest, why: str) -> Path:
    """Save a step the backend cannot run here (design V6): `requests/<k>.json`, with its input
    script beside it and the command a person runs once the backend can."""
    d = s.dir / "requests"
    k = 1 + max((int(p.stem) for p in d.glob("[0-9]*.json") if p.stem.isdigit()), default=0)
    inp = None
    if request.input is not None:
        inp = d / f"{k:04d}-input.json"
        _write_json(inp, request.input)
    path = d / f"{k:04d}.json"
    _write_json(
        path,
        {
            "session": s.name,
            "backend": s.meta["backend"],
            "step": n,
            "created": _now(),
            "why": why,
            "request": request.to_json(),
            "command": request_command(s, request, inp),
        },
    )
    return path
