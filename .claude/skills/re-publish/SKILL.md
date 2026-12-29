---
name: re-publish
description: The release of a finished rc64 workspace, the last step after the docs and the sound export - one release-editor call writes the README's opening, the controls, the screenshots' captions and a caption or refusal per picture sheet (cited, checked, stored and replayed), then `rc64 publish` makes output/<name>/ with no model, as docs/RELEASE-LAYOUT.md has it, checks it against that page, asks git that no program would be pushed, builds it from its own directory and shows on VICE that it reaches the original's first screen. An unfinished program is refused with the list of what is missing; --draft writes one that says so. Nothing is uploaded.
---

# /re-publish [workspace]

One task per program: kind `publish`, agent `release-editor`, model and effort from
`rc64 ai publish packet` (Opus at medium effort). Every command takes the workspace as an argument.
Pick a run name (`RUN=publish-<date>`) and pass `--run $RUN` to every record and write.

## 1. Is it finished?

`rc64 publish <workspace>` first: without the editor's record it already lists what is missing. If it
says the program is not finished, report the list and stop. Do not go on to step 2 for a draft unless
the user asked for one.

## 2. The packet

```
rc64 ai publish packet <workspace> --json
```

- `hit`: `rc64 ai publish write <workspace> --run $RUN`, then step 4. `carried` says that the answer was
  given on an earlier packet and still passes every check: no call.
- Under `RC64_AI_MODE=replay` a miss exits 11: stop, never call a model.
- `ask`: state the estimate (one call, about 6k tokens of output; at most one retry), then step 3.

## 3. The release-editor

Start the `release-editor` agent (Agent tool, `subagent_type: release-editor`) with `model` = the
packet's `agent_model` and `effort` = its `effort`. If the Agent tool does not know it, start a
`general-purpose` agent with the same model and effort whose prompt says: you are the `release-editor`
agent, read `.claude/agents/release-editor.md` first and follow it. The prompt gives only the workspace
path, the packet path, its `pictures/` directory, the answer path (the packet's `answer_file`) and on a
retry the refusal lines.

```
rc64 ai publish record <workspace> --answer <answer_file> --agent <agent id> --run $RUN
rc64 ai publish write <workspace> --answer <answer_file> --run $RUN
```

`record` runs the free checks and refuses on any finding: ask once more with them, record again;
refused twice: report it, and go on (the release then uses the documentation's own sentences).

## 4. The release

```
rc64 publish <workspace>
```

It writes `output/<name>/` as `docs/RELEASE-LAYOUT.md` describes it, the one standard, and nothing
until every check has passed. A finding is a fault in what an earlier step wrote or in rc64: fix it
there and run again, never by hand in `output/<name>/`. `--check` runs the checks again on a release
that is there. Never start VICE yourself.

## 5. Read it as a stranger

Open `output/<name>/README.md`, follow the links, look at the pictures. Report the directory, the file
to open, what it says stayed in the workspace, any leftover of a crack it names, the calls and tokens
(`rc64 ai cost`) and anything a reader would stumble over. Giving the release to others is the user's
step: never upload it.
