"""The per-program workspace: work/<app>/ with its .rc64/ store files.

    .rc64/project.json     input file, format, SHA-256, load address, rc64 version
    .rc64/input/<file>     the input, copied
    .rc64/input/boot.prg   a disk or tape image's boot file (the program analysed)
    .rc64/facts.json       tools only
    .rc64/journal.jsonl    tools only: every change per run, with history across reruns
    .rc64/unknowns.json    tools only
    .rc64/directives.json  human only
    .rc64/semantics.json   models and humans
    .rc64/trace/<run>.trace.json.gz  recorded runs (rc64 trace only)
    .rc64/context.json     a part of a disk: the program that loads it (rc64.parts only)
    parts/<NAME>/          a disk or tape image: a workspace per part (rc64.parts only)

Every write is validated against its schema and lands atomically (temporary file + rename).
"""

from __future__ import annotations

import datetime
import hashlib
import json
import os
import shutil
from pathlib import Path
from typing import Any

from rc64 import __version__
from rc64.store import journal, schema
from rc64.store.records import Record, layer

BOOT_FILE = "boot.prg"
JOURNAL_BODIES = 4  # runs whose journal body is kept (older runs keep their header)
# (schema name, SHA-256 of the bytes) of every file read that passed its schema in this process:
# the same bytes are not checked again (a facts file of 18 MB takes a second to check; one
# command reads it many times). Writes are always checked.
_VALID: set[tuple[str, bytes]] = set()


class WorkspaceError(RuntimeError):
    pass


def file_stamp(path: Path) -> tuple[int, int, int]:
    """What tells one version of a file from another without reading it: its inode (every write
    here replaces the file), change time and size; zeros when it is not there."""
    try:
        st = path.stat()
    except OSError:
        return (0, 0, 0)
    return (st.st_ino, st.st_mtime_ns, st.st_size)


_DIGESTS: dict[str, tuple[tuple[int, int, int], str, Any]] = {}


def _atomic_write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text)
    os.replace(tmp, path)


def dump(obj: Any) -> str:
    return json.dumps(obj, indent=1, sort_keys=False, ensure_ascii=False) + "\n"


def dump_layers(obj: dict[str, Any]) -> str:
    """`facts.json`: the meta indented, then one compact record per line (a third smaller than
    indented records and a line per record in a diff)."""
    parts = []
    for k, v in obj.items():
        if isinstance(v, list):
            body = ",\n".join(json.dumps(r, ensure_ascii=False, separators=(",", ":")) for r in v)
            parts.append(f"{json.dumps(k)}: [" + (f"\n{body}\n" if v else "") + "]")
        else:
            parts.append(f"{json.dumps(k)}: " + json.dumps(v, indent=1, ensure_ascii=False))
    return "{\n" + ",\n".join(parts) + "\n}\n"


def semantics_records(sem: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in sem.items() if not k.startswith("_")}


