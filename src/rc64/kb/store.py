"""Load kb/ into a derived SQLite cache and answer address, topic, snippet and text queries."""

from __future__ import annotations

import json
import os
import re
import sqlite3
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

Record = dict[str, Any]

CACHE_NAME = "kb.sqlite"
SCHEMA_VERSION = "1"
_HEX = re.compile(r"(?:\$|0x)?([0-9A-Fa-f]{1,4})", re.I)


class KBError(Exception):
    """A query that cannot be answered (bad address, unknown id, missing KB)."""


class AmbiguousTopic(KBError):
    """Several topics match loosely; `candidates` holds (id, title) best first."""

    def __init__(self, text: str, candidates: list[tuple[str, str]]) -> None:
        super().__init__(f"{text!r} matches several topics")
        self.candidates = candidates


def _words(text: str) -> list[str]:
    return re.findall(r"[a-z0-9]+", text.lower())


def _hex(text: str) -> int | None:
    m = _HEX.fullmatch(text.strip())
    return int(m.group(1), 16) if m else None


def parse_address(text: str) -> tuple[str | None, int, int] | None:
    """`[space:]addr[-addr]` -> (space or None, lo, hi); None when it is not an address.

    Hex forms: `$D012`, `D012`, `0xD012`, `90`. A five-digit number is decimal (`53266`):
    C64 addresses are written in hex, so shorter plain numbers are hex.
    """
    space = None
    s = text.strip()
    if ":" in s:
        space, s = s.split(":", 1)
    lo_s, sep, hi_s = s.partition("-")

    def one(part: str) -> int | None:
        part = part.strip()
        if re.fullmatch(r"\d{5}", part):
            n = int(part)
            return n if n <= 0xFFFF else None
        return _hex(part)

    lo = one(lo_s)
    hi = one(hi_s) if sep else lo
    if lo is None or hi is None or hi < lo:
        return None
    return space, lo, hi


def _range(rec: Record) -> tuple[int, int]:
    """A record's byte range: its key, widened by its `end` (a traced routine extent)."""
    a, _, b = str(rec["key"]).partition("-")
    lo, hi = int(a, 16), int(b or a, 16)
    end = rec.get("end")
    if isinstance(end, str) and (e := _hex(end)) is not None:
        hi = max(hi, e)
    return lo, hi


def _texts(x: object) -> list[str]:
    if isinstance(x, str):
        return [x]
    if isinstance(x, dict) and isinstance(x.get("text"), str) and "when" in x:
        return [x["text"]]  # a tagged note: index its text, not its tags
    if isinstance(x, dict):
        return [s for v in x.values() for s in _texts(v)]
    if isinstance(x, list):
        return [s for v in x for s in _texts(v)]
    return []


@dataclass
class Hit:
    """One address record found by containment, with how the query relates to it."""

    space: str
    record: Record
    lo: int
    hi: int
    alias_from: str | None = None
    offset: int = 0
    role: str | None = None
    parents: list[tuple[str, str]] = field(default_factory=list)
    other_layers: list[str] = field(default_factory=list)


