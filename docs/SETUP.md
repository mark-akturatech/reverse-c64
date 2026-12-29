# Setup

reverse-c64 is developed and tested on Arch Linux. Other Linux systems should work with the same tools.
macOS and Windows are untested.

## What you need

| Tool | For | Arch Linux |
| --- | --- | --- |
| [Claude Code](https://claude.com/claude-code) | running the AI stages | see its site |
| [uv](https://docs.astral.sh/uv/) and Python 3.12 or later | running rc64 | `sudo pacman -S uv python` |
| [VICE](https://vice-emu.sourceforge.io/) 3.10 | running and checking programs | `sudo pacman -S vice` |
| Java | KickAssembler | `sudo pacman -S jre-openjdk` |
| [KickAssembler](https://theweb.dk/KickAssembler/) 5.25 | building the source | `paru -S kickassembler` (AUR) |
| Xvfb | running VICE out of sight | `sudo pacman -S xorg-server-xvfb` |

`uv run rc64 doctor` lists Xvfb as optional, because the analysis works without it. A full run needs it.

### KickAssembler without a package

rc64 calls a command named `kickass`. If you downloaded `KickAss.jar` yourself, make one, for example
in `~/.local/bin/kickass`:

```sh
#!/bin/sh
exec java -jar /path/to/KickAss.jar "$@"
```

Then `chmod +x ~/.local/bin/kickass`, and make sure that directory is on your `PATH`.

### C64 ROMs

rc64 reads the BASIC, KERNAL and character ROMs that come with VICE, from `/usr/share/vice/C64`,
`/usr/local/share/vice/C64` or `/usr/lib/vice/C64`. Some distributions, Debian and Ubuntu among them,
ship VICE without the ROMs. In that case get them from the VICE source release, and if they are
somewhere else, set `RC64_ROM_DIR` to that directory.

## Install

```sh
git clone https://github.com/mark-akturatech/reverse-c64.git
cd reverse-c64
uv sync
uv run rc64 doctor
```

`doctor` prints every tool it found. `kickass`, `java`, `x64sc` and `c1541` must be there. The other
assemblers in its list (64tass, ACME, DASM, ca65, ld65) are not needed.

Then start `claude` in the same directory and type `/rc64 path/to/game.prg --deep`.

## Good to know

- **Subscription or API key.** The run starts its own Claude Code sessions. If `ANTHROPIC_API_KEY` is
  set in your shell, they may be billed to the API instead of your subscription. Unset it if you do not
  want that.
- **What it may do.** Those sessions may read and edit files and run `rc64` without asking. The project
  also has Claude Code hooks (`.claude/settings.json`), which run `rc64 hook`; Claude Code asks whether
  you trust the directory the first time.
- **The web.** The research stage searches for what is published about the program. Only the program's
  own title and author and a fixed list of general words are sent.
- **Memory.** Analysing a large program can take 10 GB. Runs on the same machine take turns.

## Following and stopping a run

```sh
uv run rc64 pipeline status work/game                # each stage: done, running, pending or failed
uv run rc64 pipeline run work/game --detach          # carry on after a stop
uv run rc64 pipeline run work/game --retry-failed    # try again what was left out
uv run rc64 pipeline stop work/game                  # stop it
```

The log is `work/game/.rc64/run/run.log`.

## When something fails

| What you see | What to do |
| --- | --- |
| `kickass not found on PATH` | See "KickAssembler without a package" above. |
| `doctor` says a required tool is missing | Install it and run `doctor` again. |
| The program starts at the wrong address | Give the start: `--entry '$C000'`. |
| The wrong file was taken from a zip | Run `uv run rc64 pipeline plan game.zip` to list them, then add `--member NAME`. |
| The wrong file was taken from a disk | Add `--boot NAME`. |
| `output/<name>/` is not there at the end | Publishing was refused. The end of the log lists what is missing. |

## Working on rc64 itself

```sh
uv run ruff check .
uv run ruff format --check .
uv run mypy
uv run pytest -q
```

Tests that need KickAssembler or the ROMs are skipped when those are missing.
