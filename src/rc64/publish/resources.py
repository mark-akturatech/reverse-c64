"""What `resources/` holds: picture sheets of the program's graphics, screenshots, the sound file.

`sheets` draws every graphics object again from the final view and says of each whether it is kept:
settled as sprites, a character set, a bitmap or a screen, drawn in a known mode with a known
character set, and showing something. The others are returned with the reason, for the report.
`shots` lists the pictures taken while the program was studied, one per distinct picture. A release
has one picture of its sprites and one of its character sets (`together`, `tables`).
"""

from __future__ import annotations

import base64
import hashlib
import json
import re
import zlib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from rc64.analyze.util import parse_hex
from rc64.publish.records import Book, first_sentence, slug
from rc64.publish.source import asset_name
from rc64.render import png, settled
from rc64.semantics import tables as joined
from rc64.values import packed

COLORS = ("black", "white", "red", "cyan", "purple", "green", "blue", "yellow", "orange", "brown",
          "light red", "dark grey", "grey", "light green", "light blue", "light grey")  # fmt: skip
# data that is no sprite wherever it is copied to
NO_SPRITES = ("charset", "screen_data", "bitmap", "music", "text", "colours", "pointers", "padding")
KEPT = ("sprites", "charset", "bitmap", "screen_data")
NOISE = 0.95  # data that does not get shorter than this when packed is no drawing
ROLES = {"background": "background", "sprite": "sprite", "foreground": "drawing",
         "multicolour0": "shared 1", "multicolour1": "shared 2", "multicolour2": "shared "
                                                                                 "3"}  # fmt: skip


@dataclass
class Sheet:
    id: str  # the object
    label: str
    kind: str
    file: str  # resources/<name>.png
    png: bytes
    purpose: str
    size: int
    frames: list[tuple[str, int, int]]
    colors: list[str]
    caption: str = ""

    @property
    def ref(self) -> str:
        """The object and its picture: an answer about another picture of it does not fit."""
        return f"{self.id}@{_sig(self.png)}"


@dataclass
class Shot:
    id: str  # `shot:` and the picture's hash
    png: bytes
    moments: list[str]  # the input and frame of each run that showed it
    claims: list[str]  # ids of the claims it was taken for
    seen: list[str] = field(default_factory=list)  # what those claims say
    looked: bool = False  # only seen while somebody played it to settle a question


@dataclass
class Dropped:
    label: str
    why: str


def _sig(body: bytes) -> str:
    return hashlib.sha256(body).hexdigest()[:8]


def sheets(b: Book) -> tuple[list[Sheet], list[Dropped]]:
    from rc64.render import source  # noqa: PLC0415
    from rc64.render.assets import GRAPHICS, Assets  # noqa: PLC0415

    out = source.Renderer(b.facts).render(b.title)
    a = Assets(b.facts, out.items, out.names)
    kept: list[Sheet] = []
    gone: list[Dropped] = []
    taken: set[str] = set()
    for it in out.items:
        if it.obj is None or it.cls != "data":
            continue
        kind = str(a.kind(it))
        if kind not in GRAPHICS:
            continue
        label = str(out.names.get(it.start) or it.id)
        p = a.params(it)
        data = a.shown_bytes(it, p) if p is not None else a.bytes_of(it.start, it.end)
        why = unfit(kind, p, data)
        pic = a.picture(it) if why is None else None
        if pic is not None and not (b.sem.get(it.id) or {}).get("purpose"):
            pic, why = None, "nobody has said what it shows"
        if pic is None:
            gone.append(Dropped(label, why or "no picture can be drawn from it"))
            continue
        assert p is not None
        stem = label.removesuffix("_list")
        name = asset_name(stem, kind, ".png", taken).removeprefix("assets/")
        rec = b.sem.get(it.id) or {}
        kept.append(Sheet(
            it.id, label, kind, f"resources/{name}", pic, b.text(rec.get("purpose")),
            it.end - it.start,
            [(str(n).replace("_", " "), int(f), int(c)) for n, f, c in p.get("groups") or []],
            _colors(p)))  # fmt: skip
    return kept, gone


def unfit(kind: str, p: dict[str, Any] | None, data: bytes) -> str | None:
    """Why a graphics object is no picture for a reader (None: it is one)."""
    if kind not in KEPT:
        return "a list of colors, not a picture"
    if len(set(data)) < 2:
        return "one value throughout: the program fills it while it runs"
    if p is None:
        return "nothing says how it is drawn"
    if p.get("drawn_in"):
        return "shown with the picture it is copied into"
    if not p.get("settled") and not _seen(p):
        return "nobody has settled what it is"
    if p.get("mode") == "unknown" and not p.get("runs"):
        return "it is not known in which mode it is shown"
    if kind == "screen_data" and "charset" in (p.get("assumed") or []):
        return "it is not known with which character set it is shown"
    if len(data) >= 256 and len(zlib.compress(data, 9)) > NOISE * len(data):
        return "it looks like packed data or noise"
    return None


