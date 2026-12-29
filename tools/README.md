# tools

Small Python helpers used while reverse engineering. They ship with rc64. Run each with `uv run python tools/<name>.py`.

| Tool | Purpose |
| --- | --- |
| `prginfo.py` | Summarise a PRG: load range, size, SHA-256, and for a BASIC program its lines and `SYS` target. `--json` for machine-readable output. |
| `vsfport.py` | Port a C64 VICE snapshot to another VICE version: transplants RAM, CPU, VIC-II, SID and CIA state into a template snapshot saved by the target VICE. Not cycle exact. |
| `mdview.py` | View a Markdown file as HTML in the browser, with Mermaid diagrams drawn (for `docs/DEPENDENCY_GRAPH.md`). Writes `<file>.html` beside it; the page loads marked and Mermaid from a CDN. `--no-open` only writes the page. |
| `sidid.py` | Name known music players, packers and library routines in a PRG, a SID file or a raw binary (`--load`) by byte signature, with the matcher `rc64 analyze` uses. `--cfg sidid.cfg` adds a SIDId configuration file, `--table` a table of your own. Needs no workspace. |
| `gfx2png.py` | Draw sprites, a charset, a bitmap or a screen from raw bytes as a PNG, with the generators `rc64 build` uses for `docs/assets/*.png`, at the same scale: offset, size, stride, mode and colours on the command line, or `--workspace W --object d:$2000` for the picture of one object. Standard library only. |
