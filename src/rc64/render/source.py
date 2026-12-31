"""Render the store to KickAssembler source that assembles back to the input bytes.

The output is a tree (`render/tree.py` decides where every object goes): `main.asm` imports
`src/io.asm`, `src/const.asm`, `src/variables.asm`, one file per module, `src/resources.asm`
(which includes the data files under `src/data/`) and the `unprocessed/` files. Every run of
objects in a file starts with its segment of `src/layout.asm` (the orig tree: `*=`). Code and
data both reproduce their bytes whatever the classification; an instruction the assembler could
encode differently is emitted as `.byte` with its decode in a comment. One render writes two trees
(`render/output.py`): the readable one, and the orig one with drift assertions, addresses and
bytes. Both record each line that produces bytes in their line map, so verify can name what is
behind a differing byte. With several modules each module file is a namespace and names are
qualified (`render/homes.py`).
"""

from __future__ import annotations

import bisect
from typing import Any

from rc64 import earlier
from rc64.analyze.data import io_view
from rc64.analyze.util import hx, parse_hex
from rc64.cpu import opcodes
from rc64.cpu.decode import Instruction, decode
from rc64.facts import Facts
from rc64.render import (
    aliases,
    bases,
    basic_stub,
    byte_rows,
    chips,
    comments,
    constants,
    datafiles,
    forms,
    graphics,
    halves,
    homes,
    immediates,
    languages,
    layout,
    local,
    output,
    prose,
    shapes,
    splits,
    sprite_records,
    suffixes,
    system_files,
    tree,
)
from rc64.render.output import MAP_MARK, Output  # noqa: F401  (callers know it here)
from rc64.semantics import areas, tables
from rc64.semantics.shown import shown
from rc64.values import places, written

HEADER = "#importonce"


