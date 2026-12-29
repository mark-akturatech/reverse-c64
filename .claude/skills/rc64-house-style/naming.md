# Naming

Source: archon-c64 README "Conventions" (quoted where marked) and its `src/*.asm`.
Checked by `rc64 set` (refuses) and `rc64 style` (reports); the rule codes are given.

## Variables and data: one role prefix

Every cell and every data object takes exactly one role prefix (`missing_prefix`,
`unknown_prefix`, `double_prefix`). The facts back the prefix (`prefix_unsupported`): rc64
checks it against the cell's `cell_profile` shapes, or its accesses when there is no profile.

| Prefix | Means (archon-c64 README) | Backed by (rc64) | archon-c64 example |
|---|---|---|---|
| `data__` | "Calculated or derived results or data stored for use later." Only when no prefix below fits: refused on a cell whose profile has exactly one shape a closer prefix names. A position, a speed, a heading or a digit that is stepped is still `data__`: being stepped does not make a value a count | anything | `data__curr_player_color`, `data__board_square_color_list` |
| `flag__` | "Used specifically for conditional logic." | a `flag` shape, or a test with two stored constants; no profile: a test | `flag__is_light_turn`, `flag__ai_player_selection` |
| `ptr__` | "Pointer to a memory address location." | a `pointer` shape or partner; no profile: an indirect pair | `ptr__player_sound_pattern_lo_list` |
| `idx__` | "Index to an item within a block of memory (or array)." | an `index` shape | `idx__board_row`, `idx__sound_movement_pattern` |
| `cnt__` | "A value that is incremented within a loop ... used to perform operations a specific number of times." Not an index, and not a value that happens to be stepped (a position). | a `counter` shape; no profile: INC/DEC or a stepped store | `cnt__countdown_timer`, `cnt__magic_square` |
| `temp__` | "Value stored specifically so that it can be retrieved later after some interim operations. ... not used outside of the routine that stored it." | (lifetime web inside one routine) | (archon-c64 writes `data__temp_...`; new output uses `temp__`) |
| `txt__` | "Pointer to the start memory location of a string of text." | a text object | `resources.txt__game_light_wins` |
| `snd__` | "Pointer to the start memory location containing a sound pattern." | a sound data object | `resources.snd__effect_walk_large` |
| `param__` | "The memory address is a parameter used to configure a subroutine." | a `param` shape | `common.param__icon_offset_list` |
| `state__` | an enumerated state a state machine steps through (rc64, from the profiles) | an `enum` shape or a state-machine cell | (archon-c64 uses `state__` on state handler *code*; new output does not) |

The one composition: `ptr__txt__` and `ptr__snd__`, a pointer (or table of pointers) to text or
a sound pattern (`board.private.ptr__txt__game_list`).

## Suffixes

| Suffix | Means | Rule |
|---|---|---|
| `_list` | "The label is followed by two or more related items." A table. | any prefix |
| `_fn` | "a pointer to a routine (function)/code" | needs `ptr__` (`suffix_needs_prefix`); the cell is jumped through |
| `_ctl` | a flag or parameter whose values select how the code runs (an enum constant) | needs `flag__` or `param__` (archon-c64 `param__render_square_ctl`) |
| `_curr` | "a variable that holds the current value of a calculation, loop or repeated logic" | archon-c64 also writes `curr` inside the name: `data__sprite_curr_x_pos_list` |
| `_lo`, `_hi` | the low and high halves of a split pointer table or pair | pair them: `ptr__screen_row_offset_lo` / `_hi` |

## Code labels

"Labels used to identify code addresses will be named to appropriately describe the
functionality of the proceeding code." Lower snake case, a verb first, no role prefix
(`code_prefix`): `get_sound_for_icon`, `convert_coord_sprite_pos`, `check_option_keypress`,
`draw_barrier`, `wait_for_jiffy`.

Multi-labels (KickAssembler `!name`) are for the inside of a routine: "code labels within a
subroutine that are not intended to be called externally ... will be treated as multi-labels".
The four standard ones are `!skip` (logic skipped by a condition), `!loop`, `!next` (out of a
loop) and `!return`; a routine may also use descriptive ones (`!check_f7`, `!row_loop`,
`!two_player`). "Double or more jumps (eg jmp !loop++) will not be used" (`double_jump`; a2d
bans `:++` too).

