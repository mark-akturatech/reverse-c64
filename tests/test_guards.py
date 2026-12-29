"""Layering and size guards.

`cpu/` knows nothing about analysis, the graph or rendering; nothing that ships imports
from `dev` (local build scripts); no file under `src/rc64` is over 600 lines. Each guard is a
function over a source root so the tests can show it fires.
"""

from __future__ import annotations

import re
import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src" / "rc64"
LIMIT = 600
_IMPORT = re.compile(r"^\s*(?:from|import)\s+([\w.]+)", re.M)


def imports(path: Path) -> list[str]:
    return _IMPORT.findall(path.read_text())


def cpu_violations(src: Path) -> list[str]:
    bad = ("rc64.analyze", "rc64.graph", "rc64.render")
    return [
        f"{p.relative_to(src)} imports {m}"
        for p in sorted((src / "cpu").rglob("*.py"))
        for m in imports(p)
        if m.startswith(bad)
    ]


def dev_violations(*roots: Path) -> list[str]:
    return [
        f"{p} imports {m}"
        for root in roots
        for p in sorted(root.rglob("*.py"))
        for m in imports(p)
        if m == "dev" or m.startswith("dev.")
    ]


def oversized(src: Path) -> list[str]:
    out = []
    for p in sorted(src.rglob("*.py")):
        rel = str(p.relative_to(src))
        if len(p.read_text().splitlines()) > LIMIT:
            out.append(rel)
    return out


_HW_REG = re.compile(r"d011|d016|d018|dd00|d019|d01a|dc0d|dd0d", re.I)
_HW_BITS = re.compile(r"<<|>>|&\s*~?\s*(?:0x|\d)|\|\s*0x")


def hw_bit_violations(src: Path) -> list[str]:
    """Lines under `analyze/` that shift or mask a VIC-II or CIA configuration register value
    by hand: only `hwfields.py` may, and it takes its masks from the KB."""
    out = []
    for p in sorted((src / "analyze").rglob("*.py")):
        if p.name == "hwfields.py":
            continue
        for n, line in enumerate(p.read_text().splitlines(), 1):
            code = line.split("#")[0]
            if _HW_REG.search(code) and _HW_BITS.search(code):
                out.append(f"{p.relative_to(src)}:{n}: {line.strip()}")
    return out


def test_no_hand_coded_hardware_bits() -> None:
    assert hw_bit_violations(SRC) == []


def test_hardware_bits_guard_fires(tmp_path: Path) -> None:
    (tmp_path / "analyze").mkdir()
    (tmp_path / "analyze" / "bad.py").write_text("screen = (d018 >> 4) * 0x400\n")
    assert hw_bit_violations(tmp_path) == ["analyze/bad.py:1: screen = (d018 >> 4) * 0x400"]


def test_cpu_imports_no_analysis() -> None:
    assert cpu_violations(SRC) == []


def test_cpu_guard_fires(tmp_path: Path) -> None:
    shutil.copytree(SRC / "cpu", tmp_path / "cpu")
    (tmp_path / "cpu" / "bad.py").write_text("from rc64.analyze.base import Pass\n")
    assert cpu_violations(tmp_path) == ["cpu/bad.py imports rc64.analyze.base"]


def test_shipped_code_never_imports_dev(tmp_path: Path) -> None:
    assert dev_violations(SRC, ROOT / "tools") == []
    (tmp_path / "x.py").write_text("import dev.kb_build\n")
    assert dev_violations(tmp_path)


def test_no_file_over_the_limit(tmp_path: Path) -> None:
    assert oversized(SRC) == []
    (tmp_path / "big.py").write_text("x = 1\n" * (LIMIT + 1))
    assert oversized(tmp_path) == ["big.py"]


_EMULATOR = re.compile(r"""(?:subprocess\.\w+|Popen|run)\(\s*\[?\s*[^)\n]*["']x64sc""")


def emulator_launches(src: Path) -> list[str]:
    """Lines under `src` that start the VICE emulator by name. The product starts it in one
    place only, `rc64 trace --backend vice` (`trace/vice/capture.py`'s `launch`, with an argv
    built elsewhere), which a person runs; analysis never does (the sandbox is the concrete
    core; snapshots come from the developer's own tools)."""
    return [
        f"{p.relative_to(src)}:{n}"
        for p in sorted(src.rglob("*.py"))
        for n, line in enumerate(p.read_text().splitlines(), 1)
        if _EMULATOR.search(line)
    ]


