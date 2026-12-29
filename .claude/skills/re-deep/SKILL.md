---
name: re-deep
description: The optional deep rewrite of a finished rc64 workspace (`/rc64 <input> --deep`; off by default) - after /re-rewrite and before the bug hunt, the docs and the sound, one deep-rewriter session reads the whole program at once (every file's source, findings, answered questions, research, terms, confirmed names) and then refines it file by file with edits; each file's answer passes the free checks, the house style and the byte gate before it is written, nothing confirmed is lost without a cited line, and a change list is kept for the owner. A program that does not fit the model's window is refused, never cut. Answers in the store with replay. Use only when the user asks for the deep rewrite, or in a run started with --deep.
---

# /re-deep [workspace]

One session per program: agent `deep-rewriter`, model and effort from `rc64 ai deep packet` (the
`deep` setting of `tiers.json`; `--tier TIER` or `--tier MODEL:EFFORT` puts another in its place:
pass it to every command). It costs a whole program's reading at the top setting: run it only when
it was asked for. Nothing here writes `facts.json`. Pick a run name (`RUN=deep-<date>`).

## 1. The packet and the estimate

```
rc64 ai deep packet <workspace> --json
```

- `not_ready`: the final rewrite comes first (`/re-rewrite`). Stop.
- `questions_open`: questions about the program have no answer yet: `/re-answer` comes first. Stop, or run
  it first when the user asked for the deep rewrite.
- `too_large`: the program does not fit the model's window. Report `why` and stop. Never split the
  packet or leave parts of it out.
- `written`: nothing to do. `moved`: written for an earlier state of the program, and it stands;
  only when the user asks for it again, `--again`.
- `hit`: every file is in the store: `rc64 ai deep write -w <workspace> --run $RUN`, then step 3.
- `ask`: say the estimate (`tokens_in` read once, `tokens_out` written, one session at `model` and
  `effort`), then step 2. Under `RC64_AI_MODE=replay` it exits 11: stop, never call a model.

## 2. One session

Start the `deep-rewriter` agent (Agent tool) with `model` = the packet's `agent_model` and `effort`
= its `effort`. If the Agent tool does not know it, start a `general-purpose` agent with the same
model whose prompt says: you are the `deep-rewriter` agent, read `.claude/agents/deep-rewriter.md`
(in the repository) first and follow it. The prompt gives the workspace path, the packet part
paths, the files left with their answer paths (`answer_files`), the house style files (`naming.md`,
`comments.md` and `terminology.md` of the `rc64-house-style` skill), the run name, how to run rc64
here, and `--tier` when one was given. It checks and records each file itself.

When it ends, log its tokens once, then look:

```
rc64 ai deep session <workspace> --agent <agent id> --run $RUN
rc64 ai deep status <workspace>
```

Files left (the session was cut off): what is recorded stands. Once more at most, `packet` again
and a new session for the files left.

## 3. Build and check

```
rc64 analyze <workspace>
rc64 build <workspace>
rc64 docs <workspace>
rc64 verify <workspace>
rc64 style tools <workspace>
rc64 lint <workspace>
```

## 4. The change list

```
rc64 ai deep changes <workspace> --out <changes_file of the packet>
```

Names, tables, moves, what was taken away and what was rewritten, each with what stood before and
why. Read it against the code: an edit that made something worse is taken back by hand (`rc64
set`), and is reported. Tell the user the counts, the most important corrections and the file.

## Rules

- One session per program per run; off unless asked for. When the answers to the open questions were
  written over a deep rewrite that was there before, `packet` asks a second, small session for the files
  they changed only.
- The agent writes only its answer files. The free checks run before every write.
- Pages, bugs and sounds written before it keep their answers; run their passes after it for
  pages in its words.
