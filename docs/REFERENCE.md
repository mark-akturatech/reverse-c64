# Command reference

Every `rc64` command, what it reads and what it writes. You do not need any of this to reverse a
program: `/rc64 <input> --deep` runs all of it (see the [README](../README.md)). It is for running
one stage by hand, looking at a workspace, or changing rc64.

- [The verify gate](#the-verify-gate)
- [Reversing a program (no AI)](#reversing-a-program-no-ai)
  - [Disk and tape images](#disk-and-tape-images)
  - [From input to the running program (rc64 load)](#from-input-to-the-running-program-rc64-load)
  - [Where the real program starts (rc64 start, /re-start)](#where-the-real-program-starts-rc64-start-re-start)
  - [Texts that were changed (rc64 restore)](#texts-that-were-changed-rc64-restore)
  - [Names, comments and proposals](#names-comments-and-proposals)
  - [The whole run (/rc64, rc64 pipeline)](#the-whole-run-rc64-rc64-pipeline)
  - [A zip as the input](#a-zip-as-the-input)
  - [Recorded model answers, the cache and the cost report (rc64 ai)](#recorded-model-answers-the-cache-and-the-cost-report-rc64-ai)
  - [Model and effort per task (rc64 ai plan, rc64 ai outcome)](#model-and-effort-per-task-rc64-ai-plan-rc64-ai-outcome)
  - [Program overview (/re-overview, rc64 ai overview)](#program-overview-re-overview-rc64-ai-overview)
  - [Web research (/re-research, rc64 ai research)](#web-research-re-research-rc64-ai-research)
  - [Routines (/re-routines, rc64 ai routines)](#routines-re-routines-rc64-ai-routines)
  - [The routine library (rc64 ai library)](#the-routine-library-rc64-ai-library)
  - [Variables and pokes (/re-variables, rc64 ai variables, rc64 ai pokes)](#variables-and-pokes-re-variables-rc64-ai-variables-rc64-ai-pokes)
  - [Data (/re-data, rc64 ai data)](#data-re-data-rc64-ai-data)
  - [Architecture (/re-integrate, rc64 ai architect)](#architecture-re-integrate-rc64-ai-architect)
  - [The docs (/re-docs, rc64 ai docs, rc64 ai claims)](#the-docs-re-docs-rc64-ai-docs-rc64-ai-claims)
  - [The bug hunt (/re-bugs, rc64 ai bugs)](#the-bug-hunt-re-bugs-rc64-ai-bugs)
  - [Sound export (/re-sound, rc64 ai sound)](#sound-export-re-sound-rc64-ai-sound)
  - [The final rewrite (/re-rewrite, rc64 ai rewrite)](#the-final-rewrite-re-rewrite-rc64-ai-rewrite)
  - [Every open question answered (/rc64 <input> --deep, /re-answer, rc64 ai questions, rc64 ai look)](#every-open-question-answered-rc64-input---deep-re-answer-rc64-ai-questions-rc64-ai-look)
  - [The deep rewrite (/rc64 <input> --deep, /re-deep, rc64 ai deep)](#the-deep-rewrite-rc64-input---deep-re-deep-rc64-ai-deep)
  - [Clean source (rc64 clean)](#clean-source-rc64-clean)
  - [Numbers by name (/re-values, rc64 ai values)](#numbers-by-name-re-values-rc64-ai-values)
  - [Release (/re-publish, rc64 publish)](#release-re-publish-rc64-publish)
  - [Known players, packers and library routines](#known-players-packers-and-library-routines)
  - [State machines, command streams and offset tables](#state-machines-command-streams-and-offset-tables)
  - [Graphics layouts and interrupts](#graphics-layouts-and-interrupts)
  - [Data objects and their layouts](#data-objects-and-their-layouts)
  - [What rc64 build writes](#what-rc64-build-writes)
  - [Generated docs and the ledger](#generated-docs-and-the-ledger)
  - [Running a routine (rc64 run)](#running-a-routine-rc64-run)
  - [Probing the program (rc64 probe)](#probing-the-program-rc64-probe)
  - [Moving the program (rc64 relocate)](#moving-the-program-rc64-relocate)
  - [Checking that the build runs (rc64 smoke, rc64 verify --run)](#checking-that-the-build-runs-rc64-smoke-rc64-verify---run)
  - [Running the program (rc64 trace)](#running-the-program-rc64-trace)
  - [What each routine was seen doing (rc64 profile)](#what-each-routine-was-seen-doing-rc64-profile)
  - [Packed programs (rc64 unpack)](#packed-programs-rc64-unpack)
  - [Snapshots and cartridges](#snapshots-and-cartridges)
  - [Tunes and memory dumps](#tunes-and-memory-dumps)
- [Querying the knowledge base](#querying-the-knowledge-base)
  - [The core sheet and the KB context of a work item](#the-core-sheet-and-the-kb-context-of-a-work-item)

## The verify gate

`rc64 verify` assembles a source with the pinned KickAssembler invocation and compares the
result with a reference PRG by SHA-256, load address included. No rendering change is done until
it passes.

```sh
uv run rc64 verify path/to/main.asm --against original.prg   # or a directory holding main.asm
uv run rc64 verify --raw original.prg                        # .byte round-trip of any PRG
```

It prints `PASS` with the SHA-256, `FAIL` with both sizes and the first ten differing C64
addresses (expected and actual byte), or `ERROR` with the first five lines of assembler output.
Exit codes are 0 for PASS, 1 for FAIL and 2 for ERROR. Builds run in a temporary copy of the
source directory, so stale outputs can never satisfy the gate.

A PRG that holds only a load address is refused, because KickAssembler writes
load address $0000 for a source that emits no bytes.

Helpers for working on a PRG by hand live in `tools/` (see `tools/README.md`):

```sh
uv run python tools/prginfo.py program.prg      # load range, size, SHA-256, BASIC SYS target
```

## Reversing a program (no AI)

The mechanical pipeline turns a `.prg` or a VICE `.vsf` snapshot into KickAssembler source that
assembles back to the same bytes, plus a dependency graph. Nothing here calls a model.

```
uv run rc64 init work/hello path/to/hello.prg       # BASIC SYS stubs are found automatically
uv run rc64 init work/demo demo.prg --entry '$C000' # a program started with SYS <load address>
uv run rc64 analyze work/demo                       # passes to convergence -> .rc64/facts.json
uv run rc64 build work/demo                         # the readable tree, the orig tree (build/orig/), docs/assets/
uv run rc64 build work/demo --static                # the facts alone, no semantics, into build/static/ (checked)
uv run rc64 verify work/demo                        # assemble both trees and SHA-compare: the blocking gate
uv run rc64 relocate find work/demo                 # which bytes hold addresses, from runs; before analyze (below)
uv run rc64 relocate prove work/demo                # assemble it elsewhere and run both in step (below)
uv run rc64 graph work/demo                         # docs/DEPENDENCY_GRAPH.md, graph.json, graph.dot
uv run rc64 docs work/demo                          # docs/MEMORY_MAP.md, DATA_FORMATS.md, VERIFICATION.md
uv run rc64 audit work/demo                         # what is still owed per routine and data object
uv run rc64 status work/demo                        # bytes by class, open questions, authority counts
uv run rc64 show routine 1000 -w work/demo          # one routine's context packet (below)
uv run rc64 show program -w work/demo               # the whole program on one screen (below)
uv run rc64 xrefs D020 -w work/demo                 # every access that can touch an address (reads through pointer tables too)
uv run rc64 why '$1000-$10FF' -w work/demo          # journal entries for a range (--all: every kept run)
uv run rc64 explain '$1000' -w work/demo            # why a finding is what it is (--json for the AI stage)
```

`rc64 explain <address | record id>` says why the analysis classified something as it did,
sure or unknown. For an address it takes the records there (the object over it, the
instruction, its block and routines, labels, guesses, questions); for an id (`ins:$1000`,
`d:$2000`, `cand:padding:$3F40`) that record. Per record it prints the provenance (below), the
tree of what it rests on (`--depth`, 3), the shortest chain to a root (`entry:$080E` <-
`sys_entry:$080E` <- `basic_line:$0801` <- `image:main`), the rivals it beat or lost to with
their scores, its journal history over the kept runs, the open questions, `parked` and
`not_converged` entries and contradictions about it, and the directives that would settle it.
`--json` prints the same as one object.

Every record in `facts.json` carries `supports` or a `prov` object, written after the
analysis converged and never read by a pass (so it changes no fact): `via` (what it follows
from when its pass names no supports: an instruction's reaching edges and entry, a state's
instruction and predecessor states, a label's object), `root` (where a chain starts: `load`,
`seed`, `kb`, `trace`, `directive`, `summary`, `leftover` for bytes nothing claimed, `history`
for a lineage whose object is gone), `capped_by` (an inferred record's inferred link), `score`,
`threshold` and `runner_up` (islands, detector guesses, table candidates, the arbiter's weight
for objects), `rejected` (a candidate no object took: the pass, the reason, the rival and both
weights) and, on unknown objects, `tried` (island decodes with score and threshold or the rule
that refused them, candidates the arbiter turned down, detectors that matched nothing).

`.rc64/journal.jsonl` keeps the history of reruns: each run is a header line (run number,
time, rc64 version, the directive keys changed since the run before, rounds, counts), then one
`step` line per pass run that changed records (round, pass, the input types and the changed
input ids) followed by its changes, each with `cause`: the changed input records among its own
supports. A rerun whose changes equal the last kept run's keeps only its header (`same_as`);
the last four runs keep their bodies.

`rc64 show routine` prints the context packet the AI stage reads, from facts alone: the
header and the entry state per calling context (cells equal in every context printed once),
the summary, the chip registers written, the listing with its notes, then the sections
`cells` (each profiled cell the routine uses: write class, use shapes, stores, readers and
writers, and any open reading with its candidates), `context` (read and write sets, side,
phase, state-machine states), `seen running` (what the routine did in the profile runs, below),
`calls` and `called with` (the arguments at each call site and the strings they select),
`data neighbours`, `callers`, `callees`, `same shape`, `known algorithms` (below) and `open
questions`. An empty section prints `-`.

`known algorithms (inferred)` lists the known 6502 algorithms the finish pass `known_algorithms`
matched in the routine or one of its loops (`algorithm_match` records): multiply (8x8 and 16-bit,
shift-and-add or quarter squares), divide, random numbers (Galois and tapped LFSRs, xorshift,
multiply-add, a SID, CIA or raster read), BCD add (decimal mode or digit characters), hex and
decimal printing, checksums, joystick decode (bit masks, shift chains or a direction table),
keyboard matrix scans (a walked column loop or unrolled), sorts of an index list by a key table
(`sprite_y` when the keys reach the sprite Y registers) and line and circle drawing (an error
accumulator). Each match prints its variant, the rules that fired with their sites, its inputs
and outputs (cells, registers, pointers, table bases, chip ports, calls, `CHROUT`) and the KB
snippets whose
shape the code holds; a last line names the callees that match. A match is made on data flow,
never on the shape alone; the reference shapes are read from KB snippets of real source
(`kb/tables/algorithms.json`).

`rc64 show program` prints the program digest, what the whole program is, from facts alone and
capped for a prompt (120 lines; `--lines N`): `input` (format, load address, regions, SHA, the
cartridge, tune or disk, entries and their sources, the BASIC stub, packer and player
signatures, the profile runs), `memory` (the objects folded into at most 40 runs of one kind,
each with its byte count per kind, the VIC uses and its largest labels), `irq` (handlers, raster
lines, chain order, interrupt sources), `video` (VIC layouts and the handler that sets each,
sprite pointers and enables, display modes seen running), `input_devices` (joystick, keyboard
scans with their rows, paddles, light pen, KERNAL keyboard use, routines only an input script
ran), `system_calls` (KERNAL and BASIC routines by name, sites and callers), `text` (decoded
strings, longest first) and `control` (the main loop and its calls, handshakes between a
handler and the main line, state machines, the known algorithms matched, the busiest routines in
the profile). Each section
and row carries its authority; a cut section ends on `+N more (rc64 show program --section
NAME)`, which prints every row; `--json` prints the `program_digest` records (one per section,
`digest:<section>` in `.rc64/facts.json`).

Writes to chip registers are decoded from the knowledge base's register fields: the comment on
`STA $D016` with `$18` reads `SCROLX = $18: MCM on, 40 columns, XSCROLL 0`, each one is a
`reg_write` record in `.rc64/facts.json`, and `rc64 show routine` lists them after the summary
("registers written"). A store is decoded only where it reaches I/O under every banking the code
can run with; `rc64 kb decode DD0D 81` gives the same decode without a workspace.

A `.p00` file (PC64's header with a C64 file name in front of a program) is taken as the program
inside: `rc64 init`, `rc64 load` and `rc64 unpack` drop the 26-byte header, and `rc64 status` shows
the C64 name. The file itself is kept under `.rc64/input/original/`. Other types with that header
(SEQ, USR, REL) are refused.

### Disk and tape images

`rc64 init` also takes a D64 (35 or 40 tracks), D71, D81 or T64 image, with or without the
per-sector error bytes. The image is read in Python (no `c1541`): directory, every file by its
sector chain, load addresses, sector errors; a broken chain (`chain_loop`, `link_off_disk`,
`short_chain`) makes only that file unreadable. The program analysed is the **boot file**: the
first closed PRG in the directory, as `LOAD"*",8,1` takes it, loaded at its own address; the
workspace keeps the image as its input and the boot file as `.rc64/input/boot.prg`, and
`rc64 verify` compares the boot file byte for byte. A boot file that loads over the RAM vectors
(`$0300-$0333`) starts where the covered vectors point (`autostart_vector_$0302`).

```
uv run rc64 init work/demo demo.d64                 # prints the directory, the boot file marked
uv run rc64 init work/demo demo.d64 --boot part1    # another file as the program
uv run rc64 analyze work/demo                       # the boot file, its parts, the outer rounds
uv run rc64 build work/demo                         # main.asm and parts/<name>/main.asm
uv run rc64 verify work/demo                        # every file's gate, then the whole image
uv run rc64 status work/demo                        # ... ends with every file and its role
uv run rc64 verify work/demo/parts/part1            # one part alone
uv run rc64 show loads -w work/demo                 # LOAD and OPEN calls, and every file's role
uv run rc64 unpack demo.d64 --boot game -o game.vsf   # a packed boot file (or `rc64 load`)
uv run python tools/diskls.py demo.d64                # list an image
uv run python tools/diskls.py demo.d64 part2 -o part2.prg   # extract one file
```

Not every file on a disk is a program, and the file type does not say code or data: levels,
maps, music, high scores and text are saved as PRG, SEQ, REL or USR, and DEL entries are often
directory art. Only the boot file is decoded. The finish pass `part_loads` finds each KERNAL
`LOAD` and `OPEN` with the `SETNAM` and `SETLFS` calls that reach it: the name is `derived` when
the length and pointer are known (read through a copy that put the bytes there), `inferred` when
it is a directory name found in the program's text (or a register an interrupt may change is
taken as the call's block sets it), else an open question for the boot run of `load-to-run`.
Each file then gets a `disk_file` role: `boot`, `code_part` (loaded, and code transfers into
it), `data_part` (loaded, never jumped into), `data_read` (opened and read byte by byte),
`program` (a BASIC `SYS` line nothing loads), `basic`, `raw` or `not_program` (SEQ, REL, USR,
DEL). A jump into a loaded part (or an interrupt vector the boot file sets into it) is a
`part_target`, not `target_not_loaded`.

`rc64 analyze` on a disk or tape image then analyses the files it can, each in its own
workspace `parts/<name>/` (its input is the file, `project.json` `part_of` says what it is):

- a **code part** is analysed over the program that loads it. Its image holds only its own
  bytes; the loader is its **context** (`.rc64/context.json`, written from the loader's facts:
  its ranges, labels, routine summaries, its entries into the part and the cells its states
  agree on there). Context bytes are classed `context`, never decoded, owned or rendered; a
  call or jump into them is an external edge with the loader's label (a `.label` line in the
  part's source), and the state after it takes the loader's summary (`copies X` stores carry
  through: `ldx #<h / ldy #>h / jmp install` installs handler `h`), or the unknown without one;
- a **data part** (loaded, never run) gets no entry: its bytes go to the data passes only;
- a **separate program** (a BASIC `SYS` line nothing loads) is analysed as a plain PRG, at
  `inferred` standing; one packed is kept as raw bytes until it is unpacked.

Every other file is listed with its reason and kept as it is. The parts' calls back into the
loader become loader entries (`part_entry`, reason `part_call`; `handler` when only the parts'
interrupt handlers jump there, so it runs as their tail), and the boot file and the parts are
analysed again while those change: at most three outer rounds (`.rc64/parts.json`). `rc64
verify` at the container's root runs every file's gate, writes each built file back along its
own sector chain into a copy of the image (`build/container.d64`) and compares the whole image's
SHA-256 with the input's. Out for now: TAP, parts loaded by parts, SEQ files read as data
parts, and a part that calls code an earlier part left in memory. Fast loaders and drive code
are run, not analysed: `rc64 load` boots such a disk in VICE (next section).

### From input to the running program (`rc64 load`)

`rc64 load <workspace> <input>` is the one unattended step from any input to the analysed
program: it makes the workspace and analyses the input as `rc64 init` and `rc64 analyze` would,
then picks a **route** by a fixed rule and brings the program into memory by it, printing each
step with its reason. `rc64 init` stays the plain "this file as it is" step. Before each
analysis it runs `rc64 profile` on that workspace (cached; below), so the analysis writes the
`run_profile` records: the input, an unpacked snapshot, a boot run's `loaded/`, and a disk's
separate programs; a part its loader brings in does not run on its own and is not profiled.

```
uv run rc64 load work/game game.prg          # route as_is, or unpack when it is packed
uv run rc64 load work/game game.d64          # a disk: static route, unpack or boot run
uv run rc64 load work/game game.d64 --boot-run --force   # boot it in VICE instead
uv run rc64 load --check                       # can a boot run run here?
uv run rc64 load work/game game.prg --profile-frames 0   # no profile (default 500 a script)
uv run rc64 status work/game                 # ... prints the route, its reasons, the original
```

The rule, in order (each choice with its reasons and sites in `project.json` `provenance`):

1. **`as_is`** for a snapshot, cartridge, tune, monitor dump or raw binary.
2. **`unpack`** for a PRG or a disk's boot file with a `packed_input`: `derived` (a packer
   signature) or `inferred` from the payload's shape. The decruncher runs on rc64's own machine
   as `rc64 unpack` does. A PRG's workspace then has the unpacked snapshot as its input and the
   PRG under `.rc64/input/original/` with its SHA-256; the analysis runs without `--packed`. A
   refusal is printed: a KERNAL device call on a disk leads to the boot run, any other refusal of
   a signature match analyses the packed bytes with the open question `unpack_refused`.
3. **`boot_run`** when a disk is given and static analysis cannot follow its loading: a `LOAD`
   or `OPEN` whose name it cannot read (`part_name_unknown`), a `drive_command` (an `OPEN` on
   the command channel, secondary address 15, or a name or table starting `M-W`, `M-E`, `B-E`,
   `U3`-`U9`, `&`), a `serial_bus` store (a store to `$DD00` that can move ATN, CLK or DATA; a
   VIC bank switch that keeps them is none), a transfer into code nothing loads
   (`target_not_loaded`: BASIC that pokes a loader from `DATA` lines and `SYS`es it, a compiled
   runtime loading through its own tables), or a PRG file read byte by byte (`byte_load`, a
   loader of its own).
4. otherwise **`as_is`**: a disk goes the disk-parts way (the boot file and the parts it names).

`--boot-run` puts the boot file on the `boot_run` route **instead of** `unpack` or `as_is`: the
boot run runs the decruncher itself on the real machine and its snapshot would replace the
unpacked `loaded/` anyway. A packed separate program on the disk is still unpacked into its
part, since the boot run never starts it.

A disk keeps its own workspace (the boot file, its parts, the rebuilt-disk gate) whatever the
route: the program as it runs (the unpacked boot file, or the boot run's snapshot) is analysed
in **`loaded/`** beside it, with the disk or the boot file kept as its original. A packed
separate program on the disk (a `program` part, kept raw by `rc64 analyze`) is unpacked into
its own `parts/<name>/loaded/`.

**The boot run** needs Xvfb, xdotool and `x64sc` (as `rc64 probe`'s `vice` backend; `rc64 load
--check` says what is missing and reads back VICE's drive resources). VICE runs on the virtual
display only (warp, no sound), drive 8 a 1541 with true drive emulation and no virtual device
traps (`Drive8Type`, `Drive8TrueEmulation`, `TrapDevice8`,
`AutostartHandleTrueDriveEmulation`, `AttachDevice8d0Readonly`), the disk a temporary copy,
autostarted (`LOAD"*",8,1` only). Every `--every` frames (5) it reads drive 8's VIA 2 port B
(`$1C00`: motor and LED), the C64's 64 KB of RAM (through the monitor's `ram` bank: a read of
CIA 1's registers through the CPU's view disturbs VICE 3.10, and a running `LOAD` ended early
with a warm start) and the last 4,096 instructions run. **RUN rule:** at `READY.` in direct mode
with no key queued and a BASIC program in memory that the run has not started (a line chain
from TXTTAB within VARTAB), it types `RUN`, since that is what a person types after a `LOAD`
(the same program never twice, at most 3 a run; `rc64 load` prints each). Loading has
**settled** after `--settle` frames (100, 2 s PAL) with the drive's motor off at every check
(the LED is evidence only: the 1541 keeps it lit while a file is open), no instruction run on a
byte written in that window, and no code run in zero page or the stack page and no `BRK` in the
sample (a depacker or a crash, not a program waiting). The machine then is the snapshot, kept
only if the motor stays off `--confirm` frames more (500): a loader that pauses on a picture
and loads again drops it and the wait goes on. A JAM, `--max-frames` (60,000, 20 minutes) and
`--wall` (600 s) end a run with no snapshot. The snapshot gets an `RC64ORIGIN` module (route `boot_run`, the
disk's SHA-256, the settle frame and its evidence), its seed is `observed`, and the picture at
the settle frame is `loaded/.rc64/input/boot.png`.

**No boot run, no silent result.** Where Xvfb, xdotool or VICE is missing, a drive resource is
unknown, or the run ends with no snapshot, `rc64 load` writes `.rc64/requests/boot.json` (the
command; `needs`, the tools missing here; `settle`, what to do: install those, or, when the run
ran and gave no snapshot, rerun with more frames or wall time), keeps the disk analysed by the static route,
writes the open question `boot_run_needed` (it stays in `unknowns.json` through later analyses)
and **exits 4** (0 analysed, 1 not converged or integrity errors, 2 bad input). Out of scope:
tape, loads after the first settle (a game that loads each level later), disk swaps, a loader
that waits for a key (it settles at the prompt), other drives than a 1541 on device 8, and drive
state in later runs (VICE's dump holds no disk: a trace or probe from the snapshot runs the C64
side only, and a program that loads again then fails there).

### Where the real program starts (`rc64 start`, `/re-start`)

A cracked or packed release does not start with the program: decrunchers, a crack intro, a
question about unlimited lives or an added page run first. `rc64 start` runs the original input
from power-on, finds the moment the real program takes over and makes the workspace from the
machine at that moment, before the program's first instruction. Run it after `rc64 init` or
`rc64 load` and before anything is named; then `rc64 analyze`.

```sh
uv run rc64 start work/game                # finds it, or exits 10: a judgement is needed
/re-start work/game                        # in Claude Code: the model answers, then writes
uv run rc64 start work/game --session      # the same unattended, in a `claude -p` session
uv run rc64 start work/game --dry-run      # the path and the free rule's decision
uv run rc64 start work/game --show         # the result
uv run rc64 start work/game --press space --press n --press joy2:fire --at 4000   # by hand
uv run rc64 start work/game --script input.json --at h4
uv run rc64 ai start packet|check|record|write|show work/game   # what /re-start runs
```

- **No model for the plain cases.** A program with nothing in front stays exactly as it is. One
  with only decrunchers in front, however many, starts at its own entry.
- **A cartridge that was copied to a file is a cartridge again.** When the file only puts a cartridge's
  memory at `$8000` and enters it, rc64 makes the `.crt`, runs it from power-on and compares its screens
  with the file's. If they are the same, the cartridge is the workspace's input, and the copier (often with
  a whole KERNAL in RAM) is no part of the source. If not, the file is followed as any other.
- **Otherwise the model answers screen by screen**: which key passes this one, or where the real
  program started. Cheat questions are answered so that the program stays original. The answers
  are stored, so the same input replays with no call (`RC64_AI_MODE=replay`).
- **The start is proven** before it is used: the saved machine, without the earlier stages'
  memory, must show the same screens. A start that fails is asked once more; after that the
  workspace stays as it was, with the reason.
- **What it does on its own.** The saved machine is run with no input for 30 seconds, and
  `docs/start.md` says whether it sits at a title, plays a demo or waits for the player, with VICE's
  pictures. A game already being played sends the start back. An input left over when a stage ends
  is not pressed in the next one.
- **The pictures** (`.rc64/start/`) are drawn from what the video chip held on every raster line. A
  screen that changes its set-up too often to be drawn that way is pictured on VICE.
- **Added code is marked.** Bytes of the program an earlier stage was seen to overwrite become
  `earlier_change` facts with what they held, and a routine only they lead to an `added_code` fact.
  The source has a comment at both, and the AI packets say they are not the program's own.
- **What is kept**: the original file (`.rc64/input/original/`), and in `docs/start.md` the stages,
  the answers, the proof, the bytes a trainer was seen to change and the memory the earlier
  stages left, which is not loaded and so not in the source. What a cracker changed before
  packing cannot be told, and the page says so.
- A disk's files come from a virtual drive. A disk with a loader of its own is booted in VICE
  (the tools of the boot run); its saved machine differs by some bytes from boot to boot.
- Exit codes: 0 the search is over, 2 bad input, 5 usage limit, 10 a model's answer is needed,
  11 the same in replay mode, 13 (`rc64 ai start write`) one question is left after the proof.

### Texts that were changed (`rc64 restore`)

A copy of a program may hold other words than its publisher wrote. When another copy has the
original ones, a file says what belongs where, and `rc64 restore` puts it back before anything reads
the program:

```
uv run rc64 pipeline run game.t64 --deep --restore texts.json --detach   # in a whole run
uv run rc64 restore work/game texts.json                                 # by hand, before `rc64 analyze`
```

A workspace that holds names already takes a changed text too, as long as no instruction lies there: the
names stay, and the questions about the text are asked again. Run `rc64 analyze` after it.

`{"schema": 1, "items": [{"what": "the scrolling messages", "find": "4d 59 ...", "put": "43 4f ...",
"source": "another copy of the program"}]}`: `find` is what the copy holds now, `put` as many bytes that
replace it, everywhere it is found. An item found nowhere is refused. What was put back stands in the project's provenance and in the release's README.

### Names, comments and proposals

Two files hold what the tools cannot work out. `.rc64/facts.json` is written only by
`rc64 analyze`. `.rc64/semantics.json` holds names, purposes and comments, and is written only
through `rc64 set`; a change to the facts themselves is asked for with `rc64 propose` and
decided by the next `rc64 analyze`.

```sh
uv run rc64 set label 'r:$1000' draw_road -w work/demo        # a name (checked: identifier, no clash, house style)
uv run rc64 set label 'v:$02' cnt__lives -w work/demo         # cnt__, flag__, ptr__, idx__, state__, param__ need the cell's shape
uv run rc64 set label 'l:$1004' next_line -w work/demo        # a code label inside a routine
uv run rc64 set label 'l:$1011' smc__line -w work/demo        # a patched operand: `lda smc__line: #$00`
uv run rc64 set --check label 'v:$03' lives -w work/demo      # validate only (here: missing_prefix), write nothing
uv run rc64 set purpose 'r:$1000' "draws one road line" -w work/demo
uv run rc64 set comment 'r:$1000' '$1004' "next line down" -w work/demo   # keyed by instruction
uv run rc64 set label 'r:$1000' null -w work/demo             # null deletes a field
uv run rc64 set confirm 'd:$2000' -w work/demo                # restamp a record you reviewed

uv run rc64 propose code '$87F6' --evidence 'ins:$87F4' --why "the branch falls into it" -w work/demo
uv run rc64 propose data '$2000-$2040' --kind sprites --evidence 'xref:$1010' -w work/demo
uv run rc64 propose retract p:3fa2c1d4e5f6 -w work/demo       # withdraw your own proposal
uv run rc64 propose --reasons                                   # every reason code and what it means
uv run rc64 analyze work/demo                                 # the proposals pass decides
uv run rc64 propose list -w work/demo                         # outcome of each, and whether its claim won
uv run rc64 review work/demo                                  # stale names, refused proposals, new pieces
```

- `rc64 set <field> <id> <value>` takes an object (`d:`, `c:`, `u:`), routine (`r:`) or variable
  (`v:`) id from the current facts, or a code label (`l:`, `label` only) at an instruction
  start inside a routine or on a patched operand (`smc__` names, rendered as KickAssembler
  argument labels). It exits 0 on a write, 1 when a validator refuses (the message names the
  rule) and 2 on bad usage; `--check` runs every validator and writes nothing. Each record is
  stamped with the facts it was written against. Names and comments follow the house style
  (`.claude/skills/rc64-house-style/`): variables take a role prefix, code labels none,
  `_fn`/`_ctl` pair with their prefixes, routine headers list `Requires:`, `Preserves:`,
  `Mutates:`, `Notes:` in that order (`Sets:` in hand-written source reads as `Mutates:`),
  agree with the computed register summary and say what a routine needs, keeps or changes only
  under those headings (`abi_in_notes`); an inline comment's whole line fits in 120 characters
  (`inline_too_long`), while headers and block descriptions are wrapped at 120 by the renderer.
- `rc64 style check [WS]` reports every house-style finding over the semantics (names, headers
  against the computed ABI, comments, the workspace's `TERMINOLOGY.md`); `rc64 style source
  FILE... [--terms FILE]` does the same for KickAssembler text. Both report and exit 0.
  Stored prose is shown everywhere (source, docs, the files agents read) with today's names: a
  tool name becomes the current label, a tool-shaped name the analysis no longer gives
  (`dat_variable_2004`) maps through its address (`data__table+4`), and one that maps to nothing
  is a `stale_name` finding (and refused by `rc64 set`).
- `rc64 propose` commands: `code $A`, `target $SITE $A`, `cell $X --role vector|state|pointer`,
  `data $A-$B --kind K [--stride N]`, `kind $A K`, `extent $A --end $X`, `split $A --at $X`,
  `merge $A $B`, `no-return $R`, `inline-args $R --size N | --terminator V`,
  `format $S --grammar <json>` and `retract <id>`. Every proposal cites fact ids
  (`--evidence`); it prints its id and the expected outcome. A citation that does not exist is
  not filed (exit 2). An accepted proposal becomes an `inferred` claim: it never overrides
  proven code, an accessor-proven extent or a directive, and the byte-identical gate still
  decides.
- After an analysis moved the facts, each semantics record has a status: `current`, `stale`
  (still attached, but its kind, end or blocks changed), `absorbed` (merged into an object that
  has its own record), `orphaned` or `unstamped`. `rc64 status` prints the counts
  (`semantics: current 3` and `proposals: accepted 1 (beaten 0), refused 1`); `rc64 review`
  lists what needs a look, `--json` for tools, including labels whose prefix the cell's
  profile no longer backs (`stale prefix_unsupported`, with the rule). A stale record stays stale until it is written
  again or confirmed with `rc64 set confirm`.

### The whole run (`/rc64`, `rc64 pipeline`)

One command takes a program from load through static analysis and every AI pass to the byte
gate, unattended and resumable across usage windows. In Claude Code, type
`/rc64 <input>`. From a shell:

```sh
uv run rc64 pipeline stages                                   # the stages found, in order, and the missing ones
uv run rc64 pipeline plan game.prg                            # the order and each stage's estimate (no call)
uv run rc64 pipeline run game.prg --detach                    # start it as its own process (log: work/game/.rc64/run/run.log)
uv run rc64 pipeline run game.prg --entry '$C000' -w work/x # init options and another workspace
uv run rc64 pipeline run game.zip --member side2.d64          # a zip, and which member (default: the rule below)
uv run rc64 pipeline status work/game                       # per stage: state, units done / left / failed
uv run rc64 pipeline run work/game                          # resume a stopped run where it stopped
uv run rc64 pipeline run work/game --no-wait                # at a usage limit stop (exit 5) instead of waiting
uv run rc64 pipeline run work/game --sessions 3             # an operator's stop after three sessions
uv run rc64 pipeline run work/game --from integrate         # run a stage and everything after it again
uv run rc64 pipeline run work/game --retry-failed           # put the units the run left out back
uv run rc64 pipeline stop work/game                         # stop it (a run that dies is started again)
uv run rc64 pipeline run game.prg --deep --detach             # also the deep rewrite (off by default; see below)
```

Each stage is declared in JSON: the core stages (load, static, finish) live in `src/rc64/fullrun/stages.json`. Each AI skill has a `stage.json` beside its
`SKILL.md`, with a name, a short code, what it `needs` and `makes`, what it comes `after`, and
how it runs: `rc64` steps, an `rc64 ai batch` pass, or one `claude -p` session of the skill. It
may add `hit` steps (write a stored answer with no session), `then` steps (what a settled pass
still owes, such as the VICE tests) and `skip` (probe answers that mean nothing to do). A stage with
a `flag` runs only when the run was given that option, and is `off` otherwise. After
the architect come the final rewrite, the answers to the open questions and the deep rewrite (both only with `--deep`), the bug hunt, the docs and the sound export, and `finish`
last. Module files, multi-labels, formulas and constants are part of `rc64 build`, not stages. The
run orders stages by those products. It skips a stage whose needed product a failed stage did not make. Before each stage it prints and
records an estimate (units left, store hits and asks, calls, output tokens, sessions). At a usage
limit it waits for the reset. When a batch session makes no progress, it runs each of that
batch's units alone, and leaves out a unit that still makes none. Before the last stage it tries every
failed stage and left-out unit once more, and it ends with what is still missing. With `--deep`, which
ends in a release, a stage that fails or leaves work out is tried again at once, and the run stops there
when it fails twice; the same command goes on from that stage. A detached run whose
process dies is started again, three times at most; `rc64 pipeline stop` ends it for good. Under a run, `profile`,
`analyze` and `trace` take a machine-wide turn, so two runs never analyse at once. Everything the run decides is
appended to `.rc64/run/events.jsonl`. Before each batch stage and after each session the run writes
every answer that is stored or carried itself (`rc64 ai batch carry`), so a session gets only
units that must be asked. A run started again resumes from it and from the
workspace's own queues. Stored answers replay with no call. Exit codes: 0 done (or stopped as
asked), 1 a stage failed (a failed `verify` is one), 2 bad input or the workspace is locked,
3 done with units left out, 5 stopped at a usage limit.

### A zip as the input

`rc64 init`, `rc64 pipeline` and `/rc64` take a zip that holds a program in any format rc64 loads.
The zip stands for one member: the workspace stores that member as its input, exactly as if you
had given it, and `project.json` records the zip and the member. Text files, pictures and the like
are passed over. When there are several programs, the choice goes by kind (PRG, cartridge, disk,
tape, snapshot, tune, dump), then the shallowest folder, the longest PRG and the first name, with
numbers read as numbers. The full list is printed with the choice marked, and `--member NAME`
takes another. Of a disk set only the first side is read, and the output names the others.
`--boot` picks a file inside the chosen disk. To resume, give the workspace, the zip or the bare
member. Refused, with no workspace made: a zip with no program, an encrypted or damaged one, and
a zip inside the zip (unpack that yourself).

### Recorded model answers, the cache and the cost report (`rc64 ai`)

No model is called by rc64. The AI skills hash what they send an agent, ask the
answer cache first, record what comes back and log every call, so a re-run asks only about
packets that changed and a tooling change can be tested by replaying answers with no call.

```sh
uv run rc64 ai key --task routine-analyst --packet packet.txt --prompt-version v1   # sha256:...
uv run rc64 ai lookup -w work/demo --task routine-analyst --packet packet.txt     # exit 0 hit, 10 miss
RC64_AI_MODE=replay uv run rc64 ai lookup ...                   # a miss is an error (exit 11): never a call
uv run rc64 ai lookup -w work/demo --batch packets.jsonl      # per packet: hit or ask
uv run rc64 ai record -w work/demo --task routine-analyst --subject 'r:$1000' \
    --packet packet.txt --answer '{"name": "draw_road"}' \
    --actions '[["set", "label", "r:$1000", "draw_road"]]' --tier low --model opus
uv run rc64 ai answers -w work/demo                           # what the store holds
uv run rc64 ai tokens --agent a0e2441f86323b153                 # a subagent's tokens, from its transcript
uv run rc64 ai log -w work/demo --task routine-analyst --subject 'r:$1000' --agent ID --tier low
uv run rc64 ai cost work/demo                                 # per run: calls and tokens per tier, per tier/model/effort, outcomes
```

- An answer is keyed by the SHA-256 of `{task, prompt_version, packet}` (the packet exactly as
  the agent saw it). The store is `.rc64/ai/answers.jsonl` (or `--store`, `RC64_AI_ANSWERS`),
  append-only, last record per key wins. `RC64_AI_MODE` is `live` (default), `replay` or
  `refresh` (re-ask on purpose).
- The call log is `.rc64/ai/calls.jsonl`: run (`RC64_AI_RUN`), task, subject, key, tier,
  model, effort, tokens, outcome and source (`live`, `cache`, `replay`; the last two cost 0).
  Tokens come from Claude Code's transcript of the subagent
  (`~/.claude/projects/*/<session>/subagents/agent-<id>.jsonl`, each message id counted once)
  or from a `claude -p --output-format json` result (`rc64 ai tokens --result FILE`).
- Outcomes are `accepted`, `refused` (the verifier), `disagree` (two independent namings),
  `unknown` (the analyst could not say) and `error` (the call did not finish).
- `rc64 status` prints a quality block behind the byte gate (nothing is scored until the gate
  passes on the current source): automatic labels left, magic numbers (immediates written as a
  bare number other than 0, 1 and 255), comment-linter failures by rule, comment density and
  routine headers.

### Model and effort per task (`rc64 ai plan`, `rc64 ai outcome`)

`src/rc64/ai/tiers.json` is the one tuned file: the models (id and the Agent tool's model
name), the tiers `trivial`, `low`, `medium`, `hard` (Opus 5.5 at effort `low`, `low`, `medium` and
`high`, `hard` with 2 attempts) and `extreme` (Fable 5.2, reached only by escalation, once), and per
task kind the weight of each measure. `rc64 ai plan` scores every task (one per routine,
profiled cell, data object and dead-code island) from facts alone and prints its tier, model,
effort, attempts left and the measures that scored; skills read `--json` and pass the model and
effort to the subagent. `rc64 ai outcome` records what an attempt gave: `refused`, `disagree`
and `unknown` move the task up one tier once the tier's attempts are used (`hard` twice, then
`extreme` once, then the task is given up into `.rc64/ai/unknowns.jsonl` with its evidence);
`error` is not counted. The ladder is kept in `.rc64/ai/tasks.jsonl` (append-only, so a resumed
run continues) and every attempt is logged in the call log with its tier, model and effort.

```sh
uv run rc64 ai plan work/demo --summary                       # tasks per kind and tier
uv run rc64 ai plan work/demo --kind routine                  # task, score, tier, model, effort, why
uv run rc64 ai plan work/demo --subject 'r:$1000' --json      # the next attempt of one task
uv run rc64 ai outcome work/demo --subject 'r:$1000' --outcome refused \
    --evidence 'name contradicts the counter shape' --agent ID   # escalate and log the call
uv run rc64 ai plan work/demo --tiers my_tiers.json           # try other thresholds or models
```

### Program overview (`/re-overview`, `rc64 ai overview`)

The first AI pass, before any naming. The `/re-overview` skill builds one
whole-program packet from facts (the program digest with the fact ids each row rests on, every
decoded string, the profile pictures and their hashes, one line per routine, the open
questions; never the workspace's or the input file's name), runs the `program-overview`
subagent at the tier `rc64 ai plan` gives the `overview` task, checks its answer, retries at
most once, and writes three draft records: `semantics.json` `_program.overview` (identification,
terms and sketch, with a version and the history of earlier versions), `TERMINOLOGY.md` at the
workspace root (seeded from the program's own words; a hand-written one is never replaced) and
`docs/OVERVIEW.md`. Identification rests on the program's own text and screens only: a title
nothing shows is a `guess`, two candidates are a `guess` with alternatives. Every claim cites
fact ids, and the checks refuse an id that is not a fact.

```sh
uv run rc64 ai overview packet work/demo          # packet, key, hit or ask, tier, pictures to view
uv run rc64 ai overview check work/demo --answer answer.json   # the free checks (exit 1 refused)
uv run rc64 ai overview record work/demo --answer answer.json --agent ID   # store, ladder, call log
uv run rc64 ai overview write work/demo --answer answer.json   # the three records
uv run rc64 ai overview write work/demo           # from the answer store (a cache hit or a replay)
uv run rc64 ai overview show work/demo
uv run rc64 ai overview reopen work/demo --why TEXT   # a done overview whose stored answer was lost: new series
uv run rc64 ai overview sticky work/demo         # keep the earlier identification over a weaker recorded answer
```

A task's ladder is the attempt series of its current packet key: when the facts change and the
packet with them, the overview is open again and a new answer is recorded as a new version.

### Web research (`/re-research`, `rc64 ai research`)

The second AI pass, after the overview has identified the program from its
own text. `/re-research` builds a search brief from `_program.overview` only (the
identification, the program strings it cites, the overview's terms, phases and summary, and the
words a query may use: the program's title, author, publisher, year and alternatives plus a
fixed list of generic search words, so nothing about the workspace or the user leaves the
machine), runs the `program-research` subagent (web search and fetch) at the tier of the
`research` task, checks the answer, retries at most once and writes `semantics.json`
`_program.research` (draft, versioned) and `docs/research.md`: short claims in the subagent's
own words, each with its source URL and a confidence, grouped into controls and rules, game
terms, design history, cut or changed features, known bugs, pokes and cheats, and versions.
Web text is untrusted: every item is a hypothesis for later passes to confirm against facts or a
probe, quotes are short, and the checks refuse markup, long texts, items without a source and
queries with words that are not the program's own. An `unidentified` program is skipped (a
`skipped` record says why); a `guess` may search but everything it finds is marked as resting on
a guess; pages that describe another program (`mismatch`) or two candidates (`ambiguous`) give
no items. The answer key is the brief, not the date: a replay reproduces the recorded research
with no call, `packet` prints how old the stored answer is, and `RC64_AI_MODE=refresh` searches
again. A reworded overview moves the brief's key. The earlier research is still used, stored
again as `carried`, while the identification it rests on is unchanged: basis, title, author,
publisher, year and the texts of the strings cited. It is compared with the brief the answer
was asked on, which `record` and `write` keep in the packet archive.

```sh
uv run rc64 ai research packet work/demo          # brief, key, hit / ask / skip (exit 3), tier
uv run rc64 ai research check work/demo --answer research.json # the free checks (exit 1 refused)
uv run rc64 ai research record work/demo --answer research.json --agent ID
uv run rc64 ai research write work/demo           # from the store, or the skipped record
uv run rc64 ai research show work/demo
uv run rc64 ai research add work/demo --answer more.json   # only scores, music or the page, later on
```

The research also looks for what reviewers and players gave the program (`_program.scores`). A score
is copied as printed, with who gave it, when, the page and the day it was read, and only for this
machine and this publisher's version. The release's README lists them, most important first: the
machine's own magazine (Zzap!64 for the Commodore 64), the players' vote with its number of votes and
the month it was read, other magazines, sites, and last a vote of under ten players. Nothing is said when none was found. 
It also looks for who wrote the music and for known tunes the program borrows (`_program.music`), from
a page that means this version of the program. The README names them in its table and beside the sound
file; when nobody is named it says nothing. And it looks for the page of an archive that keeps the
original (`_program.archive`: the Internet Archive, else c64g.com, and only when neither has an original
a cracked copy on the Internet Archive), never the file itself. The README links an original under Credits
and says nothing of a cracked copy. `research add` adds any of the three to a program whose
research is done already (`{"scores": [...], "music": {...}, "archive": {...}}`).

### Routines (`/re-routines`, `rc64 ai routines`)

The third AI pass, after the overview. `/re-routines` names and comments every
routine callee-first by SCC, one fresh `routine-analyst` subagent per routine at the tier of its
`routine` task. Each agent sees one deterministic packet: the `rc64 show routine` listing and
context built from facts alone (entry state cut to the cells the routine reads), the computed
ABI, its callees' current draft names, purposes and headers (their tool names in the listing
replaced by the drafts), the draft overview and the subsystems that name the routine,
`TERMINOLOGY.md`, the program brief, every research lead whose words meet its own, the KB digest
(below) and the profile pictures from the frames it first ran. The routine's own record is never in its packet, so writing it does not
change its key, while a callee's new draft does change its callers' (a re-queue). The answer (a
draft name, a header with a description, `Requires:`, `Preserves:`, `Mutates:`, `Notes:`, a few inline and
block comments, code labels, names for cells that have none, evidence and open questions citing
fact ids, optional `rc64 propose` actions, findings) passes the free checks before anything is
written: every `rc64 set` validator in one pass, the header against the computed ABI
(`requires_missing`, `exit_unstated`), terminology, citations, claim checks (`claim_unreached`:
a ROM routine or chip register named but not reached; `profile_contradicts`: a drawing, sprite or
sound purpose nothing it reaches can do; `algorithm_contradicted`), the comment-against-KB
check (`kb_contradicted`: "hires" at a store that turns multicolour on, "disables interrupts" at
one that enables an IRQ; `kb_value_unknown`: a mode claim where the value is unknown, unless the
comment is a `???` hypothesis; `kb_wrong_rom_call`; `technique_uncited`: a technique such as a
sprite multiplexer named without a `kb:topic:`, `kb:snippet:` or `algorithm_match` citation),
proposals (`proposal_refused`: the same guards `rc64 propose` runs, so a citation that does not
touch the subject is caught before writing) and denied URLs.
On tier medium and above (or with proposals) the `claim-verifier` subagent checks the meaning;
a `disagree` verdict counts as a failure on the ladder. `write` stores a draft version (status
`draft`, the `ai` block with version, key, verdict, claims and history), refuses a name taken back
from the history without new evidence (`flip_back`), re-queues the callers when the meaning
changes (register sets, exits, the purpose's verb; a rename does not), logs open questions to
`.rc64/ai/unknowns.jsonl` and findings (game variables, techniques, oddities, cut content,
bugs) to `.rc64/ai/findings.jsonl`, and files proposals. `rc64 set block <id> <ins> <text>`
writes a block comment by hand; `rc64 set status final` is refused (a confirmation sets it).

Before the routine pass, `rc64 ai brief` (the `program-brief` subagent, one call) turns the
overview, the research, a digest of program facts and `TERMINOLOGY.md` into `_program.brief` and
`docs/BRIEF.md`: what the program is, rules and controls, vocabulary, phases, main loop and
interrupt map, things to watch, every line citing `overview`, `research:N` or fact ids (web
leads marked). Every routine packet carries the brief; a new brief version re-asks no routine
(the key leaves it out, the record keeps the version it saw).

The packet's KB layer is `rc64 kb digest`: one decoded line per chip register, ROM entry or
vector the routine touches and per value the state facts give (`$0811 write $D016 SCROLX = $18:
MCM on, 40 columns, XSCROLL 0`, read-modify-writes as the bits they set and clear, `value unknown
at $XXXX`), the topics whose triggers fire, and the topics, re_signals and snippets the touched
addresses link, strongest first. The packet key carries the hash of every selected KB entry, so
a KB change re-asks only the routines that use it. ROM entries are named only where the ROM is
banked in at the access.

After the lines, the digest's `techniques` part matches the routine's code features (registers
written and their values, read-modify-write bits, fields stepped through, ROM calls, vectors
set) against every KB snippet, assembled and analysed by rc64 itself, and against the
`re_signals` of the address records and topics read as structured patterns
(`kb/tables/techniques.json`). Rare features weigh more
than common ones; each match has a computed strength (0-1, never a model's word), its reasons
and links. `strong` matches are offered as the likely technique, `weak` ones as links, and with
none the analyst looks the technique up. Nothing is capped. In a routine packet the matches sit
between markers the answer key leaves out; the key records the strong matches' KB entries
instead, so only routines whose strong matches change are asked again, and each written answer
keeps the entries it was offered (`ai.techniques`). A technique stated as fact in an answer while
its match is weak or absent is refused (`technique_unsupported`); hedged ("looks like", `???`)
it passes. Every `kb:` citation must name an entry the claim is about (`kb_cite_unknown`,
`kb_cite_unrelated`, `kb_cite_wrong_entry`), and every chip or ROM address an answer names, in
the digest or not, must have a KB record (`kb_no_entry`) and match the symbol written beside it
(`kb_address_mismatch`: `CHROUT ($FFE4)`). Labels an analysis took from drafts appear in packets
under the names the tools give them, so a packet does not change when `rc64 analyze` runs.

Checks that do not share the analyst's view, each one small answer at the tier `checks` in
`tiers.json` gives: `second` asks a `routine-namer` to name the routine again from the analyst's
packet less the routine's own names and grades the two namings from their words (`same`,
`close`, `differ`; verbs of one act such as draw and render count as one). A `differ` reopens the
task one tier up; a second one goes to the architect queue (`.rc64/ai/architect.jsonl`) and the
draft stands. `blind` names the routine from its code with every given name taken out; `predict`
asks a `behaviour-predictor` which chips and areas the routine reads and writes, whether it calls
the ROM, loops and returns, from its names and comments alone, and grades that against the facts
of the routine and its callees (an area a deeper callee touches may be predicted; `returns` means
an `RTS` back to the caller). Their `differ` goes to the architect queue only. The check packets
are sealed: written outside the workspace, so the agents have nothing of it nearby. A caller whose
evidence contradicts a callee's draft files a `callee_draft` finding (or `rc64 ai routines
feedback`), which re-queues the callee with the finding in its next packet.

Packets show every instruction (a part header every 120); a packet larger than one read is
written as `packet.txt`, `packet.2.txt`, ... (`rc64 show routine --part all` prints the whole
listing). The settle runs re-queues to a fixpoint: `rc64 ai routines settle` lists what is left
(no round count; routines waiting at a model not allowed, given up, or sent to the architect as
a cycle, where a re-queued answer takes back an earlier name or meaning without new evidence, are
not left). Unattended, `rc64 ai batch run` runs `claude -p` sessions of `/re-routines`, a
batch of routines in queue order at a time, until the fixpoint; a usage limit stops it cleanly (exit 5, or `--wait` to wait for the
reset) and the next run resumes from the workspace's state, recording answers an interrupted
session left (`pending_answer`) instead of asking again. Hooks are optional: `rc64 hook settings`
prints the Claude Code settings that install them (answer checks on write, the gate on stop, the
status on start, the fetch deny list and the sealed-read guard, which holds each sealed agent to
its own question's directory); rc64 never writes a settings file.

Every branch target inside a routine gets a name from the routine's answer (`code_labels`); an
answer that leaves one is refused. A routine answered before that rule is asked for the missing
names only (`rc64 ai routines labels`), not again as a whole.

A tool change moves packet keys, but a moved answer is not asked again blindly: `packet` triages
it against the packet it was asked on (kept by key in `.rc64/ai/packets/`). A change only in
context the answer does not rest on, or in wording, carries the answer to the new key (stored as
`carried`, with the diff and the reasons, no call); a change to its own facts or a callee's
meaning asks again, from the tier the earlier answer earned; anything between asks the
`change-judge` agent one cheap question (Opus low) whose `no` carries. Checks are carried while
what they read of the answer is unchanged. `rc64 ai reask` (and `rc64 ai batch run`, first)
states a round's calls and tokens, with the share the triage saves. The overview, brief and pokes
are triaged the same way: they are asked again only when the program's own evidence they rest on
changed (the strings and screens an overview cites, the pokes packet's game variables and
cells); a cited fact that no longer exists is dropped with the open question it alone held, and
a fresh `unidentified` never replaces an earlier guess made on the same strings and screens.

What the AI could not settle is kept as review items (`rc64 ai routines review`, derived from the
recorded answers with no model call): `REJECTED` claims a check or the verifier refused (in the
header's last section, `Review:`, or as `// REJECTED:` lines above their instruction) and
`CANDIDATES` names tried (in `build/orig/` only). When only comments, blocks or header items were disputed and a second
naming agrees, the label and purpose are written as a partial draft; the routine stays queued for a
better answer. Open items are listed in `docs/REVIEW.md`.

```sh
uv run rc64 ai brief packet work/demo                      # then record / write / show, as overview
uv run rc64 ai overview triage work/demo [--from KEY] [--answer F]  # a moved overview, brief or pokes answer
uv run rc64 kb digest --routine r:\$0810 -w work/demo       # the KB layer of a routine (--json)
uv run rc64 ai routines queue work/demo                    # callee-first: wave, state, tier
uv run rc64 ai routines packet r:\$0810 work/demo --json   # packet, key, hit / ask, tier, verify
uv run rc64 ai routines check work/demo --answer answer.json   # the free checks (exit 1 refused)
uv run rc64 ai routines record r:\$0810 work/demo --answer answer.json --agent ID [--verdict V]
uv run rc64 ai routines write r:\$0810 work/demo          # from the store (cache or replay)
uv run rc64 ai routines show work/demo                     # every routine with an answer
uv run rc64 ai routines second r:\$0810 work/demo          # packet, key, tier; --answer FILE grades it
uv run rc64 ai routines blind r:\$0810 work/demo           # the same for the naming from code alone
uv run rc64 ai routines predict r:\$0810 work/demo         # the same for the behaviour prediction
uv run rc64 ai routines feedback r:\$0900 work/demo --from r:\$0810 --text T --cites 'ins:$0812'
uv run rc64 ai routines checks work/demo                   # latest check per routine, architect queue
uv run rc64 ai routines requeue r:\$0810 work/demo --why "its listing was cut"   # ask again, saying why
uv run rc64 ai routines triage r:\$0810 work/demo [--answer F]   # a moved answer: carry, question, re-ask
uv run rc64 ai routines labels work/demo --list            # routines with unnamed branch targets
uv run rc64 ai routines labels r:\$0810 work/demo          # the labels question; --answer FILE stores and writes it
uv run rc64 ai batch run work/demo --pass labels           # the same, unattended
uv run rc64 ai reask work/demo [--pass routines|variables]  # a re-ask round's estimate, with triage
uv run rc64 ai routines settle work/demo --allow-models opus-5.5   # what is left; `fixpoint` when none
uv run rc64 ai batch run work/demo --allow-models opus-5.5 [--only IDS] [--wait]   # unattended
uv run rc64 ai batch status work/demo                      # batches, stops, what is left
uv run rc64 ai routines review -w work/demo                # review items, partial answers, docs/REVIEW.md
uv run rc64 ai routines review r:\$0810 -w work/demo --resolve ID --why "..."   # resolve one item
uv run rc64 hook settings                                    # the hooks' settings snippet (not installed)
uv run rc64 show routine r:\$0810 -w work/demo --part all  # every instruction of a long routine
```

### The routine library (`rc64 ai library`)

Routines named and checked in finished programs reach the routine pass of later ones as leads.
The library is one JSON document outside every workspace: per routine its shape hash (the
`routine_shapes` listing: operands outside the routine masked), the hashes of its
four-instruction windows and its callees' shapes, and the name, purpose and header written for
it, with the checks behind them and the program it came from (`authority: inferred`). It holds no
program bytes or listings (its prose may name an address). Its path is `--library`, else `RC64_LIBRARY` (`off` turns it
off), else the workspace's pin (`rc64 ai library use`), else
`~/.local/share/rc64/routine-library.json` when that file exists.

A routine matches an entry from another program as `exact` (same shape and callee shapes),
`shape` (same shape, other callees) or `near` (lengths within a quarter, at least twelve
instructions, at least 0.6 of the windows shared, immediates and in-routine offsets aside);
shapes under four instructions never match. The packet shows each lead between markers the
answer key leaves out (the key lists the leads' ids, grades and name hashes): a lead from another
program, to check against the facts. `lib:<id>` cites one, always beside a fact id
(`library_only_cite`); the second naming never sees it. `add` takes a finished program's standing
routines (not partial answers, a second naming that differs, names the architect queue disputes,
a verifier's `disagree`), stores their text with today's names (a claim or header item that
still holds a tool's name is left out and counted), replaces its earlier entries (a renamed one keeps its history, one that
no longer stands is retired) and records whether its answers agreed with the leads it was
offered; a lead disputed more than agreed is shown last as `DISPUTED`.

```sh
uv run rc64 ai library add work/demo --library lib.json     # a finished program's routines in
uv run rc64 ai library match work/other --library lib.json  # each routine's leads and grades
uv run rc64 ai library show --library lib.json [--id ID]      # programs and entries, or one entry
uv run rc64 ai library retire ID --why "..." --library lib.json   # take a wrong entry out
uv run rc64 ai library use lib.json work/other              # pin a workspace to a library (or off)
```

### Variables and pokes (`/re-variables`, `rc64 ai variables`, `rc64 ai pokes`)

The fourth AI pass, after the routines. `/re-variables` names every variable
cell by group (16-bit partners, the bytes an add carries through and cells used by exactly the
same routines go together), one fresh `variable-namer` subagent per group with a deterministic
packet: each cell's profile, its numbered lifetime webs (instruction level: `site_webs`), its readers and writers with their draft names and every access site as
a listing excerpt. A cell whose uses never share a value (more than one web) gets a name per
web, rendered as KickAssembler `.label` aliases at that web's instructions (bytes unchanged);
a truly shared cell keeps one name and the list of its uses as its header. A KB system cell the
program uses as such (the IRQ vector, a KERNAL variable it only reads) is never asked: `queue`
and `write` give it the KB's name (`CINV`, `CINV_hi`). Game variables
(lives, score, level, energy, time, player) go to the findings log. Then the `cheat-finder`
derives pokes from the code: per game variable a `set` poke (an init immediate or the cell) and
a `patch` poke (whole instructions turned into `NOP`), interesting pokes, and every web poke of
the research. `rc64 ai pokes test` runs each on VICE (rc64 starts VICE on a hidden display
through the probe; agents never do) beside a baseline, decides `confirmed`, `refuted` or
`unconfirmed` from the observed steps (a test that cannot fail, such as avoiding the call a
patch removes, is refused), saves the pictures to `docs/pokes/` and stores each run
so a replay never starts VICE; `rc64 analyze` then gives the observed `probe_result` records.
A run's time limit grows with its frames; a run cut short gives no verdict. When a baseline
never exercises what its test watches (the profile's scripts never reach that part of the
program), the test runs again under the workspace's own script files,
`.rc64/input/scripts/NAME.json` (the input script format plus `frames` and a `note` on how it was
made; for Archon `{"frames": 8000, "events": []}` lets the demonstration play a fight).
`_program.pokes` holds the structured record for the docs and the README cheat sheet
(`docs/POKES.md`).

```sh
uv run rc64 ai variables queue work/demo                        # groups, tier, state, written
uv run rc64 ai variables packet 'cell:$00FB' work/demo --json   # packet, key, hit / ask, tier
uv run rc64 ai variables check 'cell:$00FB' work/demo --answer answer.json
uv run rc64 ai variables record 'cell:$00FB' work/demo --answer answer.json --agent ID
uv run rc64 ai variables write 'cell:$00FB' work/demo          # from the store (cache or replay)
uv run rc64 ai variables triage 'cell:$00FB' work/demo [--answer F]   # a moved answer
uv run rc64 ai variables show work/demo [--group 'cell:$00FB']  # game variables, or a group
uv run rc64 ai batch run work/demo --pass variables [--only IDS] [--wait]   # unattended groups
uv run rc64 ai pokes candidates work/demo                       # init stores, steps, tests (facts)
uv run rc64 ai pokes packet work/demo --json                    # key, hit / ask / skip, tier
uv run rc64 ai pokes record work/demo --answer pokes.json --agent ID
uv run rc64 ai pokes write work/demo                            # _program.pokes, docs/POKES.md
uv run rc64 ai pokes test work/demo                             # VICE tests (or from the store)
uv run rc64 ai pokes show work/demo
```

### Data (`/re-data`, `rc64 ai data`)

The fifth AI pass, after the variables. `/re-data` describes every data group
(consecutive objects of one family, graphics, text, tables or streams, that share an accessor
routine or have none), one fresh `data-labeller` subagent per group with a deterministic packet:
each object's extent, static kind and preview guess, its bytes as sprite frames, glyphs or hex,
decoded strings, every access site with its index values, address loads, VIC facts, copies and
streams, and the program's colour-register stores with their values. The answer settles a
label, purpose and house-style data header per object, its kind, graphics mode, colours (each
cited to the store that sets it, checked against the stored value), the charset a screen is
drawn with, animation frames, whether a string is shown, a table's element meaning and game
variables, a decoded format (byte value to meaning, also written to `_formats`) and cut
content. The settled view is the object's `asset` field: `rc64 build` redraws `docs/assets/*.png`
from it (a table settled as sprites gains a picture, a false charset loses one) and shows
settled strings as text in `docs/ASSETS.md`. A game-variable table (a per-side life) becomes a
pokes candidate (init stores, steps, tests) for the cheat-finder. `rc64 ai data cut` gathers code
nothing reaches, text never shown and table entries never indexed, with evidence, into
`_program.cut_content` and `docs/CUT-CONTENT.md`.

```sh
uv run rc64 ai reask work/demo --pass data                      # the round's estimated calls
uv run rc64 ai data queue work/demo                             # groups, kinds, tier, written
uv run rc64 ai data packet 'data:$2000' work/demo --json        # packet, key, hit / ask, tier
uv run rc64 ai data check 'data:$2000' work/demo --answer answer.json
uv run rc64 ai data record 'data:$2000' work/demo --answer answer.json --agent ID
uv run rc64 ai data write 'data:$2000' work/demo                # from the store (cache or replay)
uv run rc64 ai data triage 'data:$2000' work/demo [--answer F]  # a moved answer
uv run rc64 ai data show work/demo [--group 'data:$2000']       # game-variable tables, or a group
uv run rc64 ai data cut work/demo                               # _program.cut_content, the doc
uv run rc64 ai batch run work/demo --pass data [--only IDS] [--wait]   # unattended groups
```

### Architecture (`/re-integrate`, `rc64 ai architect`)

The whole-program pass, after the data pass. `/re-integrate` first settles what
the earlier passes left (`rc64 ai architect queue`: routines and variable or data groups whose
packets moved since they were answered, re-queued routines, the architect queue of namings that
disagreed twice and settle cycles) through the triage, then runs one `program-architect` call on
a deterministic whole-program packet (the overview, `TERMINOLOGY.md`, every routine's draft, the
state machines and dispatch tables with their targets' names, the named variables and data, the
program digest, the KB layer per subsystem, the words the house style questions). The answer
picks a few big code modules with reasons (every routine in one; one or two for a small
program, at most seven), names the main loop and each state machine's states (UPPER_SNAKE), maps the interrupt handlers per phase, adds terms, renames what breaks the
vocabulary and settles the queue items. It is written as `_program.architecture`, each
routine's `module`, the renames (the old name kept in `name_history`; prose under it shows the
new one), `TERMINOLOGY.md` and `docs/ARCHITECTURE.md`. A rename re-asks nothing. The overview
packet carries the same KB layer (outside its key), and the overview record keeps it per
subsystem (`kb_layer`, `docs/OVERVIEW.md`).

```sh
uv run rc64 ai architect queue work/demo                        # the reconciliation set
uv run rc64 ai reask work/demo --pass both                      # what settling it costs
uv run rc64 ai architect packet work/demo --json                # packet parts, key, hit / ask, tier
uv run rc64 ai architect check work/demo --answer answer.json
uv run rc64 ai architect record work/demo --answer answer.json --agent ID
uv run rc64 ai architect write work/demo                        # from the store (cache or replay)
uv run rc64 ai architect triage work/demo [--answer F]          # a moved answer
uv run rc64 ai architect show work/demo
uv run rc64 ai batch run work/demo --pass integrate [--wait]    # unattended
uv run rc64 ai batch carry work/demo [--pass routines|variables|data|all]   # write what is stored or carried; no model
```

`rc64 lint work/demo` reads the rendered source as a reader would and exits 1 on any fault: a
tool name that has an answer or a KB name, a raw address the KB names, prose naming a label that
does not exist, a tool note repeating an analyst's comment, one entry's name indexed over a record
array, a chip register not named as one, a name with an address in it, an object written as
something else than an answer settled it to be, and in a finished program (every routine has an
answer) bytes nothing explains or a file under `unprocessed/`. The last line counts the tool names left by kind (`unused`: names no line uses). Every AI
skill runs it before it finishes.

### The docs (`/re-docs`, `rc64 ai docs`, `rc64 ai claims`)

After the whole-program pass, one `doc-writer` call per prose doc turns the findings log and the
AI records into `docs/WORKINGS.md` (each system in plain words, the order a frame runs, the rules
as the code has them), `docs/INTERESTING.md` (the cleverest parts with the lines of source that do them, what the code
shows of its developer, tunable tables with their original bytes,
unused features), `docs/BUGS.md` (bugs a player sees, ones they probably won't, suspected ones
and findings dismissed) and, last, `docs/README.md` (what the program is and the list of docs).
Every claim cites; every behaviour claim and bug carries a test that rc64 runs on VICE through
the probe (an input script, frames, watches, an expectation, overrides for a forced test), and
rc64 labels each claim Observed, Code or Conclusion from its test and its cites. A refuted test
sends the doc back once (a fix round); a claim refuted again moves to the page's "Still open".
`docs/CHEATS.md`, `docs/PATTERNS.md` and `docs/SOURCE_GUIDE.md` are written with no model.

```sh
uv run rc64 ai findings work/demo [--kind bug] [--json]         # the findings log as it stands
uv run rc64 ai docs plan work/demo                              # each doc's state, calls, tokens
uv run rc64 ai docs packet workings work/demo --json            # packet parts, key, hit / ask
uv run rc64 ai docs check workings answer.json work/demo
uv run rc64 ai docs record workings answer.json work/demo --agent ID
uv run rc64 ai docs write workings -w work/demo                 # from the store (cache or replay)
uv run rc64 ai claims test work/demo [--doc workings]           # every claim's test on VICE
uv run rc64 ai docs write --static -w work/demo                 # CHEATS, PATTERNS, SOURCE_GUIDE
uv run rc64 ai docs show work/demo
uv run rc64 ai docs triage-workings work/demo [--answer F]      # a moved answer
uv run rc64 ai batch run work/demo --pass docs [--wait]         # unattended
```

### The bug hunt (`/re-bugs`, `rc64 ai bugs`)

Before the docs, rc64 looks for bugs on purpose. Seven kinds of static signals are computed from
the facts (an index past its table, a read before any write, a counter that wraps, a state no
handler takes, a stale patched operand, a cell shared with an interrupt, an assumed flag), each
with a strength from 0 to 100. One `bug-analyst` call per routine at or above the threshold
answers each signal; every bug is then run on VICE, with the program's own input first and a
forced state second. A bug no run shows is listed as suspected.

```sh
uv run rc64 ai bugs signals work/demo                           # the leads, no model
uv run rc64 ai bugs plan work/demo [--routines R,...]           # routines, calls, tokens, runs
uv run rc64 ai bugs packet '$1234' work/demo --json
uv run rc64 ai bugs check '$1234' answer.json work/demo
uv run rc64 ai bugs record '$1234' answer.json work/demo --agent ID
uv run rc64 ai bugs write -w work/demo                          # from the store
uv run rc64 ai bugs test -w work/demo                           # natural run, then forced
uv run rc64 ai bugs show work/demo
uv run rc64 ai bugs triage '$1234' work/demo [--answer F]       # a moved answer
uv run rc64 ai batch run work/demo --pass bugs [--wait]         # unattended
```

### Sound export (`/re-sound`, `rc64 ai sound`)

After the decompile and the docs, one `sound-exporter` call (Opus, high effort) finds every tune
and effect from the packet (the routines that write the SID with their listings, the routines
that start sounds with their call sites and argument values, the data they read, the free
memory) and writes the inventory, the track order (intro, in-game, outro, other music, then
effects: player, enemies, world, menus), a reference recipe per track (the program's own calls on
its own image) and a converter: a standard-library Python script that reads the program's 64 KB
image and writes one multi-song PSID (the program's player and data with a small 6502 wrapper
whose init takes the song in A). A program that never writes the SID is `silent`: no task, no file.

```sh
uv run rc64 ai sound packet work/demo --json        # packet parts, answer and converter paths, key, tier; or silent
uv run rc64 ai sound image work/demo --out image.bin   # the 64 KB image a converter reads
uv run rc64 ai sound check work/demo --answer answer.json   # converter.py beside it; isolated run, proof on rc64's machine
uv run rc64 ai sound writes work/demo --answer answer.json --song 3 --out w.json  # a track's reference SID writes per frame
uv run rc64 ai sound record work/demo --answer answer.json --agent ID
uv run rc64 ai sound write work/demo                # from the store: resources/<program>.sid and the rest
uv run rc64 ai sound prove work/demo                # every song against its reference on VICE (hidden display)
uv run rc64 ai sound live work/demo --script idle --frames 3000 [--until 2 5] [--backend vice]   # the songs against the program on its own
uv run rc64 ai sound show work/demo
```

`write` puts `resources/<program>.sid`, `<program>.tracks.md` and `.tracks.json` (the format has no
names per song), `<program>.songlengths` (HVSC form), `<program>_sid.py` (the converter, kept so the
file can be rebuilt) and `docs/SOUND.md` (the player, its data format, the inventory, the proof).
The proof compares, per song, the SID state after init and every frame's ordered SID writes of the
exported song against the program's own code; differences are listed in `.rc64/ai/sound/proof.json`
and the docs, never hidden. A recipe may hold stores (`set`, each citing the program's own store)
for sounds started inline. `live` checks the recipes: the program runs with no harness and each
song is looked for in what it wrote.

### The final rewrite (`/re-rewrite`, `rc64 ai rewrite`)

The last look at every name and comment, after the whole-program pass and before
the bug hunt, the docs and the sound export, which then use the final names. One `module-rewriter` call
per architect module and one for what they share (and one for prose docs written before it): each reads its part of the
readable source whole, with the whole-program summary, and answers with edits only (names, purposes,
headers, comments, a data object's kind or elements, a second name for another use of a cell, moves
to another module, the file header). The free checks and the byte gate run before anything is
written; bytes the tools cut into several objects are written as the one table they are, a row of it
to a line (`tables`); names become `final`; the write is an overlay, so no earlier answer's packet moves and a
replay needs no call. A tool name that cannot be settled stays only with its question in the AI
unknowns.

```sh
uv run rc64 ai rewrite queue work/demo                          # contexts, what each has to settle
uv run rc64 ai rewrite estimate work/demo                       # calls and tokens left
uv run rc64 ai rewrite packet sound work/demo --json            # packet parts, key, hit / ask / carry
uv run rc64 ai rewrite check sound answer.json work/demo        # free checks and the byte gate
uv run rc64 ai rewrite record sound answer.json work/demo --agent ID [--reopen REASON]
uv run rc64 ai rewrite write -w work/demo                       # every context the store answers
uv run rc64 ai rewrite status work/demo                         # then analyze, build, docs, verify
uv run rc64 ai batch run work/demo --pass rewrite [--wait]      # unattended
uv run rc64 style tools work/demo                               # tool names left, source and docs
```

### Every open question answered (`/rc64 <input> --deep`, `/re-answer`, `rc64 ai questions`, `rc64 ai look`)

Before the deep rewrite, in the same option: the finished program has no unknowns left.
rc64 collects every question, `???`, unknown and hedge from the records, the pages and the source, each once
with all its places, and closes for free what a later record answers. One `question-answerer` session
with the whole program in view answers the rest: from the code, then by running the program and looking,
then from published sources (searches hold only the program's own words). Each question ends `settled`,
with a proof, or as a `best_guess`, with what was tried and the words "most likely". The answers
correct the names, comments, terms and early pages where the questions stood, as an overlay below the deep
rewrite, so no earlier answer moves. The deep rewrite does not start while a question is open, and no later
pass may leave one. Over a deep rewrite that is there already, only what the answers changed is read again.

```sh
uv run rc64 ai questions collect work/demo                      # every question, its places, what is closed (free)
uv run rc64 ai questions packet work/demo                       # the packet, its estimate, what is left
uv run rc64 ai questions check answers-1.json work/demo         # every check and the byte gate
uv run rc64 ai questions record answers-1.json work/demo        # check, store and write
uv run rc64 ai questions session work/demo --agent ID           # log the tokens, check the searches
uv run rc64 ai questions write work/demo                        # write what the store holds
uv run rc64 ai questions status work/demo                       # how they ended, what is left
uv run rc64 ai questions show work/demo                         # every answer with its proof
uv run rc64 ai look work/demo --script joystick --at 100,300 --sprite 3   # pictures at two moments; one sprite alone
uv run rc64 ai look work/demo --script fire --at 400 --watch C000-C003 --force 0085=01@200
```

A look runs on VICE behind the hidden display, is stored, and replays without it; `--quick` uses rc64's own
machine to find the moment and proves nothing.

### The deep rewrite (`/rc64 <input> --deep`, `/re-deep`, `rc64 ai deep`)

An optional last rewrite for a program you care about, after the final rewrite and
before the bug hunt, the docs and the sound. Off by default: one `deep-rewriter` session reads the
whole program at once, with its findings, answered questions, terms and confirmed names, and then refines
it file by file. Each file's answer passes the free checks, the house style and the byte gate before
it is written. A confirmed name, a `???` or words a finding rests on go only with a line of the code
cited. The write is a second overlay, so no earlier answer moves. A program that does not fit the
model's window is refused with the numbers, never cut. A resumed run keeps the choice; `--no-deep`
takes it back. The model is the `deep` setting under `passes` in `tiers.json` (Opus 5.6
at high); `--deep-tier fable-5.2:xhigh` or `--deep-tier hard` puts another in its place.

```sh
uv run rc64 pipeline run work/demo --deep [--deep-tier opus-5.6:high]   # in the whole run
uv run rc64 ai deep packet work/demo                            # the packet, its estimate, what is left
uv run rc64 ai deep check planes answer.json work/demo          # one file's answer: every check
uv run rc64 ai deep record planes answer.json work/demo         # check, store and write it
uv run rc64 ai deep session work/demo --agent ID                # log the session's tokens, once
uv run rc64 ai deep write -w work/demo                          # write what the store holds
uv run rc64 ai deep changes work/demo                           # every change, what stood before and why
```

### Clean source (`rc64 clean`)

The exact source holds everything that was in memory. `rc64 clean` makes a second one from it without
what is not the program's, and calls no model. `/rc64` runs it after every other stage.

```
uv run rc64 clean work/demo            # what a crack left; with a run started --deep, all that nothing uses
uv run rc64 clean work/demo --deep     # also unexplained bytes, filler, start values nobody reads, dead code
uv run rc64 clean work/demo --undo     # the exact source at the root again
```

- The workspace's root holds the clean source, `exact/` the exact one, which still passes the byte gate.
  `rc64 verify` checks both; `rc64 lint` reads the clean one, and reports as `removed` a name or a word
  about what went.
- A piece goes only when nothing in the code that stays reaches it, no script's run uses it, and the
  program runs in step without it: overwritten twice with other values, then assembled with its pieces
  closed up, on rc64's machine and on VICE (`--no-vice` leaves the last out). What fails stays, with a
  line that says who uses it.
- Scenes no input reaches (a level's end, a lost life) are run as well: where a confirmed test of the
  documents set a byte to get there, the same byte is set in the original and in the clean program.
- Instructions a crack had overwritten hold their own bytes again. What the program's authors left
  unused goes too with `--deep`, explained or not; `exact/` keeps it. An explained thing that no answer
  calls unused stays, listed with the reason.
- In a cartridge nothing moves: the places of what went are blank, and the cartridge keeps its size.
- `docs/REMOVED.md` lists what went, the evidence, the tests and what no test ran.

### Numbers by name (`/re-values`, `rc64 ai values`)

`cmp #$0D` becomes `cmp #OBJECT_BATTLESHIP`. One session per program reads the finished source, in which
every plain number carries its address, and answers groups of names, each with the instructions and table
bytes that mean it: the same number is something else elsewhere, so nothing is replaced by value. rc64
checks every use against the byte that is there. `src/const.asm` holds the definitions. Colors, tables of
addresses, character set bits and an index compared with a chip's register (`cpy #RASTER-SP0X`) are named
without a model, from what the code does with them.

The same answer writes the tables as what they are, each line checked against the program's bytes:

```
txt__fast:
    bottom_row_text("FAST")                        // text in the program's own character codes
    .byte 32, WHITE                                // a run and its color
    .word turtle_shape_list + 3*8                  // an address
    .byte chars_for_set(3, 1)                      // two values in one byte
    .for (var i = 0; i < OPENING_COUNT; i++) {     // rows that follow a rule
        .byte <(OPENING_FIRST_X + i*OPENING_SPACING)
    }
```

A character is a slice of a picture. The answer says which characters the program puts together, and the
source shows the picture whole above them, turned pieces and pieces of other tables included; a run of
empty characters is one `.fill`:

```
    // a frog that got home:
    //   ##  ######    ######  ##
    //   ...
    .byte %11111111                                // 3333   shape 0: top left
```

A sprite the program keeps without its empty lines, behind a byte that counts them, is written line by line
like a whole one. Code that reaches into a table says which entry and which field, and a table of addresses
the name of each place it leads to:

```
    lda data__movement_list+SPRITE_BRUSH*SPRITE_RECORD_SIZE+MOVE_CONTROL       // was data__movement_list+82
    .word data__player_animation_list                                          // was data__animation_list+16
```

Music is written event by event. The answer says which table holds the notes and how the events of a tune read;
rc64 finds each note by its pitch and writes every event from the bytes that are there. A command, instrument
or length has a constant, a rest says it is one:

```
    .word 452, 479, 507, 537, 569, 603, 639, 677, 718, 760, 805, 853                // A0 to G#1
    .byte PLAY_PULSE_48, NOTE_F2, PLAY_TRIANGLE_48, NOTE_F4, PLAY_REST_24, 0         // was $29,$14,$05,$2C,...
```

A picture kept as rows of bytes (a mountain drawn line by line) is shown the way the screen shows it, also when
the program keeps its lowest line first or its bytes from right to left. Sprites, characters and such pictures
are written to files of their own, which a release has in `assets/`.

Every number in the code that is no plain step, mask or chip setting, and every table of plain numbers, is
named or kept for a stated reason: an answer that passes one over is refused.

```
uv run rc64 ai values packet work/demo --json      # hit, or ask: one value-namer session
uv run rc64 ai values check work/demo --answer answer.json
uv run rc64 ai values record work/demo --answer answer.json --agent ID
uv run rc64 ai values write work/demo              # from the store: _program.values
uv run rc64 ai values show work/demo               # the groups
```

### Release (`/re-publish`, `rc64 publish`)

Turns a finished workspace into `output/<name>/`: the directory that is pushed to GitHub, for somebody
who has never heard of rc64. What it holds is written down in one place,
[RELEASE-LAYOUT.md](RELEASE-LAYOUT.md); publish refuses whatever differs. Nothing is
uploaded.

```
uv run rc64 ai publish packet work/demo --json     # hit, or ask: one release-editor call (opening, controls, captions)
uv run rc64 ai publish record work/demo --answer answer.json --agent ID
uv run rc64 ai publish write work/demo             # from the store: _program.publish
uv run rc64 publish work/demo                      # makes, checks, proves on VICE, then moves it to output/<name>/
uv run rc64 publish work/demo --draft              # an unfinished program: work/demo/release/<name>-draft/, says what is missing
uv run rc64 publish --check work/demo            # check a release that is there again
uv run rc64 workspace move work/demo work/demo   # an old workspace out of the way, its own paths following
```

- `run.asm` packs what `main.asm` gives when that cannot be opened as it is (it reaches `$D000`, has no
  BASIC line, or was taken from a running machine; then it also sets what the program needs at its
  start). The program is git-ignored: publish builds a copy with the README's lines, adds everything
  with git, and refuses when a program or a build product would be pushed.
- Exit 1 with the list when the program is not finished, and when a check finds something: a file with
  no place in the layout, an open question or something called unknown, a dead link, a private path, a
  tool name or an address in the source, a build that differs, a program that does not run as the
  original does. What a crack left and could not be shown to be free to go is named.
- Only what publish made, unchanged, is ever replaced in `output/`; its `.git` stays.

### Known players, packers and library routines

`rc64 analyze` matches byte signatures against the program before anything else names it. A
match is a `signature_match` record; the entries a signature declares (a player's `init` and
`play`) are walked as inferred code and labelled `<name>_<entry>`, and `rc64 status` prints
`signatures: 1 player (GoatTracker_V2.x)`. The shipped table (`kb/tables/signatures.json`) holds
only signatures written for this project (six players and one packer so far). Two settings add more:

```sh
export RC64_SIDID_CFG=~/sidid/sidid.cfg     # SIDId's signature file, read in place, never copied
export RC64_SIGNATURES=~/my-signatures.json # a table of your own, in the format of kb/tables/signatures.json
uv run python tools/sidid.py tune.sid --cfg ~/sidid/sidid.cfg   # the same matcher on one file
```

Per workspace, the same paths can go in `.rc64/project.json` under
`"settings": {"signatures.sidid_cfg": "...", "signatures.table": "..."}`. A file that is missing
or has a bad line gives a warning and the analysis runs on the rest.

### State machines, command streams and offset tables

Three kinds of indirection are followed without a trace or a model, and `rc64 status` counts
each:

- `state machines: 1 table (derived 0, inferred 1)`. A cell that a `JMP (cell)` jumps through,
  filled from an address table (`LDA tbl,Y / STA cell / LDA tbl+1,Y / STA cell+1`), gives one
  target per table entry, and a variable tested by a `CMP #n / BEQ` chain gives one handler
  per value. The table is as long as its index can prove; when nothing bounds the index, the
  entries that look like code are walked as inferred code.
- `command tables: 1 (6 of 7 commands counted)` and `streams: 4 objects, 22 bytes, 0
  conflicts`. A loop that fetches a byte and dispatches on it is an interpreter. Its commands
  get an argument count and an effect, and every stream its pointer starts at is decoded with
  them: music patterns, scripts and the word lists between them become data objects with
  exact ends. A command whose handlers disagree on the count stops the decode; settle it with
  `rc64 propose format <stream> --grammar '{"commands": {"$80": {"args": 1}}}' --evidence
  command_table:<site>`.
- `offset tables: 2 extents, 432 bytes`. A pointer built as a base word plus an offset word
  (sprite frames at `base + frame * 54`) bounds one extent per base, as long as the copy loop
  that reads through it.

### Graphics layouts and interrupts

Two passes turn the hardware setup into facts that every other pass reads:

- `vic_layout` records where the VIC-II can fetch from. A layout is the bank, screen base,
  character or bitmap base and modes that hold together after one store to `$DD00`, `$DD02`,
  `$D018`, `$D011` or `$D016` (or a table copied over them), so values that never share a state
  are never combined. Each layout names its context (mainline, or the handler that makes it: a
  raster split gives one layout per handler). Screens, charsets, bitmaps and sprite shapes get
  their kind from these records, and a graphics guess is dropped when it is off its alignment,
  under the character ROM, or `not in a selected VIC bank`. A register stored from a value the
  analysis does not know keeps that field unknown and is listed in `unknowns.json`.
- `irq_model` records every interrupt handler: its kind (IRQ, NMI, BRK), the raster line it
  arms (nine bits, from `$D012` and `$D011`), the handler it installs next, the sources it
  enables and acknowledges, how it exits and whether A, X and Y survive. Handlers that install
  each other form a chain with a schedule: a handler runs at the line armed by whoever
  installed it. The cells interrupt code writes are listed with the values written, so a main
  loop waiting on a flag the handler sets to 1 reads `{$00,$01}` there, not "unknown". A cell
  an NMI handler writes is unknown to mainline even under `SEI`. A pointer pair that mainline
  sets in two stores while an interrupt that uses it can come between them is an `irq_race`.

All bit meanings (which bits of `$D018` are the screen base, which bit of `$DC0D` is timer A)
come from the KB register sheet; a KB without a needed field stops the analysis.

### Data objects and their layouts

Eight splitter passes say what is inside the data the other passes bound, and `rc64 status`
counts the result (`layouts: 44 of 60 data objects described`, `previews: 3 of 3 graphics
objects`). None of them decides a kind: each splits what a sink, a copy, a VIC layout, a
signature or a detector guess already named.

| pass | what it describes |
| --- | --- |
| `split_sprites` | frames of 64 bytes, or of the stride an offset table proves (Archon's are 54) |
| `split_text` | strings with their terminator and encoding (PETSCII, screen codes, upper or mixed) |
| `split_charset` | glyphs, the part of a set a program really defines, tiles of several glyphs |
| `split_tables` | dispatch tables, pointer tables, records, parallel arrays, sines, note frequencies |
| `split_music` | the song data of a known player (see below) |
| `split_screen` | the 1000 screen cells, the 16 unused bytes and the 8 sprite pointers; copied screen and colour images |
| `split_bitmap` | bitmaps with their screen and colour parts, and pictures in a known paint format (Koala and others) |
| `split_packed` | a packed block, bounded by running its depacker on the sandbox |

`rc64 show data` prints one object with all of it: what bounds it, what it beat, the pieces
and groups inside it, the layout rows, its decoded strings and the call sites that select
each one (with the argument), and the first bytes.

```sh
uv run rc64 show -w work/mygame data '$18F0'
# d:$18F0  $18F0-$19E2  242 bytes  kind music  [derived]  dat_music_18f0
#   piece piece.music:$18F0  $18F0-$19E2  basis template  [derived]
# layout  [derived]  source split.music:$18F0
#   +0     $18F0  11 x 22 hex  ; one instrument
```

A graphics object also gets preview parameters, which the output passes draw from: stretches of
the object (`runs`), each with its own frame size, mode and colours and what they rest on (the VIC
layouts, what a profile run showed, the sprite editors' marker in a shape's last byte, frames
beside shown ones, a register with one value), the colours of a screen's cells and the charset it
is shown with, put together from the file and the character ROM where the program does that. An
unknown mode is called unknown and drawn in both readings. Bytes a copy moves before they are
shown are drawn once, as the program shows them, and bytes that are no picture get none: the
object's layout says why (`no_preview`). So profile a program (`rc64 profile`) before its analysis:
without a run many modes and colours are guesses.

**Known music players.** A matched player signature selects a layout template
(`kb/tables/player_layouts.json`): Rob Hubbard, GoatTracker 1 and 2, Future Composer 1.0,
DMC 4 and JCH NewPlayer 20. A template finds each structure (song table, tracks, patterns,
instruments, wave, pulse and filter tables, frequencies) from the player's own code, never from
a data offset, so a relocated tune fits. The result is then checked: the player's init and
play routines run on the sandbox, and if the player reads a byte no structure covers, the
whole split is marked `inferred` with an open question naming the address. A build whose code
the template does not fit is not split at all. Settings, in `.rc64/project.json`:

```json
{"settings": {"split.music_frames": 50,
              "split.packed_steps": 5000000,
              "split.player_layouts": "~/my-player-layouts.json"}}
```

`split.music_frames` is how many play calls the check runs, `split.packed_steps` caps a
depacker run (a run that hits it keeps only the block's start and asks), and
`split.player_layouts` (or `RC64_PLAYER_LAYOUTS`) adds templates of your own in the format of
the KB table.

**Data a program moves at start.** A loop that copies whole pages through two pointers is
recorded as one copy, and the bytes it moves take their meaning from how the copy is used:
sprites that are loaded at `$4400` and read only after they were moved to `$095D` are sprites
at `$4400`. A VIC window (the screen at `$4400`) claims none of the bytes that are moved out
of it first.

### What `rc64 build` writes

```
work/demo/
  main.asm               the imports, each with its title, and where the memory map is
  src/layout.asm         where each piece of the program lies in memory (below)
  src/io.asm             chip registers and ROM entries the program uses, named from the KB
  src/const.asm          named constants: entries, states, commands, counts; note and waveform names
                         and the macros of data written as commands
  src/variables.asm      cells outside the program, and every zero-page name, under the module
                         whose routines use them (then `shared`)
  src/<module>.asm       code and plain data, one file per module (below)
  src/resources.asm      includes every data file
  src/data/              sprites as binary rows with their picture, text as .text, known-player
                         music one row per line, charsets, bitmaps and screens as .bin
  unprocessed/           bytes not yet understood, in one file (unknown.asm), and snapshot RAM no
                         object covers (ram.asm); a few such bytes sit in the file around them. Gone
                         once every routine has an answer: `rc64 lint` reports what is left
  docs/assets/           copies for people: <label>.bin, <label>.png previews at 2x or 3x,
                         <label>.sid for a known player's tune
  docs/ASSETS.md         the gallery: every exported object with its facts and its picture
  build/manifest.json    every file written, its SHA-256, and one digest over the source
  build/linemap.json     the file and line of every byte, and the address of every label
  build/orig/            the orig (audit) tree: the same source with drift assertions, every
                         line's address and bytes, address lines and the memory map in main.asm,
                         with its own manifest.json and linemap.json
  build/main.vs          VICE labels, kept after a passing verify
  build/main.sym         KickAssembler symbol file (a module's labels in its namespace), likewise
  build/main.dbg         KickAssembler debug dump (Retro Debugger, C64 Debugger), likewise
  build/static/          `rc64 build --static` only: the facts alone, in readable form
  docs/                  the rest is written by `rc64 graph` and `rc64 docs`
```

The assembler reads `main.asm`, `src/` and `unprocessed/` only. Everything under `docs/` is for
reading: the build never reads it, but `rc64 verify` checks every file under `docs/assets/`
still holds the input's bytes.

One render writes two trees. The readable tree at the root is the source people read: no
original address in any comment, no drift assertion, no address column. Where a comment
names an address the house style flags (`the message at $A355`), it is written as the label
there or `label+N` (`txt__messages+9`); an address no label names stays and `rc64 build`
counts it. A label that nothing names (no operand, table or comment), that only a tool named,
at no routine entry and with no header, is not printed; the memory map keeps it. The orig tree
under `build/orig/` adds what an audit needs: every run of objects starts with `*=` (a segment
of `src/layout.asm` in the readable tree) and every object with a drift assertion (`.errorif * != $1234`), so an object that grows or shrinks by a
byte is an assembler error that names it, never a silent shift; every line that produces bytes
ends in its original address, and an instruction also in its bytes. Both trees assemble to the
same bytes, and `rc64 verify` checks both. A BASIC stub that is byte for byte what
`BasicUpstart2` writes is rendered as that macro call. A mode suffix (`lda.abs`) appears only
where the assembler would otherwise pick another encoding.

Inside a routine, a label that only the routine itself branches to, and whose name is a tool's
(`lbl_8d3a`) or only repeats the routine's (`return_from_draw_row`), is a KickAssembler
multi-label in the readable tree: `!loop`, `!next` (out of a loop, its last step, or the end of an
if/else), `!skip`, `!return`, `!outer_loop`. A name that says something (`check_next_piece`) stays.
Comments that name such a label describe it (`the loop above`); when no phrase fits, the label
stays. The orig tree, `build/linemap.json` and `build/main.vs` keep every flat name. A routine
that runs into the next one ends in `// fall through`.

Code the author unrolled is one `.for` loop in the readable tree: three or more adjacent copies
whose operands all follow from the copy's number (`sta SP0X + 2*i`, `ora #1 << slot`), when that at
least halves the lines. Names that share nothing but equal steps (`FRELO1`, `FREHI1`, `PWLO1`)
keep the code unrolled, and so do self-modified operands and jumps no label can express. A copy's
label is written `place_sprite_in_slot[3].start` from outside; the flat names stand above the loop,
in `build/main.vs` and in the orig tree, which prints every copy. The copies' comments are merged.
A call wrapped in saving and restoring the registers, at three or more places in three or more
routines, is a macro named after the routine it calls (`play_effect_keeping_registers(3)`). Before
`rc64 build` writes a loop or macro it assembles the tree and compares the bytes; a block that
differs stays unrolled, and the build report says so.

Data that is a small language (a tune, sound effects, a script) is written in it when the facts hold
its interpreter and every command the data uses has a name: `set_note_duration(7); note(CS4)`,
`sound_note(8, $34, $00, $0320, NOISE | GATE)`. Each command is a macro in `src/const.asm`, named
from the data pass's format, else from what its handler does, and refuses an argument the player
would read as another command. Frequencies that lie in one tuning are notes, a detuned voice
`FS4 + 30`; sequences and address tables are `.word` lists of labels. The data stands in the module
of the routine that reads it. One command nobody can name leaves the bytes, and so does a stream
the tree cannot prove; the orig tree and `rc64 build --static` keep them always.

Modules come from the routine records: each routine goes to the file of the `module` its `r:`
record names (the whole-program pass, `/re-integrate`, picks a few big concerns; by hand:
`{"r:$1000": {"module": "irq"}}`). A code object holding routines of different modules is cut
at their entries, each piece in its own segment (and `.pseudopc` for relocated code). Inline
data goes to the module of the routines that read or write it; data several modules use, and
code no routine claims, go to `src/common.asm`. While no record names a module everything is
in `src/program.asm`. With several modules each module file opens `.filenamespace <module>`
and a name from another module is written `<module>.<name>` (`jsr display.draw_board`); no
byte changes. `main.asm` imports the modules in the architect's order with their titles.

A rebuild removes the files the last build wrote and this one does not (a renamed data file,
a module no longer assigned), and touches nothing else in the workspace.

`rc64 verify` records the digests of both trees it assembled. Edit any rendered file afterwards
and `rc64 status` shows `verify: PASS ... (source changed since)` until you verify again. A
workspace built before the orig tree existed needs `rc64 build` first.

`rc64 build --static` renders the facts alone into `build/static/` (every label a person or a
model named takes its tool name back, no prose, one module), assembles it and compares it with
the input, so the static view can be diffed against the AI view at any time; it changes
nothing outside `build/static/`.

To use the labels in the VICE monitor:

```
x64sc -moncommands work/demo/build/main.vs work/demo/build/main.prg
```

`tools/gfx2png.py` draws any bytes with the generators the previews use (see `tools/README.md`).

### Generated docs and the ledger

`rc64 docs` writes three files from the facts, with no prose. Each row that states a fact
says where it comes from: Observed (seen in the input or a run), Code (follows from the
program's code) or Conclusion (a guess on evidence).

| file | what it holds |
| --- | --- |
| `docs/MEMORY_MAP.md`, `memory_map.json` | every loaded byte in exactly one row (class, kind, label, file; the extent class for a snapshot or cartridge), then the RAM nothing uses |
| `docs/DATA_FORMATS.md` | every data object's layout row by row, the command streams under their interpreter, and what is still open |
| `docs/VERIFICATION.md` | the last gate result and whether it applies to the source as it is now, what was run and what was only read, every open question |

`rc64 build` adds `docs/ASSETS.md`: one section per exported object (label, extent, kind, size,
the preview's parameters with each assumed colour marked, links to its `src/data/` file and its
`docs/assets/` copies) with the picture embedded. Like the files under `docs/assets/` it is
listed in the manifest, so a rebuild rewrites or removes it and never touches the other docs.

`rc64 audit` (and `--json`) is the list of what is still owed. Per routine and data object:
does it reproduce (a passing gate on the current source), is it named (not an auto label),
documented (a purpose or header in `semantics.json`) and reviewed. Then the review list: auto
labels, `[?]` banners in the source, semantics records the facts moved under, routines with
no purpose, naming and comment linter findings, parked ranges and open questions. It exits 1
while anything is open, writes nothing, and `rc64 status` prints its totals:

```
ledger: 0/112 complete; open: named 104, documented 112, reviewed 112, reproduces 0
```

### Running a routine (`rc64 run`)

`rc64 run` runs one routine of an analysed workspace on rc64's own 6510 core: no emulator, no
video, no timers, and no interrupt ever fires. It reads the facts and never writes them.

```
uv run rc64 run r:\$080E -w work/app                 # run it, print what happened
uv run rc64 run r:\$1000 --then r:\$1003 --times 50   # init once, then play 50 times
uv run rc64 run r:\$C000 --context '$C000:$0812' --set '$01=$35' --set A=\$02
uv run rc64 run r:\$C000 --check                       # compare with the analysis
uv run rc64 run r:\$C000 --json --save                 # .rc64/runs/C000-<digest>.json
```

Memory starts as the loaded image plus the start state. Registers, flags and tracked cells come
from one calling context of the routine (`--context`, default the first). A value the context
does not pin to one constant is made concrete in a fixed order: `--set`, the lowest member of a
set, the known bits with the unknown bits 0, the image byte, else `$00`. Every such choice is
printed, so one run is never mistaken for the only behaviour. ROM and I/O are mapped from `$01`
and the cartridge lines. A register that does not read back what was written (`$D012`, the CIA
interrupt registers, the keyboard) returns a fixed default, and the read is marked `assumed`.

The run stops when the routine returns, at a JAM or `BRK`, at the step budget (`--max-steps`,
the report then names the most-run block), at an address with no loaded byte, or at a ROM
address when no ROM images are installed (`rom_missing`). The report lists the bytes changed
with the instructions that wrote them, the ranges read, the blocks run, every `JMP ()` target
taken, and every instruction run that the analysis never walked.

`--check` prints each disagreement with the analysis: an instruction that was not walked, an
indirect target outside the known set, a branch arm the analysis calls infeasible, or a
register or cell outside the routine's summary. `check: agrees` means none. A disagreement
marked `open:` is one the analysis already lists as not known (an indirect jump with no
targets, a rejected table entry); only the others make the command exit non-zero.

### Probing the program (`rc64 probe`)

A probe settles a question about a routine or a cell by running the program: put the machine in
a state, run it, watch what changes. `rc64 probe` keeps sessions under `.rc64/probes/`; no probe
command writes the stores, and `rc64 analyze` turns the saved step results into `probe_result`
records.

**State files.** A session starts from a state file (JSON, `schemas/probe_state.schema.json`).
It names a base: a VICE `snapshot`, a probe `checkpoint`, the workspace's own snapshot `input`,
or its PRG at `post_boot` (booted and `RUN` up to the `SYS`). On top of it come, in this order,
the analysis fill (an optional `routine` and `context`: every register, flag and cell the
`entry_state` context holds as one value; a set takes its lowest member, and `--each CELL`
makes one starting machine per member) and the file's `overrides`, in file order: registers,
flags, the PC, `port` (`$00/$01`), `io`, `colour`, and RAM by `cell`, `range` (hex, base64 or a
file, kilobytes are normal), `fill` or `region` (copied from another snapshot or checkpoint).
Overlapping overrides are refused. Every byte and register keeps its origin (`base`,
`analysis`, `override`, `assumed`), which `show` prints and every step result carries.

**Sessions and checkpoints.** `start` makes a session and runs nothing; `step` runs it on from
exactly where it stopped; `checkpoint` saves the current machine under a name and `branch`
starts a new session from it (the same backend unless another is named); `list`, `show` and
`drop` (which removes its evidence on the next analysis). For gameplay questions prefer a base
that is already mid-game (a snapshot or a checkpoint): a cold state built from static
knowledge rarely does anything meaningful.

**Input, watches, stops.** Input is a script (`--input`, events by frame: `joy1`, `joy2`, `keys`,
`keys_down`, `keys_up`) or a constant `--hold KEY` and `--joy PORT:DIRS` for the whole step.
`--watch NAME=$A[-$B]` gives a per-frame timeline of a cell or range with old and new bytes;
`--until` stops at `NAME` (it changes), `NAME=$VV` (it becomes), `pc=$ADDR` or `return`;
`--max-steps` and `--time-limit` (60 s) bound a step. Each step saves its result
(`steps/<k>.json`: the stop, the registers, the timeline, the RAM and I/O written, the reads the
machine could only assume, the origins, the PC it started at, the executed ranges with their
instruction starts, the indirect transfers taken and the zero-page pointers used) and a picture
of the screen with sprites (`steps/<k>-<variant>.png`).

**Backends, and what each proves.**

| Backend | Machine | Runs | Picture | Results |
|---|---|---|---|---|
| `sandbox` | `rc64 run`'s machine | one routine until it returns; no interrupts, frames or input | rendered | `inferred` |
| `machine` | rc64's timed machine | frames, the frame's interrupts (raster, and the KERNAL's timer one behind it when both are on), joysticks and keys | rendered | `inferred` |
| `vice` | VICE (`x64sc`) on a virtual display | the real machine, frames, joysticks and held keys | captured | `observed` |

The simulated backends list the reads they could only assume (raster, collisions, timers), so
a result that hinges on one shows it. On `vice` the watches are read at frame ends; `--exact
NAME` puts a store checkpoint on a watch so the step stops at the write and names the writing
instruction; `--until pc=` is a checkpoint; `--until return` is refused (use a simulated
backend).

**The VICE display requirement.** The `vice` backend never opens a window on the desktop: it
starts Xvfb (a display server with no screen) on a display number of its own, VICE on it with
warp on and sound off. Held keys and a stick on control port 2 are written into VICE's machine
at their frame (its keyboard matrix and port 2 module, through a dump and an undump at a stop),
so they land on the instruction, modifiers included, as on the `machine` backend: VICE reads no
window events while it is stepped. A stick on port 1 goes through the monitor's joyport command:
VICE 3.10 reads bits 5-7 of that port low while it is held, so port 1 also shows RUN/STOP and Q
on the keyboard, and the step's `limits` says so. The VICE recorder (`trace`, `smoke`,
`verify --run`) gives input the same way. Keys and sticks held at the end of a step are let go
before the next. Both processes end when the step ends, at its time limit or on an error. Install `xorg-server-xvfb` (or `xvfb`) and
`xdotool`; `rc64 probe --check` says which backends run here and what is missing. Without them a
`vice` step exits non-zero and is saved as a request (`requests/<k>.json`, with the `rc64 probe
step` command a person can run where the tools are installed).

**As evidence.** `probe_result` records (`observed` from `vice`, `inferred` otherwise) may be
cited by `rc64 propose`: `code $A` when the probe ran an instruction at `$A`, `target $SITE $A`
when it saw the transfer, `cell $X --role vector` (a `JMP ($X)` it took), `pointer` (`$X` used
as a `(zp),Y` or `(zp,X)` base) or `state` (`--each $X` variants that ran different code). A
claim is `inferred` whatever it cites.

```bash
uv run rc64 probe start work/app --state probe.json --name p1   # runs nothing
uv run rc64 probe start work/app --state probe.json --each '$01'  # one machine per member
uv run rc64 probe show p1 -w work/app
uv run rc64 probe step p1 --frames 100 --watch 'lives=$0C34' --until lives -w work/app
uv run rc64 probe step p1 --frames 50 --joy 2:right+fire --hold space -w work/app
uv run rc64 probe checkpoint p1 combat -w work/app
uv run rc64 probe branch combat --name left --backend vice -w work/app
uv run rc64 probe step left --frames 300 --watch 'lives=$0C34' --exact lives -w work/app
uv run rc64 probe list -w work/app && uv run rc64 probe drop left -w work/app
uv run rc64 probe --check                                          # which backends run here
uv run rc64 analyze work/app                                     # step results -> probe_result
```

### Moving the program (`rc64 relocate`)

The byte gate cannot see an address that was left as a number: at the original place `#$C0` and
`#>screen` are the same byte. Two commands make the readable source movable and prove it:

```sh
uv run rc64 relocate find work/game                      # four scripts, 1500 frames each -> .rc64/origins.json
uv run rc64 analyze work/game && uv run rc64 build work/game && uv run rc64 verify work/game
uv run rc64 relocate prove work/game                     # moved by $100 and by $25, rc64's machine
uv run rc64 relocate prove work/game --vice --by '$300'  # also on VICE (hidden display)
```

`find` runs the program on rc64's own machine and follows every value back to the bytes of the
image it was made from. Where the program uses a value as an address (a pointer, a vector, an
operand it patched, an `rts` to pushed bytes) those bytes are noted, and so are the screens,
characters and sprites the VIC showed, which must stay. `rc64 analyze` makes `address_byte` and
`pin` facts of them: the source then writes `#>screen`, `.byte <row_1, <row_2`,
`.word handler` or `<handler-1`. Entries beside a used one in the same table are taken along. Run
it before the AI passes, so the labels it adds are in their packets.

`src/layout.asm` holds the whole memory layout: one `.segmentdef` per piece, each after the one
before. Only what must stay has an address, with the reason beside it: the BASIC line, graphics the
VIC reads in place, the vectors, RAM under the chips. Data the program counts through by page starts
on a page (`align=$100`). Bytes no run touched are free: a `.const FREE_1_SIZE` each, or, as zeros
in front of a fixed piece, only a gap. Code that grows pushes the rest up into the gap; an overlap
is an assembler error. No other file of the readable tree has a `*=`.

`prove` changes that one file, assembles, and runs the original and the moved program in step with
each script (`--script`, `--frames`): every instruction, every address read or written and every
value a chip gets must correspond, and the VIC must show the same bytes (a pointer that crosses a page at another moment, because its
data moved by less than a page, may take its carry elsewhere; the report counts these). The first
difference is reported with the instruction, the
address and the bytes it was made from. `--vice` then compares both on VICE: a move by whole pages
must give the same picture, chips and memory; one that breaks pages costs other cycles, so there
only a run to the last frame is required. The report (`build/relocate.json`) lists what cannot move
and why, and how many of the moved instructions no script ran: those are not proven. The last line
says so too (`PASS for what the scripts ran, NOT PROVEN for 254 of 2125 moved instructions`). Exit 0 when
every move held, 1 when one did not, 2 when nothing could be moved or run (a tape loader in the
stack page) or VICE did not finish a run. PRG and snapshot inputs.

The proof reaches as far as the scripts do, so let them play the program: give both commands a
script file of a real session and enough frames (`--script play.json --frames 4000`). A move by
whole pages only tests the high halves; a wrong low half shows in the other one, so keep both.

### Checking that the build runs (`rc64 smoke`, `rc64 verify --run`)

The byte gate proves `main.asm` assembles to the input. A snapshot's or cartridge's runnable
builds (`rc64 build --target restore|pruned`) run a generated launcher first or leave bytes out,
so two commands check that they still behave like the input:

```sh
uv run rc64 smoke work/game --backend machine            # run the build 300 frames alone
uv run rc64 verify work/game --run                       # the input and the build side by side
uv run rc64 verify work/game --run --target pruned --frames 600 --input title.json
```

`rc64 smoke` reports a jam, the final PC with the class of the byte it is in, and the screen
(`build/smoke-<target>.txt`; a PNG too on VICE); it exits 1 on a jam or a PC in bytes the build
left out. `rc64 verify --run` starts both machines from the same state, waits until the
launcher hands over (its `RTI` lands on the snapshot's PC with its stack pointer), then steps
both for the same frames with the same input and compares the kept RAM, screen, colour RAM,
chip registers, `$00/$01` and the PC's routine. Each difference lists both values and the
instruction that last wrote it on each side, and is classed `timing` (both values come from a
raster, timer or SID-oscillator read) or `behaviour`. `behaviour` fails the command; `timing`
fails it only with `--strict`. The cells the launcher itself needs are listed as `unrestored`,
and a chip the snapshot holds no state for is compared only where the original writes it. The
result goes to `.rc64/verify_run.json`, `rc64 status` and `docs/VERIFICATION.md`, and turns
stale when the source changes. A PRG input needs no run: its build is its own bytes.

`--backend machine` (the default for `verify --run`) uses rc64's timed machine and starts no
emulator; `--backend vice` runs `x64sc` and is for a person to start. The launcher cannot
restore the raster position, the timer counts or a pending interrupt, so the machine backend
sets the build's clock to the original's at the handover, and the VICE backend saves the
build's machine there and loads it into the original snapshot (the build's RAM, `$00/$01`,
registers and colour RAM; the original's chips and clocks): both sides then run from the same
phase. The chip registers are compared at the handover first, so a register the launcher
missed is still `behaviour`. A cartridge's two VICE runs start from a power cycle with VICE's
RAM pattern free of random bits. 

### Running the program (`rc64 trace`)

Static analysis is weakest where a run is strongest: where code ends and data starts, where an
indirect jump goes, which bytes are patched as the program runs, what `$01` holds when an
interrupt arrives. `rc64 trace` runs the workspace's input and saves what happened as a trace
file under `.rc64/trace/`. It never writes the facts: `rc64 analyze` reads every saved run
and turns it into records.

```sh
uv run rc64 trace work/app --frames 600              # the machine recorder: machine-1
uv run rc64 trace work/app --random 7 --frames 3000  # random joystick, repeatable by seed
uv run rc64 trace work/app --input title.json --name title
uv run rc64 trace --check                              # what the installed VICE can record
uv run rc64 trace work/app --backend vice --frames 600
uv run rc64 trace work/app --play                    # VICE opens on your desktop, you play, close it to end
uv run rc64 trace work/app --list
uv run rc64 trace work/app --drop machine-1
uv run rc64 analyze work/app                         # use the runs
```

**Two recorders, one file format.**

| | `--backend machine` (the default) | `--backend vice` |
|---|---|---|
| what runs | rc64's own timed machine: the CPU core, banking, a raster counter, one interrupt a frame. No emulator, no ROM needed until the program enters one | the installed `x64sc`, driven through its binary monitor |
| the trace is | `simulated` | `observed` |
| records made of it | `inferred`: its executed bytes are candidates for code, as strong as an island promotion | `observed`: an executed byte is code, whatever static analysis thought |
| who may start it | anyone: tests, agents, you | only you, with this command |
| what it cannot see | sprite-to-background collisions, cycle timing, a drive (sprite-to-sprite collisions are worked out once a frame from the sprites' registers and data); a wrong I/O answer can send the program down a path a real machine never takes | nothing of the machine; only what the run did not reach |

A PRG's analysis starts where `RUN` leaves it when the ROM images are installed: the timed
machine boots, loads the PRG as `LOAD` does and types `RUN` (or `SYS` to the `--entry` of a
program with no BASIC line), then runs to the program's first instruction. The zero page,
`$0200-$03FF` and what the BASIC lines wrote are start values (the seed record's `boot`), less
the cells READY activity moves (the jiffy clock, the cursor, BASIC's temporaries), the KB's
I/O cells (a real `LOAD` leaves the device and end address there) and the stack. No emulator
is started. The READY machine and each program's booted result are kept in `~/.cache/rc64`
(or `$RC64_CACHE_DIR`), keyed by the ROM images, the program and rc64's source.

The machine recorder stops early, and says why, at a JAM, at a jump into memory nothing loaded
or wrote, or when the program enters a ROM whose image is not installed. The trace up to there
is saved. The VICE recorder saves a complete run or nothing: the emulator is advanced a counted
number of instructions at a time and its CPU history read back, and if two polls do not
overlap (instructions were lost) the run fails. One history request asks for at most 12,288
items (VICE 3.10 takes the count modulo 65,536 and one reply carries about 16,000), so a step
is at most 12,224 instructions. Unattended, VICE runs on an Xvfb display of its own; only
`--play` opens its window on your desktop. A snapshot rc64 wrote before VICE's full module set
(short MAINCPU, CIA and VIC-II modules) is completed before VICE gets it. `rc64 trace --check` starts `x64sc` with no
program and prints its version, the CPU history size it accepts and whether memmap is compiled
in (the binary monitor has no memmap command, so reads and writes are computed from the
history either way).

**What a trace holds**, per phase: the bytes executed, read and written; per executed
instruction the values seen in A, X, Y, SP and `$01` (up to 8 each, then the bits they agree
on); every indirect transfer (`JMP (ind)`, an `RTS` to a pushed address, a patched `JSR` or
`JMP`) with its targets; every interrupt entry with its vector, handler and `$01`; every write
into a byte that also executed; the frame of every write to a configuration cell (`$01`,
`$D011`, `$D018`, `$DD00`, the vectors).

**Scripts and phases.** `--input FILE` replays joystick and key events at the frames given and
names the phases the run is cut into:

```json
{"format": 1, "events": [
  {"frame": 0, "phase": "title"},
  {"frame": 50, "joy2": ["fire"]},
  {"frame": 52, "joy2": []},
  {"frame": 200, "phase": "play", "keys": ["space"]}]}
```

An event sets what it names and leaves the rest alone: `joy1` and `joy2` hold directions (`up`,
`down`, `left`, `right`, `fire`; `[]` lets go), `keys` holds keys. Coverage is kept per phase,
so a table read only in `play` does not look like title-screen data. `--random SEED` makes a
script of random directions and fire on port 2 and saves it with the run, so the same seed
gives the same run. On the VICE recorder a key going down is typed into the keyboard buffer: a
program that scans the keyboard matrix itself does not see it, and the modifier keys cannot be
sent (the run says which were not).

**`--play`** opens VICE at normal speed and records until you close its window: for the parts
of a program no script reaches. It records coverage like any other run; the session itself is
not saved and cannot be replayed.

**Runs add up.** One run is one file; `rc64 analyze` merges all of them, and each record names
the runs and phases behind it. A partial run is better than none: a byte that ran is code, a
byte that did not keeps its static verdict. `--drop RUN` deletes a run, and the next
`rc64 analyze` retracts whatever only that run supported. A run recorded from another input
(the SHA-256 differs) is skipped and named in `unknowns.json`.

**What a conflict means.** A run never narrows what the analysis derived; it is checked against
it, and a disagreement is listed, not hidden:

- `trace_conflict`: the run executed bytes the static analysis had decoded otherwise (an
  instruction starting inside an executed one, or a data object over executed bytes). The
  observation wins and the loser is named: a wrong static rule to fix.
- `contradiction`: an instruction ran with a register or `$01` value the analysis had ruled
  out. Either the analysis is wrong or, on the machine recorder, the simulation was.
- Where the analysis has no value, the values a run saw are shown beside it as *seen in a
  run*: a lower bound, never the whole set.

What a record of an observed run says is what the VICE runs saw; what a machine run of the
same input saw beyond it is kept apart and counts as simulated.

**What you see.** `rc64 status` adds, once a run exists, the share of code bytes a run
executed (observed and simulated only, apart), the share per phase, the conflict and
contradiction counts and the ten largest code regions no run reached; with no run it prints
`runs: none`. `rc64 show routine` marks each entry value `derived, observed`, `derived,
simulated` or as a contradiction, shows `? (seen in a ... run: ...)` where the analysis has
none, and marks every instruction with its authority and whether a run executed it.
`rc64 docs` adds a "Runs" section to `docs/VERIFICATION.md` (each run, the coverage, the
unreached regions) and an executed column to `docs/MEMORY_MAP.md`; without a run both are as
before.

### What each routine was seen doing (`rc64 profile`)

A model names a routine better when it knows what the routine did when it ran: that it drew
rows 0-1 of the screen every frame of the title, or wrote SID voice 1 from the interrupt.
`rc64 profile` runs the workspace's program on rc64's timed machine (no emulator) once per
input script and saves what it did as the workspace's profile under `.rc64/profile/`
(`profile.json.gz` and `pictures/<script>-<frame>.png`). It never writes the facts: the finish
pass `run_profile` maps it onto the routines when `rc64 analyze` next runs.

```
uv run rc64 profile work/app                      # idle, joystick, fire and keys, 500 frames each
uv run rc64 profile work/app --script idle --frames 200
uv run rc64 analyze work/app                      # run_profile, profile_run, run_picture records
uv run rc64 show routine 1000 -w work/app         # the packet's `seen running` section
uv run rc64 show pictures -w work/app             # every picture, its frame and what ran before it
uv run rc64 profile work/app --drop
```

The scripts: `idle` (no input), `joystick` (random directions and fire on port 2 from a fixed
seed), `fire` (fire held on port 2 from frame 0) and `keys`. At frame 40 `keys` reads the
program's memory for the keys its own input code tests (compares of the KERNAL key code at
`$C5`/`$CB`, of a `GETIN` result or the keyboard buffer, of the KERNAL `STOP` call and of a
`$DC01` matrix read under a `$DC00` column) and presses each once in turn, one every 40 frames,
held 5 frames, then nothing, so a title skipped that way can fall into its demo or attract mode;
such a run may go on up to eight times the frames asked while new code still runs (it stops
once five times the frames asked pass with none), and spaces its pictures to a twentieth of the
frames it was allowed. Archon's title tests F7, F5, F3, RUN/STOP and Q: pressed in turn they end
on the options page, whose wait starts the computer's demo game (board, then an arena
challenge). With no tested key found, `keys` presses SPACE, RETURN, F1, Y and fire on port 2 in
turn, one every 40 frames from frame 40. A SID tune runs `idle` only, through the
tune harness. Per routine the records give, per script, whether it ran, its first frame, the
frames it was active in, its calls (a `JSR`, an interrupt, or a `JMP` from outside it) and the
instructions it ran; then what its own stores wrote and what it wrote with its callees:
screen, colour RAM and bitmap cells as row and column rectangles (`screen rows 0-1 cols 0-39
(80 cells)`, against the screen the VIC showed at the moment of the write, so a back buffer is
not the screen), sprite pointers, data, registers by sprite number, other VIC registers and SID
voices. The run also follows where each byte on the screen came from: the glyphs, sprites and
screen cells the VIC showed, with their mode, colours and place in the file (`display_use`
records), which is how sprites a routine copies to a buffer get their frame size, their mode and
their colours. A write the KERNAL makes for the program (`JSR $FFD2`) counts for the call, marked as
made through ROM. Pictures are taken every 50 frames (a long `keys` run: a twentieth of its
frames), when the display mode changes and at the end, at most 24 per script; one equal to the picture before it is not saved. Each picture lists
the routines that ran since the one before.

Everything is `inferred`: the timed machine is not a C64 (no cycle timing, sprite-to-sprite
collisions only, one interrupt a frame; a picture shows the registers at the frame's end). A profile is kept in
`~/.cache/rc64` (or `$RC64_CACHE_DIR`) per program, ROM images, scripts, frames and the source
of the machine code it runs, so profiling again after a change elsewhere reads the cache. A
profile of another input is skipped and named in `unknowns.json`.

### Packed programs (`rc64 unpack`)

Most single-file releases are packed: a `SYS` stub, a short decruncher and a compressed
payload. Analysing those bytes describes the decruncher, so `packer_probe` checks first. A
packer signature at the `SYS` address (Exomizer's sfx stub so far) stops `rc64 analyze` after
the load stage with exit code 3:

```sh
uv run rc64 analyze work/game        # packed with Exomizer: run rc64 unpack game.prg -o game.vsf
uv run rc64 unpack game.prg -o game.vsf --report unpack.json
uv run rc64 init work/game-unpacked game.vsf
uv run rc64 analyze work/game-unpacked
```

`rc64 unpack` runs the program's own decruncher on the sandbox core (no emulator), from the
post-boot machine, and prints each *stage*: every jump into memory written since the stage
before began (Exomizer copies its decruncher to the stack page, stage 1, then jumps into the
program it wrote, stage 2). The program is the stage the packer's signature names, else the
first jump into a written run of 1 KB or more that holds no code still running; `--stage N` or
`--stop-at ADDR` choose another, `--entry ADDR` starts somewhere other than the `SYS` address
and `--max-steps` sets the budget (50 million). It refuses, and writes nothing, when the
program reads the keyboard or joysticks or calls a KERNAL device routine (a loader, not a
packer; `--allow-device-reads` goes on), jams, returns to BASIC, jumps into memory nothing
loaded or wrote, or runs out of steps (naming the busiest addresses). Reads it can only
assume (the raster line, timers) are listed as notes. The
snapshot carries a module saying it was made by `rc64 unpack`, from which input and by which
rule, so its seed state is `derived`, not `observed`. The machine the decruncher starts in is
the one BASIC READY leaves (vectors, colours, the system timer, interrupts enabled). The
snapshot holds every module VICE 3.10 writes, laid out from VICE's own power-on machine at
`READY.` (`src/rc64/load/vsf_template.py`), so VICE undumps it.

Without a signature, a payload of 1 KB or more with an entropy of 7.2 bits per byte or more
behind a `SYS` stub is reported as an `inferred` `packed_input` (in `rc64 status` and
`unknowns.json`) and the analysis goes on; `--packed` analyses a signature-matched program as
it stands.

### Snapshots and cartridges

`rc64 init` also takes a VICE `.vsf` snapshot (C64SC, VICE 3.5 to 3.10 layout; `tools/vsfport.py`
moves an older one to the current layout) and a cartridge: a `.crt` of type 0 (8K, 16K or
Ultimax; banked types are refused by name) or a raw 8K/16K dump with the `CBM80` signature.
The input says where it starts: the snapshot's PC, the cartridge's reset vectors.

- The gate for a snapshot covers all 64 KB. `main.asm` assembles to the whole machine, and RAM
  outside the program goes to `unprocessed/ram.asm`. RAM under a ROM joins the program as
  soon as some reachable state banks the ROM out.
- The gate for a cartridge rebuilds the original container: `rc64 verify` writes
  `build/main.crt` (or `main.bin` for a raw dump), which runs in VICE as it is. `build/main.prg`
  is only the ROM image, not something to `SYS`.

### Tunes and memory dumps

`rc64 init` also takes a PSID or RSID tune (versions 1 to 4) and a VICE monitor memory dump.

- A tune loads its data part at the header's load address (or the address in the data's first
  two bytes when the header gives zero). Its init and play addresses are entries; the song
  count, start song, speed bits and the name, author and released strings are in the seed
  state. The gate compares the assembled source with the data part, not the header. Compute!
  MUS files and RSID BASIC tunes are refused by name. `rc64 trace` runs a tune as a player
  would: per song the tune loaded afresh, init called with the song number less one in A
  (phase `init.N`), then play once a frame (phase `play.N`); a tune with no play address runs
  its own interrupts. The run's reads and writes are a memory map of the player (code, work
  cells, music data), `inferred` like every machine run.
- A monitor dump is a 65,536-byte binary (the monitor's `save`/`bsave` of all memory) or the
  text the monitor's `m` command prints (`>C:0801  0b 08 0a 00 ...`), where gaps stay unloaded.
  It holds no CPU state, so `rc64 init` needs `--entry`, and the seed is the post-boot table
  (`derived`). Like a snapshot, the source covers every byte the dump holds.

```sh
uv run rc64 init work/tune tune.sid
uv run rc64 init work/dump memory.bin --entry 080d
```

The analysis then classes every loaded byte (the `extent`, printed by `rc64 status`):

| class | meaning | kept by `pruned` |
|---|---|---|
| `program` | proven code and data with derived extents | yes |
| `referenced` | inferred code and data, islands something points at | yes |
| `state` | zero page, stack, the screen the VIC shows, RAM the code indexes | yes |
| `unexplained` | no evidence either way | yes, unless `--drop-unexplained` |
| `fill` | 16 or more equal bytes nothing reads | regenerated, not stored |
| `rom_copy` | a copy of a ROM image | no |
| `stale` | RAM the program never sees (under a ROM or I/O), islands nothing can reach | no |

The pruned build is deliberately "fat". It drops only bytes with evidence that they are
unused, because dropping a used byte breaks the program and keeping an unused one only costs
space.

```
uv run rc64 build work/game --target restore   # snapshot: build/restore.prg puts the machine back
uv run rc64 build work/game --target pruned    # snapshot: build/pruned.prg; cartridge: build/pruned.crt
```

Both runnable PRGs are a BASIC stub and a launcher at `$0801`, with the program in place behind
them. `LOAD` and `RUN` them. The launcher moves what cannot load in place, regenerates the fill
runs, restores colour RAM, SID, VIC, CIA and `$00/$01`, and resumes at the snapshot's PC with
`RTI`. Before writing the PRG, the builder runs it on the CPU core and checks memory and
registers against the target. The restore is not cycle exact: raster position, CIA timer phase
and SID envelopes start fresh. Check runnable builds in VICE yourself; the tooling never starts
an emulator.

`rc64 graph work/demo --routine 1000` writes one routine's block-level view instead.
`uv run python tools/mdview.py work/demo/docs/DEPENDENCY_GRAPH.md` opens the graph as a web
page with the Mermaid diagrams drawn (other helpers: [tools/README.md](../tools/README.md)).
`rc64 analyze --contexts N` sets the calling-context depth (default 2: call site and the
caller's call site; 0 joins every caller). `--visits N` sets how many times one instruction is
visited before a loop's still-changing values are given up as unknown (default 30; each give-up
is an `unknowns.json` entry; a higher number settles more slow loops and takes longer, and a
loop that counts through many values never settles). `--jobs N` runs state propagation in N worker
processes (default 1; the records are the same either way, and the serial loop is usually
the faster).

`rc64 analyze --cache` keeps what state propagation computed in `.rc64/cache/` (keyed by the
input, the rc64 version and source, `--contexts` and `--visits`), so a later `rc64 analyze --cache` on the
same workspace is a warm start: it replays the whole fixpoint, as a cold run does, but keeps
every earlier computation of a routine whose inputs and answers are unchanged. A rerun after a
new directive costs what the directive touches and writes the records a cold run would. It
prints `warm start: ...` or `cold run: <reason>`. Without `--cache` (the default) the cache is
neither read nor written; use it only when you will rerun after small changes.

What the passes find, all of it recorded in `.rc64/facts.json` with its evidence:

- code: walked blocks and edges, routines with shared tails, tail calls, inline arguments and
  SCCs, indirect jumps and `RTS` dispatch resolved from the stores that set them (including
  paired lo/hi tables and patched `JMP`/`JSR` operands), relocated code (`.pseudopc`), and
  islands (code nothing reaches) with who could reach them and a dead-code class;
- state: per-instruction machine state, callee summaries, entry states per calling context,
  banking (`maybe_CHROUT` when `$01` is uncertain), interrupt-shared cells;
- data: cross references, loops with exact index ranges, pointers (`#<label / #>label`),
  accessor extents (counter, terminator, pointer-next, fallback), copies and fills, memory roles
  (VIC, SID, CIA registers with mirrors folded, screen, colour RAM, sprite pointers), sinks that
  give data its kind (SID data, charset, sprites, screen data), and detector guesses (padding,
  text, sprites, charsets) that never beat evidence.

The source names things from the KB (`CHROUT`, `EXTCOL`), from the evidence (`sid_data_0830`,
`charset_to_3000`, `ptr_fb`, `irq_082f`) or by kind and address (`sub_c000`); comments state
facts (`-> sub_0830, sub_0837`, `operand patched by sub_0810`, `always taken`).

Tests: `tests/data/programs/` holds one small KickAssembler program per analysis rule, run end
to end (init, analyze, build, verify) by `tests/analyze/test_programs.py`; golden outputs are in
`tests/data/golden/` (regenerate with `RC64_UPDATE_GOLDEN=1 uv run pytest` after a deliberate change).

## Querying the knowledge base

`rc64 kb` answers from `kb/` (found through `kb/index.json`; `--kb <dir>` or `$RC64_KB` for
another copy). A SQLite full-text cache is built in `kb/.build/` (gitignored) and rebuilt
automatically whenever a KB file changes.

```sh
uv run rc64 kb addr D012                 # record(s) containing an address, most specific first
uv run rc64 kb addr E3AF                 # inside a routine: "+$0D into E3A2 INITAT"
uv run rc64 kb addr CHROUT               # by symbol; also $D012, 0xD012, 53266, D000-D02E
uv run rc64 kb addr 1541:1C00            # another space: c64-ram, c64-charrom, c64-cart, 1541
uv run rc64 kb addr E000 --space all     # every layer that maps the address
uv run rc64 kb addr D012 --snippets 2    # inline the code of the first two snippets
uv run rc64 kb addr D011 D012 D019 0314  # several at once
uv run rc64 kb topics                    # every topic id and title, by group
uv run rc64 kb topic raster interrupt    # a technique by id or by words, with its snippets
uv run rc64 kb decode DD0D 81           # what a write does: "CI2ICR = $81: set mask TA"
uv run rc64 kb snippet stable-raster/double-irq-stable-raster   # one snippet's code
uv run rc64 kb search half track step    # topics first, then addresses, then snippets
uv run rc64 kb core                      # the core sheet: the compact C64 reference every AI call gets
uv run rc64 kb core --check              # is the committed sheet what the KB generates now?
uv run rc64 kb context '$0810' --why     # in a workspace: the KB text a model is sent for a routine
uv run rc64 kb digest --routine 'r:$0810' -w work/game   # decoded lines per access and value, topics, leads
echo '[{"address":"$D016","values":["$18"],"access":"write"}]' | uv run rc64 kb digest --accesses -
```

Output is compact text sized for a model's context; `--full` shows whole records and `--json`
gives the same selection as JSON. How an agent should use it (which command for which question,
`--full` by default, getting snippets, drive and banked addresses) is the `rc64-kb` skill in
`.claude/skills/rc64-kb/SKILL.md`.

### The core sheet and the KB context of a work item

Two things decide what KB text an AI call sees. Neither calls a model and neither writes to a
workspace.

The core sheet (`kb/core/C64_CORE.md`, about 16 KB) is generated from the KB by
the KB build: the memory map by page, the eight `$01` configurations, one line
per VIC-II, SID and CIA register, the KERNAL jump table with each entry's register contract, and
one disassembly signal per most-linked topic. Its sections and byte budgets are in
`kb/core/spec.json`; a section over its budget fails the build by name, nothing is cut silently.
`kb/core/C64_CORE.json` lists every entry the sheet mentions and its SHA-256. `rc64 kb core`
prints the sheet, `--manifest` the manifest, and `--check` exits non-zero with a diff when the
committed sheet is stale.

The context builder (`rc64.ai.kb_context.build(view, scope, profile, kb)`) selects the KB
entries a routine, a data object, a group, the whole program or a claim needs, from the facts
alone: every address its instructions read or write (chip mirrors folded, an indexed walk
collapsed to one range entry, the layer taken from the banking state), ROM entry points and
their offset, the routine a written vector normally points to, raster waits, illegal opcodes,
and topics on which two different triggers fire. Each entry is sent as a `card` (at most 200
characters) or `full` (at most 1,200: bit table for the direction used, then only the gotchas
and timing notes whose `when` tags match the use), or omitted when the core sheet already
covers it. Fourteen profiles (`routine_purpose`, `routine_comments`, `claim_verifier`,
`scan_data`, `architect`, `doc_writer`, `debug`, ...) set what each kind of work item gets. The
result carries the block, the selection, a SHA-256 per entry and a trace.

```sh
uv run rc64 kb context '$0810'                      # a routine, profile routine_purpose
uv run rc64 kb context 'r:$0810' --profile routine_comments --why   # with each entry's triggers
uv run rc64 kb context 'd:$0832' --profile data_labels              # a data object
uv run rc64 kb context program --profile debug --json -w work/game  # everything, as JSON
```

`--why` prints, under each entry, the triggers that selected it (`write $D016 at $0814 (value
$18)`) and how its depth was decided, then the entries that were suppressed and the topic
triggers that are dormant. The tests keep one golden packet per test program and profile in
`tests/data/golden/kb_context/` against a small test KB (`tests/data/kb_ctx/`); regenerate them on purpose with
`RC64_UPDATE_GOLDEN=1 uv run pytest tests/ai/test_kb_context_golden.py`.
