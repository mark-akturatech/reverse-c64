# reverse-c64

Turns a finished Commodore 64 program (a game, a demo, a tool) back into source code you can read,
change and build.

At its core is a static analyser made for the C64. It follows the 6510 code through interrupts, bank
switching, indirect jumps and self-modifying code, separates the code from the data, and writes
KickAssembler source that builds back to the original, byte for byte. A knowledge base of the machine
explains the hardware the code touches. On top of that, Claude names and explains everything the
analysis found, one step at a time or as a single command that does the whole job.

## More than a disassembler

The goal is source you can read, understand and change:

- **Real names.** Every routine, variable, table and picture is named after what it does in the program.
  Much of the work goes into this: names are drafted with the surrounding code in view, checked against
  what the code does, and revised once the whole program is understood. A memory cell with two unrelated
  uses gets two names.
- **Comments that explain.** Each routine has a header saying what it does, what it needs and what it
  changes. Comments in the code give the reason for a step.
- **Split by concern.** Not one long file, but a few modules such as game flow, player, display and
  sound, with the constants, variables and graphics in files of their own.
- **Bugs in the original.** What the player sees, why the code does it, and where. Each one is tried in
  the VICE emulator, and one that cannot be reproduced is listed as suspected.
- **Cheats.** Lives, time, levels and stranger ones, worked out from the code, as pokes you can type in.
  Each is tested in VICE and marked with the result.
- **Developer characteristics.** The approach the program is built on, its tricks and the problem each one
  solves, and the coding habits that run through it, as far as the finished code shows them.
- **Interesting facts.** Clever tricks, oddities, unused graphics and features that were cut, collected
  along the way.
- **The story of how it works.** A guide to the whole program, a glossary of its terms, screenshots,
  picture sheets of its graphics, and its music and sound effects as a `.sid`.

See [frogger-c64](https://github.com/mark-akturatech/frogger-c64) for a full automated example, with the
source, docs and extracted assets.

And it is still exact: before anything is cleaned up, the named and commented source is proven to build
the original program, byte for byte.

## Features

The analysis underneath, and what is built on it:

- **A C64 CPU model inside the analysis.** It understands every 6510 instruction, undocumented ones
  included, and follows the registers, flags, stack and memory along every path through the code. It also
  tracks the `$01` memory configuration, so it knows whether `$D000` is a chip, RAM or the character ROM
  at each instruction.
- **A dependency graph that knows the C64.** Follows interrupt and vector set-up, raster interrupt
  chains, indirect jumps, dispatch tables, `RTS` tricks and self-modifying code, not only `JSR` and
  `JMP`.
- **Data analysis.** Uses how the code reads each byte, and heuristics where no code does, to find
  sprites, character sets, bitmaps, screens, text, music, tables and pointers, and draws the graphics
  as pictures.
- **Known code recognised.** Several well-known music players and packers, and common algorithms such as
  multiply, random numbers, sprite sorting and joystick reading.
- **A C64 and 1541 knowledge base.** Built from textbooks, reference manuals, ROM listings, source
  code and demo scene guides: every address of both machines, 130 techniques and over 1,800 code
  examples. Search it by address, hardware register, concept or example.
- **A VICE harness the AI can drive.** Claude can start the program in a hidden VICE, play it with
  scripted joystick and keys, stop at a frame or an address, take screenshots, picture a single sprite,
  watch memory and chip registers change, and force a value to see what happens. Bugs, cheats and claims
  about how the program works are tested this way. You can use it too, with `rc64 ai look`.
- **Checked by running it.** The analysis is compared with what the code does when it runs, and anything
  a run contradicts is reported.
- **Byte-identical source.** Every build is assembled and compared with the original. A mismatch is a
  failure, never a warning.
- **Source you can change.** Can write the program so that its pieces move when code grows, and
  prove it by running the moved build in step with the original.
- **Most C64 formats.** Programs, disk and tape images, cartridges, VICE snapshots and SID files, also
  inside a zip. Packed and cracked releases are unpacked to where the real program starts.
- **AI held to the facts.** Claude works from what the analysis found, and rc64 checks each answer
  against those facts before it writes anything into the source.
- **One command for everything.** An unattended run from the input file to a finished source folder,
  with documentation, bug list, cheats, pictures and the music as a `.sid`.

## Reverse a program with one command

[Set up the tools](docs/SETUP.md), start [Claude Code](https://claude.com/claude-code) in this
directory and type:

```
/rc64 path/to/game.zip --deep
```

It runs the static analysis, then every AI stage, and checks the result. It waits when you reach a
usage limit, and carries on where it stopped if you type it again. The finished program is in
`output/<name>/`. `/rc64 work/<name>` shows how a run is going.

`--deep` adds a pass that answers every question still open, then rewrites the names and comments with
the whole program in view. Leave it off for a quicker, cheaper run.

The AI stages use your Claude subscription. This lists the stages without calling the model:

```sh
uv run rc64 pipeline plan path/to/game.prg --deep
```

## Use the analysis on its own

No AI, no Claude account. You get source that builds to the same bytes, the dependency graph, a memory
map and the graphics as pictures. The names are generated ones, and the explanations, bugs, cheats and
discoveries are left out, because those come from the AI stages:

```sh
uv run rc64 init work/game path/to/game.prg     # make a workspace
uv run rc64 analyze work/game                   # find the code and the data
uv run rc64 build work/game                     # write the source
uv run rc64 verify work/game                    # assemble it and compare
uv run rc64 graph work/game                     # the dependency graph
uv run rc64 docs work/game                      # the memory map and data formats
```

Or only ask the knowledge base:

```sh
uv run rc64 kb addr D012                        # an address or a register
uv run rc64 kb topic raster interrupt           # a technique, with example code
uv run rc64 kb search half track step           # anything
```

## What a finished program looks like

```
output/<name>/
├── README.md        what the program is, its controls, how to build it
├── main.asm         the program; builds with KickAssembler alone
├── run.asm          packs it into a PRG that starts by itself
├── <name>.prg       ready to play
├── src/             a few modules named after what they do
├── assets/          sprites, character sets and text the source uses
├── docs/            how it works, oddities, bugs, cheats, terms
└── resources/       screenshots, picture sheets, the music as a .sid
```

[docs/RELEASE-LAYOUT.md](docs/RELEASE-LAYOUT.md) describes it in full. The working files, with the
byte-identical source, stay in `work/<name>/`. The source in `output/` leaves out what a crack added,
and with `--deep` also filler and code nothing can reach.

The standard it aims at is [archon-c64](https://github.com/mark-akturatech/archon-c64), a reverse of
Archon made by hand.

## More

- [Setup](docs/SETUP.md): what to install, and what to do when something fails.
- [Command reference](docs/REFERENCE.md): every command and stage in detail.
- [Credits](docs/CREDITS.md): the books, pages and people the C64 knowledge comes from.

## Copyright

No programs are included; bring your own. The source you get from somebody else's program is still
their work, so check that you may share it before you publish it.

reverse-c64 itself is under the [MIT licence](LICENSE).
