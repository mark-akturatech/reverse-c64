"""The `split_music` pass: the data of a known music player, by its template.

A `signature_match` of family `player` names the player. Its `player_layouts` template (KB
table, plus a table of your own under the `split.player_layouts` setting) lists the player's
structures; each is found from the player's own code: the operand of the instruction at a
fixed offset from the match, the operand inside a short code pattern, or the targets of a
pointer table found that way. Data offsets are never used, since a relocated tune moves its
data but not its code.

The result is then tested: the player's init runs once and its play routine
`split.music_frames` times on the sandbox. If the player reads a loaded byte that is neither
a claimed structure, nor code, nor a cell the player itself writes, the template does not
describe this build: every record of the match becomes `inferred` and an open question names
the first such address. A player with no template gives one open question and nothing else.
"""

from __future__ import annotations

import contextlib
import os
import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from rc64 import kbdata, sigmatch
from rc64.analyze.base import RunContext, StoreView
from rc64.analyze.split.common import (
    FORMATS,
    Row,
    Splitter,
    code_bytes,
    hex_rows,
    row,
    splitter_types,
)
from rc64.analyze.split.replay import replay
from rc64.analyze.util import hx, image, parse_hex, program_mask
from rc64.store.records import Record

TABLE = "player_layouts"
SETTING = "split.player_layouts"
ENV = "RC64_PLAYER_LAYOUTS"
FRAMES = "split.music_frames"
ROLES = (
    "song_table",
    "order_list",
    "pattern_table",
    "pattern",
    "instrument",
    "wave_table",
    "pulse_table",
    "filter_table",
    "freq_table",
    "speed_table",
    "sfx_table",
    "variables",
    "code_table",
    "constants",
)
SEARCH = 0x2000  # how far past the match start a code pattern is looked for
OTHER_BUILD = 4  # a template with more than a quarter of its structures missing is not used
SCAN = 0x1000  # the longest terminator-bounded structure


@dataclass
class Extent:
    name: str
    role: str
    start: int
    end: int
    rows: list[Row]


def templates(ctx: RunContext) -> dict[str, Any]:
    """Player name -> template: the KB table, then the user's own table on top."""
    out: dict[str, Any] = {}
    with contextlib.suppress(kbdata.KBMissing):
        out.update(kbdata.table(TABLE)["players"])
    own = os.environ.get(ENV) or ctx.setting(SETTING, None)
    if own:
        import json  # noqa: PLC0415

        out.update(json.loads(Path(own).expanduser().read_text())["players"])
    return out


def check_template(name: str, t: dict[str, Any], sig_len: int | None = None) -> list[str]:
    """What is wrong with one template (the KB build and the loader both ask)."""
    bad: list[str] = []
    names = [s.get("name") for s in t.get("structures", [])]
    if len(set(names)) != len(names) or not all(names):
        bad.append(f"{name}: structure names must be given and differ")
    for s in t.get("structures", []):
        who = f"{name}.{s.get('name')}"
        if s.get("role") not in ROLES:
            bad.append(f"{who}: unknown role {s.get('role')!r}")
        a = s.get("anchor", {})
        if "at" in a:
            if sig_len is not None and not 0 <= int(a["at"]) < sig_len:
                bad.append(f"{who}: anchor offset {a['at']} is outside the signature")
        elif "find" in a:
            try:
                (seg,) = sigmatch.parse_pattern(a["find"] + " END")
            except (sigmatch.SigError, ValueError, TypeError):
                bad.append(f"{who}: anchor pattern does not parse")
                continue
            fixed = sum(1 for b in seg if b is not None)
            holes = _holes(seg)
            if fixed < 3 or int(a.get("operand", 0)) >= len(holes):
                bad.append(f"{who}: anchor pattern needs 3 fixed bytes and its operand")
        elif "cand" in a:
            if a["cand"] != "freq_table" or a.get("column") not in ("lo", "hi"):
                bad.append(f"{who}: a candidate anchor is the lo or hi column of a freq_table")
        elif "targets" in a:
            for key, ref in a["targets"].items():
                if key in ("lo", "hi", "words", "records") and not isinstance(ref, str):
                    continue  # (the byte offsets of a `records` anchor)
                if key in ("stride",):
                    continue
                if ref not in names:
                    bad.append(f"{who}: targets of unknown structure {ref!r}")
        else:
            bad.append(f"{who}: no anchor")
        size = s.get("size", {})
        if size.get("rule") not in ("fixed", "until_next", "terminator", "same"):
            bad.append(f"{who}: unknown size rule {size.get('rule')!r}")
        if size.get("rule") == "same" and size.get("as") not in names:
            bad.append(f"{who}: same size as unknown structure {size.get('as')!r}")
        r = s.get("row", {})
        if int(r.get("bytes", 0)) < 1 or r.get("format", "hex") not in FORMATS:
            bad.append(f"{who}: bad row")
    return bad


