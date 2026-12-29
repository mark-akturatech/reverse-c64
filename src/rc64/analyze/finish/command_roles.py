"""What each command of an interpreter does with the bytes it takes:
the handler is followed from the dispatch to the next fetch or the exit, and every store of a
fetched byte is noted.

A byte's role is where it goes: a voice register of the SID (written directly, or through a
pointer that the code around the interpreter fills with voice addresses), a cell something counts
down (`duration`), or an address half of a jump. Roles say nothing about meaning beyond that.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from rc64.analyze.finish.pointer_sources import Copies
from rc64.analyze.util import Decoder, parse_hex
from rc64.store.records import Record

Value = tuple[Any, ...] | None  # ("op",), ("arg", k), ("const", n), ("cell", base), ("off", base)
VOICE = ("frequency_lo", "frequency_hi", "pulse_lo", "pulse_hi", "control",
         "attack_decay", "sustain_release")  # fmt: skip
VOICES = (0xD400, 0xD407, 0xD40E)
MAX_STEPS = 400  # blocks followed from one handler


@dataclass
class Does:
    """One path of a handler."""

    stores: list[tuple[tuple[str, int | str], Value]] = field(default_factory=list)
    moves: bool = False  # the fetch pointer is filled through an index: the stream goes elsewhere


class Roles:
    def __init__(self, dec: Decoder, blocks: dict[int, Record], routines: list[Record],
                 copies: Copies, fetches: dict[int, int]) -> None:  # fmt: skip
        """`fetches`: a routine that reads one byte through a fetch pointer -> its step."""
        self.dec, self.blocks, self.copies, self.fetches = dec, blocks, copies, fetches
        self.of_block: dict[int, set[int]] = {}
        self.body: dict[int, list[int]] = {}
        for r in routines:
            e = parse_hex(r.data["entry"])
            self.body[e] = [parse_hex(b) for b in [*r.data["blocks"], *r.data.get("shared", [])]]
            for b in self.body[e]:
                self.of_block.setdefault(b, set()).add(e)

    # ---- the code around an interpreter -------------------------------------------------------

    def ins(self, b: int) -> list[Any]:
        blk = self.blocks.get(b)
        return [self.dec.at(parse_hex(a)) for a in blk.data["ins"]] if blk else []

    def around(self, site: int) -> tuple[set[int], set[int]]:
        """The routines that hold the dispatch at `site`, and those that call them."""
        own = {e for b, rs in self.of_block.items() for e in rs
               if any(i.addr == site for i in self.ins(b))}  # fmt: skip
        calls = {e for e, bs in self.body.items() for b in bs for i in self.ins(b)
                 if i.mnemonic == "jsr" and i.operand in own}  # fmt: skip
        return own, calls

    def counters(self, site: int) -> set[int]:
        """The cells the interpreter's routines count down."""
        own, calls = self.around(site)
        return {int(i.operand) for e in own | calls for b in self.body[e] for i in self.ins(b)
                if i.mnemonic == "dec" and i.operand is not None}  # fmt: skip

    def guards(self, site: int) -> set[int]:
        """The cells whose zero keeps the interpreter from being called."""
        own, calls = self.around(site)
        out: set[int] = set()
        for e in calls:
            for b in self.body[e]:
                seq = self.ins(b)
                if len(seq) < 2 or seq[-1].mnemonic != "beq" or seq[-2].mnemonic != "lda":
                    continue
                for d, kind in self.blocks[b].data.get("succ", []):
                    if kind == "fallthrough" and any(
                        i.mnemonic == "jsr" and i.operand in own for i in self.ins(parse_hex(d))
                    ):
                        out.add(int(seq[-2].operand))
        return out

    def voices(self, site: int) -> set[int]:
        """The zero-page pointers that hold a voice's address while the interpreter runs: filled
        in the code around it, or in a routine that code calls."""
        own, calls = self.around(site)
        near = {b for e in own | calls for b in self.body[e]}
        called = {i.operand for b in near for i in self.ins(b) if i.mnemonic == "jsr"}
        near |= {b for e in called for b in self.body.get(e, [])}
        used = {int(i.operand) for b in near for i in self.ins(b)
                if i.mnemonic == "sta" and i.mode == "izy"}  # fmt: skip
        out = set()
        for p in used:
            words = [w for s in self.copies.sources(p, near) for w in self.copies.first_words(s)]
            if words and all(w in VOICES for w in words):
                out.add(p)
        return out

    # ---- one handler --------------------------------------------------------------------------

    def paths(self, handler: int, top: int, pointers: set[int], voices: set[int]) -> list[Does]:
        done: list[Does] = []
        first: dict[str, Any] = {"a": ("op",), "x": None, "y": None, "n": 0, "stack": ()}
        work = [(handler, first, Does(), frozenset[int]())]
        steps = 0
        while work and steps < MAX_STEPS:
            steps += 1
            at, st, does, seen = work.pop()
            if at in seen or at not in self.blocks or (at == top and seen):
                done.append(does)
                continue
            st, does = dict(st), Does(list(does.stores), does.moves)
            for i in self.ins(at):
                self._step(i, st, does, pointers, voices)
            succ = [parse_hex(d) for d, kind in self.blocks[at].data.get("succ", [])
                    if kind in ("fallthrough", "branch", "jump")]  # fmt: skip
            if not succ:
                done.append(does)
            work += [(d, st, does, seen | {at}) for d in succ]
        return done

    def _step(self, i: Any, st: dict[str, Any], does: Does, pointers: set[int],
              voices: set[int]) -> None:  # fmt: skip
        mn, mode, op = i.mnemonic, i.mode, i.operand
        if mn == "jsr":
            st["a"], st["y"] = None, None
            if op in self.fetches:
                st["a"] = ("arg", st["n"])
                st["n"] += 1
            else:
                st["x"] = None
        elif mn[:2] == "ld":
            if mode == "imm":
                st[mn[2]] = ("const", op)
            elif mode == "izy" and op in pointers:
                st[mn[2]] = ("arg", st["n"])
                st["n"] += 1
            else:
                st[mn[2]] = ("cell", op) if mode not in ("izy", "izx") else None
        elif mn in ("tax", "tay", "txa", "tya"):
            st[mn[2]] = st[mn[1]]
        elif mn == "pha":
            st["stack"] = (*st["stack"], st["a"])
        elif mn == "pla":
            st["a"] = st["stack"][-1] if st["stack"] else None
            st["stack"] = st["stack"][:-1]
        elif mn == "and" and mode == "imm" and not op & 1 and st["a"] and st["a"][0] == "cell":
            st["a"] = ("off", st["a"][1])  # (bit 0 of a control byte is the gate)
        elif mn in ("adc", "sbc", "and", "ora", "eor") or mode == "acc":
            st["a"] = None
        elif mn in ("inx", "dex", "iny", "dey"):
            old = st[mn[2]]
            step = 1 if mn[0] == "i" else -1
            st[mn[2]] = ("const", old[1] + step & 0xFF) if old and old[0] == "const" else None
        elif mn[:2] == "st":
            self._store(i, st, does, pointers, voices)

    @staticmethod
    def _store(i: Any, st: dict[str, Any], does: Does, pointers: set[int],
               voices: set[int]) -> None:  # fmt: skip
        v, mode, op = st[i.mnemonic[2]], i.mode, int(i.operand)
        if mode == "izy":
            y = st["y"]
            known = op in voices and y and y[0] == "const" and y[1] < len(VOICE)
            to: tuple[str, int | str] = ("sid", VOICE[y[1]]) if known else ("out", op)
        elif 0xD400 <= op < 0xD415:
            to = ("sid", VOICE[(op - 0xD400) % 7])
        else:
            if mode not in ("zp", "abs") and op in pointers:
                does.moves = True
            to = ("cell", op)
        does.stores.append((to, v))


