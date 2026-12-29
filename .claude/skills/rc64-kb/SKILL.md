---
name: rc64-kb
description: Look things up in the reverse-c64 knowledge base with `rc64 kb` - C64 and 1541 addresses in every address space, techniques (topics), real code snippets, gotchas and disassembly signals. Use whenever disassembly or source touches an address, register, ROM routine, zero-page variable, drive address or idiom you are not certain of, before naming or commenting a routine, and when the user asks what an address or technique does.
---

# Using the knowledge base (`rc64 kb`)

The KB is a C64 and 1541 reference for reverse engineering: one record for every address in
every address space, topics for techniques, and real code snippets from scene coders and book
authors. Query it whenever disassembly touches an address, an idiom or a technique you are not
sure of. Run it as `uv run rc64 kb ...` from the repo (or `rc64 kb` when installed). It finds
`kb/` in the current or a parent directory; `--kb DIR` or `$RC64_KB` point elsewhere. 

**Use `--full`.** The default view is compact: it cuts long text and shows only three gotchas
and three signals, which can hide the one that matters. For any address or topic you are
actually working with, ask for everything: `rc64 kb addr D012 --full` (about 4-16 KB),
`rc64 kb topic raster-irq --full` (about 20 KB). Use the compact view only to skim a batch of
addresses, then `--full` the ones the code depends on. `--json` gives the same selection as JSON.

Run addresses without `$` (`rc64 kb addr D012`): a `$` in a shell command is expanded by
the shell, and an agent's command that holds one is denied.

## Which command for which question

| Question | Command |
|---|---|
| What is this address, and what does code that touches it mean? | `rc64 kb addr D012 --full` |
| The same address inside the 1541 drive | `rc64 kb addr 1541:1C00` or `--space 1541` |
| The RAM under a ROM, the char ROM, a cartridge | `rc64 kb addr c64-ram:A000` (spaces: c64, c64-ram, c64-charrom, c64-cart, 1541) |
| A range or a symbol | `rc64 kb addr D000-D02E`, `rc64 kb addr CHROUT` |
| Several at once (every register a routine touches) | `rc64 kb addr D011 D012 D019 D01A 0314` |
| How is a technique done, what are its traps? | `rc64 kb topic raster interrupt --full` (words are fine) |
| Every layer that maps an address (ROM, RAM under it, char ROM, cart) | `rc64 kb addr E000 --space all` |
| Which topics exist? | `rc64 kb topics`, or `rc64 kb topics sprite` |
| Show real code for a technique or an address | `rc64 kb snippet <topic>/<id>` (refs are listed by addr and topic) |
| What does writing this value to a register do? | `rc64 kb decode DD0D 7F` -> `CI2ICR = $7F: clear all masks (TA, TB, ALRM, SP, FLAG)` (never decode bits by hand) |
| Every register, ROM call and vector a routine touches, decoded per value, with the topics and leads | `rc64 kb digest --routine r:0810 -w WS` (`--json`; or `--accesses FILE` with `[{"address","values","access"}]`) |
| Which technique does this code look like? | the same `rc64 kb digest`: its `techniques` part matches the routine's code features against every KB snippet (assembled and analysed by rc64) and the `re_signals` patterns, with a computed strength, reasons and links (`strong` = likely technique, `weak` = link, `none` = look it up) |
| All the code at once | `rc64 kb addr D012 --snippets 3`, `rc64 kb topic fld --snippets` |
| I don't know where to look | `rc64 kb search half track step` (topics first, then addresses, then snippets) |
| Narrow a search | `--kind addr|topic|snippet`, `--space 1541`, `--limit N` (per group) |
| What KB text was a model sent for this routine, and why? | In a workspace: `rc64 kb context '0810' --profile routine_purpose --why` (targets: `$XXXX`, `r:$XXXX`, `d:...`, `program`; `--json` for the selection and hashes) |
| The compact reference every AI call starts with | `rc64 kb core` |

Address forms: `$D012`, `D012`, `0xD012`, `53266` (five digits = decimal), a symbol, a range.

## Getting snippets (real code)

Snippets are excerpts of real code from scene coders and book authors, each showing one
technique, with a title, what it shows, notes, and the addresses it touches.

1. Find refs. `rc64 kb addr <a>` lists the refs of the snippets that touch that address (the
   most focused 8, `--full` lists every one); `rc64 kb topic <t>` lists all of a topic's
   snippets; `rc64 kb search <words> --kind snippet` searches titles and code.
