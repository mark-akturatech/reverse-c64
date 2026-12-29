---
name: re-overview
description: The first AI pass over an rc64 workspace, before any naming - identify the program from its own text and screens, seed TERMINOLOGY.md from its own words and sketch the whole program (main loop, phases, interrupts per phase, subsystems) as cited hypotheses, written as draft records (_program.overview in semantics.json, TERMINOLOGY.md, docs/OVERVIEW.md). Runs the program-overview subagent at the model and effort rc64 ai plan gives, checks the answer with free tools, retries at most once, records every attempt in the answer store and call log, and replays a stored answer with no model call. Use when a workspace has been analysed and has no overview yet, or its facts changed.
---

# /re-overview [workspace]

One task per program: kind `overview`, subject `program`, agent `program-overview`. Every
command below runs from the workspace directory (or takes it as its first argument). Nothing in
this skill writes `facts.json`.

## 1. Packet, cache and tier

```
rc64 ai overview packet --json
```

Prints the packet path (`.rc64/ai/overview/packet.txt`), the answer `key`, `answer` (`hit` or
`ask`), and the task's `tier`, `agent_model`, `effort`, `attempts_left`, `state` and the
pictures to `view`.

- `hit`: the answer store already has an answer for exactly this packet. Run
  `rc64 ai overview write` (no `--answer`; it logs a `cache` call) and go to step 5. No model call.
- `state` is `done` with `ask`: the facts changed since the last overview. Tell the user; a new
  overview is a new version (the ladder for `program` is finished, so record by hand only if
  the user asks).
- Under `RC64_AI_MODE=replay` a miss exits 11: stop, never call a model.
- `state` is `done`, `ask`, and the store lost the accepted answer for this key (`record` says
  the task is done): `rc64 ai overview reopen --why "<what happened>"` opens a new series
  (refused while the store holds the answer); then ask as below. Never edit the store or logs.
- A recorded answer weaker in identification than the one before, from before the sticky rule
  saw it: `rc64 ai overview sticky` appends a carried record keeping the earlier one.

## 2. Run the subagent

Start the `program-overview` agent (Agent tool, `subagent_type: program-overview`) with
`model` = the packet's `agent_model` and `effort` = its `effort` (the tier file decides them;
this skill asks for that effort explicitly). If the Agent tool does not know
`program-overview` (a session started before the file existed), start a `general-purpose`
agent with the same model and effort whose prompt says: you are the `program-overview` agent,
read the body of `.claude/agents/program-overview.md` first and follow it, read nothing else
outside the workspace.

The prompt gives only: the workspace path and how to run rc64 there, the packet path, the
`view` pictures, the answer path `.rc64/ai/overview/answer.json`, and on a retry the refusal
lines. Do not add what you know or guess about the program, and never name the workspace's
program to it.

## 3. Record the attempt

```
rc64 ai overview record --answer .rc64/ai/overview/answer.json --agent <agent id> [--run RUN]
```

Runs the free checks (schema, citations, identification rules, terms against the program's
text, the `TERMINOLOGY.md` round trip, the sketch), stores the answer under the packet key with
tier, model, effort and the subagent's tokens (outcome `accepted` or `refused`), moves the
escalation ladder and logs the call. If the agent wrote no usable file, record with
`--outcome error` (not counted as a failure). Use `--tokens JSON` instead of `--agent` when the
transcript is not readable.

## 4. At most one retry

Exit 1 prints the findings and the next attempt's tier. Run the subagent once more (step 2) at
that tier's model and effort, with the findings in its prompt, then record again. If it is
refused again, stop: report the findings; the ladder keeps the state for a later run.

## 5. Write and report

```
rc64 ai overview write --answer .rc64/ai/overview/answer.json   # after an accepted record
rc64 ai overview show
rc64 style check
rc64 ai cost
```

`write` re-checks and writes `_program.overview` (status `draft`, version and history),
`TERMINOLOGY.md` (seeded; a hand-written one is never replaced) and `docs/OVERVIEW.md`. Report
to the user: identification (status, title, evidence), the terms, the sketch's phases,
interrupt map and subsystems, the open questions, and the calls and tokens from `rc64 ai cost`.

## Rules

- Identification rests on the program's own text and screens; the model's memory alone is a
  guess; the workspace's name is never evidence (the packet leaves it out).
- Every claim cites fact ids; everything written here is `draft`. Later skills read
  `_program.overview` and `TERMINOLOGY.md`; only the architect changes terms.
- Free checks run before any second model call; at most two calls per run.
