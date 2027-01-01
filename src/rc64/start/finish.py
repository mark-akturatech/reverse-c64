"""How a search ends: the start proven and written, the question sent
back once, or the fallback with its reason."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from rc64.analyze.util import hx
from rc64.start import cartridge, idle, proof, rule, write
from rc64.start.path import PathError, Route
from rc64.start.scout import Candidate
from rc64.start.search import LOADED, Search

DONE, NEEDS_MODEL, ASK_AGAIN, NEEDS_IDLE = 0, 10, 12, 13
Say = Callable[[str], None]


def start_at(s: Search, ref: str, by: str, why: str, say: Say, answer: dict[str, Any] | None = None,
             at: Candidate | None = None) -> dict[str, Any] | None:  # fmt: skip
    """Prove the start `ref` (or the hand-over `at`) and make the workspace from it. None when it
    is done, else the failed proof; for a start the model named, first an `ok` one with `idle`:
    it is still to say what the program does on its own."""
    pc, step = (at.dst, at.step) if at is not None else s.candidate(ref)[:2]
    try:
        got = s.prove(pc, step)
    except PathError as exc:
        return {"ok": False, "why": str(exc)}
    pr: dict[str, Any] = got["proof"]
    if not pr["ok"]:
        say(f"the proof of {ref} at {hx(pc)} failed: {pr['why']}")
        return pr
    known = s.state.get("idle")
    if known is not None and known["entry"] == hx(pc):
        facts = known["facts"]
    else:
        facts = idle.run(proof.snapshot(got["machine"], got["left"], True, {}), s.dir)
        known = None
    if answer is not None and known is None:
        s.state["idle"] = {"entry": hx(pc), "facts": facts, "answer": None}
        s.save()
        return {"ok": True, "idle": True}
    prov = write.provenance(s, by, why, got, ref, answer)
    prov["idle"] = {**facts, "says": known["answer"] if known else None}
    write.apply(s, prov, got)
    more = {"entry": hx(pc), "start": ref, "answers": len(s.answers), "proof": pr,
            "path": "start/path.json"}  # fmt: skip
    if answer is not None:
        more["evidence"] = answer["evidence"]
    write.record(s.ws, write.body("started", by, why, **more))
    shown = ", ".join(f"{r['rest']} ({r['picture']:.0%} of the picture)" for r in pr["rests"]
                      if r["same"])  # fmt: skip
    say(f"the program starts at {hx(pc)} (chosen by {by}); proven: it shows {shown}")
    if got["left"]:
        size = sum(b - a for a, b in got["left"])
        say(f"{size} bytes the earlier stages left are not loaded")
    for p in got["pokes"]:
        say(f"an earlier stage changed {p['addr']}: {p['before']} -> {p['after']} (by {p['by']})")
    return None


def as_cartridge(s: Search, route: Route, by: str, say: Say) -> bool:
    """A file that is a copied cartridge gives the cartridge back."""
    got = cartridge.take(route, s.name)
    if got is None:
        return False
    c, pr = got
    found, to = (hx(w) for w in c.cold)
    kb = c.size // 1024
    why = (f"the file is a copy of a {kb}K cartridge, and everything the program uses is in it: "
           f"the cartridge alone, from power-on, shows the same")  # fmt: skip
    prov = {"route": write.CARTRIDGE, "tool": "rc64 start", "why": why, "chosen_by": by,
            "entry": hx(c.entry), "proof": pr,
            "cartridge": {"size": c.size, "cold_start": {"found": found, "set": to}}}  # fmt: skip
    write.apply(s, prov, {"crt": c.image, "pokes": []})
    write.record(s.ws, write.body("started", by, why, entry=hx(c.entry), answers=0, proof=pr,
                                  start="cartridge", path="start/path.json"))  # fmt: skip
    say(f"{why} (entered at {hx(c.entry)})")
    if found != to:
        say(f"its cold-start word held {found} and is {to} again")
    return True


def by_rule(s: Search, say: Say, by: str, why: str, status: str = "clean") -> None:
    """What the free rule gives: the first hand-over the program is there at, or the file's own
    entry (nothing changes)."""
    first = s.follow([]) if s.answers else s.route
    if as_cartridge(s, first, by, say):
        return
    pick, _seen = rule.earliest(first)
    own = rule.own_entry(first)
    if first.stop is None and pick is None and first.fmt == "vsf" and first.box is not None:
        got = start_at(s, LOADED, by, why, say)
        if got is None:
            return
        why, status = f"{why}; the proof failed: {got['why']}", "fallback"
    if first.stop is None and pick is not None and (own is None or pick.step != own.step):
        ref = f"h{[c.step for c in s.route.m.handovers()].index(pick.step) + 1}" if (
            s.route.m is not None) else hx(pick.dst)  # fmt: skip
        got = start_at(s, ref, by, why, say, at=pick)
        if got is None:
            return
        why, status = f"{why}; the free rule's start failed its proof: {got['why']}", "fallback"
    write.record(s.ws, write.body(status, by, why))
    say(f"the workspace stays as it is: {why}")


def finish(s: Search, say: Say) -> int:
    """End the search with what is known: the exit code (`NEEDS_MODEL` when an answer is
    missing, `ASK_AGAIN` when a failed proof sent the question back)."""
    dec = s.decide()
    why = "; ".join(dec["reasons"])
    if dec["rule"] in ("clean", "decrunchers", "loaded"):
        by_rule(s, say, "the free rule", why)
        return DONE
    if dec["rule"] == "stopped":
        by_rule(s, say, "the free rule", why, "fallback")
        return DONE
    final = s.state["final"]
    if final is None:
        given = s.given() if not s.state["failed"] or len(s.state["failed"]) < 2 else (
            "two starts failed their proof: " + s.state["failed"][-1]["proof"]["why"])  # fmt: skip
        if given is None:
            return NEEDS_MODEL
        by_rule(s, say, "the fallback", given, "fallback")
        return DONE
    if final["do"] == "none":
        by_rule(s, say, "the model", f"no other program is in front: {final['why']}")
        return DONE
    got = start_at(s, final["start"], "the model", final["why"], say, final)
    if got is None:
        return DONE
    if got["ok"]:
        return NEEDS_IDLE
    if s.fail(got):
        return ASK_AGAIN
    return finish(s, say)