class Renderer:
    def __init__(
        self, facts: Facts, drop: set[int] | None = None, fill: int = 0, packet: bool = False
    ) -> None:
        """`drop`: addresses a pruned build leaves out. An object whose bytes are all dropped
        becomes one `.fill` of `fill`, its labels kept as constants for the code that names
        them. `packet`: the instruction text and notes the AI packets were keyed on (mode
        suffixes and guess lists kept, `suffixes`), not the source's."""
        self.f = facts
        self.packet = packet
        self.functions: dict[str, Any] = {}  # `.function`s this render's lines call
        self.flat = False  # (`render`: the text an answer is asked about, with nothing of a move)
        self.drop = drop or set()
        self.fill = fill
        self.img = facts.image
        self.labels = facts.labels()
        self.ins = facts.ins()
        self.objects = sorted(facts.of("object"), key=lambda r: parse_hex(r.data["start"]))
        self.obj_starts = [parse_hex(o.data["start"]) for o in self.objects]
        # the names the source defines at its bytes (under the I/O area they may stand beside a
        # chip register's, which `labels` holds)
        self.named = {
            parse_hex(r.data["addr"]): str(r.data["name"])
            for t in ("label", "label_under_io")
            for r in facts.of(t)
            if r.data["internal"]
        }
        self.internal = set(self.named)
        # (a clean source may have lost the table such a place lies in: the place has no name then)
        self.inside = {a: at for a, at in tables.inside(facts).items() if at[0] in self.named}
        self.places = (facts.meta.get("clean") or {}).get("places") or {}
        if not packet:  # (in a memory area outside the program: its name and the distance)
            self.places = {**areas.distances(facts), **self.places}
        self.label_addrs = sorted(self.named)
        ends = {
            parse_hex(o.data["start"]): parse_hex(o.data["end"])
            for o in self.objects
            if o.data["class"] == "data"
        }
        self.halves = halves.pairs(self.named, ends.get)
        self.chips = chips.operands(facts)
        self.labels = {**{n[0]: n[1] for n in self.chips.values() if n}, **self.labels}
        self.bases = bases.operands(facts)
        self.zero_page_names: dict[int, str] | None = None
        self.imm_links = {parse_hex(r.data["site"]): r.data for r in facts.of("imm_link")}
        self.constants: constants.Constants | None = None  # (`render` only, as `address_half`)
        self.used_external: set[int] = set()
        self.entries = {parse_hex(r.data["entry"]) for r in facts.of("routine")}
        self.zero_page: set[int] = set()  # internal labels at or below $FF: defined as `.label`
        self.tiers = {parse_hex(r.data["addr"]): r.data.get("tier") for r in facts.of("label")}
        self.layouts = splits.read(facts).layouts
        self.homes = homes.Homes([], self.named, self.ins)  # (set by `render`)
        self.cur: str | None = None  # the module of the file being written
        self.aliases = aliases.read(facts, self.labels)  # web names
        self.comments = comments.annotation_texts(self, facts)
        comments.add_notes(self, facts.of("note"))
        # headers, blocks, inline (today's names)
        self.prose = prose.read(shown(facts), bases.said(facts), chips=chips.registers(facts))
        evidenced = {o.id for o in self.objects if o.authority != "inferred"} | {
            x["object"] for a in facts.of("call_arg") for x in a.data.get("reaches") or []
        }
        evidenced = {x for x in evidenced if forms.is_text(facts.semantics, x)}
        self.strings = datafiles.string_comments(facts.of("text_value"), evidenced)
        earlier.marks(self, facts)
        self.string_starts = sorted(self.strings)
        self.raw_left: list[str] = []
        comments.name_prose(self)  # (addresses in prose written as labels)

    def obj_at(self, a: int) -> Any:
        i = bisect.bisect_right(self.obj_starts, a) - 1
        if i >= 0:
            o = self.objects[i]
            if parse_hex(o.data["start"]) <= a < parse_hex(o.data["end"]):
                return o
        return None

    def ref(self, a: int, site: int | None = None) -> tuple[str, bool]:
        """(text, is_internal_label) for an address used as an operand of the instruction at
        `site`."""
        a &= 0xFFFF
        if site in self.chips:
            reg = self.chips[site]
            if reg is None:
                return f"${a:04X}", False
            self.used_external.add(reg[0])
            return io_view.operand_text(reg[1], reg[2]), False
        if site in self.bases:
            at, name, off = self.bases[site]
            if at not in self.named:
                self.used_external.add(at)
            else:
                name = self.q(at)
            return places.offset(self, at, name, off), at in self.named
        if a in self.named:
            return self.q(a), True
        if a in self.labels and not (io_view.in_io(a) and self.obj_at(a)):
            self.used_external.add(a)
            return self.labels[a], False
        if self.places.get(a, (None, 0))[0] in self.labels:  # (or one the clean source only names)
            base, off = self.places[a]
            self.used_external.add(base)
            return f"{self.labels[base]}+{off}", False
        o = self.obj_at(a)
        if o is not None:
            lo = parse_hex(o.data["start"])
            i = bisect.bisect_right(self.label_addrs, a) - 1
            while i >= 0 and self.label_addrs[i] >= lo:
                base = self.label_addrs[i]
                if base in self.internal:
                    return places.offset(self, base, self.q(base), a - base), True
                i -= 1
        return f"${a:04X}" if a > 0xFF else f"${a:02X}", False

    def q(self, a: int) -> str:
        """The label at `a` as the file being written names it."""
        return self.homes.name(a, self.cur)

    def operand(self, ins: Instruction) -> tuple[str, bool] | None:
        """(operand text, needs forced mode) or None when the instruction must be `.byte`."""
        mode, op = ins.mode, ins.operand or 0
        if mode in ("imp", "acc"):
            return "", False
        if mode == "imm":
            return immediates.text(self, ins.addr, op), False
        if mode == "rel":
            t = ins.branch_target
            assert t is not None
            return self.ref(t)[0], False
        text, internal = self.ref(op, ins.addr)
        alias = self.aliases.name(ins.addr, op)
        if alias and text in (self.labels.get(op), op in self.named and self.q(op), f"${op:04X}"):
            text = alias
        force = suffixes.forced(ins, op, internal, self.packet)
        suffix = {"zpx": ",x", "zpy": ",y", "abx": ",x", "aby": ",y"}.get(mode, "")
        if mode == "ind":
            return f"({text})", force
        if mode == "izx":
            return f"({text},x)", force
        if mode == "izy":
            return f"({text}),y", force
        return text + suffix, force

    def text(self, ins: Instruction) -> str | None:
        info = ins.info
        if info.jam or ins.mnemonic == "brk" or not info.stable:
            return None
        if ins.mnemonic == "jmp" and ins.mode == "ind" and (ins.operand or 0) & 0xFF == 0xFF:
            return None
        got = self.operand(ins)
        if got is None:
            return None
        opnd, force = got
        if force:
            if info.kick_suffix is None:
                return None
            mn = (info.kick_name or info.mnemonic) + info.kick_suffix
        else:
            if info.kick_name is None:
                return None
            mn = info.kick_name
        return f"{mn} {opnd}".rstrip()

    # ---- objects -----------------------------------------------------------------------------

    def label_line(self, out: Output, file: str, a: int) -> None:
        if a in self.named:
            name = self.named[a]
            if a <= 0xFF:
                # a zero-page name is a `.label` (src/variables.asm): defined before any use,
                # so no reference can silently assemble as absolute
                self.zero_page.add(a)
                out.emit(file, f"// {name}", orig=f"// {hx(a)} {name}", label=(a, name))
                return
            prose.address_line(out, file, a, self.prose)
            out.emit(file, f"{name}:", label=(a, name))

    def line(
        self,
        out: Output,
        file: str,
        text: str,
        s: int,
        e: int,
        obj: str,
        note: str = "",
        at: int | None = None,
        show_bytes: bool = False,
        said: str = "",
    ) -> None:
        """One byte-emitting line: the annotation, then the address (the address the bytes run
        at, `at`, when that differs) and an instruction's bytes; `said` replaces both."""
        if self.constants is not None:
            text = self.constants.row(text, s, e, self.img.read)
        i = bisect.bisect_left(self.string_starts, s)
        while i < len(self.string_starts) and self.string_starts[i] < e:
            # (a string left as bytes)
            prose.lines(out, file, self.strings[self.string_starts[i]])
            i += 1
        where = hx(s if at is None else at)
        if show_bytes:
            where += ": " + " ".join(f"{self.img.read(a):02X}" for a in range(s, e))
        prose.code_line(out, file, text, where, (s, e, obj), note, said)

    def bytes_line(
        self, out: Output, file: str, s: int, e: int, obj: str, comment: str = ""
    ) -> None:
        vals = ",".join(f"${self.img.read(a):02X}" for a in range(s, e))
        self.line(out, file, f".byte {vals}", s, e, obj, comment)

    def byte_rows(
        self, out: Output, file: str, s: int, e: int, obj: str, comment: str = ""
    ) -> None:
        for rs, re in constants.pieces(self.constants, s, e):
            for a, b, text, note in shapes.split(self, obj, rs, re, comment):
                self.line(out, file, text, a, b, obj, note)

    def data(self, out: Output, file: str, o: Any, s: int, e: int) -> None:
        cuts = self.cuts(s, e)
        if o.data.get("kind") in ("basic_stub", "basic_program"):
            basic_stub.basic(self, out, file, o, s, e)
            return
        if s in self.halves and len(cuts) == 2:
            rows = list(
                halves.lines(self.img.read, s, e, self.halves[s], self.homes.names(self.cur))
            )
            if rows:
                self.label_line(out, file, s)
                for a, b, text in rows:
                    self.line(out, file, text, a, b, o.id)
                return
        if tables.is_joined(self.f, o.id):
            for a, b, text, note in sprite_records.rows(self, o.id, s, e):
                self.label_line(out, file, a)
                self.line(out, file, text, a, b, o.id, note)
            return
        words = datafiles.in_words(self, o.id)
        for cs, ce in zip(cuts, cuts[1:], strict=False):
            self.label_line(out, file, cs)
            if words and (cs - s) % 2 == 0:
                cs = self.word_lines(out, file, o.id, cs, ce)
            self.byte_rows(out, file, cs, ce, o.id)

    def word_lines(self, out: Output, file: str, oid: str, s: int, e: int) -> int:
        """`.word` lines from `s` (`datafiles.word_units`); returns where they stop."""
        for us, ue, text, _note in datafiles.word_units(self.img.read, s, e, self.names()):
            self.line(out, file, text, us, ue, oid)
            s = ue
        return s

    def names(self) -> dict[int, str]:
        """Every label as the file being written names it."""
        got = self.homes.names(self.cur)
        if self.inside:
            got = {**got, **{a: f"{got[t]}{n:+d}" for a, (t, n) in self.inside.items() if t in got}}
        return got

    def code(self, out: Output, file: str, o: Any, s: int, e: int) -> None:
        """Code over the storage bytes [s, e) of `o` (the object, or a piece of it)."""
        starts = sorted(
            a for a in self.ins if s <= parse_hex(self.ins[a].get("stored_at", hx(a))) < e
        )
        reloc = [a for a in starts if self.ins[a].get("stored_at")]
        if reloc:
            run = reloc[0] - (parse_hex(self.ins[reloc[0]]["stored_at"]) - s)
            self.label_line(out, file, s)  # the storage address (the copy reads from here)
            out.emit(file, f".pseudopc {hx(run)} {{")
            self.code_run(out, file, o, s, e, run - s)
            out.emit(file, "}")
            return
        self.code_run(out, file, o, s, e, 0)

    def code_run(self, out: Output, file: str, o: Any, s: int, e: int, shift: int) -> None:
        """Instructions over storage bytes [s, e); `shift` maps storage to run addresses."""
        if s == parse_hex(o.data["start"]) and (note := comments.unreached(self, o)):
            out.emit(file, note)
        img = self.img

        def read_run(x: int) -> int:
            return img.read(x - shift)

        known = {a for a in self.ins if s + shift <= a < e + shift}
        pos = s + shift
        end = e + shift
        while pos < end:
            ins = decode(read_run, pos) if pos in known or not known else None
            if ins is None and pos not in known:
                # bytes with no instruction start (overlap remains): one byte at a time
                nxt = min([k for k in known if k > pos] + [end])
                self.label_line(out, file, pos)
                self.bytes_line(out, file, pos - shift, nxt - shift, o.id)
                pos = nxt
                continue
            assert ins is not None
            inside = [k for k in known if pos < k < pos + ins.length]
            if pos in self.entries and pos != s + shift:
                # (a routine that starts inside the object; the run address under .pseudopc)
                out.audit(file, f'.errorif * != {hx(pos)}, "drift at r:{hx(pos)}"')
            st = pos - shift  # (code also entered where it is stored: name its storage address)
            if shift and pos != s + shift and st in self.named and st in self.internal:
                n = self.named[st]
                out.emit(file, f".label {n} = * - ({shift})", label=(st, n))
            self.label_line(out, file, pos)
            if inside or pos + ins.length > end:
                stop = min(inside + [end])
                self.bytes_line(
                    out,
                    file,
                    pos - shift,
                    stop - shift,
                    o.id,
                    f"{ins.mnemonic} (overlapping or cut)",
                )
                pos = stop
                continue
            txt = comments.argument_label(self, self.text(ins), pos, ins.length, known)
            note = comments.worded(self, self.comments.get(pos, ""))
            said = aliases.said(self, pos, self.prose.inline.get(pos, ""))  # (from semantics)
            prose.block(out, file, self.prose.blocks.get(pos))
            if txt is None:
                self.bytes_line(
                    out, file, pos - shift, pos - shift + ins.length, o.id, _decode_comment(ins)
                )
            else:
                stop = pos - shift + ins.length
                self.line(out, file, txt, pos - shift, stop, o.id, note, None, True, said)
            pos += ins.length

    def unknown(self, out: Output, file: str, o: Any, s: int, e: int) -> None:
        big, what = forms.unexplained_says(self, o, s, e, byte_rows.ROW)
        if big:
            out.emit(file, f"    // {big}", orig=f"    // {hx(s)}-{hx(e - 1)}: {big}")
        self.cut_rows(out, file, self.cuts(s, e), o.id, what)

    def cuts(self, s: int, e: int) -> list[int]:
        return sorted({s, e} | {a for a in self.internal if s < a < e})

    def cut_rows(self, out: Output, file: str, cuts: list[int], obj: str, what: str = "") -> None:
        """Byte rows between `cuts`, the label at each start above them."""
        for cs, ce in zip(cuts, cuts[1:], strict=False):
            self.label_line(out, file, cs)
            self.byte_rows(out, file, cs, ce, obj, what)

    def free(self, out: Output, file: str, it: tree.Item, p: layout.Piece) -> None:
        """Bytes nobody uses: in front of a pinned piece only a gap in the readable tree."""
        self.label_line(out, file, it.start)
        n, v = it.end - it.start, self.img.read(it.start)
        said = f"{n} free bytes: no instruction names them and no run touched them"
        out.emit(file, None if p.elastic else f"// {said}", orig=f"// {said}")
        text = None if p.elastic else f"    .fill {p.size}, ${v:02X}"
        out.emit(file, text, it.start, it.end, it.id, orig=f"    .fill {n}, ${v:02X}")

    def dropped(self, out: Output, file: str, s: int, e: int, what: str) -> None:
        note = f"{e - s} bytes dropped by the pruned build ({what})"
        out.emit(file, f"// {note}", orig=f"// {hx(s)}-{hx(e - 1)}: {note}")
        for a in sorted(x for x in self.internal if s <= x < e and x in self.named):
            if a <= 0xFF:
                self.zero_page.add(a)
            else:
                out.emit(file, f".label {self.named[a]} = {hx(a)}", label=(a, self.named[a]))
        out.emit(file, f"    .fill {e - s}, ${self.fill:02X}", s, e, what)

    def machine_ram(self, out: Output, file: str, s: int, e: int) -> None:
        note = f"{e - s} bytes of snapshot RAM no object covers"
        out.emit(file, f"// {note}", orig=f"// {hx(s)}-{hx(e - 1)}: {note}")
        # (a label a `JSR` names in here is defined where its byte sits)
        self.cut_rows(out, file, self.cuts(s, e), "machine")

    def binary(self, out: Output, it: tree.Item) -> None:
        """A `.bin` in the source tree, imported in place; labels inside it are offsets."""
        c, s, e = it.container, it.start, it.end
        if it.whole and written.write(self, out, c, it.obj):
            return
        self.label_line(out, c, s)
        name = it.file.removeprefix("src/")
        out.emit(c, f'    .import binary "{name}"', s, e, it.id)
        out.binaries[it.file] = bytes(self.img.read(a) for a in range(s, e))
        base = self.named.get(s) if s in self.internal else None
        for a in sorted(x for x in self.internal if s < x < e and x in self.named):
            if a <= 0xFF:
                self.zero_page.add(a)
            else:
                rel = f"{base} + {a - s}" if base else hx(a)
                out.emit(c, f".label {self.named[a]} = {rel}", label=(a, self.named[a]))

    def laid_out(self, out: Output, it: tree.Item, state: dict[str, str]) -> None:
        """An object written from its layout rows; one with a label inside is cut at it."""
        f, s, e = it.file, it.start, it.end
        rows = sprite_records.modes(self, it.id)
        inner = sorted(a for a in self.internal if s <= a < e and a in self.named)
        units = datafiles.layout_units(self.img.read, s, rows, not (self.flat or self.packet))
        for directive, (us, ue, text, note) in units:
            cuts = [a for a in inner if us < a < ue]
            if cuts or shapes.addressed(self, it.id, us, ue):
                self.cut_rows(out, f, [us, *cuts, ue], it.id, note)
                continue
            self.label_line(out, f, us)
            if directive and state.get(f) != directive:
                out.emit(f, directive)
                state[f] = directive
            self.line(out, f, text, us, ue, it.id, note)

    def plan_only(self) -> Output:
        """The placement plan and the names, with nothing rendered (for the doc generators)."""
        out = Output()
        out.names = dict(self.named)
        out.items = layout.cut(self.f, tree.plan(self.f, out.names), out.names)
        tree.check(self.f, out.items)
        return out

    def render(self, title: str, named: bool = True, flat: bool = False) -> Output:
        """`named`: values as named constants. `flat`: every copy of repeated code by itself."""
        self.flat, self.functions, out = flat, {}, Output()
        if flat or self.drop:  # (a packet shows the bytes; a pruned tree may lack the label)
            self.halves = {}
        places.name(self)
        self.imm_links = {**immediates.halves(self), **self.imm_links}
        self.bases = {**bases.before(self.f), **bases.high_bit(self.f), **self.bases}
        items = tree.plan(self.f, dict(self.named), not self.drop, not (flat or self.packet))
        if not self.drop:
            items = layout.cut(self.f, items, self.named)
        tree.check(self.f, items)
        out.items = items
        self.languages = languages.of(self) if named and not self.drop else None
        out.names = dict(self.named)
        runs = tree.runs(items)
        stub_file = basic_stub.stub_file(
            self, runs, items
        )  # the file a `BasicUpstart2` call goes to
        self.homes = homes.of(self, items, stub_file)
        if named:
            self.constants = constants.of(self, flat)
            out.constants = comments.trimmed(self)
            languages.constants(self)
        now = prose.renames(self.f)  # (a purpose written before a rename says today's name)
        heads = output.module_heads(
            self.f, lambda t: comments.name_text(self, prose.renamed(t, now), True)
        )
        gap = [run for run in runs if stub_file is not None and tree.after_stub(run.items[0])]
        placed = layout.pieces(self, [run for run in runs if run not in gap])
        for p in placed:  # (`BasicUpstart2` goes on behind the byte at $080D)
            p.end += any(run.start == p.end for run in gap)
        out.pieces, piece = placed, {p.start: p for p in placed}
        order: list[str] = []  # files in the order `main.asm` imports them
        state: dict[str, str] = {}  # the `.encoding` in force per data file
        imported: set[str] = set()

        def start(file: str, what: str) -> None:
            if not out.has(file):
                output.file_head(out, file, what, heads, self.homes)

        for run in runs:
            c = run.container
            only = run.items[0]
            self.cur = homes.module_of_file(c)
            if stub_file is not None and run in gap:
                # the macro moves on to $080E; the assembler fills the byte between with zero
                note = "one zero byte, left by BasicUpstart2 (the macro goes on at the next byte)"
                out.emit(stub_file, f"// {note}", 0x080D, 0x080E, only.id,
                         orig=f"// $080D: {note}")  # fmt: skip
                if 0x080D in self.internal and 0x080D in self.named:
                    n = self.named[0x080D]
                    out.emit(stub_file, f".label {n} = $080D", label=(0x080D, n))
                continue
            if not out.has(c):
                order.append(c)
            start(c, output.what(c, title))
            out.emit(c, "")
            pl = piece[run.start]
            org = None if run.goes_on else f"*={hx(run.start)}"
            out.emit(c, org if flat else f".segment {pl.name}", orig=org)
            for it in run.items:
                s, e = it.start, it.end
                after = tree.after(items, it)
                dropped = bool(self.drop) and all(a in self.drop for a in range(s, e))
                if dropped or it.form not in tree.FILED or (it.file not in imported):
                    out.audit(c, f'.errorif * != {hx(s)}, "drift at {it.id} ({hx(s)})"')
                if dropped:
                    self.dropped(out, c, s, e, it.id)
                elif it.free:
                    self.free(out, c, it, pl)
                elif it.form == "binary":
                    self.binary(out, it)
                elif it.cls == "ram":
                    self.machine_ram(out, c, s, e)
                elif it.whole and (code := forms.decoded(self, it.obj)):
                    forms.link_pairs(self, code)
                    self.code_run(out, c, it.obj, s, e, 0)
                elif it.cls == "unknown":
                    self.unknown(out, c, it.obj, s, e)
                elif it.form in tree.FILED:
                    start(it.file, f"{title}: {graphics.title(it)}")
                    if it.file not in imported:
                        imported.add(it.file)
                        out.emit(c, f'#import "{it.file.removeprefix("src/")}"')
                    out.emit(it.file, "")
                    out.audit(it.file, f'.errorif * != {hx(s)}, "drift at {it.id} ({hx(s)})"')
                    self.cur = None
                    if it.form == "drawn":
                        if not written.write(self, out, it.file, it.obj):  # (packed pictures)
                            self.data(out, it.file, it.obj, s, e)
                    elif not datafiles.formula(self, out, it.file, it.obj):
                        self.laid_out(out, it, state)
                    self.cur = homes.module_of_file(c)
                elif it.cls == "code":
                    self.code(out, c, it.obj, s, e)
                elif it.obj.data.get("kind") == "basic_stub" and basic_stub.upstart(
                    self, out, c, it.obj, after
                ):
                    pass
                elif not datafiles.formula(self, out, c, it.obj):
                    self.data(out, c, it.obj, s, e)
        self.cur = None
        languages.run(self, out)
        system_files.emit(self, out, title)
        output.main_rows(out, title, order, heads, output.program_line(self.f, title),
                         None if flat else placed)  # fmt: skip
        for it in items:
            out.counts[it.form] = out.counts.get(it.form, 0) + 1
        self.homes.check(out.defined)
        local.finish(self, out, flat)
        out.raw_left = self.raw_left
        return out

    def keep(self) -> set[int]:
        """Labels printed even when nothing names them: names a person, a model or the KB gave,
        routine entries, and labels with a header."""
        out = {a for a in self.named if self.tiers.get(a, "kb") not in ("auto", "derived")}
        return out | self.entries | set(self.prose.headers)


def _decode_comment(ins: Instruction) -> str:
    m, op = ins.mnemonic, ins.operand
    if ins.mode == "imm":
        return f"{m} #${op:02X}"
    if op is None:
        return m
    return f"{m} ${op:04X}" if ins.length == 3 else f"{m} ${op:02X}"


def opcode_table() -> tuple[opcodes.OpInfo, ...]:
    return opcodes.table()
