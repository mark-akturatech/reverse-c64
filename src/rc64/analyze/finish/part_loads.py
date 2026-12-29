"""The `part_loads` finish pass: the files a program loads by name, found statically, and what
each file of a disk is known to be.

A load site is a `JSR`/`JMP` to the KERNAL `LOAD` (`$FFD5`, or the routine itself at `$F49E` or
the `ILOAD` default `$F4A5`); an open site one to `OPEN` (`$FFC0`, `$F34A`): a file read byte by
byte through `CHKIN`/`CHRIN`, never loaded into memory. The `SETNAM` and `SETLFS` calls that pair
with a site are the last ones on every path to it (a backwards walk over the program's flow edges,
calls stepped over). The values are the state before each call: A (length), X/Y (pointer) at
`SETNAM`; X (device), Y (secondary address) at `SETLFS`; A (0 load, else verify) and X/Y at `LOAD`.
A register the state gives up only because an interrupt handler may come between is taken as the
call's own block sets it (the `kernal` note), under `assumes`, and the record is `inferred`.

The name is `derived` when the length and the pointer are known and no proven store writes the
name's bytes (one record per value of a small set). Otherwise each directory name whose bytes
lie in one of the program's text values gives an `inferred` record citing the text value (rule
10: a model or `load-to-run` decides which is loaded when). With neither, the record has no name
and an open question names the boot run. The load address is the file's own when the secondary
address is not 0, else X/Y at the `LOAD` site. A name matches a directory entry with the CBM
wildcards (`*` ends the match, `?` one character), first in directory order.

An `OPEN` on secondary address 15 (the command channel) opens no file: it is a `drive_command`,
as is a stored write to CIA 2's port that can drive the serial bus a `serial_bus` record
(`load_evidence`: the loads static analysis does not follow, for `rc64 load`).

A transfer the walk rejected as not loaded becomes a `part_target` when a load covers it, else
the `target_not_loaded` open question (moved here from the walk, where loads are not known).

With a disk record, one `disk_file` per directory entry says what the file is known to be. The
file type does not say code or data, so only the boot file is decoded: a file a load names is
a `code_part` when a transfer (or an interrupt vector the program sets) lands in its range, else
a `data_part`; a file an `OPEN` names is
`data_read`; a PRG nothing loads is a `program` (a BASIC `SYS` line at `$0801`), `basic` (BASIC
lines, no `SYS`) or `raw`; a SEQ, REL, USR or DEL file nothing names is `not_program` (DEL
entries are often directory art). Nothing here decodes a part.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from rc64.analyze.base import Pass, RunContext, StoreView
from rc64.analyze.finish.load_evidence import Evidence, serial_bus
from rc64.analyze.util import hx, image, parse_hex
from rc64.load.disk import wildcard
from rc64.store.records import Record, weakest

LOAD = frozenset({0xFFD5, 0xF49E, 0xF4A5})
OPEN = frozenset({0xFFC0, 0xF34A})
SETNAM = frozenset({0xFFBD, 0xFDF9})
SETLFS = frozenset({0xFFBA, 0xFE00})
MAX_NAMES = 16  # a pointer or length set larger than this gives no derived names
MAX_WALK = 4096  # instructions a backwards walk visits


def values(text: str | None) -> list[int] | None:
    """A printed abstract value as its bytes, or None when it is not a small known set."""
    if not text:
        return None
    if text.startswith("$"):
        return [int(text[1:], 16)]
    if text.startswith("{"):
        return sorted(int(x.strip().lstrip("$"), 16) for x in text.strip("{}").split(","))
    return None


class PartLoads(Pass):
    name = "part_loads"
    stage = "finish"
    needs = frozenset({"ins", "edge", "state", "rejected_target"})
    uses = frozenset({"text_value", "disk", "xref", "note", "address_region", "copy", "pointer"})
    produces = frozenset({"part_load", "part_target", "disk_file", "drive_command", "serial_bus"})

    def run(self, view: StoreView, ctx: RunContext) -> Iterable[Record]:
        self.img = image(view)
        disk = view.get("disk:main")
        self.files: list[dict[str, Any]] = list(disk.data["files"]) if disk is not None else []
        self.states = {r.data["addr"]: r.data["state"] for r in view.of("state")}
        self.ins = {r.data["addr"]: r for r in view.of("ins")}
        self.preds: dict[int, set[int]] = {}
        sites: dict[int, tuple[str, int]] = {}  # site -> (kind, target)
        for e in view.of("edge"):
            s, t, kind = parse_hex(e.data["src"]), parse_hex(e.data["dst"]), e.data["kind"]
            if kind != "call":
                self.preds.setdefault(t, set()).add(s)
            if kind in ("call", "jump"):
                for what, called in (
                    ("load", LOAD), ("open", OPEN), ("setnam", SETNAM), ("setlfs", SETLFS),
                ):  # fmt: skip
                    if t in called:
                        sites[s] = (what, t)
        self.sites = sites
        self.writes = [
            (r, [(parse_hex(a), parse_hex(b)) for a, b in r.data.get("ranges") or []])
            for r in view.of("xref")
            if r.data.get("kind") in ("write", "rmw") and r.authority != "inferred"
        ]
        self.texts = view.of("text_value")
        copy_sites = {c.id: frozenset(c.data.get("sites") or ()) for c in view.of("copy")}
        self.copies = [
            (
                parse_hex(r.data["src"]),
                parse_hex(r.data["dst"]),
                int(r.data["len"]),
                copy_sites.get(str(r.data.get("copy")), frozenset()) | {r.id},
            )
            for r in view.of("address_region")
            if r.authority != "inferred"
        ]
        self.kernal = {
            parse_hex(n.data["site"]): n for n in view.of("note") if n.data.get("class") == "kernal"
        }
        loads: list[Record] = []
        self.evidence = Evidence(self)
        for site, (what, _t) in sorted(sites.items()):
            if what in ("load", "open"):
                got = list(self._site(site, what))
                loads += [r for r in got if r.type == "part_load"]
                yield from got
        yield from self.evidence.records(view)
        yield from serial_bus(self, view)
        targets = list(self._targets(view, loads))
        yield from targets
        if disk is not None:
            into = [
                (parse_hex(t.data["target"]), t.data["target"], t)
                for t in targets
                if t.type == "part_target"
            ]
            # an interrupt vector the program sets into a loaded range transfers there too
            for p in view.of("pointer"):
                if "hardware_vector" in p.data.get("kinds", ()):
                    for w in p.data.get("writers") or []:
                        at = parse_hex(w["target"])
                        if not self.img.loaded(at):
                            into.append((at, f"{w['target']} ({p.data['lo']})", p))
            yield from self._disk_files(disk, loads, into)

    # ---- one load or open site -----------------------------------------------------------

    def _back(self, site: int, kind: str) -> list[int]:
        """The `kind` calls that are the last on some path to `site`."""
        found: set[int] = set()
        seen = {site}
        todo = list(self.preds.get(site, ()))
        while todo and len(seen) < MAX_WALK:
            p = todo.pop()
            if p in seen:
                continue
            seen.add(p)
            if self.sites.get(p, ("", 0))[0] == kind:
                found.add(p)
                continue
            todo.extend(self.preds.get(p, ()))
        return sorted(found)

    def _regs(self, sites: list[int], reg: str) -> list[int] | None:
        """The values of `reg` before the calls at `sites`, joined; None when any is unknown. A
        register the state gives up only because an interrupt may come between is taken as the
        site's block leaves it (the `kernal` note), noted in `self.assumed` (rule 10)."""
        out: set[int] = set()
        for s in sites:
            got = values(self.states.get(hx(s), {}).get(reg))
            note = self.kernal.get(s)
            if got is None and note is not None and isinstance(note.data["values"].get(reg), int):
                got = [int(note.data["values"][reg])]
                self.assumed.append((f"{hx(s)}:{reg}", note.id))
            if got is None:
                return None
            out.update(got)
        return sorted(out) if sites else None

    def _site(self, site: int, how: str) -> Iterable[Record]:
        names = self._back(site, "setnam")
        lfs = self._back(site, "setlfs")
        self.assumed: list[tuple[str, str]] = []
        length, lo, hi = (self._regs(names, r) for r in ("A", "X", "Y"))
        device, secondary = self._regs(lfs, "X"), self._regs(lfs, "Y")
        a_load = self._regs([site], "A") if how == "load" else [0]
        x_load, y_load = (self._regs([site], r) for r in ("X", "Y"))
        ins = self.ins.get(hx(site))
        site_auth = ins.authority if ins is not None else "inferred"
        if self.assumed:
            site_auth = weakest(site_auth, "inferred")
        base: dict[str, Any] = {
            "site": hx(site),
            "how": how,
            "setnam": [hx(s) for s in names],
            "setlfs": [hx(s) for s in lfs],
            "device": device[0] if device and len(device) == 1 else None,
            "secondary": secondary[0] if secondary and len(secondary) == 1 else None,
            "verify": bool(a_load and 0 not in a_load),
            "length": length,
        }
        if self.assumed:
            base["assumes"] = [a for a, _n in self.assumed]
        supports = [f"ins:{hx(site)}", *(f"ins:{hx(s)}" for s in names + lfs)]
        supports += [n for _a, n in self.assumed]
        cands = self._derived(length, lo, hi)
        if how == "open" and self.evidence.channel(
            site, secondary, base, site_auth, [*supports, *sorted(self.via)], cands
        ):
            return  # (the command channel: no file is opened)
        if cands is not None:
            supports += sorted(self.via)
            for at, name in cands:
                yield from self._record(base, name, "setnam", hx(at), site_auth, supports, x_load,
                                        y_load)  # fmt: skip
            return
        texts = self._from_text()
        for name, rec, at in texts:
            yield from self._record(
                base, name, "text_value", hx(at), weakest(site_auth, "inferred"),
                [*supports, rec.id], x_load, y_load,
            )  # fmt: skip
        if texts:
            return
        yield self.rec("part_load", f"part_load:{hx(site)}", site_auth, {**base, "name": None},
                       supports)  # fmt: skip
        yield self.unknown(
            "part_name_unknown",
            hx(site),
            f"the {'LOAD' if how == 'load' else 'OPEN'} at {hx(site)} takes a name static "
            "analysis cannot read"
            + ("" if names else " (no SETNAM call reaches it in its routine)"),
            "the boot run (`rc64 load`, plan load-to-run) follows the load as it happens",
            "derived",
            [f"ins:{hx(site)}"],
            {"length": base["length"], "pointer_lo": lo, "pointer_hi": hi},
        )

    def _derived(
        self, length: list[int] | None, lo: list[int] | None, hi: list[int] | None
    ) -> list[tuple[int, bytes]] | None:
        """(pointer, name) for each value the SETNAM site gives, when every one is known and no
        proven store writes the name's bytes (a copy that puts them there is read through, and
        cited in `self.via`); None otherwise."""
        self.via: set[str] = set()
        if not length or not lo or not hi or len(length) * len(lo) * len(hi) > MAX_NAMES:
            return None
        out = []
        for n in length:
            for a in lo:
                for b in hi:
                    at = a | b << 8
                    got = [g for i in range(n) if (g := self._byte(at + i)) is not None]
                    if n == 0 or len(got) < n:
                        return None
                    by = {s for _v, sites in got for s in sites}
                    if any(
                        s < at + n and at < e and r.data["site"] not in by
                        for r, rs in self.writes
                        for s, e in rs
                    ):
                        return None  # (the program writes the name: it is not the image's)
                    self.via |= {s for s in by if s.startswith("address_region:")}
                    out.append((at, bytes(v for v, _s in got)))
        return out

    def _byte(self, a: int) -> tuple[int, frozenset[str]] | None:
        """The image byte at `a`, or the byte a copy (`address_region`) puts there with the
        copy's store sites (whose writes are that byte) and the region's id."""
        if self.img.loaded(a):
            return self.img.read(a), frozenset()
        for src, dst, n, sites in self.copies:
            if dst <= a < dst + n and self.img.loaded(src + a - dst):
                return self.img.read(src + a - dst), sites
        return None

    def _from_text(self) -> list[tuple[bytes, Record, int]]:
        """Each directory name whose bytes lie in a text value of the program."""
        out = []
        for f in self.files:
            name = bytes.fromhex(f["name_hex"])
            if f["type"] == "DEL" or len(name) < 2:
                continue
            for t in self.texts:
                hit = self._find(name, t)
                if hit is not None:
                    out.append((name, t, hit))
                    break
        return out

    def _find(self, name: bytes, t: Record) -> int | None:
        for s in t.data["strings"]:
            start, end = parse_hex(s["start"]), parse_hex(s["end"])
            data = bytes(self.img.read(a) for a in range(start, end))
            i = data.find(name)
            if i >= 0:
                return start + i
        return None

    def _record(
        self,
        base: dict[str, Any],
        name: bytes,
        source: str,
        at: str,
        auth: str,
        supports: list[str],
        x: list[int] | None,
        y: list[int] | None,
    ) -> Iterable[Record]:
        f = next((f for f in self.files if wildcard(name, bytes.fromhex(f["name_hex"]))), None)
        data = {
            **base,
            "name": "".join(chr(b) if 0x20 <= b < 0x7F else f"{{${b:02X}}}" for b in name),
            "name_hex": name.hex(),
            "name_from": source,
            "name_at": at,
            "file": f["name"] if f else None,
            "file_index": f["index"] if f else None,
        }
        load: int | None = None
        if base["how"] == "load" and not base["verify"]:
            if base["secondary"] == 0:
                load = x[0] | y[0] << 8 if x and y and len(x) == len(y) == 1 else None
            elif base["secondary"] is not None and f is not None and f["load_address"]:
                load = parse_hex(f["load_address"])
            data["load"] = (
                "own" if base["secondary"] not in (0, None) else hx(load) if load else None
            )
            if load is not None and f is not None and f["length"]:
                data["range"] = [hx(load), hx(load + int(f["length"]) - 2)]
        rid = f"part_load:{base['site']}:{name.hex()}"
        yield self.rec("part_load", rid, auth, data, supports)

    # ---- transfers into what a load covers -------------------------------------------------

    def _targets(self, view: StoreView, loads: list[Record]) -> Iterable[Record]:
        spans = [
            (parse_hex(r.data["range"][0]), parse_hex(r.data["range"][1]), r)
            for r in loads
            if r.data.get("range")
        ]
        for r in view.of("rejected_target"):
            if r.data["why"] != "not_loaded" or r.data.get("from") is None:
                continue
            t, src = parse_hex(r.data["addr"]), r.data["from"]
            hits = [p for s, e, p in spans if s <= t < e]
            if hits:
                yield self.rec(
                    "part_target",
                    f"part_target:{hx(t)}",
                    weakest(r.authority, *(p.authority for p in hits)),
                    {
                        "site": src,
                        "target": hx(t),
                        "parts": sorted({str(p.data["file"] or p.data["name"]) for p in hits}),
                    },
                    [r.id, *(p.id for p in hits)],
                )
            else:
                yield self.unknown(
                    "target_not_loaded",
                    hx(t),
                    f"code at {src} transfers to {hx(t)}, which the input does not load",
                    "load the missing part (a snapshot or the other files)",
                )

    # ---- what each file of the disk is ------------------------------------------------------

    def _disk_files(
        self, disk: Record, loads: list[Record], into: list[tuple[int, str, Record]]
    ) -> Iterable[Record]:
        boot = disk.data.get("boot_index")
        for f in self.files:
            i = int(f["index"])
            by = [r for r in loads if r.data.get("file_index") == i]
            role, why, auth, sup = self._role(f, i == boot, by, into)
            yield self.rec(
                "disk_file",
                f"disk_file:{i:03d}",
                auth,
                {
                    "index": i,
                    "name": f["name"],
                    "type": f["type"],
                    "role": role,
                    "why": why,
                    "decoded": i == boot,
                    "loaded_by": [r.data["site"] for r in by],
                },
                ["disk:main", *sup],
            )

    def _role(
        self,
        f: dict[str, Any],
        boot: bool,
        by: list[Record],
        into: list[tuple[int, str, Record]],
    ) -> tuple[str, str, str, list[str]]:
        if boot:
            return "boot", "the boot file: the program analysed", "derived", []
        loads = [r for r in by if r.data["how"] == "load"]
        auth = weakest(*(r.authority for r in by)) if by else "derived"
        sup = [r.id for r in by]
        if loads:
            spans = [r.data["range"] for r in loads if r.data.get("range")]
            hit = [(w, t) for a, w, t in into for s, e in spans if parse_hex(s) <= a < parse_hex(e)]
            if hit:
                return (
                    "code_part",
                    f"loaded by {', '.join(r.data['site'] for r in loads)}; code transfers into "
                    f"it at {', '.join(w for w, _t in hit)}",
                    weakest(auth, *(t.authority for _w, t in hit)),
                    sup + sorted({t.id for _w, t in hit}),
                )
            return "data_part", (
                f"loaded by {', '.join(r.data['site'] for r in loads)}; no transfer into its "
                "range: data, never decoded"
            ), auth, sup  # fmt: skip
        if by:
            return "data_read", (
                f"opened by {', '.join(r.data['site'] for r in by)} and read byte by byte"
            ), auth, sup  # fmt: skip
        if f["type"] != "PRG":
            return "not_program", (
                "a DEL entry (directory art or a separator)"
                if f["type"] == "DEL"
                else f"a {f['type']} file nothing loads: data, never decoded"
            ), "derived", []  # fmt: skip
        if f.get("error"):
            return "raw", f"unreadable ({f['error']}): kept as raw bytes", "derived", []
        return self._prg_role(f)

    @staticmethod
    def _prg_role(f: dict[str, Any]) -> tuple[str, str, str, list[str]]:
        """A PRG nothing in the boot file loads: another program, BASIC, or raw bytes (the
        signs are the `load` pass's, read from the file's bytes)."""
        if f.get("basic_sys"):
            return "program", (
                f"a separate program (BASIC SYS {f['basic_sys']}) nothing in the boot file "
                "loads: a menu or the user starts it"
            ), "inferred", []  # fmt: skip
        if f.get("basic"):
            return "basic", "BASIC lines with no SYS: listed, never decoded", "inferred", []
        return "raw", "a PRG nothing loads with no program sign: kept as raw bytes", "derived", []
