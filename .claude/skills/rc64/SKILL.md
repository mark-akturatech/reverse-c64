---
name: rc64
description: The whole run, one command - take a C64 program (.prg, disk or tape image, snapshot, cartridge, tune, or a .zip holding one) from load through static analysis and every AI pass (overview, research, routines, branch labels, variables and pokes, data and cut content, the architect, and every later stage a plan has added) to the byte gate and lint, unattended and resumable across usage windows. Prints the plan and each stage's estimate, starts `rc64 pipeline run --detach`, and reports progress. Typed again on the workspace, it resumes where the run stopped without asking anything twice. Use when the user types /rc64 <input> or asks to reverse a whole program end to end.
---

# /rc64 <input | workspace> [--entry ADDR] [--workspace DIR] [--member NAME] [--deep]

One command, no questions: the run is unattended. Every step below runs from the repository
root through `uv run rc64 ...`. Nothing here edits settings, facts or sources by hand.

## 1. The plan

```
uv run rc64 pipeline plan <input | workspace> [--entry ADDR] [-w DIR]
```

Prints the stages found, in order (each found from its `stage.json`, ordered by what it needs
and makes), the stages that are missing because they are not built yet, and each stage's
estimate: model calls, output tokens, sessions. Stages that come after the static analysis are
estimated once it has run, and each stage prints its own estimate again before it starts. Tell
the user the order, the missing stages and the estimate in a few lines. Do not ask whether to go
on.

A program started with `SYS` to its load address and no BASIC stub needs `--entry`. A disk or
tape image takes `--boot NAME` for any file other than the first. Both go to `rc64 init`.

`--deep` adds two sessions at the top setting over the whole finished program: the first answers every
open question (from the code, by running the program and looking, from sources; a best guess where
nothing decides), the second rewrites the program from the answers. Nothing stays open in the result.
Nothing more has to be typed. Pass it to `plan` and `run` only when the user typed it; without it both stages are `off`. A
resumed run keeps it. `--restore FILE` goes along when the user has the original of texts that
were changed in this copy (`rc64 restore`). `--deep-tier TIER` goes along when the user names a model.

A zip stands for one of its members. `plan` lists every program found in it with the one taken
marked (a fixed rule: PRG, cartridge, disk, tape, snapshot, tune, dump; then the shallowest
folder, the longest PRG, the first name). Tell the user which one was taken, and pass on any "NOT
READ" line about the other sides of a disk set. `--member NAME` takes another.

## 2. Start it

```
uv run rc64 pipeline run <input | workspace> [--entry ADDR] [-w DIR] [--deep] --detach
```

This starts the run as its own process, which outlives this session, including this session's
own usage limit. It prints the process id and the log, `<ws>/.rc64/run/run.log`. The default
workspace is `work/<input name>/`; the finished decompile will be `output/<name>/`. A workspace made from another input is refused; give
`-w`. If a run already holds the workspace's lock, say so and only report its status.

The run, per stage:

- skips a stage that is done, a missing stage, and a stage whose needed products a failed stage
  did not make;
- prints and records the estimate;
- runs it. That is `rc64` steps (load, static, finish), an `rc64 ai batch` pass over
  `claude -p` sessions of the skill (routines, labels, variables, data, integrate, bugs, docs), or one
  `claude -p` session of a skill (overview, research, pokes, cut, sound);
- at a usage limit, waits for the reset and goes on. Stored answers replay with no call;
- runs each unit of a batch that made no progress on its own, and leaves out a unit that still
  makes none (`unit_failed`). The pass goes on;
- before the last stage, tries every failed stage and left-out unit once more; with `--deep`, at
  once, and stops there when it fails again (there would be no release), so say what failed;
- is started again by its supervisor when its process died (three times at most), never after
  `rc64 pipeline stop <workspace>`;
- ends with what is still missing, or "nothing is missing";
- takes turns with every other run on the machine for `profile`, `analyze` and `trace`, since one
  large program can take 10 GB ("waiting for its turn" means queued, not hung).

## 3. Report

```
uv run rc64 pipeline status <workspace>
```

Report each stage's state (done, running, pending, off, failed, skipped, missing), the units done,
left and failed, and the calls and tokens so far (the log's stage lines; `uv run rc64 ai cost
<workspace>`). Typed again later, `/rc64 <workspace>` checks `status`. A run that stopped (it
was stopped, or ended with `--no-wait` at a limit) is started again with step 2, and it resumes
where it stopped. `--retry-failed` puts the units it left out back. `--from STAGE` runs a stage
and everything after it again.

When the run ends, the last stages have made the clean source (`rc64 clean`) and the release
(`rc64 publish`). Read `output/<name>/` as its reader would (`README.md`, `src/`, `docs/`; what it
holds is in `docs/RELEASE-LAYOUT.md`) and tell the user that path, not the workspace's. When
publish refused, there is no `output/<name>/`: report its list, the failed units and the missing
stages.

## Rules

- No questions and no human gate inside the run. A full run of a large
  program uses a lot of the user's allowance: start one only when asked.
- Never edit `.claude/settings.json` or any settings. A hook setup is passed with `--settings
  FILE` only when the user gives one.
- Answer stores, `tasks.jsonl`, `calls.jsonl` and `.rc64/run/events.jsonl` are append-only.
- VICE runs only through rc64's hidden display. Web searches send only the program's own title,
  author and the research brief's generic words.
- A new pass adds a `stage.json` beside its skill (`name`, `row`, `title`,
  `needs`, `after`, `makes`, `run`). The run finds it and replaces the planned placeholder of
  the same name. `uv run rc64 pipeline stages` lists what is found and what is refused.
