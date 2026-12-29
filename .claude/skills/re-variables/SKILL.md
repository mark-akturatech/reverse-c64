---
name: re-variables
description: The variable and pokes pass over an rc64 workspace after the routine pass - name every variable cell by group (partners and cells used by the same routines together), one fresh variable-namer per group with a deterministic packet (profile, numbered lifetime webs, readers and writers with their drafts, every access site), a name per web for uses that never share a value, the uses of a truly shared cell as its header, game variables (lives, score, level, energy, time, player) into the findings log; then the cheat-finder derives set, patch and interesting pokes from the code (and accounts for every web poke of `/re-research`), and rc64 tests each on VICE with a picture as observed records. Free checks before any write, answers in the store with replay (VICE runs too). Use after /re-routines when cells still carry tool names.
---

# /re-variables [workspace] [cell:$XXXX ...]

Two kinds of task: one per variable group (kind `cell`, agent `variable-namer`), then one per
program (kind `pokes`, agent `cheat-finder`). Model and effort come from each packet. Every
command runs from the workspace (or takes it as an argument). Nothing in this skill writes
`facts.json`; poke tests are probe sessions that `rc64 analyze` turns into observed records.
Given group ids, only those run and the pokes step is skipped (a batch or a bench subset).
Pick a run name (`RUN=variables-<date>`) and pass `--run $RUN` to every record and write.

## 1. The queue

```
rc64 ai variables queue
```

Lists every group (`cell:$XXXX`, its cells), tier, task state and whether its answer is
written. Groups are independent: run up to about six at a time, in queue order. It first writes
the KB's name for every KB system cell the program uses as such (they are in no group and never
go to a namer).

## 2. Per group: packet, cache, tier

```
rc64 ai variables packet cell:$XXXX --json
```

Prints `packet` and `packet_parts`, `pending_answer`, `answer_file`, `key`, `answer` (`hit` or
`ask`), `tier`, `agent_model`, `effort`, `attempts_left`, `state`.

- `pending_answer` set: an earlier session asked about this very packet; record that file
  (step 4) instead of asking again.
- `hit`: run `rc64 ai variables write cell:$XXXX --run $RUN` (a `cache` call) and go on.
- Under `RC64_AI_MODE=replay` a miss exits 11: stop, never call a model.
- `state` not `open` (given up): skip it and report it.
- `triage` (the group was answered before under another key): `do: carry` comes with `hit`
  (the earlier answer stored again as `carried`: write it); `do: ask` is one cheap question to
  the `change-judge` agent at the triage's model and effort with only its `question_packet` and
  `answer_file`, recorded with `rc64 ai variables triage cell:$XXXX --answer <file> --agent <id>
  --run $RUN` (`no` carries: run `packet` again; `yes` re-asks: step 3); `do: reask`: step 3.

## 3. Run the variable-namer

Start the `variable-namer` agent (Agent tool, `subagent_type: variable-namer`) with `model` =
the packet's `agent_model` and `effort` = its `effort`. If the Agent tool does not know it, start
a `general-purpose` agent with the same model and effort whose prompt says: you are the
`variable-namer` agent, read `.claude/agents/variable-namer.md` first and follow it. The prompt
gives only the workspace path, the packet part paths, the answer path, the absolute path of the
house style file (`<repository>/.claude/skills/rc64-house-style/naming.md`, the repository rc64
runs from, not the workspace), and on a retry the refusal lines. Add nothing you know or guess about the program.

## 4. Record, at most one retry, write

```
rc64 ai variables record cell:$XXXX --answer <answer_file> --agent <agent id> --run $RUN
```

`<agent id>` is the id the Agent tool returned for that run (its transcript gives the tokens),
not the agent type.

Free checks: schema, every cell once, every label through the naming validator (house style,
prefixes against `cell_profile`, duplicates), web names only for a cell with more than one web
and one per web, `temp__` only on a local web, shared uses only on a shared cell, citations.
Exit 1 prints the findings and the next tier: ask once more there with the findings, record
again; refused twice: report it and go on. No usable file: `--outcome error`. Then:

```
rc64 ai variables write cell:$XXXX --answer <answer_file> --run $RUN
```

## 5. The pokes (only on a whole run, not a group subset)

```
rc64 ai pokes packet --json
```

`skip` (exit 3: no game variable and no web poke): run `rc64 ai pokes write` (records `none`)
and stop. `hit`: `rc64 ai pokes write --run $RUN`, then step 6. `ask`: start the
`cheat-finder` agent at the packet's `agent_model` and `effort` with the packet parts and the
answer path `.rc64/ai/pokes/answer.json`; then

```
rc64 ai pokes record --answer .rc64/ai/pokes/answer.json --agent <agent id> --run $RUN
rc64 ai pokes write --answer .rc64/ai/pokes/answer.json --run $RUN
```

Checks: addresses in the program, a patch is whole instructions turned into `$EA`, a set
changes an init immediate or the variable, every game variable has a set and a patch poke (or a
`not_poked` reason), every web poke is tested or explained, each test runnable. At most one
retry, as in step 4.

## 6. Test on VICE, then refresh the facts once

```
rc64 ai pokes test --run $RUN
rc64 analyze
rc64 build
rc64 verify
rc64 lint
```

`rc64 lint` reads the rendered source as a reader would and must print `0 findings`: a tool's name
left where an answer gave one, a number the KB names, a comment naming what does not exist, a field
named after one record, a chip access not named as its register. Fix a finding at its answer
(re-ask the unit, or `rc64 ai routines feedback`), never in the source; its last line counts the
tool names left, which are the work still to ask.

`test` runs a baseline and a poked probe session per poke on VICE (rc64 starts VICE on a hidden
display; never start VICE yourself), or rebuilds them from the store; it prints each verdict
(`confirmed`, `refuted`, `unconfirmed` with the reason) and saves pictures to `docs/pokes/`.
Run `rc64 analyze` once after it (the observed `probe_result` records), then build and verify:
the byte gate must PASS.

## 7. Report

`rc64 ai variables show --game`, `rc64 ai pokes show`, `rc64 ai cost`: the groups written,
refused or given up, the game variables, each poke with its verdict and BASIC text, the calls and
tokens.

## Rules

- Agents never start VICE and never write anything but their answer file.
- No caps: every cell, site and candidate is in the packet.
- Names are drafts; a poke test is the confirmation, and a poke not exercised by the test input
  stays `unconfirmed` with that reason, never guessed.
- Free checks run before any second call; at most two calls per task per run.
