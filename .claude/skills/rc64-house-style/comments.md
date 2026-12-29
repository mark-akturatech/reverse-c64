# Comments

Every comment kind with its template and real archon-c64 exemplars. A semantics `header` (what
`rc64 set header` writes) is the text without `//` and without the address line: the renderer
adds both. The address line is rendered only in the `orig` (audit) build; the readable build has
no original addresses above labels or in comments. The rule codes are what `rc64 set` refuses and `rc64 style` reports.

Measured on archon-c64 (11 files, 5,442 instructions): 10.6% of instructions carry an inline
comment (median 4 words, mean 5.8); 0.40 comment lines per instruction; 186 of 192 routine
labels and 326 of 348 data labels have a header; of the headers, 33 have `Requires:`, 27
`Sets:`, 6 `Preserves:`, 15 `Notes:`; a header is 2 lines at the median, 8 at the 90th
percentile. Tone: plain present tense, third person ("Converts", "Draws", "Gets"), the game's
own words, no hedging except a marked hypothesis.

## Line width

Block comments wrap at 120 characters (the dividers below are that wide). There are two kinds
of block comment: the **routine header**, and the **block description** above a stretch of code
with one concern (a loop, setting up the SID, clearing the screen). Wrapping is layout, not a
size limit: nothing is cut. A block wraps at word boundaries into more `//` lines; a wrapped
`- ` list item continues indented by two spaces under its text. Write the semantics text as
long, unwrapped lines; the renderer wraps, so a re-render after an edit reflows it.

Inline comments never wrap, so they must be terse: the whole rendered line, instruction and
comment, fits in 120 characters (`inline_too_long`). An inline comment that needs more words is
the wrong kind: shorten it, or say it in a block description or a header `Notes:` item. This
holds for comments rc64 writes itself (a long `operand patched by ...` list goes in a block
description above the instruction).

## Words

A reader of the source has never seen rc64, a packet or a pass. Say what the program does; never
"the packet does not show", "the computed ABI", "the cell profile", "xref" or "an earlier naming"
(refused as `wording` when an answer is recorded, `tool_word` in lint). What is not known is said
about the program (`// ??? nothing seen reads it`). One spelling: `color`. A comment never uses a
tool's name (`sub_1be9`): say what the routine does.

## File header

What the file holds, between two dividers, right after the namespace:

```
.filenamespace board
//---------------------------------------------------------------------------------------------------------------------
// Code and assets used to render the game board.
//---------------------------------------------------------------------------------------------------------------------
```

## Section divider

A divider, a title, a divider; inside a file a divider and a title line suffice:

```
//---------------------------------------------------------------------------------------------------------------------
// Assets
//---------------------------------------------------------------------------------------------------------------------
.segment Assets
```

```
//---------------------------------------------------------------------------------------------------------------------
// Private assets.
.namespace private {
```

## Routine header

Template (`header_address`, `no_purpose`, `section_order`, `section_item`):

```
// <original address, 4 hex digits; orig build only, the renderer adds it>
// <description: what the routine is for, one sentence; more lines if needed>
// Requires:
// - <register or cell>: <what it must hold>
// Preserves:
// - <register or cell>
// Mutates:
// - <register, cell or flag>: <what it holds after, or how it is changed>
// Notes:
// - <how it works, a trick, an abnormal exit>
<label>:
```

Sections appear only when they have items, in that order (description,
Requires, Preserves, Mutates, Notes), each item a `- ` line with indented continuations.
`Requires:` is every input: a register (`- X: screen column`, `- Y: screen row`, `- A: PETSCII
character`) or a cell (`- cnt__icons: number of icons to draw`). `Mutates:` is every register,
cell or flag the routine changes on purpose for its caller (a result, a flag output, a counter
it steps, a register it deliberately leaves changed). Each section is a heading on its own line with its items under it: what a routine needs,
keeps or changes goes under its heading, never into the description or `Notes:`
(`abi_in_notes`: refused, e.g. a Notes item "A, X and Y are changed" belongs under
`Mutates:`). `Mutates:` replaces archon-c64's `Sets:`;
the style checks read `Sets:` in hand-written source as the same section.

With rc64 facts the lists match the computed ABI: every register the routine reads before
writing is under `Requires:` (`requires_missing`), nothing it changes is under `Preserves:`
(`preserves_contradicted`), nothing it preserves is under `Mutates:` (`mutates_contradicted`).
Flag outputs get a `Mutates:` line (`- C: set when the square is occupied`). Abnormal exits are
said in the header (`exit_unstated`): "never returns", "returns to the caller's caller", "drops
its return address", "inline arguments follow the JSR".

Exemplars (archon-c64, written before `Mutates:`; read their `Sets:` as `Mutates:`, placed
after `Preserves:`):

