---
name: re-integrate
description: The whole-program pass over an rc64 workspace after the routine, variable and data passes - first reconcile what the settle left (routines and variable or data groups whose callees or accessors changed meaning, through the triage: carried, one cheap question, or asked again), then one program-architect call on the whole program, which picks a few big code modules with reasons, names the main loop and the state machines' states, maps the interrupts per phase, keeps the vocabulary consistent (TERMINOLOGY.md terms, renames, banned synonyms) and settles the architect queue; then the overview refreshed through the triage with the program's KB layer. Free checks before any write, answers in the store with replay. Use after /re-data, or when the architect queue or the reconciliation set is not empty.
---

# /re-integrate [workspace]

One task per program: kind `architect`, agent `program-architect`, model and effort from
`rc64 ai architect packet` (Opus). Every command runs from the workspace (or takes it as an
argument). Nothing in this skill writes `facts.json`. Pick a run name (`RUN=integrate-<date>`)
and pass `--run $RUN` to every record and write.

## 0. The reconciliation set and the estimate

```
rc64 ai architect queue
rc64 ai reask --pass both
rc64 ai reask --pass data
```

`queue` lists the routines whose drafts were answered on another packet (a callee changed
meaning, the facts moved) or were re-queued, the variable and data groups likewise, and the
architect-queue items (second or blind namings that disagreed twice, settle cycles). `reask`
states what settling them costs with the triage (carries, cheap questions, re-asks). Say the
estimate before asking anything.

## 1. Reconcile, callees first

```
rc64 ai batch carry --run $RUN
```

writes every unit whose answer is stored or carried by the triage, in one process with no model,
until nothing is left to write, and names the units that need a question or a re-ask. Never write
carried units one by one by hand. Run it again after each group of re-asks: a new name carries
most of what it moved.

For each routine it names, in the order `queue` prints (callee-first), run `/re-routines`'s
steps 2 to 6 for that routine id: `rc64 ai routines packet r:XXXX --json` triages a moved
answer (`do: carry` comes with `hit`: write it; `do: ask`: one `change-judge` question,
recorded with `rc64 ai routines triage`; `do: reask`: ask the analyst at the tier it earned,
with its checks). Then the variable groups (`/re-variables` steps 2 to 4 per group) and the
data groups (`/re-data` steps 2 to 4 per group) the same way. Then `rc64 ai routines settle`:
anything a new meaning re-queued is settled the same way, until it reports the fixpoint.

## 2. The architect

```
rc64 ai architect packet --json
```

Prints `packet_parts`, `answer_file`, `key`, `answer` (`hit` or `ask`), `tier`,
`agent_model`, `effort`, `attempts_left`, `state`, `triage`.

- `hit`: `rc64 ai architect write --run $RUN` and go to step 4.
- Under `RC64_AI_MODE=replay` a miss exits 11: stop, never call a model.
- `triage` (an architecture was written before under another key): `do: carry` comes with
  `hit`; `do: ask` is one `change-judge` question with its `question_packet` and
  `answer_file`, recorded with `rc64 ai architect triage --answer <file> --agent <id> --run
  $RUN`, then `packet` again; `do: reask`: step 3.

## 3. Run the program-architect, record, write

Start the `program-architect` agent (Agent tool, `subagent_type: program-architect`) with
`model` = the packet's `agent_model` and `effort` = its `effort`. If the Agent tool does not
know it, start a `general-purpose` agent with the same model and effort whose prompt says: you
are the `program-architect` agent, read `.claude/agents/program-architect.md` first and follow
it. The prompt gives only the workspace path, the packet part paths, the answer path, the
absolute path of the house style naming file
(`<repository>/.claude/skills/rc64-house-style/naming.md`) and on a retry the refusal lines.

```
rc64 ai architect record --answer <answer_file> --agent <agent id> --run $RUN
```

Free checks: schema; 1 to 7 modules (1 or 2 for a dozen routines or fewer), every routine in
exactly one, each with reasons, none named `io`, `const`, `variables`, `resources`, `main`
or `program`; the main loop and interrupt handlers are routines; each state
machine a `state_machine` or `dispatch_table` id, states the values the facts list with
UPPER_SNAKE names; terms that parse; renames and settled names through `rc64 set`'s
validators and no banned synonym; items open in the architect queue; every claim cited. Exit 1
prints the findings: ask once more at the next tier with them, record again; refused twice:
report it. Then:

```
rc64 ai architect write --answer <answer_file> --run $RUN
```

Writes `_program.architecture` (modules with the KB layer per module, main loop, state
machines, interrupt map, terms, renames, settled items), each routine's `module`, the renames
(`name_history` keeps the old name; prose under it shows the new one), `TERMINOLOGY.md` and
`docs/ARCHITECTURE.md`. A rename re-asks nothing (revision rule 4): callers and accessors whose
packets show the new name carry. Write them all at once, right after the architect's write:

```
rc64 ai batch carry --run $RUN
```

It must name nothing left to ask, or only units whose meaning a rename really changed, and units
whose kept purpose now contradicts the new name (one question each; step 1).

## 4. The overview, refreshed

```
rc64 ai overview packet --json
```

The overview packet carries the program's KB layer per subsystem; a moved overview is triaged
like any other program-level answer (usually carried: the KB lines are context). Follow
`/re-overview` on `ask` or `reask`. Then `rc64 ai brief packet --json` likewise.

## 5. Refresh, build, verify

```
rc64 analyze
rc64 build
rc64 verify
rc64 lint
```

The byte gate must PASS.

`rc64 lint` reads the rendered source as a reader would and must print `0 findings`: a tool's name
left where an answer gave one, a number the KB names, a comment naming what does not exist, a field
named after one record, a chip access not named as its register, a name that says the opposite of its
purpose. Fix a finding at its answer
(re-ask the unit, or `rc64 ai routines feedback`), never in the source; its last line counts the
tool names left, which are the work still to ask. After any re-ask here, run `rc64 ai batch carry`
again and settle what it names: a program with a moved unit left is not integrated, and the next
session starts over on it. `rc64 ai architect queue` must list nothing at the end.

## 6. Report

`rc64 ai architect show`, `rc64 ai architect queue`, `rc64 ai cost`: the modules with their
reasons, the main loop and named states, the interrupt map, terms added and renames, the
routines and groups reconciled (carried, questioned, re-asked, names changed), items settled,
the calls and tokens.

## Rules

- Agents never start VICE and never write anything but their answer file.
- No caps: every routine, name and item is in the packet (in parts when large).
- Free checks run before any second call; at most two calls per task per run; Opus only.
