"""Draw the charts of the benchmarks page from ``docs/benchmarks/charts/charts.json``.

Each chart is written twice, for the light and the dark theme of the docs:

    python tools/benchmark_charts.py
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any
from xml.sax.saxutils import escape  # nosec B406  # writes text, parses nothing

FOLDER = Path(__file__).resolve().parents[1] / "docs" / "benchmarks" / "charts"
WIDTH = 402
SCALE = 260  # pixels for 100%
BAR = 13
THEMES = {
    "light": {"ink": "#111111", "soft": "#555555", "grid": "#d9d9d9", "paper": "#ffffff"},
    "dark": {"ink": "#f2f2f2", "soft": "#b3b3b3", "grid": "#4a4a4a", "paper": "#1e2129"},
}
STYLE = 'font-family="Roboto, Helvetica, Arial, sans-serif"'


def _lines(text: str, most: int) -> list[str]:
    """Break a text into lines of at most ``most`` characters."""
    lines = [""]
    for word in text.split():
        if len(lines[-1]) + len(word) >= most:
            lines.append("")
        lines[-1] = f"{lines[-1]} {word}".strip()
    return lines


def _share(count: int, total: int) -> str:
    """Write a share, so that a few of many never reads as none or as all."""
    percent = 100 * count / total
    near_an_end = 0 < percent < 1 or 99 < percent < 100
    return f"{percent:.1f}%" if near_an_end else f"{percent:.0f}%"


def draw(chart: dict[str, Any], theme: dict[str, str]) -> str:
    """Return one chart as SVG: a pair of bars for each row, on a scale from 0 to 100%."""
    ink, soft, grid, paper = (theme[k] for k in ("ink", "soft", "grid", "paper"))
    out: list[str] = []

    def text(x: float, y: float, words: str, size: int = 14, fill: str = ink, **more: str) -> None:
        extra = "".join(f' {k.replace("_", "-")}="{v}"' for k, v in more.items())
        out.append(
            f'<text x="{x}" y="{y}" font-size="{size}" fill="{fill}"{extra}>{escape(words)}</text>'
        )

    def box(x: float, y: float, width: float, *, now: bool) -> None:
        fill = ink if now else "url(#before)"
        out.append(
            f'<rect x="{x + 0.75}" y="{y + 0.75}" width="{max(width - 1.5, 0.5):.1f}" '
            f'height="{BAR - 1.5}" fill="{fill}" stroke="{ink}" stroke-width="1.5"/>'
        )

    y = 20
    text(0, y, chart["title"], 17, font_weight="700")
    y += 10
    for number, name in enumerate(chart["bars"]):
        box(0, y + 4, 26, now=bool(number))
        text(34, y + 15, name, 14)
        y += 21
    y += 14
    top = y
    marks = len(out)
    for name, *pair in chart["rows"]:
        text(0, y + 14, name, 14, font_weight="500")
        y += 21
        for number, (count, total) in enumerate(pair):
            width = SCALE * count / total
            if count:
                box(0, y, width, now=bool(number))
            words = f"{_share(count, total)}  ({count:,} of {total:,})"
            text(width + 7 if count else 5, y + 11.5, words, 13, soft if not number else ink)
            y += BAR + 3
        y += 10
    lines = [
        f'<line x1="{0.5 + SCALE * part / 4}" x2="{0.5 + SCALE * part / 4}" y1="{top}" '
        f'y2="{y}" stroke="{grid}" stroke-width="{1.5 if not part else 1}"/>'
        for part in range(5)
    ]
    out[marks:marks] = lines
    for part in range(3):
        text(
            SCALE * part / 2,
            y + 16,
            f"{50 * part}%",
            12,
            soft,
            text_anchor=("start", "middle", "middle")[part],
        )
    y += 38
    for line in _lines(chart["note"], 60):
        text(0, y, line, 13, soft)
        y += 18
    # A strip of paper behind each number keeps the grid out of it.
    body = "\n".join(out).replace(
        "<text ", f'<text paint-order="stroke" stroke="{paper}" stroke-width="4" '
    )
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="-4 0 {WIDTH + 8} {y}" '
        f'width="{WIDTH + 8}" height="{y}" role="img" {STYLE}>\n'
        f"<title>{escape(chart['title'])}</title>\n"
        '<defs><pattern id="before" width="5" height="5" patternUnits="userSpaceOnUse" '
        f'patternTransform="rotate(45)"><rect width="5" height="5" fill="{paper}"/>'
        f'<rect width="1.4" height="5" fill="{ink}"/></pattern></defs>\n{body}\n</svg>\n'
    )


def main() -> int:
    """Write every chart in both themes."""
    charts = json.loads((FOLDER / "charts.json").read_text(encoding="utf-8"))
    for name, chart in charts.items():
        for theme, colours in THEMES.items():
            path = FOLDER / f"{name}-{theme}.svg"
            path.write_text(draw(chart, colours), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