```
// 62EB
// Gets sound pattern for the current icon.
// Requires:
// - X:
//   $00: Retrieve sound for one player icon only (moving on board)
//   $01: Retrieve sound for two player icons (when in battle)
// - Y: Current player offset (0 for light, 1 for dark, 0 when X is $01)
// Sets:
// - `ptr__player_sound_pattern_lo_list`: Low byte pointer to sound pattern
// - `ptr__player_sound_pattern_hi_list`: High byte pointer to sound pattern
// Preserves:
// - X
get_sound_for_icon:
```

```
// 6629
// Draw a single barrier character.
// A barrier comprises 4 characters in a 2x2 grid.
// Requires:
// - idx__board_row: Screen row where barrier will be drawn.
// - idx__board_col: Screen column where barrier will be drawn.
// - cnt__barrier_character: Initial character id of character in top left position of the grid.
// Sets:
// - flag__was_barrier_drawn: TRUE if the barrier was drawn or FALSE an existing barrier already occupies the
//   screen location.
// - cnt__barrier_character: Updated to character id of character in bottom right position of the grid.
// Preserves:
// - X is purposely untouched
draw_barrier:
```

```
// 677C
// Detect if RUN/STOP or Q key is pressed.
// Sets:
// - `flag__is_complete` is toggled if RUN/STOP pressed. This will force the intro to exit and the options
//   screen to display.
// Notes:
// - Game is reset if Q key is pressed.
// - Subroutine waits for key to be released before exiting.
check_stop_keypess:
```

As `rc64 set header r:$6629 "..."` the same header is the purpose and sections only:

```
Draws a single barrier character (a barrier is 4 characters in a 2x2 grid).
Requires:
- idx__board_row: screen row of the barrier
Preserves:
- X
Mutates:
- flag__was_barrier_drawn: TRUE if drawn, FALSE if a barrier is already there
```

## Block description

Own lines above a stretch of code with one concern (a loop, setting up the SID, clearing the
screen): what the stretch achieves and why it is there (a block may open with the step's verb,
unlike an inline comment). It wraps at 120 like a header:

```
    // Get state of RUN/STOP. Note this retuns the top line status in A, so we can read if other keys were pressed
    // also (as long as it was on the top line).
    jsr STOP
```

```
    // We only handle interrupts when the raster fires. So here we store the default system interrupt handler so that
    // we can call whenever a non-raster interrupt occurs.
    lda CINV
```

## Inline comment

Only what a reader cannot see: a value's meaning, a trick, a hardware effect. Terse: it never
wraps, and the whole line fits in 120 characters (`inline_too_long`); more words belong in a
block description.

```
    ldx #$01 // Voice counter (0 offset)
    sta flag__is_player_sound_enabled,x // Disable voice for each player (light player voice 1, dark player voice 2)
    cpy #$E8 // Screen memory ends at +$03E8 (remaining bytes are used for sprite pointers)
    pha // X position of square
    tay // Convert X=02 to Y=00 or X=03 to Y=01
```