# the process starts allowed in trace/: the emulator's one launch, its print-and-exit
# queries (`-version`, `-features`) for `rc64 trace --check`, and the probe's virtual display
# (Xvfb, and xdotool's key events on it); `bound.py` starts none: it holds the `exec` with which a
# child those two started becomes its program
TRACE_PROCESSES = {
    "vice/bound.py": ["os.execvp("],
    "vice/capture.py": ["Popen("],
    "vice/check.py": ["subprocess.run("],
    "vice/display.py": ["Popen(", "subprocess.run("],
}
_PROCESS = re.compile(
    r"subprocess\.(?:run|Popen|call|check_call|check_output)\(|os\.(?:system|exec\w*|spawn\w*)\("
)


def trace_process_starts(trace: Path) -> list[str]:
    return [
        f"{p.relative_to(trace)}:{n}"
        for p in sorted(trace.rglob("*.py"))
        for n, line in enumerate(p.read_text().splitlines(), 1)
        if _PROCESS.search(line)
    ]


def test_nothing_shipped_starts_an_emulator() -> None:
    assert emulator_launches(SRC) == []
    assert dev_violations(SRC / "trace") == []
    # every process started under trace/ is one of the allowed ones, and only the launch
    # (reached from `rc64 trace --backend vice` and `--check`) opens the emulator
    starts = trace_process_starts(SRC / "trace")
    assert [s.split(":")[0] for s in starts] == [f for f, ks in TRACE_PROCESSES.items() for _ in ks]
    display = (SRC / "trace" / "vice" / "display.py").read_text()
    assert "capture.launch(" in display  # (VICE itself starts in `capture.launch` only)
    users = [p.name for p in sorted(SRC.rglob("*.py")) if "vice.bound import" in p.read_text()]
    # (the whole run binds its own commands and sessions with it, never an emulator)
    assert users == ["runner.py", "supervise.py", "capture.py", "display.py"]
    boot = (SRC / "trace" / "vice" / "boot_run.py").read_text()
    assert "display.Display(" in boot and "subprocess" not in boot  # (the boot run: the display)
    load = [p.name for p in SRC.glob("*.py") if "subprocess" in p.read_text()]
    assert "cli_load.py" not in load and "boot_route.py" not in load
    probe = [p for p in (SRC / "probe").rglob("*.py") if "subprocess" in p.read_text()]
    assert probe == []  # the probe backends start nothing themselves
    check = (SRC / "trace" / "vice" / "check.py").read_text()
    assert 'said("-version")' in check and 'said("-features")' in check
    assert check.count("said(") == 3  # (the definition and the two queries)
    analysis = [p for p in (SRC / "analyze").rglob("*.py") if "rc64.trace.vice" in p.read_text()]
    assert analysis == []  # no pass reaches the emulator


def test_emulator_guard_fires(tmp_path: Path) -> None:
    (tmp_path / "bad.py").write_text('subprocess.run(["x64sc", "-warp", snap])\n')
    assert emulator_launches(tmp_path) == ["bad.py:1"]


CONTEXT_TYPES = {
    "routine_context",
    "routine_shape",
    "shape_family",
    "cell_profile",
    "text_value",
    "call_arg",
    "note",
}


def test_no_analysis_pass_reads_routine_context() -> None:
    """The routine-context records are for the AI stage: no analysis pass may need or use them,
    so they can never add a round."""
    from rc64.analyze import passes

    st = passes.stages()
    bad = [
        f"{p.name}: {sorted((p.needs | p.uses) & CONTEXT_TYPES)}"
        for stage in ("load", "analysis")
        for p in st[stage]
        if (p.needs | p.uses) & CONTEXT_TYPES
    ]
    assert bad == []
    assert {t for p in st["finish"] for t in p.produces} >= CONTEXT_TYPES


def test_call_args_do_not_import_the_oracle_pass() -> None:
    """The per-context walk uses the oracle's step, summaries and refinement, never the pass
    itself."""
    for name in ("call_args.py", "call_walk.py"):
        mods = imports(SRC / "analyze" / "finish" / name)
        assert not [m for m in mods if m.endswith("state.propagation")], name
