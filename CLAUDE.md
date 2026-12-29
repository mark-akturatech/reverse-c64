# reverse-c64

AI-assisted reverse engineering of Commodore 64 programs into documented, byte-identical
KickAssembler source. `/rc64 <input> --deep` does the whole job. Start with `README.md`; every
command is in `docs/REFERENCE.md`, and the finished folder in `docs/RELEASE-LAYOUT.md`.

## Rules

- Python only: the `rc64` package (`src/rc64/`) and the helpers in `tools/`. Run things through
  `uv run`.
- Workspaces live in `work/<name>/`, finished decompiles in `output/<name>/`. Neither is committed,
  and no program image is.
- Facts versus semantics. `.rc64/facts.json` is written only by tools; `.rc64/semantics.json` by
  models and people. Never hand-edit facts; fix the pass that produced them. Every record carries
  `authority: observed | derived | inferred`.
- The byte-identical gate is blocking. If `rc64 verify` reports a SHA mismatch, the task is not done.
- `kb/` is generated. Do not edit it by hand.
- rc64 has no runtime dependencies. Do not add one without asking.

## Checks

```
uv run rc64 doctor
uv run ruff check . && uv run ruff format --check . && uv run mypy && uv run pytest -q
```
