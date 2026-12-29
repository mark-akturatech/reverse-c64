"""The source renderer and the workspace gate (tasks 5.7, 5.8): random programs rendered as a
mix of code and data rebuild byte for byte, and a planted wrong byte is traced to its object."""

from __future__ import annotations

import tempfile
from pathlib import Path

from hypothesis import given, settings
from hypothesis import strategies as st

from conftest import DATA, needs_kickass
from rc64 import pipeline, verify
from rc64.store.workspace import Workspace


@st.composite
def programs(draw: st.DrawFn) -> tuple[int, bytes]:
    """A start at a random address followed by random bytes: the walk decodes whatever is
    there (undocumented, JAM, overlapping, `JMP ($xxFF)`), the rest stays data or unknown."""
    load = draw(st.sampled_from([0x0801, 0x1000, 0x3FF0, 0xC000]))
    body = draw(st.binary(min_size=1, max_size=300))
    return load, bytes([load & 0xFF, load >> 8]) + body


@needs_kickass
@settings(max_examples=6, deadline=None)
@given(programs())
def test_random_programs_round_trip(prog: tuple[int, bytes]) -> None:
    load, prg = prog
    with tempfile.TemporaryDirectory() as tmp:
        src = Path(tmp) / "r.prg"
        src.write_bytes(prg)
        ws = Workspace(Path(tmp) / "ws")
        ws.init(src, "prg", load, [load])
        pipeline.analyze(ws)
        pipeline.build(ws)
        wv = pipeline.verify_workspace(ws)
        assert wv.result.status is verify.Status.PASS, (wv.result.errors, wv.attributed[:3])


@needs_kickass
def test_a_planted_byte_is_attributed(tmp_path: Path) -> None:
    ws = Workspace(tmp_path / "ws")
    ws.init(DATA / "verify" / "hello.prg", "prg", 0x0801, [])
    pipeline.analyze(ws)
    pipeline.build(ws)
    assert pipeline.verify_workspace(ws).result.status is verify.Status.PASS
    # one planted byte per kind of file: a module, then (if the program has one) unprocessed;
    # in the orig tree (the gate's attribution) and in the readable tree (its own result)
    orig = ws.root / "build" / "orig"
    files = [orig / "src" / "program.asm", *sorted((orig / "unprocessed").glob("*.asm"))]
    files += [ws.root / "src" / "program.asm"]
    for path in files[:2] + files[-1:]:
        original = path.read_text()
        lines = original.splitlines()
        # (a data byte, or the operand of an immediate where the file has no `.byte`)
        key = ".byte " if any(ln.strip().startswith(".byte $") for ln in lines) else "#"
        at = next(i for i, ln in enumerate(lines) if ln.startswith("    ") and f"{key}$" in ln)
        first = lines[at].split(key, 1)[1].split(",")[0].split()[0]
        wrong = "$00" if first != "$00" else "$01"
        lines[at] = lines[at].replace(f"{key}{first}", f"{key}{wrong}", 1)
        path.write_text("\n".join(lines) + "\n")
        wv = pipeline.verify_workspace(ws)
        assert wv.result.status is verify.Status.FAIL
        (d,) = wv.attributed or wv.readable["diffs"]
        rel = str(path.relative_to(ws.root))
        assert d["file"] == rel and d["line"] == at + 1 and d["object"]
        path.write_text(original)