def _seen(p: dict[str, Any]) -> bool:
    runs = p.get("runs") or []
    return bool(runs) and any(r.get("basis") == "shown" for r in runs)


def _colors(p: dict[str, Any]) -> list[str]:
    return [f"{ROLES.get(k, k)} {COLORS[int(v['value']) & 15]}"
            for k, v in (p.get("colours") or {}).items() if not v.get("assumed")]  # fmt: skip


# ---- the pictures of the running program --------------------------------------------------------


def shots(b: Book) -> list[Shot]:
    """One per distinct picture of the unchanged program: the pictures of tests that ran it as it
    is, the poke tests' runs without a poke, the profile's."""
    claims = b.claims()
    got: dict[str, Shot] = {}

    def put(p: Path, moment: str, claim: str | None = None) -> None:
        if not p.is_file():
            return
        body = p.read_bytes()
        sig = hashlib.sha256(body).hexdigest()
        s = got.setdefault(sig, Shot(f"shot:{sig[:8]}", body, [], []))
        if moment not in s.moments:
            s.moments.append(moment)
        if claim and claim not in s.claims:
            s.claims.append(claim)
            s.seen.append(first_sentence(b.text(claims[claim]["text"])))

    for cid, c in sorted(claims.items()):
        res, test = c.get("result") or {}, c.get("test") or {}
        if res.get("verdict") == "confirmed" and res.get("picture") and not res.get("forced"):
            put(
                b.ws.root / res["picture"],
                f"{test.get('script')} input, frame {test.get('frames')}",
                cid,
            )
    for p in sorted((b.ws.docs_dir / "pokes").glob("baseline-*.png")):
        m = re.fullmatch(r"baseline-(\w+)-(\d+)", p.stem)
        if m:
            put(p, f"{m.group(1)} input, frame {m.group(2)}")
    for body, frame, says in _looked(b):
        sig = hashlib.sha256(body).hexdigest()
        s = got.setdefault(sig, Shot(f"shot:{sig[:8]}", body, [], [], looked=True))
        s.moments.append(f"a look while it was played, frame {frame}")
        s.seen += [x for x in says if x not in s.seen]
    if not got:
        for p in sorted((b.ws.dir / "profile" / "pictures").glob("*.png")):
            m = re.fullmatch(r"(\w+)-(\d+)", p.stem)
            if m:
                put(p, f"{m.group(1)} input, frame {m.group(2)}")
    return sorted(got.values(), key=lambda s: (_frame(s), s.id))


def _looked(b: Book) -> list[tuple[bytes, int, list[str]]]:
    """(picture, frame, what an answer says it saw) of the looks an open question was settled with,
    those on VICE where no cell was forced: often the only pictures of a game being played."""
    from rc64.ai import answers, look  # noqa: PLC0415
    from rc64.clean.scrub import CRACK  # noqa: PLC0415
    from rc64.clean.view import Clean  # noqa: PLC0415

    ws = b.ws.exact if isinstance(b.ws, Clean) else b.ws
    path = answers.store_path(ws.root, None)
    if not path.is_file():
        return []
    says: dict[str, list[str]] = {}
    asked = ((b.facts.semantics.get("_program") or {}).get("answers") or {}).get("questions") or {}
    for q in asked.values():
        for c in q.get("cites") or []:
            if str(c).startswith("look:") and not CRACK.search(q["answer"]):
                says.setdefault(str(c), []).append(first_sentence(b.text(q["answer"])))
    out = []
    for lid, got in sorted(look.known(ws, answers.Store(path)).items()):
        if got.get("backend") != look.PROOF:
            continue
        for x in got["looks"]:
            if x["forced"]:
                break  # (from here on it is not the program's own doing)
            if x["asked"]:
                out.append((base64.b64decode(x["picture"]), int(x["frame"]),
                            list(dict.fromkeys(says.get(lid, [])))[:4]))  # fmt: skip
    return out


def _frame(s: Shot) -> int:
    return min(int(m.rsplit(" ", 1)[-1]) for m in s.moments)


# ---- the files ----------------------------------------------------------------------------------

SHEETS = {"sprites": "resources/sprites.png", "charset": "resources/charset.png"}
BETWEEN = 8  # rows between two sheets in one picture
COLUMNS = 32  # characters in a row of a plain character table


def together(pngs: list[bytes]) -> bytes:
    """Sheets of one kind below one another as one picture."""
    if len(pngs) == 1:
        return pngs[0]
    rows: png.Pixels = []
    read = [png.read(p) for p in pngs]
    width = max(w for w, _h, _r in read)
    for w, _h, px in read:
        rows += png.canvas(width, BETWEEN) if rows else []
        rows += [bytearray(r) + bytearray(width - w) for r in px]
    return png.encode(rows)


