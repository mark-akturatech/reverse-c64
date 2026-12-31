---
name: re-values
description: Names the numbers of a finished rc64 workspace - after the docs and the sound export and before the release, one value-namer call reads the whole source with the address of every plain number in it and answers groups of constants (`OBJECT_BATTLESHIP`, `SPLIT_STATUS_AREA`), each with the instructions and table bytes that use it, so that the source says `cmp #OBJECT_BATTLESHIP` and `.byte OBJECT_BATTLESHIP,OBJECT_HELICOPTER`, and writes its tables as what they are: text as text, runs and colors, two values in a byte, rows that follow a formula. Every number is named or kept for a reason. rc64 checks every use against the byte that is there before it is written, and `src/const.asm` holds the definitions. Answers in the store with replay. Use after /re-docs, or when the source still holds numbers a reader has to look up.
---

# /re-values [workspace]

One task per program: kind `values`, agent `value-namer`, model and effort from `rc64 ai values
packet`. Pick a run name (`RUN=values-<date>`) and pass `--run $RUN` to every record and write.

## 1. The packet

```
rc64 ai values packet <workspace> --json
```

- `hit`: `rc64 ai values write <workspace> --run $RUN`, then step 3. An earlier answer that still passes
  every check is a hit too: its places are addresses.
- `only_rest` true: nothing in an earlier answer is wrong and something is missing; it is in the answer file
  already, the packet is short and lists what is left, and the namer only adds that (about 5k tokens of output).
- Under `RC64_AI_MODE=replay` a miss exits 11: stop, never call a model.
- `ask`: state the estimate (one session that reads the program once, about 40k tokens of output; at
  most one retry), then step 2.

## 2. The value-namer

Start the `value-namer` agent (Agent tool) with `model` = the packet's `agent_model` and `effort` = its
`effort`. If the Agent tool does not know it, start a `general-purpose` agent with the same model whose
prompt says: you are the `value-namer` agent, read `.claude/agents/value-namer.md` first and follow it.
The prompt gives only the workspace path, the packet path, the answer path (the packet's
`answer_file`), how to run rc64 here and, on a retry, the refusal lines.

```
rc64 ai values record <workspace> --answer <answer_file> --agent <agent id> --run $RUN
rc64 ai values write <workspace> --answer <answer_file> --run $RUN
```

`record` runs the free checks and refuses on any finding: ask the same agent once more with them, record
again; refused twice: report it and go on (the source then keeps its numbers).

## 3. Build and check

```
rc64 build <workspace>
rc64 verify <workspace>
rc64 lint <workspace>
```

Read `src/const.asm` and a few of the places. Report the groups, the counts and the tokens.
