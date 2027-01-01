"""Shared test setup.

Hypothesis profiles: `commit` (the default, used by the pre-commit pytest run) keeps the
KickAssembler round-trip property test quick; `check` (set by `just check` and `just test`
through HYPOTHESIS_PROFILE) runs many more examples.
"""

from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path

import pytest
from hypothesis import HealthCheck, settings

# a commit hook runs with git's own variables set: a test that asks git about a folder of its own
# would be told about the repository of the commit
for _name in [n for n in os.environ if n.startswith("GIT_")]:
    if _name in ("GIT_DIR", "GIT_INDEX_FILE", "GIT_WORK_TREE", "GIT_PREFIX", "GIT_COMMON_DIR"):
        del os.environ[_name]


settings.register_profile(
    "commit", max_examples=10, deadline=None, suppress_health_check=[HealthCheck.too_slow]
)
settings.register_profile(
    "check", max_examples=100, deadline=None, suppress_health_check=[HealthCheck.too_slow]
)
settings.load_profile(os.environ.get("HYPOTHESIS_PROFILE", "commit"))

DATA = Path(__file__).parent / "data"
LOCAL = Path(__file__).parent.parent / "dev"  # build scripts that are not in the repository
FULL_RUN = 500  # this many tests is the whole suite, not a few files


def pytest_collection_finish(session: pytest.Session) -> None:
    """The whole suite queues with other long jobs, where the local job queue is there."""
    if not (LOCAL / "heavy.py").is_file():
        return
    if len(session.items) >= FULL_RUN and not session.config.option.collectonly:
        sys.path.insert(0, str(LOCAL))
        import heavy  # type: ignore[import-not-found]  # noqa: PLC0415

        heavy.acquire("one", "pytest (whole suite)")


needs_kickass = pytest.mark.skipif(
    shutil.which("kickass") is None, reason="KickAssembler not installed"
)
needs_build_scripts = pytest.mark.skipif(
    not (LOCAL / "kb_build").is_dir(), reason="the knowledge base build scripts are not here"
)


@pytest.fixture(autouse=True)
def _no_ai_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Tests never see a bench or batch run's answer store settings from the environment."""
    for name in ("RC64_AI_ANSWERS", "RC64_AI_MODE", "RC64_AI_RECORD", "RC64_SEALED_DIR"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("RC64_LIBRARY", "off")  # (no routine library unless a test sets one)


def fake_tool(bindir: Path, name: str, output: str, code: int = 0) -> Path:
    """A stand-in executable that prints `output` and exits with `code`."""
    path = bindir / name
    path.write_text(f"#!{sys.executable}\nimport sys\nprint({output!r})\nsys.exit({code})\n")
    path.chmod(0o755)
    return path
