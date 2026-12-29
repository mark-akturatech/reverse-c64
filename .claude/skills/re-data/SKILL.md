---
name: re-data
description: The data pass over an rc64 workspace after the variable pass - name and describe every data group (neighbouring tables, strings, sprites, charsets, screens and maps, music) with one fresh data-labeller per group from a deterministic packet (bytes as pictures or hex, decoded strings, access sites with index values, VIC facts, colour-register stores), settling kind, graphics mode, real colours, a screen's charset, animation frames, whether a string is shown, a table's element meaning and game variables, decoded data formats and cut content; previews redrawn from the settled view; then the cut-content list and the pokes on new game-variable tables tested on VICE through rc64. Free checks before any write, answers in the store with replay. Use after /re-variables when data objects still carry tool names.
---

# /re-data [workspace] [data:$XXXX ...]

One task per data group (kind `data`, agent `data-labeller`); model and effort come from each
packet (Opus). Every command runs from the workspace (or takes it as an argument). Nothing in
this skill writes `facts.json`. Given group ids, only those run and the cut and pokes steps are
skipped (a batch or a bench subset). Pick a run name (`RUN=data-<date>`) and pass `--run $RUN`
to every record and write.

## 0. The estimate

```
rc64 ai reask --pass data
```

States the calls and output tokens the groups left will cost (first asks, carries, questions,
re-asks). Say it before asking anything.

## 1. The queue

```
rc64 ai data queue
```

Lists every group (`data:$XXXX`, its objects, kinds and bytes), tier, task state and whether
its answer is written. Groups are independent: run up to about six at a time, in queue order.

## 2. Per group: packet, cache, tier

```
rc64 ai data packet data:XXXX --json
```

(Write the address without `$` if the shell would expand it; `data:$XXXX` in single quotes
works too.) Prints `packet` and `packet_parts`, `pending_answer`, `answer_file`, `key`, `answer`
(`hit` or `ask`), `tier`, `agent_model`, `effort`, `attempts_left`, `state`, `triage`.

- `pending_answer` set: an earlier session asked about this very packet; record that file
  (step 4) instead of asking again.
- `hit`: run `rc64 ai data write data:XXXX --run $RUN` (a `cache` call) and go on.
- Under `RC64_AI_MODE=replay` a miss exits 11: stop, never call a model.
- `state` not `open` (given up): skip it and report it.
- `triage` (the group was answered before under another key): `do: carry` comes with `hit`
  (write it); `do: ask` is one cheap question to the `change-judge` agent at the triage's model
  and effort with only its `question_packet` and `answer_file`, recorded with
  `rc64 ai data triage data:XXXX --answer <file> --agent <id> --run $RUN` (`no` carries: run
  `packet` again; `yes` re-asks: step 3); `do: reask`: step 3.

## 3. Run the data-labeller

Start the `data-labeller` agent (Agent tool, `subagent_type: data-labeller`) with `model` = the
packet's `agent_model` and `effort` = its `effort`. If the Agent tool does not know it, start a
`general-purpose` agent with the same model and effort whose prompt says: you are the
`data-labeller` agent, read `.claude/agents/data-labeller.md` first and follow it. The prompt
gives only the workspace path, the packet part paths, the answer path, the absolute paths of the
house style files (`<repository>/.claude/skills/rc64-house-style/naming.md` and `comments.md`,
the repository rc64 runs from), and on a retry the refusal lines. Add nothing you know or guess
about the program.

## 4. Record, at most one retry, write

```
rc64 ai data record data:XXXX --answer <answer_file> --agent <agent id> --run $RUN
```

Free checks: schema, every object once, labels, purposes and headers through `rc64 set`'s
validators, mode exactly on graphics kinds, a graphics kind that fits the bytes, each colour set
by a cited store (and its value when known), a screen's charset, frames inside the frame count,
elements within the size, formats with byte values, names for the values the packet wants named, cut items with cites, citations. Exit 1
prints the findings and the next tier: ask once more there with the findings, record again;
refused twice: report it and go on. No usable file: `--outcome error`. Then:

```
rc64 ai data write data:XXXX --answer <answer_file> --run $RUN
```

## 5. Cut content (only on a whole run)

```
rc64 ai data cut --run $RUN
```

Gathers code nothing reaches, text never shown and table entries never indexed, each with its
evidence, into `_program.cut_content` and `docs/CUT-CONTENT.md` (no model).

## 6. Game-variable tables: the pokes (only on a whole run)

When `rc64 ai data show` lists a game-variable table that `rc64 ai pokes show` does not cover
yet, run the pokes step of `/re-variables` (step 5 and 6 there): `rc64 ai pokes packet`, the
`cheat-finder` on `ask`, record, write, then `rc64 ai pokes test --run $RUN` (rc64 runs VICE on a
hidden display; never start VICE yourself).

## 7. Refresh, build, verify

```
rc64 analyze
rc64 build
rc64 verify
rc64 lint
```

`analyze` takes the new labels (and any poke test sessions) into the facts; `build` redraws the
previews from the settled view (`docs/ASSETS.md`); the byte gate must PASS.

`rc64 lint` reads the rendered source as a reader would and must print `0 findings`: a tool's name
left where an answer gave one, a number the KB names, a comment naming what does not exist, a field
named after one record, a chip access not named as its register. Fix a finding at its answer
(re-ask the unit, or `rc64 ai routines feedback`), never in the source; its last line counts the
tool names left, which are the work still to ask.

## 8. Report

`rc64 ai data queue`, `rc64 ai data show`, `rc64 ai pokes show`, `rc64 ai cost`: the groups
written, refused or given up, kinds and modes changed from the static guess, the game-variable
tables and pokes, cut content, formats decoded, the calls and tokens.

## Rules

- Agents never start VICE and never write anything but their answer file.
- No caps: every object, byte and site is in the packet (in parts when large).
- Names, kinds and colours are drafts; a colour comes from a store the program makes, never a
  guess; a poke test is the confirmation.
- Free checks run before any second call; at most two calls per task per run.