class Workspace:
    def __init__(self, root: Path) -> None:
        self.root = root.resolve()
        self.dir = self.root / ".rc64"

    # ---- paths -------------------------------------------------------------------------------

    @property
    def project_path(self) -> Path:
        return self.dir / "project.json"

    @property
    def facts_path(self) -> Path:
        return self.dir / "facts.json"

    @property
    def journal_path(self) -> Path:
        return self.dir / "journal.jsonl"

    @property
    def unknowns_path(self) -> Path:
        return self.dir / "unknowns.json"

    @property
    def directives_path(self) -> Path:
        return self.dir / "directives.json"

    @property
    def semantics_path(self) -> Path:
        return self.dir / "semantics.json"

    @property
    def context_path(self) -> Path:
        """A part's context (`rc64.parts`): the program that loads it, from that one's facts."""
        return self.dir / "context.json"

    @property
    def parts_dir(self) -> Path:
        """A disk or tape image's parts: one workspace per file analysed (`rc64.parts`)."""
        return self.root / "parts"

    @property
    def trace_dir(self) -> Path:
        return self.dir / "trace"

    @property
    def clean_dir(self) -> Path:
        """The store of the clean version (`rc64.clean`)."""
        return self.dir / "clean"

    @property
    def source_root(self) -> Path:
        """Where the exact source is: the root, or `exact/` once the root holds the clean one."""
        return self.root / "exact" if (self.clean_dir / "clean.json").is_file() else self.root

    @property
    def main_asm(self) -> Path:
        return self.source_root / "main.asm"

    @property
    def build_dir(self) -> Path:
        return self.source_root / "build"

    def adapt[F](self, facts: F) -> F:
        """The facts as this workspace's source is written from them (the clean one leaves out what
        was removed)."""
        return facts

    @property
    def docs_dir(self) -> Path:
        return self.root / "docs"

    def exists(self) -> bool:
        return self.project_path.is_file()

    # ---- creation ----------------------------------------------------------------------------

    @staticmethod
    def find(start: Path) -> Workspace:
        for d in (start.resolve(), *start.resolve().parents):
            if (d / ".rc64" / "project.json").is_file():
                return Workspace(d)
        raise WorkspaceError(f"no rc64 workspace at or above {start} (run `rc64 init`)")

    def init(
        self,
        source: Path,
        fmt: str,
        load: int | None,
        entries: list[int],
        force: bool = False,
        container: dict[str, Any] | None = None,
        program: bytes | None = None,
    ) -> None:
        """A new workspace for `source`. A disk or tape image also gives its directory
        (`container`) and its boot file's bytes (`program`), kept as `input/boot.prg`."""
        if self.exists() and not force:
            raise WorkspaceError(f"{self.root} is already a workspace (use --force)")
        if self.dir.exists() and force:
            shutil.rmtree(self.dir)
        (self.dir / "input").mkdir(parents=True, exist_ok=True)
        data = source.read_bytes()
        dest = self.dir / "input" / source.name
        shutil.copyfile(source, dest)
        project = {
            "input": f"input/{source.name}",
            "format": fmt,
            "sha256": hashlib.sha256(data).hexdigest(),
            "size": len(data),
            "load_address": f"${load:04X}" if load is not None else None,
            "created": datetime.datetime.now(datetime.UTC).isoformat(timespec="seconds"),
            "rc64": __version__,
        }
        if container is not None and program is not None:
            (self.dir / "input" / BOOT_FILE).write_bytes(program)
            project["container"] = {**container, "program": f"input/{BOOT_FILE}"}
        self.write_json(self.project_path, project, "project")
        directives: dict[str, Any] = {"entries": [f"${e:04X}" for e in entries]}
        self.write_json(self.directives_path, directives, "directives")
        self.write_json(self.semantics_path, {}, "semantics")

    # ---- reading and writing -----------------------------------------------------------------

    def write_json(self, path: Path, obj: Any, schema_name: str) -> None:
        schema.validate(obj, schema_name)
        _atomic_write(path, dump(obj))

    def read_json(
        self, path: Path, schema_name: str, default: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        if not path.is_file():
            if default is not None:
                return default
            raise WorkspaceError(f"missing {path}")
        raw = path.read_bytes()
        obj: dict[str, Any] = json.loads(raw)  # every workspace schema is an object
        seen = (schema_name, hashlib.sha256(raw).digest())
        if seen not in _VALID:  # (the same bytes passed once in this process: architect D2)
            schema.validate(obj, schema_name)
            _VALID.add(seen)
        return obj

    def project(self) -> dict[str, Any]:
        return self.read_json(self.project_path, "project")

    @property
    def input_path(self) -> Path:
        rel: str = self.project()["input"]
        return self.dir / rel

    @property
    def program_path(self) -> Path:
        """The program the analysis reads: the input, or a disk or tape image's boot file."""
        c = self.project().get("container")
        return self.dir / c["program"] if c else self.input_path

    @property
    def program_format(self) -> str:
        """The format of `program_path`: `prg` for a disk or tape image's boot file."""
        proj = self.project()
        return "prg" if proj.get("container") else str(proj["format"])

    @property
    def boot(self) -> int | None:
        """A disk or tape image's boot file, as its directory index (None for other inputs)."""
        c = self.project().get("container")
        return int(c["boot_index"]) if c else None

    def directives(self) -> dict[str, Any]:
        return self.read_json(self.directives_path, "directives", {})

    def semantics(self) -> dict[str, Any]:
        return self.read_json(self.semantics_path, "semantics", {})

    def semantics_records(self) -> dict[str, Any]:
        """The records of semantics.json, without the reserved `_` sections."""
        return semantics_records(self.semantics())

    def proposals(self) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = self.semantics().get("_proposals", [])
        return out

    @property
    def semantics_lock_path(self) -> Path:
        return self.dir / "semantics.lock"

    def write_facts(self, records: list[Record], meta: dict[str, Any]) -> None:
        layers: dict[str, list[dict[str, Any]]] = {
            "evidence": [],
            "claims": [],
            "objects": [],
            "lineage": [],
        }
        for r in sorted(records, key=lambda r: (r.type, r.id)):
            layers[layer(r.type)].append(r.to_json())
        obj = {"meta": meta, **layers}
        schema.validate(obj, "facts")
        _atomic_write(self.facts_path, dump_layers(obj))

    def read_facts(self) -> tuple[list[Record], dict[str, Any]]:
        obj = self.read_json(self.facts_path, "facts")
        recs = [
            Record.from_json(r)
            for lay in ("evidence", "claims", "objects", "lineage")
            for r in obj[lay]
        ]
        return recs, obj["meta"]

    def write_journal(
        self, steps: list[dict[str, Any]], entries: list[dict[str, Any]], head: dict[str, Any]
    ) -> dict[str, Any]:
        """Append a run to `journal.jsonl` and return its header.

        A run is a header line (`run`, `at`, `head`, the directive keys changed since the run
        before, counts, the body's digest), then per step its line and its changes. A body equal
        to the last kept one is not written again (`same_as`); bodies are kept for the last
        `JOURNAL_BODIES` runs, older runs keep their header (`dropped`)."""
        by_step: dict[int, list[str]] = {}
        for e in entries:
            line = {"step": e["step"], "op": e["op"], "id": e["id"], "type": e["type"]}
            if e.get("cause"):
                line["cause"] = e["cause"]
            by_step.setdefault(e["step"], []).append(json.dumps(line))
        body = "".join(
            json.dumps(st) + "\n" + "".join(ln + "\n" for ln in by_step.get(st["step"], []))
            for st in steps
        )
        runs = journal.split_runs(self.read_journal_text())
        last = runs[-1][0] if runs else {}
        keys = journal.directive_keys(self.directives())
        digest = hashlib.sha256(body.encode()).hexdigest()[:16]
        hdr: dict[str, Any] = {
            "run": int(last.get("run", 0)) + 1,
            "at": datetime.datetime.now(datetime.UTC).isoformat(timespec="seconds"),
            **head,
            "directives": keys,
            "directives_changed": journal.changed_keys(last.get("directives"), keys),
            "steps": len(steps),
            "changes": len(entries),
            "body": digest,
        }
        same = next((h for h, b in reversed(runs) if b), None)
        if same is not None and same.get("body") == digest:
            hdr["same_as"] = same["run"]
            body = ""
        runs.append((hdr, body))
        _atomic_write(self.journal_path, journal.join_runs(runs, JOURNAL_BODIES))
        return hdr

    def read_journal_text(self) -> str:
        return self.journal_path.read_text() if self.journal_path.is_file() else ""

    def read_journal(self, all_runs: bool = False) -> list[dict[str, Any]]:
        """The changes of the latest run with a body (every kept run's: `all_runs`), each with
        its step's `round` and `pass` and its run number."""
        return journal.changes(self.read_journal_text(), all_runs)

    def write_unknowns(self, items: list[dict[str, Any]]) -> None:
        self.write_json(self.unknowns_path, {"unknowns": items}, "unknowns")

    def read_unknowns(self) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = self.read_json(
            self.unknowns_path, "unknowns", {"unknowns": []}
        )["unknowns"]
        return items

    def facts_id(self) -> tuple[str, Any]:
        """(the SHA-256 of `facts.json`, the input it was made from), read once per version of
        the file in this process: every field written asks for both."""
        p = self.facts_path
        stamp = file_stamp(p)
        hit = _DIGESTS.get(str(p))
        if hit is None or hit[0] != stamp:
            meta = self.read_json(p, "facts")["meta"]
            digest = hashlib.sha256(p.read_bytes()).hexdigest()
            hit = _DIGESTS[str(p)] = (stamp, digest, meta.get("input_sha256"))
        return hit[1], hit[2]

    def facts_stale(self) -> str | None:
        """Why the facts cannot be used, or None when they are current."""
        if not self.facts_path.is_file():
            return "no facts yet: run `rc64 analyze`"
        if self.facts_id()[1] != self.project()["sha256"]:
            return "facts are from a different input: run `rc64 analyze`"
        if self.input_path.stat().st_mtime > self.facts_path.stat().st_mtime:
            return "the input changed after the last analysis: run `rc64 analyze`"
        return None
