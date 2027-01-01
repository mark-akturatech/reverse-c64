---
name: re-sound
description: The sound export of an rc64 workspace after the decompile and the docs - one sound-exporter call finds every tune and effect (name, trigger, call sites, voices, looping, length, phase; unused and open ones listed) and writes a standard-library Python converter that turns the program's own player and data, with a small 6502 wrapper whose init takes the song in A, into one multi-song .sid ordered intro, in-game, outro, other music, then effects; rc64 checks the converter isolated and proves every song frame by frame against the program's own SID writes, on its own machine and on VICE (hidden display), and writes resources/<program>.sid with the track list, song lengths, the converter and docs/SOUND.md. A program that never writes the SID gives no file. Use after /re-integrate and the docs.
---

# /re-sound [workspace]

One task per program: kind `sound`, agent `sound-exporter`, model and effort from
`rc64 ai sound packet` (Opus at high effort). Every command runs from the workspace (or takes it
as an argument). Nothing in this skill writes `facts.json`. Pick a run name
(`RUN=sound-<date>`) and pass `--run $RUN` to every record and write.

## 1. The packet

```
rc64 ai sound packet --json
```

- `{"answer": "silent"}`: no code writes the SID. Report "silent, no file" and stop: no model
  call, nothing written.
- `hit`: `rc64 ai sound write --run $RUN`, then step 4.
- Under `RC64_AI_MODE=replay` a miss exits 11: stop, never call a model.
- `ask`: state the estimate (one call at the packet's tier; the agent runs `rc64 ai sound
  check` itself while it works), then step 2.

## 2. Run the sound-exporter

Start the `sound-exporter` agent (Agent tool, `subagent_type: sound-exporter`) with `model` =
the packet's `agent_model` and `effort` = its `effort`. If the Agent tool does not know it,
start a `general-purpose` agent with the same model and effort whose prompt says: you are the
`sound-exporter` agent, read `.claude/agents/sound-exporter.md` first and follow it. The prompt
gives only the workspace path, the packet part paths, the answer and converter paths (the
packet's `answer_file` and `converter_file`), the absolute path of the house style naming file
(`<repository>/.claude/skills/rc64-house-style/naming.md`) and on a retry the refusal lines.

## 3. Record and write

```
rc64 ai sound record --answer <answer_file> --agent <agent id> --run $RUN
rc64 ai sound write --answer <answer_file> --run $RUN
```

Free checks (record refuses on any): schema and the track order; sites and calls are
instructions; the converter imports only the listed standard-library modules and is run
isolated (`python -I -S`, a temporary directory, 60 s); its file is PSID/RSID v2 with one song
per track, the answer's clock, model and title; every track's SID writes equal its reference
recipe's frame by frame on rc64's machine (or `expect` names the registers and why) and it
is not silent; a cell a recipe sets is one the cited store of the program writes. Exit 1 prints
the findings: ask once more at the next tier with them, record again; refused twice: report it.
An answer whose packet moved but still passes every check is kept with no call:
`rc64 ai sound record --answer <file> --carried-from <its key>`.

`write` puts `resources/<program>.sid`, `<program>.tracks.json` and `.tracks.md`,
`<program>.songlengths`, `<program>_sid.py` and `docs/SOUND.md`, and `_program.sound`.

## 4. The proof on VICE

```
rc64 ai sound prove --run $RUN
```

Plays every song and its reference on VICE through rc64's hidden display (never start VICE
yourself) and reads the SID writes from the CPU history; per song the frames matched and every
difference go to `.rc64/ai/sound/proof.json`, the track list and `docs/SOUND.md`. A difference is
reported, never hidden.

When a track differs that no `expect` explains, ask the same agent once to correct its answer (give it
the rows), then
`rc64 ai sound record --answer <answer_file> --agent <agent id> --corrected --run $RUN`, `write` and
`prove` again. rc64 runs both answers on VICE and takes the new one only when it passes and the old one
does not. Never prove an answer that is not the stored one and leave it at that.

A proof shows that the song plays what its recipe plays. That the recipe is what the program
does is checked by the program running on its own, no harness:

```
rc64 ai sound live --script <FILE | idle | profile:keys> --frames N [--until SONG ...] [--backend vice] --run $RUN
```

`--until` ends the run once those songs were heard whole; use it whenever you know which songs
a script reaches.

Per song: heard to its end, heard in part (where they part, and what the program wrote) or not
heard in this run. Use scripts that reach the sounds; the runs are kept in the docs.

## 5. Report

The inventory (exported, unused, open, with triggers), the track list with lengths, the proof
on both machines, what the live runs heard, the calls and tokens (`rc64 ai cost`), and the paths of the `.sid` and the
track list for the user to listen to. The listening check is the user's: never tick it.
