#!/usr/bin/env python3
"""Render the real output of `ai-contribution-policy check REPO` as a terminal-style SVG.

    python scripts/make_demo_svg.py jhy/jsoup docs/demo.svg

The text is exactly what the command prints (long links are shortened so the
picture stays readable); only the colors are added here.
"""

from __future__ import annotations

import html
import os
import re
import sys
import textwrap

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "skills", "ai-contribution-policy", "scripts"))
import ai_contribution_policy as acp  # noqa: E402

WIDTH = 96  # characters per line
CHAR_W = 8.4
LINE_H = 20
PAD = 22
TOP = 46
COLORS = {"forbids": "#ff8a80", "disclosure": "#ffd479", "allowed": "#8fe3a6", "agents": "#9ab8ff",
          "unclear": "#c9d1d9", "none": "#c9d1d9"}


def shorten_url(url: str) -> str:
    # https://github.com/o/r/blob/<40 hex>/path?plain=1#L5 -> https://github.com/o/r/blob/d90d575/path#L5
    url = re.sub(r"/blob/([0-9a-f]{7})[0-9a-f]{33}/", r"/blob/\1/", url)
    return url.replace("?plain=1", "")


def render(repo: str, text: str, verdict: str, exit_code: int) -> str:
    lines = []
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith("https://"):
            line = line.replace(stripped, shorten_url(stripped))
        indent = len(line) - len(line.lstrip())
        wrapped = textwrap.wrap(line.strip(), WIDTH - indent - 2) or [""]
        for i, part in enumerate(wrapped):
            lines.append(" " * (indent + (2 if i else 0)) + part)
    prompt = f"$ ai-contribution-policy check {repo}"
    after = f"$ echo $?   # {exit_code}"
    rows = [("prompt", prompt)] + [("out", ln) for ln in lines] + [("out", ""), ("prompt", after)]
    width = int(PAD * 2 + WIDTH * CHAR_W)
    height = TOP + LINE_H * len(rows) + PAD
    out = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}" '
        f'role="img" aria-labelledby="t d">',
        f"<title id=\"t\">ai-contribution-policy check {html.escape(repo)}</title>",
        f"<desc id=\"d\">Terminal output: {html.escape(repo)} {html.escape(verdict)}, with the quoted rule and a link "
        f"to the line, and what to do.</desc>",
        "<style>text{font-family:ui-monospace,SFMono-Regular,Menlo,Consolas,'Liberation Mono',monospace;font-size:14px;"
        "white-space:pre;fill:#d6dde6}.p{fill:#8b98a8}.h{font-weight:700}.v{font-weight:700}.u{fill:#7f8ea3}"
        ".q{fill:#eef2f6}.s{fill:#8b98a8}</style>",
        f'<rect width="{width}" height="{height}" rx="10" fill="#151b23"/>',
        f'<rect width="{width}" height="30" rx="10" fill="#222b36"/><rect y="20" width="{width}" height="10" fill="#222b36"/>',
        '<circle cx="20" cy="15" r="5.5" fill="#ff5f57"/><circle cx="38" cy="15" r="5.5" fill="#febc2e"/>'
        '<circle cx="56" cy="15" r="5.5" fill="#28c840"/>',
    ]
    y = TOP + 6
    for kind, line in rows:
        cls = ""
        style = ""
        stripped = line.strip()
        if kind == "prompt":
            cls = "p"
        elif line.startswith(repo + ":"):
            cls, style = "v", f' style="fill:{COLORS.get(verdict, "#d6dde6")}"'
        elif stripped in ("Evidence", "What to do"):
            cls = "h"
        elif stripped.startswith("https://"):
            cls = "u"
        elif stripped.startswith('"') or (line.startswith("      ") and not stripped.startswith("[")):
            cls = "q"
        elif stripped.startswith("Checked:") or stripped.startswith("Detection is"):
            cls = "s"
        attr = f' class="{cls}"' if cls else ""
        out.append(f'<text x="{PAD}" y="{y}"{attr}{style} xml:space="preserve">{html.escape(line)}</text>')
        y += LINE_H
    out.append("</svg>")
    return "\n".join(out) + "\n"


def main() -> int:
    if len(sys.argv) != 3:
        print(__doc__)
        return 1
    repo, target = sys.argv[1], sys.argv[2]
    result = acp.check(repo, acp.find_token())
    if result.error:
        print(result.error, file=sys.stderr)
        return 1
    text = acp.format_text(result, color=False, max_evidence=1)
    svg = render(result.repo, text, result.policy.verdict, result.exit_code)
    with open(target, "w", encoding="utf-8") as fh:
        fh.write(svg)
    print(f"wrote {target}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
