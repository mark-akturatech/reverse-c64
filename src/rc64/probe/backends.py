"""The probe backend interface: a backend takes a machine and a step request and
returns the new machine and a result. `sandbox` and `machine` are rc64's own machines
(`sim_sandbox`, `sim_machine`, plan 12) and `vice` is VICE on a virtual display
(`vice_backend`, plan 13), each registered when first asked for.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol

from rc64.probe.machine import Machine

NAMES = ("sandbox", "machine", "vice")
BUILT = {
    "sandbox": ("rc64.probe.sim_sandbox", "SandboxBackend"),
    "machine": ("rc64.probe.sim_machine", "MachineBackend"),
    "vice": ("rc64.probe.vice_backend", "ViceBackend"),
}


class BackendError(RuntimeError):
    pass


@dataclass
class StepRequest:
    frames: int | None = None
    input: dict[str, Any] | None = None  # an input script (`rc64.trace.inputs`)
    max_steps: int | None = None
    time_limit: float | None = None
    options: dict[str, Any] = field(default_factory=dict)  # `watch`, `until`: lists of text

    def to_json(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            k: v for k, v in self.__dict__.items() if v is not None and k != "options"
        }
        if self.options:
            out["options"] = dict(self.options)
        return out


@dataclass
class StepOutcome:
    """The machine after the step, and a JSON-ready result holding at least `stop`
    (`reason`, `pc`), `registers` and `assumed` (the reads the backend could only assume)."""

    machine: Machine
    result: dict[str, Any]
    picture: bytes | None = None  # a PNG the backend captured; else the session renders one


class Backend(Protocol):
    name: str
    authority: str  # `observed` (VICE) or `inferred`

    def available(self) -> tuple[bool, str]: ...

    def step(self, machine: Machine, request: StepRequest, info: dict[str, Any]) -> StepOutcome: ...


REGISTRY: dict[str, Backend] = {}


def _built(name: str) -> Backend | None:
    got = REGISTRY.get(name)
    if got is None and name in BUILT:
        import importlib  # noqa: PLC0415

        mod, cls = BUILT[name]
        got = REGISTRY.setdefault(name, getattr(importlib.import_module(mod), cls)())
    return got


def get(name: str) -> Backend:
    if name not in NAMES:
        raise BackendError(f"no backend {name!r} (backends: {', '.join(NAMES)})")
    got = _built(name)
    if got is None:
        raise BackendError(f"the {name} backend is not built")
    return got


def status() -> list[tuple[str, bool, str]]:
    """(name, usable, why) for every backend."""
    out = []
    for name in NAMES:
        b = _built(name)
        if b is None:
            out.append((name, False, "not built"))
            continue
        ok, why = b.available()
        out.append((name, ok, why))
    return out
