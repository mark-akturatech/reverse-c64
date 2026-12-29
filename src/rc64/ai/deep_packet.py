"""The deep rewrite's packet: the whole finished program in one text.

First the program in short, as the final rewrite's packets have it, then everything known beside
the source: what was confirmed, what the passes found, what is still open, the research, how each
name came to be, what each routine takes and gives back. Then every file's subjects that something
is still said against and its source whole, in the order they are answered. One text for one
session: it is never cut. A program that does not fit the model's window is refused (`fits`).

Built from the semantics without the deep rewrite (`Scene.records`), so writing a file moves
nothing. What later passes log (the bug hunt, the docs) is left out: it would move the key of an
answer that cost a whole program's reading.
"""

from __future__ import annotations

import re
from typing import Any

from rc64.ai import docs_packet, findings, questions, rewrite_packet
from rc64.ai.rewrite_select import Scene, addr_key, settle
from rc64.semantics import tables
from rc64.semantics.shown import names_of, shown

PROMPT_VERSION = "deep/1"
TASK = "deep"
CHARS_A_TOKEN = 2.5  # (the current tokenizer on listings: provisional)
AROUND = 60_000  # tokens beside the packet: instructions, the house style, the checks' output
OUT_BASE, OUT_EACH = 4_000, 90  # tokens of a file's answer, and per subject of it (provisional)
GOOD = "confirmed"
FRAME = re.compile(r"//-{20,}")  # (a header's frame: said once, it is the same everywhere)
READ_CHARS = 48_000  # a part file one `Read` takes: listings are dense in tokens


def tokens(text: str) -> int:
    return int(len(text) / CHARS_A_TOKEN)


def output(s: Scene, files: list[str] | None = None) -> int:
    """The answers' tokens, roughly."""
    return sum(OUT_BASE + OUT_EACH * len(s.subjects(c))
               for c in (s.contexts if files is None else files))  # fmt: skip


def needs(s: Scene, text: str, files: list[str] | None = None) -> int:
    """What the session has to hold: the packet, its own answers (written, then checked and
    perhaps written again) and what stands around them."""
    return tokens(text) + 2 * output(s, files) + AROUND


def confirmed(s: Scene) -> dict[str, str]:
    """Subject -> what confirmed it: a name verified by hand or a check, a cell whose meaning a
    poke tested on VICE rests on."""
    out: dict[str, str] = {}
    for k, rec in s.records.items():
        if k.startswith("_") or not isinstance(rec, dict) or not rec.get("label"):
            continue
        was = ((rec.get("ai") or {}).get("rewrite") or {}).get("before") or {}
        if "verified" in (rec.get("status"), was.get("status")):
            out[k] = "verified"
    pokes = ((s.records.get("_program") or {}).get("pokes") or {}).get("pokes") or []
    for p in pokes:
        if (p.get("test") or {}).get("verdict") != GOOD or not p.get("variable"):
            continue
        for k in (f"v:{p['variable']}", f"d:{p['variable']}"):
            if (s.records.get(k) or {}).get("label"):
                out.setdefault(k, f"the poke `{p['id']}` was tested: {p['effect']}")
    return out


def found(s: Scene) -> list[dict[str, Any]]:
    """The findings of the passes before this one, with today's names."""
    names = names_of(s.facts)
    rows = findings.current(s.ws.root, tables.apart(s.facts), today=False)
    return [{**r, "name": s.name(r["subject"]), "text": names.text(r["text"])}
            for r in rows if not r.get("bug")]  # fmt: skip


def finding_lines(s: Scene, ids: bool = False) -> list[str]:
    rows = found(s)
    out = [f"## findings ({len(rows)}): the pages after this pass are written from them"]
    for r in docs_packet.in_order(rows):
        fid = f"[{r['id']}] " if ids else ""
        out.append(f"- {fid}{r['kind']}, {r['subject']} {r['name']}: {r['text']} "
                   f"[{', '.join(r['cites'])}]")  # fmt: skip
    return out


def question_lines(s: Scene) -> list[str]:
    names = names_of(s.facts)
    if questions.written(s.records):  # (the deep rewrite starts from their answers)
        return [questions.ANSWER_HEAD, *(names.text(x) for x in questions.answer_lines(s.records))]
    rows = [q for q in docs_packet.open_questions(s.ws, s.records, every=True)
            if str(q["kind"]).endswith("_question")]  # fmt: skip
    out = ["## open questions, as the passes that saw one part left them (many are answered by "
           "the rest of the program)"]  # fmt: skip
    for q in docs_packet.in_order(rows):
        who = s.name(q["subject"]) if "$" in q["subject"] else ""
        out.append(f"- {q['subject']} {who}: {names.text(q['question'])}")
    return out if rows else [*out, "none"]


