"""Stage declarations, where they are found and their order.

A stage is one JSON object: `name`, `row` (its short code), `title`, `needs` (products that
must have been made: a failed or missing producer skips the stage), `after` (order only; `"*"`:
after every other stage, and with a product beside it after that one's maker too), `makes`, an
optional `flag` (the stage runs only when the run was given that option: `--deep`), `run` (`load`,
`rc64` steps, a `batch` pass, a `session` prompt, or `planned` for a stage not built yet) and an
optional `estimate`. An `rc64` step may name exit codes that do not fail the stage (`ok`), with
what is then missing at the end (`else`). Beside a batch or a
session, `hit` holds the steps that write a stored answer with no session (`{unit}`, `{name}`:
the unit, and it without its kind), `then` the steps a settled batch still owes (tests, pages
without a model; they may open new units), and `skip` the probe's answers that mean
nothing to do. A session may also have `refuse` (probe answers that skip the stage, with the probe's
`why`) and `settled` (the probe answers that say it is finished; without one it is tried again,
`tries` sessions in all).

The core stages and the planned ones are in `stages.json` beside this file; each
AI skill declares its own in a `stage.json` beside its `SKILL.md`, which replaces a planned stage
of the same name. A file that breaks a rule is reported with its path and left out; the others
still run.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

SCHEMA = 1
CORE = Path(__file__).with_name("stages.json")
KINDS = ("load", "rc64", "batch", "session", "planned")
ALL = "*"
FLAGS = ("deep",)  # options of a run a stage can wait for


class StageError(ValueError):
    pass


@dataclass
class Stage:
    name: str
    row: str
    title: str
    needs: list[str]
    after: list[str]
    makes: list[str]
    run: dict[str, Any]
    source: str
    estimate: dict[str, Any] = field(default_factory=dict)
    flag: str | None = None

    @property
    def kind(self) -> str:
        return next(k for k in KINDS if k in self.run)

    @property
    def planned(self) -> bool:
        return self.kind == "planned"


@dataclass
class Catalog:
    order: list[Stage]
    problems: list[str]

    def by_name(self) -> dict[str, Stage]:
        return {s.name: s for s in self.order}

    def makers(self, product: str) -> list[Stage]:
        return [s for s in self.order if product in s.makes]

    def preceding(self, s: Stage) -> list[Stage]:
        """The stages `s` follows: the makers of what it needs or comes after."""
        if ALL in s.after:
            return [x for x in self.order if x is not s
                    and (ALL not in x.after or set(s.after) & set(x.makes))]  # fmt: skip
        want = set(s.needs) | set(s.after)
        return [x for x in self.order if x is not s and want & set(x.makes)]


def _strings(d: dict[str, Any], key: str, where: str) -> list[str]:
    v = d.get(key, [])
    if not isinstance(v, list) or not all(isinstance(x, str) and x for x in v):
        raise StageError(f"{where}: `{key}` must be a list of names")
    return list(v)


def _steps(v: Any) -> bool:
    return (isinstance(v, list) and bool(v) and all(
        isinstance(s, dict) and isinstance(s.get("argv"), list) and s["argv"]
        and all(isinstance(a, str) for a in s["argv"]) for s in v))  # fmt: skip


def parse(d: Any, source: str) -> Stage:
    """One declaration, or StageError naming the file and the fault."""
    if not isinstance(d, dict):
        raise StageError(f"{source}: a stage is a JSON object")
    if d.get("schema") != SCHEMA:
        raise StageError(f"{source}: schema must be {SCHEMA}")
    name = d.get("name")
    if not isinstance(name, str) or not re.fullmatch(r"[a-z][a-z0-9-]*", name):
        raise StageError(f"{source}: `name` must be a lower-case word ({name!r})")
    where = f"{source} ({name})"
    for k in ("row", "title"):
        if not isinstance(d.get(k), str) or not d[k]:
            raise StageError(f"{where}: `{k}` must be a non-empty string")
    run = d.get("run")
    kinds = [k for k in KINDS if isinstance(run, dict) and k in run]
    if len(kinds) != 1:
        raise StageError(f"{where}: `run` must hold exactly one of {', '.join(KINDS)}")
    k = kinds[0]
    assert isinstance(run, dict)
    for key in ("rc64", "then", "hit"):
        if key in run and not _steps(run[key]):
            raise StageError(f"{where}: `{key}` must be a list of steps with an `argv` list")
    if k in ("batch", "session") and (not isinstance(run[k], str) or not run[k]):
        raise StageError(f"{where}: `{k}` must be a non-empty string")
    if k == "session":
        for opt in ("tools", "probe", "skip", "refuse", "settled"):
            if opt in run and not (isinstance(run[opt], list)
                                   and all(isinstance(a, str) for a in run[opt])):  # fmt: skip
                raise StageError(f"{where}: `{opt}` must be a list of strings")
    if not isinstance(run.get("tries", 1), int) or run.get("tries", 1) < 1:
        raise StageError(f"{where}: `tries` must be a number from 1")
    flag = d.get("flag")
    if flag is not None and flag not in FLAGS:
        raise StageError(f"{where}: `flag` must be one of {', '.join(FLAGS)}")
    est = d.get("estimate", {})
    if not isinstance(est, dict):
        raise StageError(f"{where}: `estimate` must be an object")
    return Stage(name, d["row"], d["title"], _strings(d, "needs", where),
                 _strings(d, "after", where), _strings(d, "makes", where), run, source,
                 est, flag)  # fmt: skip


def _load(path: Path) -> list[Any]:
    try:
        d = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise StageError(f"{path}: not readable JSON ({exc})") from None
    if isinstance(d, dict) and "stages" in d:
        d = d["stages"]
    return d if isinstance(d, list) else [d]


def declarations(repo: Path, core: Path = CORE) -> tuple[list[Stage], list[str]]:
    """Every declaration found: the core file, then each skill's `stage.json` in name order. A
    found stage replaces a planned one of its name; a second found stage of a name is refused."""
    problems: list[str] = []
    planned: dict[str, Stage] = {}
    found: dict[str, Stage] = {}
    files = [core, *sorted((repo / ".claude" / "skills").glob("*/stage.json"))]
    for f in files:
        try:
            items = _load(f)
        except StageError as exc:
            problems.append(str(exc))
            continue
        for d in items:
            try:
                s = parse(d, str(f))
            except StageError as exc:
                problems.append(str(exc))
                continue
            if s.planned:
                planned.setdefault(s.name, s)
            elif s.name in found:
                problems.append(f"{f}: stage {s.name!r} is already declared in "
                                f"{found[s.name].source}; this one is left out")  # fmt: skip
            else:
                found[s.name] = s
    out = list(found.values()) + [s for n, s in planned.items() if n not in found]
    return out, problems


def _row_key(row: str) -> tuple[Any, ...]:
    return tuple(int(p) if p.isdigit() else p for p in re.findall(r"\d+|\D+", row))


def order(stages: list[Stage]) -> tuple[list[Stage], list[str]]:
    """Kahn's order over the products (ties by row, then name). A stage that needs a product no
    stage makes, or sits in a cycle, is reported and left out."""
    problems: list[str] = []
    stages = list(stages)
    while True:  # (leaving one out can leave another's need unmade)
        made = {p for s in stages for p in s.makes}
        bad = [s for s in stages if set(s.needs) - made]
        for s in bad:
            problems.append(f"{s.source}: stage {s.name!r} needs "
                            f"{', '.join(sorted(set(s.needs) - made))}, which no stage makes "
                            "or plans; it is left out")  # fmt: skip
        if not bad:
            break
        stages = [s for s in stages if s not in bad]
    cat = Catalog(stages, [])
    before = {s.name: {x.name for x in cat.preceding(s)} for s in stages}
    done: list[Stage] = []
    left = sorted(stages, key=lambda s: (_row_key(s.row), s.name))
    while left:
        ready = [s for s in left if before[s.name] <= {d.name for d in done}]
        if not ready:
            for s in left:
                problems.append(f"{s.source}: stage {s.name!r} is in a cycle of needs and "
                                "afters; it is left out")  # fmt: skip
            break
        done.append(ready[0])
        left.remove(ready[0])
    return done, problems


def find(repo: Path, core: Path = CORE) -> Catalog:
    stages, problems = declarations(repo, core)
    ordered, more = order(stages)
    return Catalog(ordered, problems + more)


def fill(argv: list[str], values: dict[str, str]) -> list[str]:
    """An argv with `{ws}`, `{run}`, `{repo}` filled in."""
    return [a.format(**values) for a in argv]