def counted(paths: list[Does], counters: set[int]) -> set[int]:
    """The cells that hold a time: counted down, or copied by a handler into one that is."""
    return counters | {
        int(src[1]) for p in paths for to, src in p.stores
        if to[0] == "cell" and to[1] in counters and src and src[0] == "cell"
    }  # fmt: skip


def role_of(paths: list[Does], byte: tuple[Any, ...], times: set[int]) -> str | None:
    """Where the byte goes on every path that keeps it; None when that is no known place or the
    paths differ."""
    got: set[str] = set()
    for p in paths:
        for to, src in p.stores:
            if src != byte:
                continue
            if to[0] == "sid":
                got.add(str(to[1]))
            elif to[0] == "cell" and to[1] in times:
                got.add("duration")
    return got.pop() if len(got) == 1 else None


def action(paths: list[Does], value: int | None) -> str | None:
    """What a command does to the gate without a byte of its own: `gate_off`, or `strike`, the
    gate cleared and then set again."""
    zero = [("const", 0), *([("op",)] if value == 0 else [])]
    got = set()
    for p in paths:
        control = [src for to, src in p.stores if to == ("sid", "control")]
        kinds = ["off" if s in zero or (s and s[0] == "off") else "on" for s in control]
        got.add({("off",): "gate_off", ("off", "on"): "strike"}.get(tuple(kinds)))
    return got.pop() if len(got) == 1 else None


def clears(paths: list[Does], cells: set[int], value: int | None) -> bool:
    """Every path stores 0 in one of `cells`."""
    zero = [("const", 0), *([("op",)] if value == 0 else [])]
    return bool(paths) and all(
        any(to[0] == "cell" and to[1] in cells and src in zero for to, src in p.stores)
        for p in paths
    )
