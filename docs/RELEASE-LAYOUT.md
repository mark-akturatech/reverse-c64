# Release layout

What the output directory of every finished decompile looks like. It is the
directory that is pushed to GitHub, written for somebody who has never heard of rc64.
`rc64 publish` makes it at `output/<name>/` and refuses a release that differs. `output/<name>/`
holds this and nothing else. All working material (`.rc64/`, `build/`, notes, proofs, the exact
source) is in the workspace `work/<name>/`, which is never pushed. While a run is not finished
there is no `output/<name>/`.

## How it is made

`/rc64 <input> --deep` and nothing else: no second command, no question to the owner, no step a
person or a session does by hand. Every step below is a stage of the run, so it also happens on
the next program: find the real start, name and explain everything, answer every open question,
deep rewrite, bugs, docs, sound, remove the crack and the leftovers, make this directory and check
it. A step that needs somebody to know about it is a fault in the skill.

## Template

```
<name>/
├── README.md               see below
├── main.asm                the program: imports everything in src/
├── run.asm                 packs it into the PRG that opens by itself
├── <name>.prg              the one to play; git-ignored, never pushed
├── .gitignore
│
├── src/
│   ├── <module>.asm        a few big modules named after what they do (game_flow, player, display, sound)
│   ├── common.asm          code and data several modules share
│   ├── resources.asm       imports the files in assets/
│   ├── variables.asm
│   ├── const.asm
│   ├── io.asm              chip registers and ROM entries
│   └── layout.asm          where each piece lies in memory
│
├── assets/                 what the source imports, same kinds together
│   ├── charset-<what>.asm  drawn, as sprites are; a whole set is a .bin
│   ├── sprites-<what>.asm
│   ├── shapes-<what>.asm   other pictures the program draws
│   └── strings.asm
│
├── docs/                   these five and nothing else
│   ├── WORKINGS.md         how it works, with sound, track names and data formats
│   ├── INTERESTING.md      the clever parts with their code, how its developer worked, cut content
│   ├── BUGS.md
│   ├── CHEATS.md
│   └── TERMINOLOGY.md
│
└── resources/              not needed to build
    ├── <name>.sid
    ├── <name>.songlengths
    ├── sprites.png
    ├── charset.png         as the running program shows them, when it builds them itself
    └── screenshots/        two or three good ones
```

A part a program does not have (no sound, no sprites, no own character set) is left out, not left
empty. Module and asset names follow the program.

## README

What the program is, the scores reviewers and players gave it, most important first (players'
with the number of votes and the month they were read; nothing when none was found), one screenshot, the controls, how to build and run it with KickAssembler
alone, the published sources and credits with the page of an archive that keeps the original, the original's checksum, that crack code was removed
(when it was), and that the PRG is not in the repository because the build lines make it.

## .gitignore

Every program image (`*.prg`, `*.d64`, `*.d71`, `*.d81`, `*.crt`, `*.t64`, `*.tap`, `*.p00`,
`*.vsf`, `*.zip`) and everything the build lines write. The `.sid` is pushed. Publish checks with
git itself that none of these would be committed and that nothing the build or the docs need is
ignored.

## Source

- No crack material: text, menus, screens, added code, names or comments. Where the crack
  overwrote the program and the original bytes are known, they are back.
- With `--deep` also no unexplained bytes, filler, spare bytes or code nothing can reach.
- Every removal is tested first. What cannot be proven stays, with one plain line saying why.
- Unused features by the program's own authors stay, headed as unused.
- No open questions and no unknowns, in the source or the docs: every question is settled from the
  code, by running the program and looking at it, or from published sources. What none of these
  proves is answered with the best guess, worded "most likely". No `???`, "unknown", "unclear".
- No tool names, no addresses or bytes in comments, no `.errorif`, no review notes.

## Stays in the workspace (`work/<name>/`)

The exact source and PRG (byte-identical, always built and checked first), the list of what was
removed, memory map, variable list, source guide, patterns, research, open questions, overview,
brief, architecture, review, verification, graphs, asset list, poke and claim pictures, the `.sid`
converter.
