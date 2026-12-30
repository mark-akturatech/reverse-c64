"""`docs/REMOVED.md`: what the clean source leaves out, where it was, what shows that nothing uses
it and how that was tested."""

from __future__ import annotations

from typing import Any

from rc64.analyze.util import hx, parse_hex

PAGE = "REMOVED.md"
KINDS = {"crack": ("What the crack left", "Text, screens and code of the people who cracked the "
                   "program."),
         "unexplained": ("Bytes nothing explains", "Nothing uses them, and nothing says what they "
                         "were."),
         "filler": ("Filler", "Bytes of one value, or left over in memory."),
         "unused": ("Unused data", "The program's authors left it in, and nothing reads it."),
         "unreachable": ("Code nothing can reach", "No jump, call, table or pointer leads to it."),
         "start value": ("Start values nobody reads", "The program writes these cells before it "
                         "reads them: the cells keep their names, their first value is not in the "
                         "source.")}  # fmt: skip


def _last(e: str) -> str:
    return hx((parse_hex(e) or 0x10000) - 1)


def _cell(t: str) -> str:
    return " ".join(t.split()).replace("|", "\\|")


def page(state: dict[str, Any]) -> str:
    n = sum(u["cells"] for u in state["units"])
    prog = state.get("program") or {}
    out = ["# What was removed", "",
           f"The source leaves out {n:,} bytes of the original program. It assembles to "
           f"{prog.get('bytes', 0):,} bytes. The exact source, which assembles to the original "
           "byte for byte, is in `exact/` and still holds everything listed here. Addresses are "
           "those of the original.", ""]  # fmt: skip
    if state["changed"]:
        out += ["## Put back", "", "The crack had overwritten these instructions of the program. "
                "Their own bytes were seen before it did, and are back.", "",
                "| Where | The crack's | The program's own |", "| --- | --- | --- |"]  # fmt: skip
        out += [f"| `{c['start']}` | `{_code(c, 'now', 'after')}` | `{_code(c, 'was', 'before')}` |"
                for c in state["changed"]]  # fmt: skip
        out.append("")
    for kind, (title, what) in KINDS.items():
        us = [u for u in state["units"] if u["kind"] == kind]
        if not us:
            continue
        out += [f"## {title}", "", f"{what} {sum(u['cells'] for u in us):,} bytes in all.", "",
                "| Where | Bytes | What it was | Why it could go | First bytes |",
                "| --- | --- | --- | --- | --- |"]  # fmt: skip
        out += [f"| `{u['start']}`-`{_last(u['end'])}` | {u['cells']:,} | {_cell(u['what'])} | "
                f"{_cell('; '.join(u['why']))} | `{u['bytes']}` |" for u in us]  # fmt: skip
        out.append("")
    if state["kept"]:
        out += ["## What was looked at and stays", "",
                "It could not be shown that the program does without it.", "",
                "| Where | Why it stays |", "| --- | --- |"]  # fmt: skip
        out += [f"| `{k['start']}`-`{_last(k['end'])}` | {_cell(k['why'])} |"
                for k in state["kept"]] + [""]  # fmt: skip
    return "\n".join([*out, *tested(state)]) + "\n"


def _code(c: dict[str, Any], text: str, raw: str) -> str:
    return "; ".join(c[text]) if c.get(text) else " ".join(c[raw])


def tested(state: dict[str, Any]) -> list[str]:
    out = ["## How it was tested", "",
           "The program ran in a simulated C64 with each input below. Then it ran again with the "
           "bytes overwritten, twice with other values, and last as the clean source assembles. "
           "Each run was compared with the first one instruction by instruction, with every "
           "address used, every value a chip was given and every picture.", "",
           "| Input | Frames | Instructions |", "| --- | --- | --- |"]  # fmt: skip
    out += [f"| {r['script']} | {r['frames']:,} | {r['steps']:,} |" for r in state["runs"]]
    good = {r["version"] for r in state["tests"]}
    bad = [r for r in state["tests"] if not r["same"]]
    out += ["", f"{len(state['tests'])} comparisons ({'; '.join(sorted(good))}), "
            f"{len(bad)} with a difference"
            + ("; what differed was put back." if bad else "."), ""]  # fmt: skip
    vice = state.get("vice") or []
    out += [f"On the emulator VICE, {v['version']}, input {v['script']}: {v['said']}."
            for v in vice] or ["It was not compared on the emulator VICE."]  # fmt: skip
    c = state["code"]
    out += ["", f"These inputs run {c['ran']:,} of the {c['stays']:,} instructions that stay. What "
            "the others do was not tried: nothing in them names a removed byte, but a pointer "
            "worked out while they run could."]  # fmt: skip
    return out
