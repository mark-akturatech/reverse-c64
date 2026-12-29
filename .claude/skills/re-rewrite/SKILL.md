---
name: re-rewrite
description: The final rewrite of an rc64 workspace after the whole-program pass and before the bug hunt, the docs and the sound export - one module-rewriter call per code module, one for the shared files (and one for the prose pages when the docs were written before it), from a deterministic packet (the whole program in short, every subject still to settle with its reasons and evidence, the part's source as its reader sees it); corrects names, purposes, headers, comments and data kinds, gives unrelated uses of a cell their own names, moves misplaced subjects, settles what earlier answers left open and removes every tool name and tool word. Free checks and the byte gate before any write, an overlay that keeps every earlier answer valid, answers in the store with replay. Use after /re-integrate and before /re-bugs and /re-docs, or when `rc64 ai rewrite status` shows a context moved.
---

# /re-rewrite [workspace]

One call per context, kind `rewrite`, agent `module-rewriter`, model and effort from
`rc64 ai rewrite packet` (Opus). Every command runs from the workspace (or takes it as its last
argument). Nothing here writes `facts.json`. Pick a run name (`RUN=rewrite-<date>`) and pass
`--run $RUN` to every record and write.

## 0. The estimate

```
rc64 ai rewrite queue
rc64 ai rewrite estimate
```

`queue` lists the contexts (each module, `shared`) with what is left to settle and why; `estimate`
each context's state (`written`, `hit`, `ask`), the calls and the tokens. Say the estimate before
asking anything.

## 1. Per context: the modules, then `shared`

```
rc64 ai rewrite packet <context> --json
```

- `hit`: step 3.
- Under `RC64_AI_MODE=replay` a miss exits 11: stop, never call a model.
- `triage` (answered before under another key): `do: carry` comes with `hit`; `do: ask` is one
  `change-judge` question with its `question_packet` and `answer_file`, recorded with
  `rc64 ai rewrite triage <context> --answer <file> --agent <id> --run $RUN`, then `packet` again;
  `do: reask`: step 2.

The packets do not depend on each other: contexts may be asked in parallel (at most a few at a
time). Write them one after another.

## 2. Run the module-rewriter, record

Start the `module-rewriter` agent (Agent tool) with `model` = the packet's `agent_model` and
`effort` = its `effort`. If the Agent tool does not know it, start a `general-purpose` agent with the
same model whose prompt says: you are the `module-rewriter` agent, read
`.claude/agents/module-rewriter.md` (in the repository) first and follow it. The prompt gives only
the workspace path, the packet part paths, the house style files (`naming.md`, `comments.md` of
the `rc64-house-style` skill), the answer path, and on a retry the refusal lines.

```
rc64 ai rewrite record <context> <answer_file> --agent <agent id> --run $RUN
```

Checks: schema; every subject in the context; every listed subject answered; the setter's own
validators; no tool-shaped name, tool word or second spelling; an earlier name or a settled `???`
only with a line of the code cited; a use whose value another routine hands over; for a table
joined from several objects (`tables`): its pieces lie in one piece, hold no code and belong to the
context, and every line that named one names the table; and the byte
gate: the source is rendered with the new names in a temporary directory and assembled. Exit 1
prints the findings: ask once more with them, record again; refused twice: report it. When reading
the written source shows an accepted answer wrong, ask again with what is wrong and record with
`--reopen "<what the reading found>"`.

## 3. Write

```
rc64 ai rewrite write <context> --run $RUN
```

One locked write: the fields, what stood before (an overlay: no earlier answer's packet moves), the
old names, `status: final`, the review items closed, kept tool names as open questions.

## 4. The pages, only when they are older

Bugs, docs and sound come after this pass and read the final names. Where the docs were written
before it, `queue` also lists `docs`: when every module and `shared` are written, steps 1 to 3 for
it. It corrects the pages' words and names; what the bug hunt and the docs answered stays valid.

## 5. Build, draw, check

```
rc64 analyze && rc64 build && rc64 docs && rc64 verify
rc64 style tools
rc64 lint
```

`docs` draws every page again with today's names. `style tools` must report no failure: each tool
name left has a kept question, or was never asked about (a program only partly asked).

## 6. Read it

Read every module and every page as the owner would: each header against its code, one name for one
thing, nothing about how it was made. A fault goes back to its context (at most one more round:
delete nothing, ask again with the fault as the refusal) or, when rc64's rendering made it, is
fixed in rc64.

## 7. Report

`rc64 ai rewrite status` and `rc64 ai cost --run $RUN`: contexts written, subjects changed, tool
names kept with their questions, names a second naming now differs from, headers whose prediction
is due again, calls and tokens against the estimate.

## Rules

- Free checks run before any second call; at most two calls per context per run; Opus only.
- Agents write only their answer file. No caps on what a packet holds.
