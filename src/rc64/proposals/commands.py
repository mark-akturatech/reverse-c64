"""The proposal command table, the reason codes, the consumer table and the proposal id.

A proposal is a JSON entry in `_proposals` of semantics.json:
`{id, command, <subject fields>, args, evidence, reasoning, author, date, checked}`. The id is a
digest of the command, subject, args and sorted evidence, so the same idea filed twice is a
duplicate whoever files it.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from typing import Any

from rc64.analyze.util import hx, parse_hex


class BadCommand(ValueError):
    """A malformed command: nothing is filed (exit 2)."""


@dataclass(frozen=True)
class Command:
    name: str
    subject: tuple[str, ...]  # address fields that identify what the proposal is about
    args: tuple[str, ...] = ()
    usage: str = ""


COMMANDS: dict[str, Command] = {
    c.name: c
    for c in (
        Command("code", ("addr",), usage="code $A"),
        Command("target", ("site", "target"), usage="target $SITE $A"),
        Command("cell", ("cell",), ("role",), "cell $X --role vector|state|pointer"),
        Command("data", ("start", "end"), ("kind", "stride"), "data $A-$B --kind K [--stride N]"),
        Command("kind", ("addr",), ("kind",), "kind $A K"),
        Command("extent", ("addr",), ("end",), "extent $A --end $X"),
        Command("split", ("addr",), ("at",), "split $A --at $X"),
        Command("merge", ("addr", "other"), usage="merge $A $B"),
        Command("no-return", ("routine",), usage="no-return $R"),
        Command(
            "inline-args",
            ("routine",),
            ("size", "terminator"),
            "inline-args $R --size N | --terminator V",
        ),
        Command("format", ("addr",), ("grammar",), "format $S --grammar <json>"),
        Command("retract", (), ("reason",), "retract <id> [--reason <code>]"),
    )
}
ROLES = ("vector", "state", "pointer")

# The kinds a data object can have (detectors, sinks, accessors, directives and the splitters).
KINDS = frozenset(
    {
        "sprites", "charset", "bitmap", "screen", "screen_data", "screen_text", "colours",
        "text", "string_table", "table", "address_table", "bytes", "padding", "buffer",
        "copied", "inline_args", "sid_data", "music", "command_stream", "basic_stub",
        "basic_program", "packed", "code_table",
    }
)  # fmt: skip
VIC_KINDS = {"sprites": 64, "charset": 0x800, "bitmap": 0x2000, "screen": 0x400}

# reason code -> (outcome, one-line meaning). One table for the pass, the pre-check, `--reasons`
# and the test that every code is produced by some case.
REASONS: dict[str, tuple[str, str]] = {
    "no_citation": ("refused", "the proposal cites no fact"),
    "citation_unknown": ("refused", "a cited id does not exist and never did"),
    "citation_gone": ("lapsed", "a cited id existed when the proposal was filed and is gone"),
    "citation_off_range": ("refused", "a cited record does not touch the subject"),
    "citation_inadmissible": ("refused", "no cited record is evidence the command accepts"),
    "proven_code": ("refused", "the range covers observed or proven code"),
    "not_instruction_start": ("refused", "the address is inside a decoded instruction"),
    "merges_code": ("refused", "one side of the merge is code"),
    "kind_mismatch": ("refused", "the merged objects have different kinds"),
    "crosses_proven_start": ("refused", "the new extent would cross a proven start"),
    "piece_too_small": ("refused", "it would leave a piece under 2 bytes with no accessor"),
    "vic_alignment": ("refused", "a VIC-fetched kind is off its alignment"),
    "rom_shadow": ("refused", "the VIC sees the character ROM there, not these bytes"),
    "vic_bank": ("refused", "the range is in no VIC bank the program selects"),
    "directive_conflict": ("refused", "a directive says otherwise, and directives win"),
    "outside_image": ("refused", "the subject is not in the loaded image"),
    "not_data": ("refused", "the object is not data"),
    "not_a_routine": ("refused", "the address is not a routine entry"),
    "not_an_indirect_site": ("refused", "the site is not an indirect transfer"),
    "writer_contradicts": ("refused", "the cited writer provably stores a different value"),
    "unknown_kind": ("refused", "the kind is not in the kind vocabulary"),
    "bad_args": ("refused", "the arguments are inconsistent"),
    "gate_failed": ("refused", "the byte-identical gate failed with this proposal applied"),
    "not_own_proposal": ("refused", "only its author retracts a proposal"),
    "retracted": ("superseded", "withdrawn by its author"),
    "replaced": ("superseded", "a later proposal has the same command and subject"),
    "parked_range": ("deferred", "the range is parked: wait for /re-review"),
    "no_consumer": ("deferred", "no pass acts on this command yet"),
    "unsettled": ("deferred", "applying it removes the evidence it cites, every time"),
}  # fmt: skip

# Which pass acts on an accepted claim. A command with no consumer is never `accepted`: there is
# no path by which an accepted change can fail to reach the output. Keys are `command` or
# `command:role`.
CONSUMERS: dict[str, str | None] = {
    "code": "entries",
    "target": "vector_tracking",
    "cell:vector": "vector_tracking",
    "cell:state": None,
    "cell:pointer": None,
    "data": "resolve",
    "kind": "resolve",
    "extent": "resolve",
    "split": "resolve",
    "merge": "resolve",
    "no-return": "walk",
    "inline-args": "walk",
    "format": "stream_walk",
}


def consumer(p: dict[str, Any]) -> str | None:
    key = p["command"]
    if key == "cell":
        key = f"cell:{p.get('args', {}).get('role')}"
    return CONSUMERS.get(key)


def _addr(text: str, what: str) -> str:
    try:
        a = parse_hex(text.strip())
    except ValueError:
        raise BadCommand(f"{what}: {text!r} is not an address") from None
    if not 0 <= a <= 0xFFFF:
        raise BadCommand(f"{what}: {text!r} is out of range")
    return hx(a)


def _int(text: Any, what: str) -> int:
    try:
        t = str(text).strip()
        return int(t[1:], 16) if t.startswith("$") else int(t, 0)
    except ValueError:
        raise BadCommand(f"{what}: {text!r} is not a number") from None


def build(command: str, words: list[str], opts: dict[str, Any]) -> dict[str, Any]:
    """A proposal body (no id, evidence or author yet) from a command line's words and options;
    raises `BadCommand` on a malformed one."""
    if command not in COMMANDS:
        raise BadCommand(f"unknown command {command!r} (one of {', '.join(COMMANDS)})")
    spec = COMMANDS[command]

    def need(n: int) -> None:
        if len(words) != n:
            raise BadCommand(f"usage: rc64 propose {spec.usage}")

    def opt(name: str) -> Any:
        v = opts.get(name)
        if v is None:
            raise BadCommand(f"usage: rc64 propose {spec.usage}")
        return v

    p: dict[str, Any] = {"command": command, "args": {}}
    if command == "code":
        need(1)
        p["addr"] = _addr(words[0], "address")
    elif command == "target":
        need(2)
        p["site"], p["target"] = _addr(words[0], "site"), _addr(words[1], "target")
    elif command == "cell":
        need(1)
        p["cell"] = _addr(words[0], "cell")
        if opt("role") not in ROLES:
            raise BadCommand(f"--role is one of {', '.join(ROLES)}")
        p["args"]["role"] = opts["role"]
    elif command == "data":
        need(1)
        lo, sep, hi = words[0].partition("-")
        if not sep:
            raise BadCommand(f"usage: rc64 propose {spec.usage}")
        p["start"], p["end"] = _addr(lo, "start"), _addr(hi, "end")
        if parse_hex(p["end"]) <= parse_hex(p["start"]):
            raise BadCommand(f"range {words[0]} is empty or out of order")
        p["args"]["kind"] = opt("kind")
        if opts.get("stride") is not None:
            p["args"]["stride"] = _int(opts["stride"], "--stride")
    elif command == "kind":
        need(2)
        p["addr"] = _addr(words[0], "address")
        p["args"]["kind"] = words[1]
    elif command == "extent":
        need(1)
        p["addr"] = _addr(words[0], "address")
        p["args"]["end"] = _addr(opt("end"), "--end")
    elif command == "split":
        need(1)
        p["addr"] = _addr(words[0], "address")
        p["args"]["at"] = _addr(opt("at"), "--at")
    elif command == "merge":
        need(2)
        p["addr"], p["other"] = _addr(words[0], "first"), _addr(words[1], "second")
    elif command == "no-return":
        need(1)
        p["routine"] = _addr(words[0], "routine")
    elif command == "inline-args":
        need(1)
        p["routine"] = _addr(words[0], "routine")
        size, term = opts.get("size"), opts.get("terminator")
        if (size is None) == (term is None):
            raise BadCommand("give exactly one of --size N and --terminator V")
        if size is not None:
            p["args"]["size"] = _int(size, "--size")
        else:
            p["args"]["terminator"] = _int(term, "--terminator")
    elif command == "format":
        need(1)
        p["addr"] = _addr(words[0], "stream")
        try:
            g = json.loads(opt("grammar"))
        except json.JSONDecodeError as exc:
            raise BadCommand(f"--grammar is not JSON: {exc}") from None
        if not isinstance(g, dict):
            raise BadCommand("--grammar is a JSON object")
        p["args"]["grammar"] = g
    elif command == "retract":
        need(1)
        p["ref"] = words[0]
        if opts.get("reason") is not None:
            if opts["reason"] not in REASONS:
                raise BadCommand(f"--reason {opts['reason']!r} is not a reason code")
            p["args"]["reason"] = opts["reason"]
    return p


def subject_key(p: dict[str, Any]) -> tuple[Any, ...]:
    """What a proposal is about: two proposals with the same key replace one another."""
    spec = COMMANDS[p["command"]]
    if p["command"] == "retract":
        return ("retract", p.get("ref"))
    return (p["command"], *(p.get(f) for f in spec.subject))


def proposal_id(p: dict[str, Any]) -> str:
    """`p:` plus 12 hex digits over (command, subject, args, sorted evidence). Author, date and
    reasoning are left out, except that a retraction is its author's: another author's refused
    retraction must not stand in the way of the real one."""
    who = [p.get("author", "")] if p["command"] == "retract" else []
    blob = json.dumps(
        [list(subject_key(p)), p.get("args", {}), sorted(p.get("evidence", [])), *who],
        sort_keys=True,
        separators=(",", ":"),
    )
    return "p:" + hashlib.sha256(blob.encode()).hexdigest()[:12]


def describe(p: dict[str, Any]) -> str:
    """One line for listings: the command as it would be typed."""
    c, a = p["command"], p.get("args", {})
    if c == "code":
        return f"code {p['addr']}"
    if c == "target":
        return f"target {p['site']} {p['target']}"
    if c == "cell":
        return f"cell {p['cell']} --role {a.get('role')}"
    if c == "data":
        s = f"data {p['start']}-{p['end']} --kind {a.get('kind')}"
        return s + (f" --stride {a['stride']}" if a.get("stride") else "")
    if c == "kind":
        return f"kind {p['addr']} {a.get('kind')}"
    if c == "extent":
        return f"extent {p['addr']} --end {a.get('end')}"
    if c == "split":
        return f"split {p['addr']} --at {a.get('at')}"
    if c == "merge":
        return f"merge {p['addr']} {p['other']}"
    if c == "inline-args":
        how = f"--size {a['size']}" if "size" in a else f"--terminator {a.get('terminator')}"
        return f"inline-args {p['routine']} {how}"
    if c == "no-return":
        return f"no-return {p['routine']}"
    if c == "format":
        return f"format {p['addr']}"
    return f"retract {p.get('ref')}" + (f" --reason {a['reason']}" if a.get("reason") else "")
