---
name: re-routines
description: The routine pass over an rc64 workspace after the overview - name and comment every routine callee-first by SCC, one fresh routine-analyst per routine with a deterministic packet (listing, context, computed ABI, callees' drafts, overview, TERMINOLOGY.md, research leads, pictures), the claim-verifier on harder routines, free checks before any write, draft versions with evidence and history in semantics.json, open questions and findings logged, answers in the store with replay. Use after /re-overview (and /re-research) when routines still carry tool names, or to re-run re-queued ones.
---

# /re-routines [workspace] [r:$XXXX ...]

One task per routine: kind `routine`, agent `routine-analyst`, model and effort from
`rc64 ai plan`. Every command runs from the workspace directory (or takes it as an argument).
Nothing in this skill writes `facts.json`; fact changes are filed through `rc64 propose` by
`write` and applied by `rc64 analyze` at the end. Given routine ids, only those run (a bench
subset): callees outside the subset keep their tool names.

## 0. Before: the program brief

`rc64 ai overview show` must show an overview (else run `/re-overview` first; research is
optional). Pick a run name (`RUN=routines-<date>`) and pass `--run $RUN` to every record and
write.

```
rc64 ai brief packet --json
```

Prints the brief's packet (the draft overview, the research items, `TERMINOLOGY.md` and the
program digest), `key`, `answer` (`hit`/`ask`), `tier`, `agent_model`, `effort`. On `hit` run
`rc64 ai brief write --run $RUN`. On `ask` start the `program-brief` agent (fallback through
`general-purpose` and `.claude/agents/program-brief.md`, as below) with the packet and answer
paths, then `rc64 ai brief record --answer <answer_file> --agent <id> --run $RUN` (free checks:
citations, leads marked, vocabulary from `TERMINOLOGY.md`, no banned word; no size limit), at
most one retry, and `rc64 ai brief write --answer <answer_file> --run $RUN`. Every routine
packet then carries the brief. The routine answer key leaves the brief out and each routine
record keeps the brief version it saw (`ai.brief`), so a later brief revision (after `/re-integrate`)
re-asks no routine by itself; only routines re-queued for another reason see the new one.

## 1. The queue

```
rc64 ai routines queue [--only "r:$XXXX r:$YYYY"]
```

Lists every routine callee-first with its wave, SCC, state (`done`, `ready`, `waiting`,
`requeued by ...`), tier and model. Work wave by wave: run the `ready` routines, then ask the
queue again. Routines of different SCCs that are ready together may run in parallel (at most
about six agents at a time); members of one SCC run one after another in queue order.

## 2. Per routine: packet, cache, tier

```
rc64 ai routines packet r:$XXXX --json
```

Prints the packet path, `packet_parts` (a large packet is written as `packet.txt`,
`packet.2.txt`, ...; give the agent every part), `pending_answer`, `answer_file`,
`verdict_file`, `key`, `answer` (`hit` or `ask`), `tier`, `agent_model`, `effort`,
`attempts_left`, `state`, `verify` and the pictures to `view`.

- `pending_answer` set: an earlier session asked the analyst about this very packet and stopped
  before recording; record that file (step 5) instead of asking again.

- `hit`: run `rc64 ai routines write r:$XXXX --run $RUN` (from the store; a `cache` call) and
  go on. No model call. `stored` says what the store holds for the packet: `ask` with `stored`
  `refused by today's checks` means a rule was added since that answer; ask again with the
  findings `rc64 ai routines check --answer` gives, and `record` opens a new series for it.
- Under `RC64_AI_MODE=replay` a miss exits 11: stop, never call a model.

## 2b. Library leads

When a routine library is in use (`rc64 ai library use <file>` pins one to the workspace;
`RC64_LIBRARY` or `~/.local/share/rc64/routine-library.json` otherwise; `off` turns it off), a
routine whose shape matches a routine named in another finished program gets a
`## routine library` section in its packet: per lead its id, grade (`exact`, `shape`, `near`),
the name and header written there and what checked it. It is a lead, never an answer: the
analyst checks it against the facts and cites `lib:<id>` beside fact ids
(`library_only_cite` refuses one alone); every other check applies; the second naming's sealed
packet leaves the leads out. The key lists the leads, so a library that grows re-asks only the
routines whose leads change, through the triage (a new lead is one cheap question). When the
whole program is finished (after `/re-integrate`), `rc64 ai library add` puts its standing
routines in the library and records its votes on the leads it was offered.

## 2a. A moved answer: the triage

