"""The guard of task 7.2: no test starts a process named `x64sc`.

Three ways round the same rule. The trap in `tests/trace/emulator_trap.py` (autouse in every
test module that goes near the VICE recorder) refuses the process at run time, shown firing
here on the recorder's own `launch`. The recorder starts processes in two named places only.
And no test source anywhere under `tests/` spells an emulator command line.
"""

from __future__ import annotations

import re
import subprocess
import tempfile
from pathlib import Path

import pytest
from emulator_trap import EmulatorStarted, no_emulator  # noqa: F401

from rc64.trace.vice import capture, check

TESTS = Path(__file__).resolve().parents[1]
VICE = Path(capture.__file__).parent
_STARTS = re.compile(r"\b(?:Popen|run|call|check_call|check_output|system|spawn\w*|exec\w*)\(")
_COMMAND = re.compile(r"""\(\s*\[?\s*[^)\n]*["']x64sc""")


def test_the_trap_refuses_the_recorders_own_launch(no_emulator: list[str]) -> None:  # noqa: F811
    with tempfile.TemporaryFile() as log, pytest.raises(EmulatorStarted):
        capture.launch(capture.command_line("/usr/bin/x64sc", 6502), log)
    with pytest.raises(EmulatorStarted):
        subprocess.run(["x64sc", "-version"], check=False)
    with pytest.raises(EmulatorStarted):
        check.describe("x64sc")
    assert len(no_emulator) == 3
    no_emulator.clear()  # (refused on purpose)


def test_other_processes_still_start() -> None:
    import sys  # noqa: PLC0415

    assert subprocess.run([sys.executable, "-c", "print(1)"], check=True).returncode == 0


def test_the_recorder_starts_processes_in_named_places() -> None:
    """`capture.launch` (the emulator), `check.describe` (`-version`, `-features`), and the
    probe's display (`display._spawn` Xvfb, `display._run` xdotool)."""
    found = []
    for p in sorted(VICE.glob("*.py")):
        for n, line in enumerate(p.read_text().splitlines(), 1):
            if "subprocess." in line and _STARTS.search(line):
                found.append(f"{p.name}:{n}")
    assert [f.split(":")[0] for f in found] == [
        "capture.py",
        "check.py",
        "display.py",
        "display.py",
    ]


def emulator_commands(root: Path) -> list[str]:
    """Lines of the test sources that start something with an `x64sc` command line."""
    return [
        f"{p.relative_to(root)}:{n}"
        for p in sorted(root.rglob("*.py"))
        for n, line in enumerate(p.read_text().splitlines(), 1)
        if _STARTS.search(line) and _COMMAND.search(line)
    ]


def test_no_test_source_starts_the_emulator(tmp_path: Path) -> None:
    # the two lines allowed are the guards' own demonstrations, both refused or never run
    allowed = {"test_guards.py", "trace/test_no_emulator.py"}
    got = [f for f in emulator_commands(TESTS) if f.rsplit(":", 1)[0] not in allowed]
    assert got == []
    (tmp_path / "bad.py").write_text('subprocess.Popen(["x64sc", "-warp"])\n')
    assert emulator_commands(tmp_path) == ["bad.py:1"]
