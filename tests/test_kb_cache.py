"""The KB's search cache when several processes build it at the same moment (a fresh checkout)."""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

from conftest import DATA

BUILD = "import sys; from pathlib import Path; from rc64.kb import KB\n"
BUILD += "for _ in range(25): assert KB(Path(sys.argv[1])).build()['topics']"


def test_built_by_several_processes_at_once(tmp_path: Path) -> None:
    kb = tmp_path / "kb"
    shutil.copytree(DATA / "kb_ctx", kb, ignore=shutil.ignore_patterns(".build"))
    cmd = [sys.executable, "-c", BUILD, str(kb)]
    runs = [subprocess.Popen(cmd, stderr=subprocess.PIPE, text=True) for _ in range(6)]
    errors = [p.communicate(timeout=120)[1] for p in runs]
    assert [p.returncode for p in runs] == [0] * 6, errors
    assert not list((kb / ".build").glob("*.tmp"))
