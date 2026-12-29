"""The evaluator agrees with the pinned KickAssembler on one table of every family the renderer
writes: each line is assembled and its bytes compared with what
`rc64.kickexpr` gives. Also records that `.lohifill` and `.fillword` exist and how `.lohifill`
names its columns."""

from __future__ import annotations

from pathlib import Path

from conftest import needs_kickass
from rc64 import kickexpr, toolchain
from rc64.analyze.finish import generators as g

FAMILIES = [
    (".fill", 16, "$10 + 8*i"),
    (".fill", 16, "$ff - 3*i"),
    (".fill", 25, "<($0400 + 40*i)"),
    (".fill", 25, ">($0400 + 40*i)"),
    (".fill", 256, "<floor(i*i/4)"),
    (".fill", 256, ">floor(i*i/4)"),
    (".fill", 256, ">floor((i - 255)*(i - 255)/4)"),
    (".fill", 32, "<(i*i)"),
    (".fill", 256, "round(128 + 100*sin(toRadians(i*360/256)))"),
    (".fill", 64, "round(100*cos(toRadians(i*360/64)))"),
    (".fill", 128, "round(127 + 120*sin(toRadians((i + 3)*360/128)))"),
    (".fill", 64, "floor(127.5 - 63.5*sin(toRadians(i*360/64)))"),
    (".fill", 96, "<noteFreqPal(i)"),
    (".fill", 96, ">noteFreqPal(i)"),
    (".fill", 84, ">noteFreqNtsc(i + 12)"),
    (".fill", 96, "<noteFreqPal432(i)"),
    (".fill", 96, "<noteFreqPal985(i)"),
    (".fill", 96, ">noteFreqNtsc1023(i)"),
    (".fill", 36, "<round(268 * pow(2, i / 12))"),
    (".fill", 8, "1 << i"),
    (".fill", 8, "$80 >> i"),
    (".fill", 8, "$ff ^ (1 << i)"),
    (".fill", 8, "$ff ^ ($80 >> i)"),
    (".fill", 4, "3 << (2*i)"),
    (".fill", 4, "$c0 >> (2*i)"),
    (".fill", 4, "$ff ^ (3 << (2*i))"),
    (".fill", 4, "$ff ^ ($c0 >> (2*i))"),
    (".fill", 8, "table + 64*(i + 2)"),
    (".fill", 4, "$30 + mod(floor(table / pow(10, 3 - i)), 10)"),
    (".fillword", 8, "$c000 + 320*i"),
    (".lohifill", 25, "$d800 + 40*i"),
]


@needs_kickass
def test_evaluator_matches_the_assembler(tmp_path: Path) -> None:
    fns = {f.name: f for f, _info in g.note_functions()}
    lines = ["*=$1000", "table:"]
    lines += [f.source() for f in fns.values()]
    for n, (directive, count, expr) in enumerate(FAMILIES):
        lines.append(f"t{n}: {directive} {count}, {expr}")
    lines.append('.print "lohifill " + toHexString(t30.lo) + " " + toHexString(t30.hi)')
    src = tmp_path / "golden.asm"
    src.write_text("\n".join(lines) + "\n")
    b = toolchain.assemble(src, tmp_path / "out")
    assert b.ok and b.prg is not None, b.errors
    prg = b.prg.read_bytes()[2:]
    at = 0
    for directive, count, expr in FAMILIES:
        if directive == ".lohifill":
            words = kickexpr.fill(expr, count, 2, {"table": 0x1000}, fns)[0]
            want = [w & 0xFF for w in words] + [w >> 8 for w in words]
        elif directive == ".fillword":
            words = kickexpr.fill(expr, count, 2, {"table": 0x1000}, fns)[0]
            want = [x for w in words for x in (w & 0xFF, w >> 8)]
        else:
            want = kickexpr.fill(expr, count, 1, {"table": 0x1000}, fns)[0]
        got = list(prg[at : at + len(want)])
        assert got == want, f"{directive} {count}, {expr}"
        at += len(want)
    assert at == len(prg)
