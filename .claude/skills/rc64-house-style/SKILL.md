---
name: rc64-house-style
description: The reverse-c64 house style every AI skill writes to - label names (role prefixes such as cnt__ and ptr__, suffixes, code labels and multi-labels, constants, smc__ argument labels, shared cells), the program's TERMINOLOGY.md vocabulary, and each comment kind (file header, section divider, routine header with Requires/Preserves/Mutates/Notes, block, inline, data header, explainer, // fall through, // ??? hypotheses) with templates and exemplars from the owner's archon-c64 source. Load it before naming or commenting anything in an rc64 workspace, and run its checks before writing.
---

# The rc64 house style

One style for every name and comment rc64's AI layer writes, taken from the hand-made reverse
of Archon ([archon-c64](https://github.com/mark-akturatech/archon-c64): README "Conventions", `TERMINOLOGY.md`, `src/*.asm`) and checked
against the a2d style guide, the KickAssembler manual, Leemon's *Mapping the Commodore 64* and
the original ROM listings. Where archon-c64 and this file differ, this
file wins for new output; the differences are listed in the reference files.

Read only the reference you need:

| Writing | Read |
|---|---|
| a label for a cell, table, routine, code label or constant | [naming.md](naming.md) |
| a routine header, data header, block or inline comment | [comments.md](comments.md) |
| any word for a game or program concept, or a new term | [terminology.md](terminology.md) |

## The rules in one screen

- **Variables and data** take one role prefix: `data__`, `flag__`, `ptr__`, `idx__`, `cnt__`,
  `temp__`, `txt__`, `snd__`, `param__`, `state__` (`ptr__txt__`/`ptr__snd__` is the one
  composition). `data__` only when no closer prefix fits the cell's profile. Suffixes: `_list`
  (a table), `_fn` (with `ptr__`), `_ctl` (with `flag__` or `param__`), `_curr`, `_lo`/`_hi`.
- **Code labels** say what the code after them does, lower snake case, no role prefix. Inside a
  routine use multi-labels (`!loop`, `!skip`, `!next`, `!return`, or `!check_f7`); never jump
  over a multi-label (`!loop++`). A rewritten operand gets an argument label `smc__name`.
- **Constants** are upper snake case; chip registers and KERNAL names are Mapping the C64's
  (`EXTCOL`, `VMCSB`, `CHROUT`); never invent a name for a register the KB names.
- **Words** come from the program's `TERMINOLOGY.md`; a banned synonym (`Not:`) is never used.
- **Every routine** has a header: original address (orig build only, added by the renderer), description, then `Requires:`,
  `Preserves:`, `Mutates:`, `Notes:` (only those that apply, in that order, each a heading with
  `- ` items) matching the computed ABI, a line for flag outputs and for abnormal exits (no
  return, stack drop, inline arguments). What a routine needs, keeps or changes is said only
  under its heading (`abi_in_notes`). Headers and block descriptions wrap at 120; an inline
  comment never wraps and its whole line fits in 120 (`inline_too_long`).
- **Comments** say what a reader cannot see: why, a value's meaning, a trick, a hardware effect.
  Never restate the instruction, never begin with a bare mechanical verb (`Set sprite color`),
  never write a raw `$XXXX` for a program thing (name it); offsets (`+$03E8`), chip registers and
  memory-configuration windows are fine. `// fall through` where code runs into the next routine.
  `// ???` marks a hypothesis the tools could not confirm (link its unknowns entry).
- **Numbers by use**: decimal for counts and sizes, `%` binary for bit patterns, hex for
  addresses and masks (archon-c64 writes counts in hex; new output follows this rule).
- **Density** (archon-c64): 10.6% of instructions carry an inline comment (median 4 words), 0.40
  comment lines per instruction, a header on every routine and table.

## Check before writing

Free checks run before any second model call:

```
rc64 set --check label v:$BD2B cnt__moves            # every validator, nothing written
rc64 set --check header r:$6422 "Converts ...\nRequires:\n- A: board column"
rc64 style check <workspace>                          # all findings over the semantics
rc64 style source <file.asm> --terms TERMINOLOGY.md   # the same over KickAssembler text
```

`rc64 set` refuses (exit 1, the rule named) a name or comment that breaks a mechanical rule:
`missing_prefix`, `unknown_prefix`, `double_prefix`, `code_prefix`, `smc_prefix`,
`suffix_needs_prefix`, `bad_casing`, `prefix_unsupported` (the facts do not back the prefix),
`raw_address`, `mechanical_verb`, `trivial_instruction`, `restates_instruction`, `no_purpose`,
`section_order`, `section_item`, `preserves_contradicted`, `sets_contradicted`.
`rc64 style check` also reports `requires_missing`, `exit_unstated`, `unknown_word` and
`banned_synonym`; `rc64 status` counts them under "house style". Fix the cause; never reword
only to get past a rule.

What no tool checks is the verifier's checklist: the name says what the cell is *for*; the
purpose is true of the facts (`rc64 show routine`); word order (naming.md); one name per concept across the program; a comment earns its
line.
