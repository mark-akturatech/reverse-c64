---
name: re-bugs
description: The bug hunt over an rc64 workspace after the whole-program pass and before the docs - static signals of seven kinds computed from the facts, each with a strength; one bug-analyst call per routine at or above the threshold (or named by hand), which answers every signal and earlier bug finding, adds bugs it sees itself and settles open questions; rc64 reproduces every bug on VICE, natural input first, then a forced state, else it stays suspected; one fix round for a refuted forced test. Free checks before any write, answers and runs in the store with replay. Use after /re-integrate and before /re-docs, or when a routine's bug packet moved.
---

# /re-bugs [workspace] [routines]

Kind `bugs`, agent `bug-analyst`, model and effort from `rc64 ai bugs packet` (Opus). Nothing here
writes `facts.json`. Pick a run name (`RUN=bugs-<date>`) and pass `--run $RUN` to every record,
write and test.

## 0. Signals and the estimate

```
rc64 ai bugs signals
rc64 ai bugs plan [--routines R,...]
```

`signals` lists every lead with its strength and, per kind, how many places were left out because
a fact is unknown. `plan` prints each routine at or above the threshold with its state
(`written`, `hit`, `ask`), tier and rough tokens, the calls and the VICE runs. Say the estimate
before asking anything. A routine named with `--routines` is read even when it has no signal.

## 1. Per routine, strongest first

```
rc64 ai bugs packet <R> --json
```

- `hit`: `rc64 ai bugs write <R> --run $RUN`, then step 3.
- Under `RC64_AI_MODE=replay` a miss exits 11: stop, never call a model.
- `triage`: `do: carry` comes with `hit`; `do: ask` is one `change-judge` question
  (`question_packet`, `answer_file`), recorded with
  `rc64 ai bugs triage <R> --answer <file> --agent <id> --run $RUN`, then `packet` again;
  `do: reask`: step 2.

## 2. Ask, record, write

Start `bug-analyst` (Agent tool) with `model` = `agent_model` and `effort` = `effort`; several
routines may run at once. If the Agent tool does not know it, start a `general-purpose` agent
with the same model and effort whose prompt says: you are the `bug-analyst` agent, read
`.claude/agents/bug-analyst.md` (in the repository) first and follow it. The prompt gives only
the workspace path, the packet part paths, the answer path, and on a retry the refusal.

```
rc64 ai bugs record <R> <answer_file> --agent <agent id> --run $RUN
rc64 ai bugs write <R> --run $RUN
```

`record` runs the free checks: every item answered once, cites resolve, a bug has a test that can
fail or the reason none can show it, `test` has no overrides and `forced` has some, no tool name
or banned term. Exit 1 prints the faults: ask once more with them. Refused twice: report it.

## 3. Reproduce

```
rc64 ai bugs test [<R> ...] -w <workspace> --run $RUN
```

rc64 runs the natural test, and the forced one when that does not confirm. Status: `confirmed`
(the program's own start and input), `confirmed_forced`, `suspected` (with the reason) or
`not_reproduced`. Stored runs replay with no VICE. Agents never start VICE.

A refuted forced test opens one fix round: `packet` says `ask` again; step 2, then this step.

## 4. Read the confirmed ones

For every confirmed bug read the test beside the bug's text: does the run show the wrong
behaviour, or only that the code ran? A test that does not show it goes back with that as the
refusal. Then `rc64 ai bugs show`, and `/re-docs`: the bugs page lists what was found.

## 5. Report

Signals per kind, routines asked, verdicts by kind, bugs by status, questions settled, calls and
tokens against the estimate (`rc64 ai cost --run $RUN`).

## Rules

- A signal is a lead, not a bug; nothing is called confirmed without a run that shows it.
- No caps: strength and the threshold decide what is asked.
- At most two calls per routine per run plus one fix round; Opus only.
