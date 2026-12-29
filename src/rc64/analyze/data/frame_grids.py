"""Frame grids for `offset_tables`: what the offsets and bases of a pointer say about the
size of the frames it reads, when the loop's own length does not."""

from __future__ import annotations

from math import gcd

GROUP_MIN = 3
STEP_MIN = 8  # bytes: bases closer than this share no frame size


def grid(offs: list[int], lens: list[int]) -> int | None:
    """The frame stride when the offsets and lengths do not agree on one: a length `s`
    for which the offsets `0, s, 2s, ...` are all there (at least three) and make up two
    thirds of the offsets. The code then reads frames of `s` bytes on that grid; its other
    offsets and lengths belong to another table read through the same instructions."""
    steps = {b - a for a, b in zip(offs, offs[1:], strict=False)}
    if len(lens) == 1 and len(steps) <= 1:
        return None
    for s in sorted(set(lens)):
        if s < 2:
            continue
        on = [o for o in offs if o % s == 0]
        if len(on) >= 3 and on == list(range(0, s * len(on), s)) and 3 * len(on) >= 2 * len(offs):
            return s
    return None


def close_bases(bases: list[int], span: int, stride: int) -> list[tuple[list[int], int]]:
    """Runs of bases that lie closer together than the `span` one base's frames cover, and
    not on its `stride` grid: they cannot each carry that many frames, so they are the frames
    of a set of their own, each as long as the step the bases share. (bases, step) per run of
    at least `GROUP_MIN`."""
    out: list[tuple[list[int], int]] = []
    run: list[int] = []
    step = 0
    for b in [*sorted(bases), None]:
        if b is not None and run:
            gap = b - run[-1]
            if 0 < gap < span and gap % stride and gcd(step, gap) >= STEP_MIN:
                run.append(b)
                step = gcd(step, gap)
                continue
        if len(run) >= GROUP_MIN:
            out.append((run, step))
        run, step = ([b] if b is not None else []), 0
    return out
