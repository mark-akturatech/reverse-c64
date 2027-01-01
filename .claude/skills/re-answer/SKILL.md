---
name: re-answer
description: Answers every open question of a finished rc64 workspace before its deep rewrite (only with `/rc64 <input> --deep`) - rc64 collects every question, ???, unknown and hedge from the records, pages and source, each once with all its places, and closes for free what a later record answers; one question-answerer session with the whole program in view answers the rest from the code, by running the program and looking (`rc64 ai look`), then from published sources; every question ends settled with a proof or as a best guess, nothing stays open, and the answers correct the source, the pages and the terms where the questions stood, as an overlay that keeps every earlier answer valid. Free checks and the byte gate before any write, answers in the store with replay. Use after /re-rewrite and before /re-deep, or when `rc64 ai deep packet` says `questions_open`.
---

# /re-answer [workspace]

One session per program: agent `question-answerer`, model and effort from `rc64 ai questions packet` (the
`deep` setting of `tiers.json`; `--tier` puts another in its place: pass it to every command). Nothing
here writes `facts.json`. Pick a run name (`RUN=answer-<date>`).

## 1. The packet and the estimate

```
rc64 ai questions packet <workspace> --json
```

- `not_ready`: the final rewrite comes first (`/re-rewrite`). Stop.
- `too_large`: the program does not fit the model's window. Report `why` and stop.
- `written`: every question has an end. `moved`: they had, and a later pass left new ones; they wait
  until the user asks (`--again`). Nothing to do.
- `hit`: the store answers all that is left, or nothing is: `rc64 ai questions write <workspace> --run
  $RUN`, then step 3.
- `ask`: say the estimate (questions `left`, and `now`: how many of them this session has room for; the rest
  are the next session's, `tokens_in`, `tokens_out`, `model`, `effort`), then step 2. Under
  `RC64_AI_MODE=replay` it exits 11: stop, never call a model.

## 2. One session

Start the `question-answerer` agent (Agent tool) with `model` = the packet's `agent_model` and `effort` =
its `effort`. If the Agent tool does not know it, start a `general-purpose` agent with the same model
whose prompt says: you are the `question-answerer` agent, read `.claude/agents/question-answerer.md` (in
the repository) first and follow it. The prompt gives the workspace path, the packet part paths, `left_file`,
`answer_dir`, the house style files (`naming.md`, `comments.md` and `terminology.md` of the
`rc64-house-style` skill), the run name, how to run rc64 here, and `--tier` when one was given. It checks and
records its answers itself. VICE runs only through `rc64 ai look`.

When it ends, log its tokens once, then look:

```
rc64 ai questions session <workspace> --agent <agent id> --run $RUN
rc64 ai questions status <workspace>
```

`session` exits 1 when a search held a word that may not go out or a denied page was opened: report it.
Questions left: what is recorded stands. In an unattended run end here, the run starts the next session
itself. Else `packet` again and a new session for the rest, as long as the last one recorded answers.

## 3. Build and check

```
rc64 analyze <workspace>
rc64 build <workspace>
rc64 docs <workspace>
rc64 verify <workspace>
rc64 style tools <workspace>
rc64 lint <workspace>
rc64 ai questions show <workspace> --out <workspace>/.rc64/ai/questions/ANSWERS.md
```

Read the answers against the code, the guesses first. Tell the user how many questions there were, how many
were settled by a record, the code, a look or a source, how many are best guesses, and which.

## Rules

- One session at a time, each with the whole program in view. The agent writes only its answer files.
- The deep rewrite does not start while a question has no end (`questions_open`).
- With the answers written, no later pass may leave a question open: its answer is refused.
- Written over a deep rewrite that was there before, the answers make `/re-deep` read again only what they
  changed.
