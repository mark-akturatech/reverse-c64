"""The prompt of each unattended batch session, per pass (`ai/batch.py`)."""

from __future__ import annotations

from pathlib import Path

from rc64.store.workspace import Workspace

HOUSE_NAMING = Path(".claude/skills/rc64-house-style/naming.md")
HOUSE_COMMENTS = Path(".claude/skills/rc64-house-style/comments.md")


def prompt(ws: Workspace, ids: list[str], run: str, allow: set[str] | None,
           only: set[str] | None = None, pass_: str = "routines",
           repo: Path | None = None) -> str:  # fmt: skip
    models = f"only the tier models {', '.join(sorted(allow))}" if allow else "every tier model"
    if pass_ == "data":
        return (
            f"/re-data {ws.root} {' '.join(ids)}\n\n"
            f"This is an unattended batch (rc64 ai batch, run {run}); nobody will answer "
            f"questions. Pass --run {run} to every record and write. Work only on the data "
            "groups named, in the order given, following the skill: packet, then (on `ask`) the "
            "data-labeller, record, write. Do not run the cut or pokes steps: the batch is for "
            f"groups only. Ask {models}: skip a group whose tier uses another model. When "
            "`packet` reports a `pending_answer`, record that file instead of asking again. If a "
            "usage limit stops you, stop at once: the next batch resumes from the workspace's "
            f"state. End with `rc64 ai data queue {ws.root}` and a short report."
            + (
                f" The house style files are {repo / HOUSE_NAMING} and "
                f"{repo / HOUSE_COMMENTS}: give each data-labeller those absolute paths."
                if repo is not None
                else ""
            )  # fmt: skip
        )
    if pass_ == "labels":  # (run-hardening 5a.2: branch targets an earlier answer left)
        return (
            f"/re-routines {ws.root} {' '.join(ids)}\n\n"
            f"This is an unattended batch (rc64 ai batch, run {run}); nobody will answer "
            f"questions. Pass --run {run} to every command that takes it. Do only step 7b (the "
            "branch labels) of the skill, for the routines named: `rc64 ai routines labels "
            "r:XXXX`, then (on `ask`) a routine-namer, then `--answer`. If a usage limit stops "
            "you, stop at once. End with "
            f"`rc64 ai routines labels --list {ws.root}` and a short report."
        )
    if pass_ == "docs":  # (the docs left, the readme last)
        return (
            f"/re-docs {ws.root}\n\n"
            f"This is an unattended batch (rc64 ai batch, run {run}); nobody will answer "
            f"questions. Pass --run {run} to every record, write and test. Follow the skill: "
            "state the estimate, then each doc left (workings, interesting, bugs, then readme), "
            f"its claim tests and at most one fix round. Ask {models}. If a usage limit stops "
            "you, stop at once: the next batch resumes from the workspace's state. End with "
            f"`rc64 ai docs show {ws.root}` and a short report."
        )
    if pass_ == "bugs":
        return (
            f"/re-bugs {ws.root} {' '.join(ids)}\n\n"
            f"This is an unattended batch (rc64 ai batch, run {run}); nobody will answer "
            f"questions. Pass --run {run} to every record, write and test. Follow the skill for "
            f"the routines named only: estimate, answers, tests, at most one fix round. Ask "
            f"{models}. If a usage limit stops you, stop at once. End with "
            f"`rc64 ai bugs show {ws.root}` and a short report."
        )
    if pass_ == "rewrite":  # (the contexts left)
        return (
            f"/re-rewrite {ws.root}\n\n"
            f"This is an unattended batch (rc64 ai batch, run {run}); nobody will answer "
            f"questions. Pass --run {run} to every record and write. Follow the skill: state the "
            f"estimate, then each context left, the pages last. Ask {models}. If a usage limit "
            "stops you, stop at once: the next batch resumes from the workspace's state. End "
            f"with `rc64 ai rewrite status {ws.root}` and a short report."
        )
    if pass_ == "integrate":  # (architect D9: one program, reconciliation first)
        return (
            f"/re-integrate {ws.root}\n\n"
            f"This is an unattended batch (rc64 ai batch, run {run}); nobody will answer "
            f"questions. Pass --run {run} to every record and write. Follow the skill: state the "
            "estimate, reconcile the set `rc64 ai architect queue` lists through the triage, "
            "then the architect, then the overview refresh. Write carried units only with "
            f"`rc64 ai batch carry {ws.root} --run {run}`, never one by one. Ask {models}. "
            "If a usage limit stops you, stop at once: the next batch resumes from the "
            "workspace's state. End "
            f"with `rc64 ai architect show {ws.root}` and a short report."
            + (
                f" The house style file is {repo / HOUSE_NAMING}: give each agent that absolute "
                "path."
                if repo is not None
                else ""
            )  # fmt: skip
        )
    if pass_ == "variables":
        return (
            f"/re-variables {ws.root} {' '.join(ids)}\n\n"
            f"This is an unattended batch (rc64 ai batch, run {run}); nobody will answer "
            f"questions. Pass --run {run} to every record and write. Work only on the variable "
            "groups named, in the order given, following the skill: packet, then (on `ask`) the "
            "variable-namer, record, write. Do not run the pokes step: the batch is for groups "
            f"only. Ask {models}: skip a group whose tier uses another model. When `packet` "
            "reports a `pending_answer`, record that file instead of asking again. If a usage "
            "limit stops you, stop at once: the next batch resumes from the workspace's state. "
            f"End with `rc64 ai variables queue {ws.root}` and a short report."
            + (
                f" The house style file is {repo / HOUSE_NAMING}: give each variable-namer that "
                "absolute path."
                if repo is not None
                else ""
            )  # fmt: skip
        )
    settle_args = (f" --allow-models {','.join(sorted(allow))}" if allow else "") + (
        f' --only "{" ".join(sorted(only))}"' if only else ""
    )
    return (
        f"/re-routines {ws.root} {' '.join(ids)}\n\n"
        f"This is an unattended batch (rc64 ai batch, run {run}); nobody will answer questions. "
        f"Pass --run {run} to every record and write. Work only on the routines named, callees "
        "first, following the skill: packet, then (on `ask`) the agents, record, write, the "
        f"checks. Ask {models}: skip a routine whose tier uses another model. When `packet` "
        "reports a `pending_answer`, record that file instead of asking again. If a usage limit "
        "stops you, stop at once: the next batch resumes from the workspace's state. End with "
        f"`rc64 ai routines settle {ws.root}{settle_args}` and a short report."
    )