When the store holds an earlier answer for the routine under another key (a tool change, a
callee's new draft, a reworded overview), `packet` triages it against the packet it was asked on
and prints `triage` (decision, `do`, reasons):

- `do: carry` (with `answer: hit`, `stored: accepted (carried)`): the earlier answer was stored
  again under the new key as `carried`, with the diff and the reasons. Write it as any hit
  (`write`); no model call. Its checks are carried the same way when `second`, `blind` and
  `predict` print `hit`.
- `do: ask`: one cheap question. Start the `change-judge` agent (fallback through
  `general-purpose` and `.claude/agents/change-judge.md`) at the triage's `agent_model` and
  `effort` with only the `question_packet` paths and the `answer_file`, then
  `rc64 ai routines triage r:$XXXX --answer <answer_file> --agent <id> --run $RUN`. Its `no`
  carries the answer (run `packet` again: `hit`); its `yes` re-asks: go on with step 3.
- `do: reask`: the routine's own facts, a callee's meaning or a caller's finding changed: step 3.

Never present a carried answer as freshly asked; the settle and the later passes re-queue it on
new evidence like any draft. `rc64 ai reask` prints a round's estimated calls and tokens, with
the share the triage saves, before it runs (`rc64 ai batch run` states it first).

## 3. The analyst

Start the `routine-analyst` agent (Agent tool, `subagent_type: routine-analyst`) with `model` =
`agent_model` and `effort` = `effort` (the tier file decides them; this skill asks for that
effort explicitly). If the Agent tool does not know `routine-analyst` (a session started before
the file existed), start a `general-purpose` agent with the same model and effort whose prompt
says: you are the `routine-analyst` agent, read the body of `.claude/agents/routine-analyst.md`
in <repo> first and follow it, read nothing else outside the workspace but the house-style
files it names.

The prompt gives only: the repository and workspace paths and how to run rc64 there
(`uv run --project <repo> rc64 ...` from the workspace), the packet path, the `view` pictures,
the answer path, and on a retry the findings. Never add what you know or guess about the
program, never name the workspace's program, and keep one routine per agent (a fresh, short
context each time).

## 3a. Name twice (in parallel with the analyst)

```
rc64 ai routines second r:$XXXX --json
```

prints the second naming's key, `hit`/`ask`, the tier (the task's: an equal of the analyst) and
its own sealed copy of the packet and `answer_file`, in a directory outside the workspace. On
`ask` start a `routine-namer` agent (fallback through `general-purpose` and
`.claude/agents/routine-namer.md`) at that model and effort, at the same time as the analyst,
with only the sealed packet path (every part), the answer path and the repository path (for
`rc64 kb`); never the workspace path, never the analyst's answer. A `pending_answer` is recorded
instead of asked. It is recorded after the analyst's answer (step 5).

## 4. The claim-verifier

When the packet says `verify: yes` (tier medium and above) or the answer holds proposals, and
`rc64 ai routines check --answer <answer_file>` passes, start the `claim-verifier` agent the
same way (same model and effort; fallback through `general-purpose` and
`.claude/agents/claim-verifier.md`) with the packet, answer and verdict paths.

## 5. Record

```
rc64 ai routines record r:$XXXX --answer <answer_file> --agent <analyst id> \
    [--verdict <verdict_file> --verifier-agent <verifier id>] --run $RUN
```

Runs the free checks (schema, citations, every `rc64 set` validator in one pass, the header
against the computed ABI, terminology, claim checks, the comment-against-KB check on the
`rc64 kb digest` lines and its computed technique matches (`technique_unsupported`: a technique
stated as fact while its match is not strong), proposals, denied URLs), reads a verdict
(`disagree` with cited conflicts is a ladder failure), stores the answer (and verdict) under the
packet key with tier, model, effort and tokens, moves the ladder and logs the calls. No usable
answer file: `--outcome error` (not counted). Use `--tokens JSON` when a transcript is missing.

## 5a. Compare the namings

After an accepted record:

```
rc64 ai routines second r:$XXXX --answer <namer answer> --agent <namer id> --run $RUN
```

grades the two namings (`same`, `close`, `differ`, from their words). `same` and `close` go on.
`differ` (exit 1) reopens the task one step up the ladder from the tier the answer was accepted
at: ask the analyst and the namer again at the tier it prints (verify again if due), record, and
compare again. A second `differ` for the routine goes to the architect queue
(`.rc64/ai/architect.jsonl`) and the draft stands. On a `hit`, `--record` grades the stored
second naming instead (no call).

## 6. At most one retry

Exit 1 prints the findings (or the verifier's conflicts) and the next attempt's tier. Run the
analyst once more at that tier's model and effort with the findings in its prompt (rebuild the
packet first: `rc64 ai routines packet r:$XXXX --json`), verify again if due, record again. Still
refused: leave the routine (the ladder keeps its state; at the top tier it goes to
`.rc64/ai/unknowns.jsonl`) and go on; callers then run with its tool name.

## 6a. Partial acceptance and review items

After a routine is left refused, run `rc64 ai routines review r:$XXXX`. When the verifier or the
checks disputed only comments, blocks or header items, its label and purpose are written as a
partial draft, the disputed claims kept as `REJECTED` review items (rendered `Review:` in the
header, or `// REJECTED:` lines above their instruction) - but only when (1) nothing disputes the
label or purpose, (2) a second naming of the same packet grades `same` or `close` (when `review`
prints `ask: rc64 ai routines second r:$XXXX --at-tier T`, run that `routine-namer` once on its
sealed packet, record it with the same `--at-tier`, then `review` again), and (3) the attempt
stays a failure on the ladder (the routine stays queued; a later accepted answer supersedes the
partial one). Otherwise the tool name stays and the names tried are `CANDIDATES` items. Open
items are listed in `docs/REVIEW.md`; a re-ask's packet shows its routine's items.