2. Read one. A ref is `<topic>/<id>`: `rc64 kb snippet raster-irq/<id>` prints its code, title,
   shows, notes and addresses. Add `--json` to parse it.
3. Or inline several. `--snippets N` on `addr` or `topic` prints the code of the first N
   (`--snippets` alone: all of them), e.g. `rc64 kb topic stable raster --snippets 3`.

Code lines are exactly as their author wrote them, in their assembler's syntax (KickAssembler,
64tass, ACME, PAL, Turbo Assembler, ...). `    ...` marks lines left out between two parts.
A snippet marked `source: a printed book, OCR-fixed` (`ocr_fixed` in JSON) was typed from a
scanned page: corrected only where the page image showed a misread, and proven to assemble to the
bytes the book prints for it.

## Modes of work

**Reading a routine.** Collect the absolute and zero-page addresses it reads, writes or calls and
look them up in one `addr` call (compact), then `--full` the ones the routine depends on. Compare each record's `re_signals` with the instructions around
the access, and read its `gotchas`. If the signals point at a technique, open that topic.

**Naming a technique.** `rc64 kb topic <words>` (or `search` when unsure). A topic gives the
summary, the steps, its gotchas and signals, the addresses involved and its snippets. Open one or
two snippets and compare their shape with the code: matching register order, timing loops and
table layout are the evidence. Say "looks like" unless the shape really matches.

**Drive code.** Code sent with `M-W`/`M-E`, or run from a buffer at `$0300`-`$07FF` in the drive,
uses the 1541 space: `rc64 kb addr 1541:1C00`. The same number means different things on the
two machines (`$1800` is VIA1 in the drive, plain RAM in the C64), so always give the space for
drive code. The drive topics are in the `storage` group (`rc64 kb topics storage`):
`1541-internals` (job queue, drive code, VIA2), `disk-format` (GCR, sectors, BAM), `1541-dos`,
`iec-bus`, `fastloaders`, `copy-protection`.

**Banking.** When code writes `$01`, the addresses it then touches may be RAM under ROM
(`c64-ram`) or the character ROM (`c64-charrom`); a lookup in `c64` lists these under `also_in`.

**Topic names.** You don't need exact ids: `topic` accepts words and resolves them. When the
words fit several topics it lists them with the command for each and exits 1; pick one and run
it again. `topics [words]` lists ids and titles by group.

## Exit codes

0 found; 1 nothing found, or an ambiguous topic (candidates are printed); 2 a bad query or no KB.
With several addresses, the ones found are printed and the exit is 1 if any were missing.

## The files behind it

The JSON in `kb/` is the truth; the command only indexes it (cache in `kb/.build/`, rebuilt
automatically). `kb/index.json` describes the layout: every space and its files with address
ranges, how address and snippet refs resolve, the fields, the topic taxonomy and the sources.
Read it if you need the files directly: `kb/addresses/<space>/<region>.json` (address records),
`kb/topics/<id>.json` (a topic with its snippets in full).

## Reading an address record

- `summary`, `access` (read/write behaviour): what the address is.
- `gotchas`: traps that make code wrong (hardware bugs, revisions, timing). Check them before you
  name or explain a routine. Each is `{text, when}`: `when` lists the uses it matters for (`read`,
  `write`, `rmw`, `call`, `indexed`, `in_irq`, `rom_banked_out`, `ntsc`, `pal`, `bit:n`,
  `value:$XX`, `chip:<model>`); `--json` shows the tags, so pick the gotchas that match how the
  code uses the address.
- `write_mode`, `bits_write`, `bits_read` (chip registers): what a write does per bit (a
  set/clear mask, an acknowledge, a latch) and which bits read back what was written.
- `re_signals`: patterns in disassembly that tell you what code touching this address is doing.
  This is the field to compare against the code you are reading.
- `related`, `topics`: where to go next. `part_of`: the enclosing chip or region.
- `also_in`: the same address has another meaning in another space of the same machine (RAM
  under ROM, char ROM). Which one applies depends on `$01` at that point in the code.
- `(query is +$NN into ...)`: the address falls inside a larger record (a table, a register
  block, a buffer); `role` names the part when the record lays it out.
- `(+N more)`: the compact view cut a list; `--full` shows it all.

## Rules

- A KB record describes the hardware or the stock ROM. Code you are reversing can bank the ROM
  out, copy routines elsewhere or patch vectors: check `$01` and the code before trusting a ROM
  record for an address.
- Snippets are real code by other authors, for comparison. They are not the program you are
  reversing; never paste them into its source.
- An address not in the KB does not exist in it: every address has a record, so an empty result
  means a typo or the wrong space.
