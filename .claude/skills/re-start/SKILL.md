---
name: re-start
description: Find where the real program starts in a packed or cracked release, before any analysis - rc64 records the path from power-on (decrunchers, crack intros, trainer questions, added pages, loaders), a free rule settles a clean or merely packed program with no model call, and otherwise one start-finder agent per screen gives the next input (cheats refused, so the program stays original) or names the hand-over where the program takes over; rc64 proves the choice on its own machine and makes the workspace from the machine at that moment, with the original file, the stages, the answers and any observed crack changes kept as provenance. Stored answers replay with no call. Use between `rc64 init` or `rc64 load` and `rc64 analyze`, when a program shows an intro, a trainer or a decruncher in front.
---

# /re-start [workspace]

One task per screen of the path, and one at the end about what the program does on its own: kind `start`, subject `program`, agent `start-finder`. It runs on
a workspace with an input and no names yet, before `rc64 analyze`. Every command takes the
workspace as an argument.

## 1. The free rule

```
rc64 start <workspace>
```

- Exit 0: the search is over with no model call. Report what it printed and stop.
- Exit 10: a judgement is needed; the reasons are printed. Go on.
- The user asked for the search whatever the rule says: `rc64 start <workspace> --ask`.

## 2. The question

```
rc64 ai start packet <workspace> --json
```

- `answer` is `done`: nothing is left to ask (stored answers were played on the way). Go to 4.
- `answer` is `ask`: start the `start-finder` agent (Agent tool, `subagent_type: start-finder`) with
  `model` = `agent_model` and `effort` = `effort`. If the Agent tool does not know it (a session
  older than the file), start a `general-purpose` agent with the same model and effort, and tell it
  to read `.claude/agents/start-finder.md` first and follow it.
- `state` is `given_up`, or the tier's model is not one the user allowed: stop and report.
- Exit 11: replay mode and no stored answer. Stop; never call a model.

The prompt gives only: the workspace, the command prefix for rc64, the packet file, the `view`
pictures (newest first), the answer file, and on a retry the refusal lines. Do not add what you
know or guess about the program.

## 3. Record and go on

```
rc64 ai start record <workspace> --answer <answer_file> --agent <agent id> [--run RUN]
```

An accepted `press` or `wait` is played, and the path runs on to the next screen: go back to 2. An
accepted `start` or `none`: go to 4. Exit 1 prints the findings: ask once more for the same packet
(step 2 gives the next tier), with the findings in the prompt. A second refusal ends the run;
report it. Record an agent that left no usable file with `--outcome error`.

## 4. Prove and write

```
rc64 ai start write <workspace> [--run RUN]
```

- Exit 0: the workspace starts at the program, or stays as it was with the reason (a fallback).
- Exit 13: the start is proven and one question is left: what the program does when nobody touches
  it. Go back to 2: the agent views the pictures of the saved machine run with no input (`view`
  lists them) and answers `idle`; record it and run this command again. An answer `in_play` means
  that a game is already being played, so the start goes back as wrong, like a failed proof.
- Exit 12: the saved machine did not show the path's screens. The next packet says what it saw. Go
  back to 2 once; a second failure falls back by itself.

Then look at the picture of the first screen after the start (`docs/start.md` lists the screens,
the pictures are in `.rc64/start/`), at the pictures of the run with no input (`idle-*.png`) and run `rc64 ai start show` and `rc64 ai cost`. Report: the
entry, the stages before it, the answers given, the proof, what the program does on its own, what was seen changed, and the calls and
tokens.

## Rules

- Never answer a screen yourself: an answer without a record cannot be replayed.
- By hand, without a model: `rc64 start <workspace> --press space --press n --at h4`, or `--at 4000`.
- A workspace with names is refused: another start would orphan them.
