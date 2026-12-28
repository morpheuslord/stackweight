"""The charts of the benchmarks page show the figures of their data file and of the page."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]


def test_the_charts_are_drawn_from_their_figures() -> None:
    spec = importlib.util.spec_from_file_location("charts", ROOT / "tools/benchmark_charts.py")
    assert spec is not None
    assert spec.loader is not None
    charts = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(charts)
    page = (ROOT / "docs/benchmarks/index.md").read_text(encoding="utf-8")
    for name, chart in json.loads((charts.FOLDER / "charts.json").read_text("utf-8")).items():
        for theme, colours in charts.THEMES.items():
            drawn = (charts.FOLDER / f"{name}-{theme}.svg").read_text(encoding="utf-8")
            assert drawn == charts.draw(chart, colours), "run tools/benchmark_charts.py again"
            assert f"charts/{name}-{theme}.svg#only-{theme}" in page
        for row in chart["rows"]:
            for count, _ in row[1:]:
                assert f"{count:,}" in page
