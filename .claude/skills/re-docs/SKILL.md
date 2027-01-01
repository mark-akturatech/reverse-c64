---
name: re-docs
description: The docs pass over an rc64 workspace after the whole-program pass - one doc-writer call per prose doc (WORKINGS.md, INTERESTING.md, BUGS.md, then docs/README.md last) from a deterministic packet of the findings log, the overview, architecture, research, terminology and every named routine, variable and data object; every claim cited, every behaviour claim and bug with a VICE test that rc64 runs (claims test), labels Observed, Code or Conclusion computed by rc64, one fix round for refuted tests; then CHEATS.md, PATTERNS.md and SOURCE_GUIDE.md with no model. Free checks before any write, answers in the store with replay. Use after /re-integrate, or when a doc's packet moved.
---

# /re-docs [workspace]

Four tasks per program, kind `docs`, agent `doc-writer`, model and effort from
`rc64 ai docs packet` (Opus). Every command runs from the workspace (or takes it as an
argument). Nothing here writes `facts.json`. Pick a run name (`RUN=docs-<date>`) and pass
`--run $RUN` to every record, write and test.

## 0. The estimate

```
rc64 ai docs plan
```

Prints each doc's state (`written`, `hit`, `ask`) with its tier and rough tokens, and the total.
Say the estimate before asking anything. The readme is always last: it sums up the other docs'
written claims after their tests.

Run `/re-bugs` first: its bugs, with their status and tests, are what BUGS.md lists.

## 1. Per doc, in order: workings, interesting, bugs

```
rc64 ai docs packet <doc> --json
```

Prints `packet_parts`, `answer_file`, `key`, `answer` (`hit` or `ask`), `tier`, `agent_model`,
`effort`, `attempts_left`, `triage`.

- `hit`: `rc64 ai docs write <doc> --run $RUN`, then step 3.
- Under `RC64_AI_MODE=replay` a miss exits 11: stop, never call a model.
- `triage` (the doc was answered before under another key): `do: carry` comes with `hit`;
  `do: ask` is one `change-judge` question with its `question_packet` and `answer_file`,
  recorded with `rc64 ai docs triage-<doc> --answer <file> --agent <id> --run $RUN`, then
  `packet` again; `do: reask`: step 2.

## 2. Run the doc-writer, record, write

Start the `doc-writer` agent (Agent tool, `subagent_type: doc-writer`) with `model` = the
packet's `agent_model` and `effort` = its `effort`. If the Agent tool does not know it, start a
`general-purpose` agent with the same model and effort whose prompt says: you are the
`doc-writer` agent, read `.claude/agents/doc-writer.md` (in the repository) first and follow
it. The prompt gives only the workspace path, the packet part paths, the answer path and on a
retry the refusal lines. Never give it another program's docs.

```
rc64 ai docs record <doc> <answer_file> --agent <agent id> --run $RUN
```

Free checks: schema; every cite resolves; a behaviour claim has a test or the reason none can
show it; each test names a packet script, sane frames and an expectation that can fail (no
override of what it reads); INTERESTING opens with `Developer characteristics` and shows the code of its best finds; the lines a claim shows are in the source; no tool name, id or word about the reverse in any text; no banned
term; the bugs doc answers every bug finding. Exit 1 prints the findings: ask once more with
them, record again; refused twice: report it. Then:

```
rc64 ai docs write <doc> --run $RUN
```

## 3. The claim tests on VICE

```
rc64 ai claims test --doc <doc> --run $RUN
```

rc64 runs every test of the doc on VICE through the probe (a run already stored is replayed with
no VICE; under replay a missing run fails) and labels each claim. Agents never start VICE.

If a test is refuted and this was the doc's first answer on its packet, run `packet` again: it
now carries a fix round (the refuted tests with their runs) and says `ask`: step 2 once more
(keep the doc's answer file: the agent edits its earlier answer there, and `packet` puts it back
from the store when it is missing),
then this step. A claim refuted again is dropped to the doc's "Still open" section by rc64.

## 4. The readme, then the deterministic docs

Steps 1 to 3 for `readme` (it has no tests of its own). Its answer also settles what one page
leaves open and another answers; writing it renders the other pages again. Then:

```
rc64 ai docs write --static --run $RUN
rc64 ai docs show
```

`--static` writes CHEATS.md (the tested pokes and the game variables), PATTERNS.md (techniques
a reader cited, known algorithms and idioms per module) and SOURCE_GUIDE.md (modules, reading
order, module dependencies). No model.

## 5. Read what was written

Read every doc in `docs/` as its reader would: is each section true to the code, plain and
specific, free of tool words and repeats? A fault goes back to its doc (re-ask with the fault as
the refusal) or, when the fault is in rc64's rendering or a check, is fixed in rc64.

## 6. Report

`rc64 ai docs show` and `rc64 ai cost --run $RUN`: per doc its claims, labels and test verdicts
(confirmed natural, confirmed forced, refuted, unconfirmed), bugs kept and dismissed, the calls
and tokens against the estimate.

## Rules

- Agents never start VICE and never write anything but their answer file.
- No caps: every finding, routine and name is in the packet (in parts when large).
- Free checks run before any second call; at most two calls per doc per run plus one fix round;
  Opus only.
