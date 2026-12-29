"""View a Markdown file (with Mermaid diagrams) as HTML in the browser.

Writes `<file>.html` next to the Markdown (or to `-o`), with the Markdown embedded and rendered in
the page by marked, and every ```mermaid block drawn by Mermaid. Both scripts load from the
jsDelivr CDN at pinned versions, so viewing needs a network connection; nothing is installed.
Large graphs are allowed (Mermaid's default text and edge limits are raised).

Usage: uv run python tools/mdview.py <file.md> [-o out.html] [--no-open]
"""

from __future__ import annotations

import argparse
import html
import json
import sys
import webbrowser
from pathlib import Path

MARKED = "https://cdn.jsdelivr.net/npm/marked@12.0.2/marked.min.js"
MERMAID = "https://cdn.jsdelivr.net/npm/mermaid@10.9.1/dist/mermaid.min.js"

PAGE = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title}</title>
<style>
  :root {{ --bg: #ffffff; --fg: #1f2328; --muted: #656d76; --line: #d0d7de; --code: #f6f8fa; }}
  @media (prefers-color-scheme: dark) {{
    :root {{ --bg: #0d1117; --fg: #e6edf3; --muted: #8d96a0; --line: #30363d; --code: #161b22; }}
  }}
  body {{ background: var(--bg); color: var(--fg); margin: 0;
         font: 15px/1.55 -apple-system, "Segoe UI", Helvetica, Arial, sans-serif; }}
  main {{ max-width: 1200px; margin: 0 auto; padding: 24px 16px 64px; }}
  h1, h2, h3 {{ border-bottom: 1px solid var(--line); padding-bottom: .3em; }}
  a {{ color: #4493f8; }}
  code {{ background: var(--code); padding: .1em .35em; border-radius: 4px;
         font: 13px ui-monospace, SFMono-Regular, Menlo, monospace; }}
  pre {{ background: var(--code); padding: 12px; border-radius: 6px; overflow: auto; }}
  pre code {{ padding: 0; background: none; }}
  table {{ border-collapse: collapse; display: block; overflow: auto; }}
  th, td {{ border: 1px solid var(--line); padding: 4px 10px; }}
  .mermaid {{ background: #ffffff; border: 1px solid var(--line); border-radius: 6px;
             padding: 12px; overflow: auto; margin: 16px 0; }}
  .mermaid svg {{ max-width: none; }}
  .note {{ color: var(--muted); font-size: 13px; }}
</style>
</head>
<body>
<main id="content"><p class="note">Rendering {title}...</p></main>
<script src="{marked}"></script>
<script src="{mermaid}"></script>
<script>
  const source = {source};
  const el = document.getElementById("content");
  el.innerHTML = marked.parse(source);
  // turn ```mermaid blocks into diagram containers
  el.querySelectorAll("pre > code.language-mermaid").forEach((code) => {{
    const div = document.createElement("div");
    div.className = "mermaid";
    div.textContent = code.textContent;
    code.parentElement.replaceWith(div);
  }});
  mermaid.initialize({{
    startOnLoad: false,
    securityLevel: "loose",
    maxTextSize: 10000000,
    maxEdges: 100000,
    flowchart: {{ htmlLabels: true, useMaxWidth: false }},
  }});
  mermaid.run({{ querySelector: ".mermaid" }}).catch((e) => console.error(e));
</script>
</body>
</html>
"""


def render(md: str, title: str) -> str:
    # the Markdown goes in as a JSON string; `</` is escaped so the text cannot end the script
    source = json.dumps(md).replace("</", "<\\/")
    return PAGE.format(title=html.escape(title), source=source, marked=MARKED, mermaid=MERMAID)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("file", type=Path, help="the Markdown file")
    ap.add_argument("-o", "--out", type=Path, help="the HTML file (default: <file>.html)")
    ap.add_argument("--no-open", action="store_true", help="write the page, do not open it")
    args = ap.parse_args(argv)
    if not args.file.is_file():
        print(f"mdview: no such file: {args.file}", file=sys.stderr)
        return 2
    out = args.out or args.file.with_suffix(".html")
    out.write_text(render(args.file.read_text(), args.file.name))
    print(out)
    if not args.no_open:
        webbrowser.open(out.resolve().as_uri())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