## 7. Write

```
rc64 ai routines write r:$XXXX --answer <answer_file> [--verdict <verdict_file>] --run $RUN
```

after an accepted record. Writes the draft version (label, purpose, header, comments, block
comments, code labels, names for unnamed cells, evidence, open questions, `ai` block with
history), logs open questions to `.rc64/ai/unknowns.jsonl` and findings to
`.rc64/ai/findings.jsonl`, files proposals and prints callers re-queued by a change of meaning.
`flip_back` refuses a name taken back from the history without new evidence.

A caller's `callee_draft` finding (its evidence shows a callee's draft is wrong) re-queues that
callee: the queue shows it `requeued by` the caller and its next packet carries the finding.
When the finding came only in an agent's report, file it with
`rc64 ai routines feedback r:$CALLEE --from r:$CALLER --text "..." --cites "ins:$XXXX ..."`.

## 7a. The blind checks (after the write)

Two measures of whether the names and comments say what the code does, each a fresh agent at
the tier `checks` in the tier file gives (trivial):

```
rc64 ai routines blind r:$XXXX --json      # the code with every name taken out
rc64 ai routines predict r:$XXXX --json    # the names and comments only
```

Both packets are sealed (a directory outside the workspace; the agent gets only the packet,
the answer path and, for the namer, the repository path for `rc64 kb`). On `ask` start a
`routine-namer` on the blind packet and a `behaviour-predictor` on the predict packet (both may
run in parallel, and beside other routines' checks), then record each with
`--answer <file> --agent <id> --run $RUN` (on `hit`: `--record`). The blind naming is graded
against the draft's name, the prediction against the facts (chips and areas read and written,
ROM calls, loops, returning). A `differ` goes to the architect queue; it never moves the ladder.
`rc64 ai routines checks` lists the results.

## 7b. Branch targets an earlier answer left

Every branch target inside a routine gets a name: `record` refuses an answer that leaves one
(`code_label_missing`). Answers recorded before that rule are not asked again for it; they get one
small question each:

```
rc64 ai routines labels --list             # the answered routines with targets left
rc64 ai routines labels r:$XXXX --json     # the sealed question
```

On `ask` start a `routine-namer` agent on it (the printed model and effort, the packet, the answer
path and the repository path only), then
`rc64 ai routines labels r:$XXXX --answer <answer_file> --agent <id> --run $RUN`, which checks,
stores and writes the names. On `hit`: `--write`. Unattended: `rc64 ai batch run <workspace>
--pass labels`.

## 8. After the last wave

```
rc64 analyze        # after any write: lint reads the facts, and they hold the names
rc64 ai routines review       # review items and partial answers, docs/REVIEW.md
rc64 build && rc64 verify
rc64 lint
rc64 style check
rc64 ai routines show
rc64 ai routines checks
rc64 ai cost --run $RUN
```

`rc64 lint` reads the rendered source as a reader would and must print `0 findings`: a tool's name
left where an answer gave one, a number the KB names, a comment naming what does not exist, a field
named after one record, a chip access not named as its register. Fix a finding at its answer
(re-ask the unit, or `rc64 ai routines feedback`), never in the source; its last line counts the
tool names left, which are the work still to ask.

The gate must pass. Report: routines done, refused and given up, escalations, verifier
disagreements, naming agreement (same/close/differ), blind check results, the architect queue,
proposals and their outcomes, house-style findings, and calls and tokens.

## 9. The settle and unattended batches

A change of meaning re-queues the callers (rule 4), a `callee_draft` finding the callee, and
`rc64 ai routines requeue r:$XXXX --why "..."` any routine by hand (the reason shows in its next
packet). `rc64 ai routines settle [--only IDS] [--allow-models KEYS]` lists what is left: run
it until it says `fixpoint` (nothing left to ask; no round count). A re-queued routine whose new
answer takes back an earlier label or meaning without new evidence is refused at `write`
(`flip_back`, `meaning_back`): a cycle, sent to the architect, its re-queue resolved; go on.
Routines waiting at a model not allowed (`--allow-models opus-5.5` keeps Fable out) or given up
are not left; their callers run with their tool names.

Unattended: `rc64 ai batch run <workspace> [--only IDS] [--allow-models KEYS] [--wait]` runs
`claude -p` sessions of this skill over the next routines in queue order until the settle's
fixpoint. In such a session nobody answers questions: follow the skill, record pending answers,
and if a usage limit stops you, stop; the next batch resumes from the workspace's state (the
store, the ladder, the versions). `rc64 ai batch status` lists the batches and what is left.

## Rules

- Callees first; one routine per agent; the packet is all the agent gets.
- Everything written is `draft`; only the final or deep rewrite or a confirmation makes a record `final`.
- Free checks before any second call; at most two analyst calls per routine per run.