An `rc64` workspace names a label inside a routine with `rc64 set label l:$XXXX name` (an
instruction start that is not a routine entry or object start). A name that says something
stays as it is, so keep it unique and descriptive (`fill_loop`, not `loop`). The readable build
writes a label with no such name (a tool's, or `return_from_` + the routine) as `!loop`, `!next`,
`!skip` or `!return` by itself.

No name, of code or data, has an address of the program in it (`data__map_5aef_list`): it says
nothing of what the thing is and counts as a tool's name.

### Self-modified operands: `smc__` argument labels

An operand the program rewrites gets a KickAssembler argument label on its first byte, named
`smc__` + what the value is (`smc_prefix`; the facts must show a patch, `prefix_unsupported`):

```
fill_loop:
    lda smc__fill_value: #$00   // the value stored, stepped by the INC below
    sta $0400,x
    inc smc__fill_value
```

`rc64 set label l:$0811 smc__fill_value` (the operand byte, one after the opcode) writes it; the
renderer emits `lda smc__fill_value: #$00` and every reference to `$0811` uses the name, the
high byte as `smc__fill_value+1`. Do this for every operand the program patches: a reader should
never meet `fill_loop+1`.

## Constants and chip names

"Constant labels will use all caps." (`bad_casing`): `NUM_SCREEN_COLUMNS`, `FLAG_ENABLE`,
`BYTES_PER_SPRITE`, `KEY_F7`. Enumerations: one constant per value with a shared stem
(`RIGHT_FACING_ICON_FRAME`, `LEFT_FACING_ICON_FRAME`).

"IO and kernel address constants are named using labels defined in Mapping the Commodore 64 by
Sheldon Leemon": `EXTCOL`, `VMCSB`, `SCROLX`, `SP0COL`, `CI2PRA`, `LSTX`, `FREEZP`, `STOP`.
rc64 gives these from the KB (`rc64 kb addr $D020`); never rename a KB symbol.

Not constants: KickAssembler `.var` (assembler variables, lower camel case allowed).

## Namespaces and files

"Each file will implement a separate namespace" (`.filenamespace board`). "Code and labels that
are not used outside of the file will be wrapped in a private namespace within the file"
(`.namespace private { ... }`). Other files refer to a name by namespace
(`common.param__icon_offset_list`); a name inside `private` is used only in its own file.

## Word order, plurals, abbreviations

- Prefix, then qualifier, then the thing, then its attribute, then the suffix:
  `data__` `curr_` `player_` `color`; `ptr__` `screen_row_` `offset_` `lo`;
  `data__` `sprite_` `curr_` `x_pos_` `list`.
- One spelling: `color`, not `colour`, in labels and comments (lint: `spelling`).
- A boolean flag reads as a question with `is`, `was`, `did`: `flag__is_light_turn`,
  `flag__was_barrier_drawn`, `flag__did_player_weapon_hit_list`.
- Singular nouns, with `_list` for a table: `data__magic_square_col_list`, not
  `data__magic_square_cols`.
- Abbreviations only from the house list (rc64 `style/terms.py`): `ptr`, `idx`, `cnt`, `temp`,
  `txt`, `snd`, `param`, `fn`, `ctl`, `curr`, `lo`, `hi`, `pos`, `num`, `max`, `min`, `len`,
  `addr`, `col`, `row`, `irq`, `nmi`, `zp`, `init`, `calc`, `prev`, `src`, `dst`, `buf`,
  `char`, `bg`, `fg`, `msg`, `ai`, `sfx`, `gfx`, `x2`. Any other short form is an
  `unknown_word` (archon-c64 has `adj`, `fq`, `pref`, `adv`, `vert`, `pow2`).
- Every other label word is a term of the program's `TERMINOLOGY.md` or a word the KB uses
  (`unknown_word` otherwise: a misspelling, or a term to add: terminology.md).

## Shared cells

archon-c64: "The source uses some temporary memory addresses for multiple different purposes
... we do not reuse temporary memory addresses for more than one purpose." In a byte-identical
reverse the cell stays shared, so:

- uses that never overlap in lifetime (separate `cell_classes` webs) get one name each, as
  KickAssembler `.label` aliases on the same address (KickAssembler 5.25 accepts two `.label`s
  on one address without a warning);
- uses that overlap get one name and a header listing every use:

```
// BF24
// Shared: the colour phase while the board is drawn, the sprite frame in the arena,
// the x offset of a walking icon.
data__curr_square_color_code: .byte $00
```

## Differences from archon-c64 (for new output)

`temp__` instead of `data__temp_...`; no `state__` on code labels; `smc__` argument labels;
`data__` only where nothing closer fits; counts written in decimal. archon-c64's own
inconsistencies (typo prefixes `prt__`, `date__`; `ptr__` on tables of IDs) are not models.
