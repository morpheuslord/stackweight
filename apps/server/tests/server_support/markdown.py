"""Read a Markdown table into dictionaries."""

from __future__ import annotations

from pathlib import Path


def read_markdown_table(path: Path, heading: str) -> list[dict[str, str]]:
    """Return the rows of the first table after ``heading``, keyed by the header cells."""
    lines = path.read_text(encoding="utf-8").splitlines()
    start = next(i for i, line in enumerate(lines) if line.lstrip("# ").strip() == heading)
    table = []
    for line in lines[start + 1 :]:
        if line.startswith("|"):
            table.append([cell.strip() for cell in line.strip().strip("|").split("|")])
        elif table:
            break
    header, _separator, *rows = table
    return [dict(zip(header, row, strict=True)) for row in rows]