def history_lines(s: Scene) -> list[str]:
    out = ["## names given up, and why (taking one back needs a line of the code)"]
    n = len(out)
    names = names_of(s.facts)
    for k in sorted((k for k in s.records if k[1:2] == ":"), key=addr_key):
        rec = s.records[k]
        for h in rec.get("name_history") or []:
            if h.get("label") and h["label"] != rec.get("label"):
                why = names.text(str(h.get("why") or ""))
                out.append(f"- {k} {rec.get('label')}: was `{h['label']}`; {why}".rstrip("; "))
    return out if len(out) > n else [*out, "none"]


def register_lines(s: Scene) -> list[str]:
    """What each routine takes in the registers and leaves in them, as the code was computed."""
    regs = {x.data["routine"]: x.data for x in s.facts.of("summary")}
    out = ["## registers (computed from the code: a header must agree)"]
    for r in s.facts.of("routine"):
        if not s.shown(r.id):
            continue
        d, sm = r.data, regs.get(r.id) or {}
        end = "unknown at exit" if sm.get("havoc") else ", ".join(
            f"{x} {how}" for x, how in sorted((sm.get("regs") or {}).items()))  # fmt: skip
        needs = ", ".join(x.upper() for x in d.get("inputs") or []) or "nothing"
        out.append(f"- {r.id} {s.name(r.id)}: needs {needs}; {end or '-'}"
                   + ("; never returns" if d.get("no_return") else ""))  # fmt: skip
    return out


def confirmed_lines(s: Scene) -> list[str]:
    got = confirmed(s)
    out = ["## confirmed names (a change needs a line of the code cited)"]
    return [*out, *(f"- {k} {s.name(k)}: {got[k]}" for k in sorted(got, key=addr_key))] if got \
        else [*out, "none"]  # fmt: skip


def left_lines(s: Scene, ctx: str) -> list[str]:
    """What is still said against the context's subjects: to look at, no list to answer."""
    st = settle(s, ctx)
    sem = shown(s.facts)
    out = [f"## still said against `{ctx}` ({len(st)}; the pass before may have decided it: "
           "change it only where you know better)"]  # fmt: skip
    for k, why in st.items():
        out.append(f"- {k} {s.name(k)}: {(sem.get(k) or {}).get('purpose') or '-'}")
        out += [f"  {r}: {d}" for r, d in why]
    return out if st else [*out, "nothing"]


def use_lines(s: Scene) -> list[str]:
    """Cells with a second name for another use of them. (Where a cell is used the source says.)"""
    out = ["## cells with another name in some routines"]
    n = len(out)
    for k in sorted(s.records, key=addr_key):
        rec = s.records[k]
        for w in rec.get("web") or [] if k[1:2] == ":" and isinstance(rec, dict) else []:
            who = ", ".join(s.name(r) for r in w["routines"])
            out.append(f"- {k} {s.name(k)}: `{w.get('label')}` in {who}: {w.get('purpose')}")
    return out if len(out) > n else [*out, "none"]


def file_lines(s: Scene, ctx: str) -> list[str]:
    """The file's source, a frame line as `//---` and no blanks at a line's end."""
    return [FRAME.sub("//---", ln).rstrip() for ln in rewrite_packet.source_lines(s, ctx)]


def whole_lines(s: Scene, asked: list[str]) -> list[str]:
    """The whole program: in short, what is known beside the source (`asked`: its
    questions; without them the findings carry the id an answer corrects them by), then
    every file's source."""
    lines = [
        *rewrite_packet.program_lines(s),
        "",
        *docs_packet.research_lines(shown(s.facts)),
        "",
        *confirmed_lines(s),
        "",
        *finding_lines(s, ids=not asked),
        "",
        *([*asked, ""] if asked else []),
        *history_lines(s),
        "",
        *register_lines(s),
        "",
        *use_lines(s),
    ]  # fmt: skip
    for ctx in s.contexts:
        lines += ["", f"# file `{ctx}`", "", *left_lines(s, ctx), "", *file_lines(s, ctx)]
    return lines


def build(s: Scene) -> str:
    from rc64.ai.overview_packet import _scrub  # noqa: PLC0415

    order = ", ".join(f"`{c}`" for c in s.contexts)
    lines = [
        f"# rc64 deep rewrite packet ({PROMPT_VERSION})",
        "The whole finished program for one reader. Read all of it before you change a word; "
        f"then answer its files one by one in this order: {order}. "
        "A header's frame is shown as `//---`; you never write it.",
        "",
        *whole_lines(s, question_lines(s)),
    ]
    return _scrub("\n".join(lines) + "\n", s.ws)