def _holes(seg: Sequence[int | None]) -> list[int]:
    """The offsets where a two-byte wildcard (an address operand) starts."""
    out, i = [], 0
    while i < len(seg) - 1:
        if seg[i] is None and seg[i + 1] is None:
            out.append(i)
            i += 2
        else:
            i += 1
    return out


class SplitMusic(Splitter):
    name = "split_music"
    family = "music"
    needs = frozenset({"signature_match", "idiom_match", "accessor", "sink"})
    uses = frozenset(
        {"cand", "stream_object", "ins", "routine", "entry_state", "block", "xref", "island"}
    )
    produces = splitter_types("music")

    def run(self, view: StoreView, ctx: RunContext) -> Iterable[Record]:
        matches = [m for m in view.of("signature_match") if m.data.get("family") == "player"]
        if not matches:
            return
        self.view = view
        self.img = image(view)
        self.mask = program_mask(view)
        # proven code, and what looks like code that nothing was seen to reach (a player's
        # routines are often entered only through its jump table)
        self.code = code_bytes(view)
        for i in view.of("island"):
            if i.data.get("kind") == "code":
                self.code.update(range(parse_hex(i.data["start"]), parse_hex(i.data["end"])))
        known = templates(ctx)
        frames = int(ctx.setting(FRAMES, 50))
        for m in sorted(matches, key=lambda r: r.id):
            name = m.data["name"]
            t = known.get(name)
            if t is None or check_template(name, t):
                why = "has no layout template" if t is None else "has a template that is wrong"
                yield self.unknown(
                    "no_template",
                    m.id,
                    f"the music player {name} at {m.data['start']} {why}: its song data is "
                    "not split",
                    f"a `player_layouts` entry for {name} (KB table, or `{SETTING}`)",
                    "inferred",
                )
                continue
            yield from self._apply(m, t, frames)

    # ---- locating ------------------------------------------------------------------------------

    def _anchor(self, start: int, a: dict[str, Any]) -> int | None:
        """The address a code anchor names, None when the code is not there (or twice)."""
        if "cand" in a:
            return self._column(start, a)
        if "at" in a:
            site = start + int(a["at"])
            return (self.img.read(site + 1) | self.img.read(site + 2) << 8) + int(a.get("add", 0))
        (seg,) = sigmatch.parse_pattern(a["find"] + " END")
        # every place the pattern fits, overlapping ones too (a hole fits any byte)
        end = min(start + SEARCH, 0x10000 - len(seg))
        window = bytes(self.img.read(s) for s in range(start, max(start, end + len(seg) - 1)))
        fits = b"".join(b"[\\x00-\\xff]" if b is None else re.escape(bytes([b])) for b in seg)
        hits = [
            start + m.start()
            for m in re.finditer(b"(?=" + fits + b")", window)
            if start + m.start() < end
        ]
        if len(hits) != 1:
            return None
        at = hits[0] + _holes(seg)[int(a.get("operand", 0))]
        return (self.img.read(at) | self.img.read(at + 1) << 8) + int(a.get("add", 0))

    def _column(self, start: int, a: dict[str, Any]) -> int | None:
        """The low or high column of the one frequency table the sampler found in the
        player (a player subtracts its lowest note from the table's address, so no operand
        names the table's first byte)."""
        found = [
            c
            for c in self.view.of("cand")
            if c.data["kind"] == "freq_table"
            and start <= parse_hex(c.data["start"]) < start + SEARCH
            and c.data["params"]["form"] in ("lo_hi", "hi_lo")
        ]
        if len(found) != 1:
            return None
        s, n = parse_hex(found[0].data["start"]), int(found[0].data["params"]["notes"])
        first = "lo" if found[0].data["params"]["form"] == "lo_hi" else "hi"
        return s if a["column"] == first else s + n

    def _data(self, a: int) -> bool:
        return 0 <= a <= 0xFFFF and bool(self.mask[a]) and a not in self.code

    def _run_end(self, a: int) -> int:
        while self._data(a):
            a += 1
        return a

    def _locate(self, m: Record, t: dict[str, Any]) -> tuple[list[Extent], list[str]]:
        start = parse_hex(m.data["start"])
        structs = t["structures"]
        first: dict[str, int] = {}
        missing: list[str] = []
        for s in structs:
            if "targets" in s["anchor"]:
                continue
            a = self._anchor(start, s["anchor"])
            if a is None or not self._data(a):
                missing.append(s["name"])
            else:
                first[s["name"]] = a
        sized: dict[str, tuple[int, int]] = {}
        marks = sorted(set(first.values()))

        def size(s: dict[str, Any], a: int, pool: list[int]) -> int:
            rule = s["size"]
            if rule["rule"] == "fixed":
                return a + int(rule["bytes"])
            if rule["rule"] == "terminator":
                want = parse_hex(rule["byte"])
                e = a
                step = int(rule.get("step", 1))  # the terminator is looked for every `step`
                while e < a + SCAN and self._data(e) and self.img.read(e) != want:
                    e += step
                return e + 1 if self._data(e) else e
            nxt = next((x for x in pool if x > a), None)
            end = self._run_end(a)
            return min(end, nxt) if nxt is not None else end

        for s in structs:
            if s["name"] in first and s["size"]["rule"] != "same":
                a = first[s["name"]]
                sized[s["name"]] = (a, size(s, a, marks))
        for s in structs:
            if s["name"] in first and s["size"]["rule"] == "same":
                ref = sized.get(s["size"]["as"])
                if ref is None:
                    missing.append(s["name"])
                else:
                    a = first[s["name"]]
                    sized[s["name"]] = (a, a + ref[1] - ref[0])
        out: list[Extent] = []
        for s in structs:
            if s["name"] in sized:
                a, e = sized[s["name"]]
                out.append(Extent(s["name"], s["role"], a, e, self._rows(s, e - a)))
        # the targets of pointer tables, each an extent of its own; one ends where any other
        # structure or target begins
        aimed: list[tuple[dict[str, Any], list[int]]] = []
        known = set(marks)  # a pointer table ends where the next known thing starts
        for s in structs:
            tg = s["anchor"].get("targets")
            if tg is None:
                continue
            starts = self._targets(tg, sized, sorted(known))
            if starts is None:
                missing.append(s["name"])
            else:
                aimed.append((s, starts))
                known.update(starts)
        pool = sorted({*marks, *(a for _s, starts in aimed for a in starts)})
        for s, starts in aimed:
            for a in starts:
                e = size(s, a, pool)
                if e > a:
                    out.append(Extent(s["name"], s["role"], a, e, self._rows(s, e - a)))
        return self._disjoint(out), missing

    def _targets(
        self, tg: dict[str, Any], sized: dict[str, tuple[int, int]], known: list[int]
    ) -> list[int] | None:
        rd = self.img.read

        def table(name: str) -> tuple[int, int] | None:
            w = sized.get(name)
            if w is None:
                return None
            nxt = next((x for x in known if x > w[0]), w[1])
            return w[0], min(w[1], nxt)

        if "records" in tg:
            # records that each hold some low bytes and, further on, their high bytes
            w = table(tg["records"])
            if w is None:
                return None
            stride = int(tg["stride"])
            vals = [
                rd(a + lo) | rd(a + hi) << 8
                for a in range(w[0], w[1] - stride + 1, stride)
                for lo, hi in zip(tg["lo"], tg["hi"], strict=True)
            ]
        elif "words" in tg:
            w = table(tg["words"])
            if w is None:
                return None
            vals = []
            end = w[1]
            for a in range(w[0], w[1] - 1, 2):
                if a + 1 >= end:
                    break  # the table's own first target follows it
                v = rd(a) | rd(a + 1) << 8
                vals.append(v)
                if a < v < end and self._data(v):
                    end = v
        else:
            lo, hi = table(tg["lo"]), table(tg["hi"])
            if lo is None or hi is None:
                return None
            n = min(lo[1] - lo[0], hi[1] - hi[0])
            vals = [rd(lo[0] + i) | rd(hi[0] + i) << 8 for i in range(n)]
        return sorted({v for v in vals if self._data(v)})

    @staticmethod
    def _disjoint(found: list[Extent]) -> list[Extent]:
        """In address order; an extent that would run into the next one stops there."""
        found = sorted(found, key=lambda x: (x.start, x.end))
        out: list[Extent] = []
        for x in found:
            if out and x.start == out[-1].start:
                continue
            if out and x.start < out[-1].end:
                prev = out[-1]
                prev.end = x.start
                prev.rows = hex_rows(prev.end - prev.start)
            out.append(x)
        return out

    @staticmethod
    def _rows(s: dict[str, Any], n: int) -> list[Row]:
        r = s.get("row", {})
        unit = int(r.get("bytes", 1))
        extra = {k: v for k, v in r.items() if k not in ("bytes", "format")}
        fmt = r.get("format", "hex")
        out = [row(unit, n // unit, fmt, **extra)] if n >= unit else []
        return out + hex_rows(n % unit)

    # ---- records -------------------------------------------------------------------------------

    def _apply(self, m: Record, t: dict[str, Any], frames: int) -> Iterable[Record]:
        found, missing = self._locate(m, t)
        name = m.data["name"]
        if len(missing) * OTHER_BUILD > len(t["structures"]):
            # most of the player's code is not what the template was written from: what
            # the few patterns that do match name is as likely another table
            yield self.unknown(
                "anchor",
                m.id,
                f"the {name} template does not fit the player at {m.data['start']} "
                f"({len(missing)} of its {len(t['structures'])} structures were not found): "
                "another build of the player, its song data is not split",
                "a template for this build, or extents by hand (`rc64 propose extent`)",
                "inferred",
            )
            return
        stray = self._stray(m, t, found, frames)
        auth = "derived" if not missing and stray is None else "inferred"
        if missing:
            yield self.unknown(
                "anchor",
                m.id,
                f"the {name} template's code anchors for {', '.join(sorted(missing))} are not "
                f"in the player at {m.data['start']}: another build of the player",
                "a template for this build, or extents by hand (`rc64 propose extent`)",
                "inferred",
            )
        if stray is not None:
            yield self.unknown(
                "stray_read",
                m.id,
                f"{stray}: the {name} template does not cover what the player reads",
                "a template that names the structure there",
                "inferred",
            )
        for x in found:
            common = {"player": name, "structure": x.name, "role": x.role}
            yield self.piece(x.start, x.end, "music", "template", auth, [m.id], **common)
            yield self.split(x.start, x.end, "music", x.rows, auth, [m.id], [], None, **common)

    def _stray(self, m: Record, t: dict[str, Any], found: list[Extent], frames: int) -> str | None:
        """What is wrong with the replay, None when the player read only what the template
        claims, code, and cells it writes itself."""
        ent = m.data.get("entries", {})
        if "init" not in ent or "play" not in ent:
            return "the signature does not give the player's init and play entries"
        sets = {str(k): int(v) for k, v in t.get("init", {"A": 0}).items()}
        rp = replay(
            self.view, [(parse_hex(ent["init"]), 1), (parse_hex(ent["play"]), frames)], sets
        )
        if not rp.ok:
            what = rp.detail or rp.exit
            return f"the replay stopped after {rp.calls} calls at {hx(rp.last_pc)} ({what})"
        claimed: set[int] = set()
        for x in found:
            claimed.update(range(x.start, x.end))
        for a in sorted(rp.reads):
            if self.mask[a] and a not in claimed and a not in self.code and a not in rp.writes:
                by = ", ".join(hx(s) for s in sorted(rp.reads[a])[:3])
                return f"the player reads {hx(a)} (at {by}), which no structure covers"
        return None