Refused: restating the instruction (`restates_instruction`: `lda counter // load counter`), a
comment that only restates a trivial instruction (`trivial_instruction`: `sei // disable
interrupts`; `pha // X position of square` is fine, it gives the value's meaning), a bare
mechanical verb (`mechanical_verb`: `sta SP0COL,x // Set sprite color`; fine with a reason or
the value's meaning: `// Set AI player selection to none (00=none, 55=light, AA=dark)`), a raw
address for a program thing (`raw_address`: `// small character set at $6000`; name the label).
Allowed addresses: chip registers (`$D000-$DFFF`), offsets (`+$03E8`) and windows of the
memory configuration (`// +$0000-$07FF char memory, +$0400-$07FF screen memory`).

Comments written by rc64 itself (decoded register writes, `operand patched by fill_loop+5`, loop
and copy summaries) are facts, not prose: only the raw-address rule applies to them.

## Explainer

Clever code gets a longer note: a `Notes:` item in the routine header, or a block comment at
the step, and an entry for the program's `docs/INTERESTING.md` (archon-c64 keeps one):

```
// Notes:
// - Icon frames add 24 sprites as follows:
//   - 4 x East facing icons (4 animation frames)
//   ...
// - Mirrored sprite sources are not represented in memory. Instead the sprite uses the original version and logic is
//   used to create a mirrored copy.
```

### Technique explainer

A comment may name the technique the code is and its wider context, with the knowledge base as
the source (one or two sentences, a block comment at the step or a `Notes:` item):

```
// Sprite multiplexer: the usual way demo and game code shows more than eight sprites
// (kb:topic:sprite-multiplexing).
```

Template: `<technique>: <what it is for, from the topic's summary> (kb:topic:<id>)`. The
technique word is the KB topic's title or a word from it; the context comes from the topic
(`rc64 kb topic <id>`), never from memory.

When it may be stated:
- the packet's `## techniques` section gives the topic as a `strong` match (the likely
  technique), or a topic trigger fired for it (`concepts`), or an `algorithm_match` fact is
  cited: state it plainly and cite the topic;
- the match is `weak` (a link): hedge it, `// Looks like a sprite multiplexer ...
  (kb:topic:sprite-multiplexing)`, or mark it `???`;
- no match: look the technique up first (`rc64 kb search`, `rc64 kb topic`); without a match it
  stays a hypothesis.

The comment-against-KB check enforces this: a technique name (a KB topic title) without a
`kb:topic:`, `kb:snippet:` or `algorithm_match` citation is `technique_uncited`; a cited one
stated as fact while its computed match is weak or absent is `technique_unsupported`. Without
a citation the name goes in as a hypothesis: `// ??? sprite multiplexer`.

## Data header

Address, then what the data is: layout, stride, who reads it, what an index means:

```
// 8B94
// Points to a list of sounds that can be made for each icon type. The same sounds may be reused by different icon
// types.
prt__sound_icon_effect_list:
    .word resources.snd__effect_walk_large   // 00
```

```
// BD14
// Set to 0 to render all occupied squares, $80 to disable rendering icons and $01-$79 to render a specified
// square only.
param__render_square_ctl: .byte $00
```

A header that fits on one line stands without dividers. Cells that say nothing on their own (the
unused half of a pair, a spare byte) get no more than that: `// Port 1 of the pair, never read.`

One table is written as one: one label, one header, and one row of the table (a map's row, a tile's
codes, an entry) to a source line.

A column legend above a table row is good practice:

```
    //    UC, WZ, AR, GM, VK, DJ, PH, KN, BK, SR, MC, TL, SS, DG, BS, GB, AE, FE, EE, WE
    .byte 06, 08, 08, 00, 02, 02, 10, 08, 20, 08, 06, 00, 02, 04, 02, 08, 02, 02, 00, 04
```

Tables that continue a group with no blank line between share the group's header (archon-c64's
`ptr__color_row_offset_lo` / `_hi`).

## Markers

- `// fall through` on its own line where a routine's last instruction runs into the next
  routine (`fall_through_unmarked`; archon-c64 predates the rule: 26 places).
- `// ??? <hypothesis>` where a reading is not confirmed by the tools; name its unknowns entry
  (`// ??? only used by the AI (unknowns u:$BD6C)`).
- No `TODO` and no commented-out disassembly in finished output (`todo`, `commented_code`).

## Review items

What the AI considered but could not settle is kept, tagged, for the whole-program passes (A6
architect, A8 final rewrite) and the human reviewer, never thrown away. They are structured
`review` items in semantics.json (kind, text, address for a rejected comment, evidence fact ids, the attempt they came from) and
render as the last header section, a `Review:` heading with one tagged item each (`CANDIDATES`, the
names tried, in `build/orig/` and `docs/REVIEW.md` only: they are development notes, not the
reader's):

```
// Review:
// - CANDIDATES: check_route_to_square (re-ask, refused for route-table claims), find_ground_route
//   (A3, superseded)
// - REJECTED: "lbl_bd37+1 is the route length" - the loop at sub_7348 runs length+1 times (ins:$7361)
// - UNCERTAIN: the distances not in dat_table_7270 may also mean "out of range", not only "adjacent"
```

- `CANDIDATES:` other names proposed for this routine or cell (a refused or superseded answer,
  the second naming, the blind naming, an architect disagreement), each with where it came from
  and why it is not the current name.
- `REJECTED:` a claim a check or the verifier refused, kept with the reason and its fact ids so a
  later pass can see what was wrong and clean it up. It is never stated anywhere else as fact.
  A rejected header claim sits in `Review:`; a rejected inline comment or block description sits
  where it was written, as its own line above the instruction (inline comments never carry it):

  ```
      // REJECTED: "Restart this side's attack state after the hit." - this starts a sound effect on the
      //   side's SID voice: bf08,x is the per-voice effect state the player at $A0B3 tests (ins:$9A79)
      lda #$81
  ```
- `UNCERTAIN:` a reading the AI holds but could not confirm, too long for an inline `// ???`; or,
  filed by rc64, a name that says the opposite of the purpose beside it.

A whole-program pass reads every review item before it renames or rewrites; resolving one
removes it (and records the resolution in the record's history). Items still open at the end stay
in the source and are listed in `docs/REVIEW.md`, so a reader sees exactly what is not settled.

## Numbers by use

Decimal for counts and sizes (`ldx #16`, `.const BYTES_PER_SPRITE = 64`), `%` binary for bit
patterns (`lda #%0001_0010` into `VMCSB`), hex for addresses and masks (`and #$3F`). A named
constant beats any literal (archon-c64: "Where relevant, all magic numbers will be replaced with
a descriptive constant"). Not checked by a tool: the use of a number is not known soundly enough.
