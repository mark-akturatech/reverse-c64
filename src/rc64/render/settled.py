"""The one reader of the data pass's settled view for the output side.

The data pass writes, per data object, a semantics `asset` field marked `by: ai-data`: the
kind, mode, colours (each with the store that sets it), the charset a screen is drawn with, its
row width, animation frame groups, whether a string is shown, the element meaning of a table and
a decoded format. The renderer asks here for an object's effective kind and preview parameters:
the settled view where there is one, the static pass's `preview` record otherwise. With no
settled view every answer is the static one, unchanged.
"""

from __future__ import annotations

from typing import Any

BY = "ai-data"
GENERATOR = {"sprites": "sprites", "charset": "charset", "bitmap": "bitmap", "screen": "screen",
             "colours": "screen"}  # fmt: skip
STATIC_KIND = {"sprites": "sprites", "charset": "charset", "bitmap": "bitmap",
               "screen": "screen_data", "colours": "colours"}  # fmt: skip
STRIDE = {"sprites": 64, "charset": 8, "screen": 40, "bitmap": 8}
# the colours a generator draws with and the default each takes when nothing sets it (the
# static `layouts` pass's defaults; `foreground` where no colour source is known)
DEFAULTS: dict[str, dict[str, int]] = {
    "sprites": {"background": 0, "sprite": 1, "multicolour0": 12, "multicolour1": 11},
    "charset": {"background": 0, "multicolour1": 12, "multicolour2": 11, "foreground": 1},
    "screen": {"background": 0, "multicolour1": 12, "multicolour2": 11},
    "bitmap": {"background": 0, "foreground": 1},
}  # fmt: skip


def view(sem: dict[str, Any], oid: str) -> dict[str, Any] | None:
    """The settled view of an object, None when the data pass has not settled it."""
    rec = sem.get(oid)
    a = rec.get("asset") if isinstance(rec, dict) else None
    return a if isinstance(a, dict) and a.get("by") == BY else None


def words(sem: dict[str, Any], oid: str) -> bool:
    """The data pass says the object is a table of whole addresses, low byte first."""
    v = view(sem, oid)
    return v is not None and v.get("kind") == "pointers" and (
        v.get("elements") or {}).get("stride") == 2  # fmt: skip


def kind(sem: dict[str, Any], oid: str, static: Any) -> Any:
    """The object's kind in the static pass's words (`screen_data` for a settled `screen`): the
    settled kind where there is one."""
    v = view(sem, oid)
    if v is None:
        return static
    return STATIC_KIND.get(str(v.get("kind")), v.get("kind"))


def _count(gen: str, size: int, stride: int) -> int:
    if gen == "screen":
        return -(-size // stride)
    if gen == "sprites":
        return (size + (1 if stride == 64 else 0)) // stride
    return size // stride


def preview(sem: dict[str, Any], oid: str, size: int,
            static: dict[str, Any] | None) -> dict[str, Any] | None:  # fmt: skip
    """The preview parameters to draw an object with: the static record merged with the settled
    view (generator, mode, colours, charset, width, frame groups), None for a settled kind that
    is not graphics. `settled` marks a merged record for the gallery."""
    v = view(sem, oid)
    if v is None:
        return static
    gen = GENERATOR.get(str(v.get("kind")))
    if gen is None:
        return None
    same = static is not None and static.get("generator") == gen
    p: dict[str, Any] = dict(static) if same and static is not None else {"object": oid}
    p["generator"] = gen
    stride = int(v["width"]) if gen == "screen" and v.get("width") else int(
        p.get("stride") or STRIDE[gen])  # fmt: skip
    p["stride"] = stride
    p["count"] = _count(gen, size, stride)
    p["mode"] = v.get("mode") or "unknown"
    if gen == "sprites":
        p["width"], p["height"] = 24, min(21, stride // 3)
    if v.get("kind") == "colours":
        p["role"] = "colour"
    cols: dict[str, dict[str, Any]] = {
        k: {"value": d, "assumed": True} for k, d in DEFAULTS[gen].items()
    }
    if same:
        cols = {k: dict(c) for k, c in (p.get("colours") or {}).items()}
    if gen == "screen" and not same and "foreground" not in cols:
        cols["foreground"] = {"value": 1, "assumed": True}
    for k, c in (v.get("colours") or {}).items():
        cols[k] = {"value": int(c["value"]) & 15, "assumed": False,
                   "from": str((c.get("cites") or ["the data pass"])[0])}  # fmt: skip
    p["colours"] = cols
    assumed = [a for a in p.get("assumed") or [] if not (a == "charset" and v.get("charset"))]
    sources = dict(p.get("sources") or {}) if same else {}
    if gen == "screen":
        ch = v.get("charset")
        if ch:
            sources["charset"] = ch if str(ch).startswith("rom:") else f"d:{ch}"
        elif "charset" not in sources:
            sources["charset"] = "rom:upper"
            assumed = sorted({*assumed, "charset"})
    if sources:
        p["sources"] = sources
    if assumed:
        p["assumed"] = assumed
    else:
        p.pop("assumed", None)
    groups = [(str(f["label"]), int(f["first"]), int(f["count"])) for f in v.get("frames") or []]
    if groups:
        p["groups"] = groups
    if same and p.get("runs"):
        p["runs"] = [_settle_run(r, p["mode"], v.get("colours") or {}) for r in p["runs"]]
        p["count"] = sum(int(r["count"]) for r in p["runs"])
        p["stride"] = static["stride"] if static is not None else p["stride"]
    p["settled"] = True
    return p


def _settle_run(r: dict[str, Any], mode: str, cols: dict[str, Any]) -> dict[str, Any]:
    """One run under the settled view: what the layouts prove or a run showed stands, the mode and
    the colours that were assumed are the data pass's."""
    out = dict(r)
    if (
        r.get("basis") not in ("layout", "shown", "neighbours", "same_code", "marker")
        and mode != "unknown"
    ):
        out.update(mode=mode, basis="settled")
        for k in ("likely", "why"):
            out.pop(k, None)
    out["colours"] = {
        k: {"value": int(cols[k]["value"]) & 15, "assumed": False, "from": "the data pass"}
        if c.get("assumed") and k in cols and r.get("basis") not in ("neighbours", "same_code")
        else c
        for k, c in r["colours"].items()
    }
    return out


def text(sem: dict[str, Any], oid: str) -> bool:
    """A string the data pass settled as text (the gallery shows it as text)."""
    v = view(sem, oid)
    return v is not None and v.get("kind") == "text"


def formats(sem: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """The structured decoded formats (`_formats` records the data pass wrote), for A7b."""
    fm = sem.get("_formats")
    return {k: v for k, v in (fm or {}).items() if isinstance(v, dict) and v.get("by") == BY}


def sheet_rows(count: int, per_row: int, groups: list[Any] | None) -> list[list[int]]:
    """Frame indexes per sheet row: each frame group on rows of its own (in the order given),
    the frames no group names after them; without groups, frames in order."""
    order: list[list[int]] = []
    named: set[int] = set()
    for _label, first, n in groups or []:
        idx = [i for i in range(first, first + n) if i < count]
        named |= set(idx)
        order += [idx[i : i + per_row] for i in range(0, len(idx), per_row)]
    rest = [i for i in range(count) if i not in named]
    order += [rest[i : i + per_row] for i in range(0, len(rest), per_row)]
    return [r for r in order if r]
