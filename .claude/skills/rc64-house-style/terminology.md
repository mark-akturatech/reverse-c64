# Terminology

Each program has one `TERMINOLOGY.md` (workspace root or `docs/`): the controlled vocabulary for
every label and comment. archon-c64's is the model:

```
- `Icon`: An icon is a game piece, such as a Unicorn or Wizard.
- `Light` and `Dark`: Archon comprises two sides. ...
- `Challenge`: When two icons occupy the same square, they will initiate a challenge. ...
```

## Format

- One list item per term: the term back-quoted, a colon, its definition (two terms may share
  one: `` `Light` and `Dark` ``; `` `Weapon/Projectile` `` gives two).
- Banned synonyms in a `Not:` sentence at the end: ``- `Icon`: A game piece, such as a Unicorn.
  Not: piece, figure.``
- Define each term once, from the program's own text (screens, messages, manuals); a term the
  program shows on screen wins over a general word.

## Use

- Label words and comment terms use the terms; a banned synonym is `banned_synonym` (labels and
  comments). Label words that are neither terms, house abbreviations (naming.md) nor words the
  KB uses are `unknown_word`: a misspelling (`keypess`, `enabed`) or a term to add.
- One concept, one word, across the whole program: names drift across routines; so look the word up here before naming.

## Adding a term

Only the architect skill adds or changes terms (`/re-overview` seeds the list from the
program's own words, `/re-integrate` keeps it consistent). Another skill that needs a new word names it in
its answer (`new_term: <word>: <definition>`) and uses it; the architect accepts it, maps it
to an existing term, or bans it. A banned word is replaced everywhere in the same pass.

## archon-c64 as a check

`rc64 style source src/*.asm --terms TERMINOLOGY.md` runs the house-style checks
over archon-c64 with `piece` banned: it reports where the hand source mixes the two words.
Game nouns that archon-c64's terms do not define (spell, elemental, the icon names) show as
`unknown_word`.