def plain_charset(data: bytes) -> bytes | None:
    """A character set as a table of its characters, one color: how it is shown is not known."""
    n = len(data) // 8
    if not n or len(set(data)) < 2:
        return None
    px = png.canvas(COLUMNS * 9, (n + COLUMNS - 1) // COLUMNS * 9)
    for i in range(n * 64):
        c, y, x = i // 64, i // 8 % 8, i % 8
        if data[c * 8 + y] & 0x80 >> x:
            px[c // COLUMNS * 9 + y][c % COLUMNS * 9 + x] = 1
    return png.encode(png.scale(px, 2))


def tables(b: Book, kept: list[Sheet]) -> list[Sheet]:
    """The character sets that are in no sheet, as plain tables."""
    known = {s.id for s in kept}
    out = []
    for o in b.facts.of("object"):
        if o.id in known or settled.kind(b.facts.semantics, o.id, o.data.get("kind")) != "charset":
            continue
        s, e = parse_hex(o.data["start"]), parse_hex(o.data["end"]) or 0x10000
        data = bytes(b.facts.image.read(a) for a in range(s, e))
        pic = plain_charset(data) if e - s >= 64 else None  # (less is a few characters)
        if pic is not None:
            rec = b.sem.get(o.id) or {}
            out.append(Sheet(o.id, str(b.names.at.get(s) or ""), "charset", SHEETS["charset"], pic,
                             b.text(rec.get("purpose")), e - s, [], []))  # fmt: skip
    return out


def _held(b: Book) -> list[tuple[int, int, str]]:
    """What the memory of the running program holds: start, end, kind. The clean source leaves out
    the screens the program draws itself; the run has them all the same."""
    from rc64.clean.view import Clean  # noqa: PLC0415

    f = joined.load(Clean(b.ws.exact, raw=True) if isinstance(b.ws, Clean) else b.ws)
    return [(parse_hex(o.data["start"]), parse_hex(o.data["end"]) or 0x10000,
             str(settled.kind(f.semantics, o.id, o.data.get("kind"))))
            for o in f.of("object")]  # fmt: skip


def built(b: Book, drawn: list[Sheet]) -> list[Sheet]:
    """The character sets as the running program shows them, when it builds them itself and the
    tables `drawn` from its file are only the pieces."""
    from rc64.publish import shown_chars  # noqa: PLC0415

    at = {o.id: parse_hex(o.data["start"]) for o in b.facts.of("object")}
    data = [bytes(b.facts.image.read(a) for a in range(at[s.id], at[s.id] + s.size))
            for s in drawn]  # fmt: skip
    got = shown_chars.sets(b.ws, data, [(s, e) for s, e, kind in _held(b) if kind == "charset"])
    says = shown_chars.caption(len(got))
    return [Sheet(f"shown:{n}", "", "charset", SHEETS["charset"], shown_chars.draw(s),
                  says if n == 0 else "", 0, [], [])
            for n, s in enumerate(got)]  # fmt: skip


def running(b: Book, drawn: list[Sheet]) -> list[Sheet]:
    """One table of the sprites as they lie in the running program's memory, when it holds more
    shapes than the pictures `drawn` from its file."""
    from rc64.publish import shown_sprites  # noqa: PLC0415

    held = _held(b)
    homes = [(s, e) for s, e, kind in held if kind == "sprites"]
    others = [(s, e) for s, e, kind in held if kind in NO_SPRITES]
    read = b.facts.image.read
    short = {bytes(int(p["empty"])) + bytes(read(x) for x in range(a + 1, packed.end(p)))
             for a, p in packed.of(b.facts).items() if p["wide"] == 3}  # fmt: skip
    got = shown_sprites.sprites(b.ws, homes, others,
                                {x[: shown_sprites.SIZE] for x in short})  # fmt: skip
    if len(got) <= sum(max(1, sum(n for _name, _first, n in s.frames)) for s in drawn):
        return []
    return [Sheet("shown:sprites", "", "sprites", SHEETS["sprites"], shown_sprites.draw(got),
                  shown_sprites.CAPTION, 0, [], [])]  # fmt: skip


def sound(b: Book) -> dict[str, bytes]:
    """The `.sid` and its song lengths under the release's name."""
    rec = b.program.get("sound")
    if not isinstance(rec, dict):
        return {}
    out = {}
    for ext in ("sid", "songlengths"):
        p = b.ws.root / "resources" / f"{rec['name']}.{ext}"
        if p.is_file():
            body = p.read_bytes()
            if ext == "songlengths":
                body = body.replace(f"{rec['name']}.sid".encode(), f"{b.name}.sid".encode())
            out[f"resources/{b.name}.{ext}"] = body
    return out


def tracks(b: Book) -> list[dict[str, Any]]:
    """The songs of the `.sid`, from the workspace's track list."""
    rec = b.program.get("sound")
    p = b.ws.root / "resources" / f"{rec['name']}.tracks.json" if isinstance(rec, dict) else None
    if p is None or not p.is_file():
        return []
    return list(json.loads(p.read_text(encoding="utf-8")).get("tracks") or [])


def shot_name(s: Shot, caption: str, taken: set[str]) -> str:
    base = slug(first_sentence(caption).split(":")[0] or s.id, 6)
    name, n = f"resources/screenshots/{base}.png", 2
    while name in taken:
        name, n = f"resources/screenshots/{base}-{n}.png", n + 1
    taken.add(name)
    return name
