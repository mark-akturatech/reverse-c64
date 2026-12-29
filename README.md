# reverse-c64

Turns a finished Commodore 64 program (a game, a demo, a tool) back into source code you can read,
change and build.

At its core is a static analyser made for the C64. It follows the 6510 code through interrupts, bank
switching, indirect jumps and self-modifying code, separates the code from the data, and writes
KickAssembler source that builds back to the original, byte for byte. A knowledge base of the machine
explains the hardware the code touches. On top of that, Claude can name and explain everything the
analysis found, one step at a time or as a single command that does the whole job.

## Features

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
- **Checked by running it.** Runs the program on its own C64 model and on VICE to see what the code
  really does, and reports what a run contradicts.
- **Byte-identical source.** Every build is assembled and compared with the original. A mismatch is a
  failure, never a warning.
- **Source you can change.** Can write the program so that its pieces move when code grows, and
  prove it by running the moved build in step with the original.
- **Most C64 formats.** Programs, disk and tape images, cartridges, VICE snapshots and SID files, also
  inside a zip. Packed and cracked releases are unpacked to where the real program starts.
- **AI naming and commenting.** Claude names and documents routines, variables and data from the facts
  of the analysis, and rc64 checks each answer against those facts before it writes it.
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

No AI, no Claude account. You get source that builds to the same bytes, with generated names, the
dependency graph, a memory map and the graphics as pictures:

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
