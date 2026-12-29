"""No test starts the emulator. A test module that goes near the VICE recorder imports
`no_emulator` (an autouse fixture): every process its tests start then goes through this trap,
which refuses one named `x64sc` (or the probe display's `Xvfb` and `xdotool`), whatever its
arguments (`-version` included: a test must not depend on an installed emulator either) and
fails the test that tried.

(Not a `conftest.py`: the tests import `tests/conftest.py` by that name.)"""

from __future__ import annotations

import subprocess
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

EMULATORS = ("x64sc", "x64", "x128", "xvic", "xplus4", "xpet", "x64dtv", "xscpu64")
# the probe's virtual display: no test starts it either
DISPLAY_TOOLS = ("Xvfb", "xdotool")


class EmulatorStarted(AssertionError):
    pass


@pytest.fixture(autouse=True)
def no_emulator(monkeypatch: pytest.MonkeyPatch) -> Iterator[list[str]]:
    """Trap `subprocess.Popen` (which `subprocess.run` and the rest go through). The list
    yielded holds the emulator command lines refused."""
    refused: list[str] = []
    real = subprocess.Popen

    class Trap(real):  # type: ignore[misc, valid-type]
        def __init__(self, args: Any, *rest: Any, **kw: Any) -> None:
            first = args if isinstance(args, (str, bytes, Path)) else args[0]
            name = Path(first.decode() if isinstance(first, bytes) else str(first)).name
            if name.split()[0] in EMULATORS + DISPLAY_TOOLS:
                refused.append(str(args))
                raise EmulatorStarted(f"a test started the emulator: {args}")
            super().__init__(args, *rest, **kw)

    monkeypatch.setattr(subprocess, "Popen", Trap)
    yield refused
    assert refused == [], f"a test started the emulator: {refused}"