class KB:
    """The knowledge base at `root` (the directory holding index.json)."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.index_path = root / "index.json"
        if not self.index_path.is_file():
            raise KBError(f"no knowledge base at {root} (index.json missing)")
        self.cache = root / ".build" / CACHE_NAME
        self._db: sqlite3.Connection | None = None
        self._keywords: dict[str, str] = {}

    # ---- cache -----------------------------------------------------------------------------

    def _sources(self) -> list[Path]:
        index = json.loads(self.index_path.read_text())
        files = [self.index_path]
        for sp in index.get("spaces", {}).values():
            files += [self.root / f["path"] for f in sp.get("files", [])]
        tdir = self.root / Path(index.get("topics", {}).get("path", "topics/<id>.json")).parent
        files += sorted(tdir.glob("*.json"))
        return files

    def stale(self) -> bool:
        if not self.cache.exists():
            return True
        built = self.cache.stat().st_mtime
        return any(p.stat().st_mtime > built for p in self._sources() if p.exists())

    def build(self) -> dict[str, int]:
        """(Re)build the cache from the JSON files; returns counts."""
        self.cache.parent.mkdir(parents=True, exist_ok=True)
        # (a file of its own: several processes may find no cache at the same moment)
        tmp = self.cache.with_suffix(f".{os.getpid()}.tmp")
        tmp.unlink(missing_ok=True)
        db = sqlite3.connect(tmp)
        db.executescript(
            """
            CREATE TABLE meta(k TEXT PRIMARY KEY, v TEXT);
            CREATE TABLE rec(space TEXT, key TEXT, lo INT, hi INT, symbol TEXT, alias_of TEXT,
                             doc TEXT, PRIMARY KEY(space, key));
            CREATE INDEX rec_lo ON rec(space, lo, hi);
            CREATE INDEX rec_sym ON rec(symbol);
            CREATE TABLE topic(id TEXT PRIMARY KEY, alias_of TEXT, doc TEXT);
            CREATE TABLE snip(ref TEXT PRIMARY KEY, topic TEXT, doc TEXT);
            CREATE VIRTUAL TABLE fts USING fts5(kind UNINDEXED, ref UNINDEXED, space UNINDEXED,
                                                title, body);
            """
        )
        index = json.loads(self.index_path.read_text())
        n_rec = n_top = n_snip = 0
        for space, sp in index.get("spaces", {}).items():
            for f in sp.get("files", []):
                for rec in json.loads((self.root / f["path"]).read_text()).get("records", []):
                    lo, hi = _range(rec)
                    sym = rec.get("symbol")
                    db.execute(
                        "INSERT OR REPLACE INTO rec VALUES (?,?,?,?,?,?,?)",
                        (
                            space,
                            rec["key"],
                            lo,
                            hi,
                            sym.upper() if sym else None,
                            rec.get("alias_of"),
                            json.dumps(rec),
                        ),
                    )
                    n_rec += 1
                    if not rec.get("alias_of"):
                        title = " ".join(str(rec.get(k) or "") for k in ("key", "symbol", "name"))
                        body = " ".join(
                            _texts(
                                [
                                    rec.get(k)
                                    for k in (
                                        "summary",
                                        "keywords",
                                        "gotchas",
                                        "re_signals",
                                        "usage",
                                        "alt_symbols",
                                    )
                                ]
                            )
                        )
                        db.execute(
                            "INSERT INTO fts VALUES ('addr',?,?,?,?)",
                            (rec["key"], space, title, body),
                        )
        tdir = self.root / Path(index.get("topics", {}).get("path", "topics/<id>.json")).parent
        for p in sorted(tdir.glob("*.json")):
            t = json.loads(p.read_text())
            tid = str(t.get("id") or p.stem)
            db.execute(
                "INSERT OR REPLACE INTO topic VALUES (?,?,?)",
                (tid, t.get("alias_of"), json.dumps(t)),
            )
            n_top += 1
            if t.get("alias_of"):
                continue
            db.execute(
                "INSERT INTO fts VALUES ('topic',?,NULL,?,?)",
                (
                    tid,
                    f"{tid} {t.get('title', '')}",
                    " ".join(
                        _texts(
                            [
                                t.get(k)
                                for k in ("summary", "keywords", "gotchas", "re_signals", "steps")
                            ]
                        )
                    ),
                ),
            )
            for s in t.get("snippets") or []:
                if "ref" in s or not s.get("id"):
                    continue
                ref = f"{tid}/{s['id']}"
                db.execute("INSERT OR REPLACE INTO snip VALUES (?,?,?)", (ref, tid, json.dumps(s)))
                db.execute(
                    "INSERT INTO fts VALUES ('snippet',?,NULL,?,?)",
                    (
                        ref,
                        str(s.get("title", "")),
                        " ".join(_texts([s.get("shows"), s.get("notes"), s.get("addresses")])),
                    ),
                )
                n_snip += 1
        db.execute("INSERT INTO meta VALUES ('schema', ?)", (SCHEMA_VERSION,))
        db.commit()
        db.close()
        tmp.replace(self.cache)
        self._db = None
        return {"records": n_rec, "topics": n_top, "snippets": n_snip}

    @property
    def db(self) -> sqlite3.Connection:
        if self._db is None:
            if self.stale():
                self.build()
            self._db = sqlite3.connect(self.cache)
        return self._db

    def spaces(self) -> list[str]:
        return [r[0] for r in self.db.execute("SELECT DISTINCT space FROM rec ORDER BY space")]

    # ---- addresses -------------------------------------------------------------------------

    def _get(self, space: str, key: str) -> Record | None:
        row = self.db.execute(
            "SELECT doc FROM rec WHERE space=? AND key=?", (space, key)
        ).fetchone()
        return json.loads(row[0]) if row else None

    def resolve_symbol(self, name: str) -> list[tuple[str, int, int]]:
        rows = self.db.execute(
            "SELECT space, lo, hi FROM rec WHERE symbol=? AND alias_of IS NULL ORDER BY space, lo",
            (name.upper(),),
        ).fetchall()
        return [(r[0], r[1], r[2]) for r in rows]

    def lookup(self, query: str, space: str | None = "c64") -> list[Hit]:
        """Records containing the address/range/symbol, most specific first, per space."""
        parsed = parse_address(query)
        targets: list[tuple[str, int, int]] = []
        if parsed:
            sp, lo, hi = parsed
            sp = sp or space
            for s in self.spaces() if sp in (None, "all") else [sp]:
                targets.append((s, lo, hi))
        else:
            found = self.resolve_symbol(query)
            if space not in (None, "all"):
                found = [f for f in found if f[0] == space] or found
            if not found:
                raise KBError(
                    f"{query!r} is not an address or a known symbol; try: rc64 kb search {query}"
                )
            targets = found
        hits: list[Hit] = []
        for s, lo, hi in targets:
            if s not in self.spaces():
                raise KBError(f"unknown space {s!r}; spaces: {', '.join(self.spaces())}")
            rows = self.db.execute(
                "SELECT key, lo, hi, alias_of, doc FROM rec WHERE space=? AND lo<=? AND hi>=? "
                "ORDER BY (hi-lo), lo",
                (s, lo, hi),
            ).fetchall()
            chain = []
            seen: set[str] = set()
            for key, rlo, rhi, alias_of, doc in rows:
                rec = json.loads(doc)
                alias_from = None
                if alias_of:
                    target = self._get(s, alias_of)
                    if target is None:
                        continue
                    alias_from, rec = key, target
                    rlo, rhi = _range(rec)
                if rec["key"] in seen:
                    continue
                seen.add(rec["key"])
                chain.append((rec, rlo, rhi, alias_from))
            if not chain:
                continue
            rec, rlo, rhi, alias_from = chain[0]
            hit = Hit(space=s, record=rec, lo=rlo, hi=rhi, alias_from=alias_from, offset=lo - rlo)
            for item in rec.get("layout") or []:
                if isinstance(item, dict) and item.get("offset") == hit.offset:
                    hit.role = str(item.get("role"))
            hit.parents = [(r["key"], str(r.get("name") or "")) for r, *_ in chain[1:]]
            others = self.db.execute(
                "SELECT DISTINCT space FROM rec WHERE space<>? AND lo<=? AND hi>=? "
                "AND alias_of IS NULL ORDER BY space",
                (s, lo, hi),
            ).fetchall()
            machine = s.split("-")[0]  # c64-ram is a layer of c64; 1541 is another machine
            hit.other_layers = [o[0] for o in others if o[0].split("-")[0] == machine]
            hits.append(hit)
        return hits

    # ---- topics, snippets, search ----------------------------------------------------------

    def topic(self, tid: str) -> tuple[Record, str | None]:
        """(topic record, how it was reached: an alias id or a 'matched ...' note).

        An exact id wins; otherwise the text is matched loosely (slug form, words of ids, titles
        and taxonomy descriptions, then full text). One clear winner is returned; several raise
        AmbiguousTopic with the candidates.
        """
        row = self.db.execute("SELECT alias_of, doc FROM topic WHERE id=?", (tid,)).fetchone()
        if row is None:
            slug = "-".join(_words(tid))
            row = self.db.execute("SELECT alias_of, doc FROM topic WHERE id=?", (slug,)).fetchone()
            if row is not None:
                tid = slug
        if row is None:
            cands = self.topic_candidates(tid)
            if not cands:
                raise KBError(f"no topic matches {tid!r}; see: rc64 kb topics")
            if cands[0][2] > 0 and (len(cands) == 1 or cands[0][2] > cands[1][2]):
                rec, _ = self.topic(cands[0][0])
                return rec, f"matched {tid!r}"
            raise AmbiguousTopic(tid, [(c[0], c[1]) for c in cands[:8]])
        if row[0]:
            target = self.db.execute("SELECT doc FROM topic WHERE id=?", (row[0],)).fetchone()
            if target is None:
                raise KBError(f"topic {tid!r} points at missing {row[0]!r}")
            return json.loads(target[0]), tid
        return json.loads(row[1]), None

    def _taxonomy(self) -> dict[str, list[dict[str, str]]]:
        index = json.loads(self.index_path.read_text())
        p = self.root / str(index.get("taxonomy", "taxonomy/topics.json"))
        if not p.is_file():
            return {}
        groups = json.loads(p.read_text()).get("groups", {})
        return groups if isinstance(groups, dict) else {}

    def topics(self, filt: str | None = None) -> list[tuple[str, str, str, str]]:
        """(group, id, title, about) for every real topic, in taxonomy order; filtered by words."""
        about = {}
        order: list[tuple[str, str]] = []
        for group, items in self._taxonomy().items():
            for it in items:
                if isinstance(it, dict) and it.get("slug"):
                    about[it["slug"]] = str(it.get("about") or "")
                    order.append((group, it["slug"]))
        docs = {
            r[0]: json.loads(r[1])
            for r in self.db.execute("SELECT id, doc FROM topic WHERE alias_of IS NULL")
        }
        real = {t: d.get("title", "") for t, d in docs.items()}
        self._keywords = {t: " ".join(map(str, d.get("keywords") or [])) for t, d in docs.items()}
        seen = {t for _, t in order}
        order += [("other", t) for t in sorted(real) if t not in seen]
        rows = [(g, t, str(real[t]), about.get(t, "")) for g, t in order if t in real]
        if filt:
            want = _words(filt)
            rows = [
                r
                for r in rows
                if all(any(w2.startswith(w) for w2 in _words(" ".join(r))) for w in want)
            ]
        return rows

    def topic_candidates(self, text: str) -> list[tuple[str, str, float]]:
        """(id, title, score) best first: word prefix matches on id, title and taxonomy
        description (every query word counts), with the full-text rank as the tie-break."""
        want = _words(text)
        if not want:
            return []
        words: dict[str, float] = {}
        titles: dict[str, str] = {}
        for _g, tid, title, about in self.topics():
            titles[tid] = title
            name = set(_words(tid + " " + title))
            keys = set(_words(self._keywords.get(tid, "")))
            desc = set(_words(about))
            score = 0.0
            for w in want:
                if w in name:
                    score += 3  # a whole word of the id or title
                elif w in keys:
                    score += 2.5  # one of the topic's own keywords
                elif any(n.startswith(w) for n in name | keys) and len(w) >= 3:
                    score += 1.5
                elif w in desc:
                    score += 1
            joined = "".join(want)  # "fast loader" -> fastloaders, "raster bars" -> rasterbars
            if len(want) > 1 and any(n.startswith(joined) for n in name | keys):
                score += 3
            if score:
                words[tid] = score
        fts = {
            ref: rank
            for rank, (_k, ref, _sp, _t) in enumerate(self.search(text, kind="topic", limit=8))
        }
        for ref in fts:
            words.setdefault(ref, 0)
        # word score decides; the full-text rank only orders ties (it never makes a winner)
        best = sorted(words, key=lambda t: (-words[t], fts.get(t, 99)))
        return [(t, titles.get(t, ""), words[t]) for t in best]

    def snippet(self, ref: str) -> Record:
        row = self.db.execute("SELECT doc FROM snip WHERE ref=?", (ref,)).fetchone()
        if row is None:
            topic, _, sid = ref.partition("/")
            alias = self.db.execute("SELECT alias_of FROM topic WHERE id=?", (topic,)).fetchone()
            if alias and alias[0]:
                return self.snippet(f"{alias[0]}/{sid}")
            raise KBError(f"no snippet {ref!r}")
        rec: Record = json.loads(row[0])
        rec["ref"] = ref
        return rec

    def snippet_title(self, ref: str) -> str:
        try:
            return str(self.snippet(ref).get("title") or "")
        except KBError:
            return ""

    def search_grouped(
        self, text: str, kind: str | None = None, space: str | None = None, limit: int = 10
    ) -> list[tuple[str, str, str | None, str]]:
        """Topics first (up to 5, matched like `rc64 kb topic`), then address records, then
        snippets, each group ranked by relevance and cut to `limit`."""
        out: list[tuple[str, str, str | None, str]] = []
        if kind in (None, "topic"):
            first: list[tuple[str, str]] = []
            slug = "-".join(_words(text))
            row = self.db.execute("SELECT alias_of FROM topic WHERE id=?", (slug,)).fetchone()
            if row is not None:  # an exact id or a merged slug (`sid` -> sid-registers)
                tid = row[0] or slug
                first.append((tid, str(self.topic(tid)[0].get("title", ""))))
            for tid, title, score in self.topic_candidates(text):
                if score > 0 and tid not in {t for t, _ in first}:
                    first.append((tid, title))
            out += [("topic", t, None, ti) for t, ti in first[: min(5, limit)]]
        for k in ("addr", "snippet"):
            if kind in (None, k):
                out += self.search(text, kind=k, space=space, limit=limit)
        return out

    def search(
        self, text: str, kind: str | None = None, space: str | None = None, limit: int = 10
    ) -> list[tuple[str, str, str | None, str]]:
        """(kind, ref, space, title) ranked by relevance."""
        words = re.findall(r"[\w$]+", text)
        if not words:
            return []
        terms = ['"' + w.replace('"', "") + '"' for w in words]
        hits = self._search(" ".join(terms), kind, space, limit)  # every word
        if not hits and len(terms) > 1:
            hits = self._search(" OR ".join(terms), kind, space, limit)  # any word
        return hits

    def _search(
        self, q: str, kind: str | None, space: str | None, limit: int
    ) -> list[tuple[str, str, str | None, str]]:
        sql = "SELECT kind, ref, space, title FROM fts WHERE fts MATCH ?"
        args: list[object] = [q]
        if kind:
            sql += " AND kind=?"
            args.append(kind)
        if space and space != "all":
            sql += " AND (space=? OR space IS NULL)"
            args.append(space)
        sql += " ORDER BY bm25(fts, 0, 0, 0, 4.0, 1.0) LIMIT ?"
        args.append(limit)
        return [(r[0], r[1], r[2], r[3]) for r in self.db.execute(sql, args).fetchall()]
