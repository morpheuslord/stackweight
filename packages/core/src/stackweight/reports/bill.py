"""Read a comparison with a real bill and work out how far apart the two are."""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from decimal import Decimal
from typing import Final

from stackweight.reports.check import MARK, Answer, Verdict
from stackweight.reports.forms import BILL, US_DOLLARS, number_of
from stackweight.reports.private import private_details, quoted

__all__ = ["Line", "check_bill", "read_lines"]

_MONTH: Final = re.compile(r"20\d{2}-(?:0[1-9]|1[0-2])")
_MOST_LINES: Final = 60
_NOT_NAMED: Final = frozenset({"service", "name", "what", ""})


@dataclass(frozen=True)
class Line:
    """One service or measure: what Stackweight said and what came out."""

    name: str
    ours: Decimal
    real: Decimal

    @property
    def off(self) -> str:
        """How far Stackweight was off, in percent of the real figure."""
        if not self.real:
            return "the same" if not self.ours else "not on the bill"
        part = (self.ours - self.real) / self.real * 100
        return f"{part:+.1f}%"


def read_lines(text: str) -> tuple[list[Line], list[str]]:
    """Read ``name, estimated, real`` lines, or a table; return them and what can't be read."""
    good: list[Line] = []
    bad: list[str] = []
    for raw in text.splitlines()[: _MOST_LINES + 1]:
        cells = [c.strip() for c in re.split(r"[|;\t]|,(?!\d{3}\b)", raw.strip().strip("|"))]
        if len(cells) < 3 and not raw.strip():
            continue
        if cells[0].lower() in _NOT_NAMED or set("".join(cells)) <= set("-: "):
            continue
        ours, real = (number_of(c) for c in [*cells[1:3], "", ""][:2])
        if len(cells) != 3 or ours is None or real is None:
            bad.append(raw)
        else:
            good.append(Line(cells[0], ours, real))
    return good[:_MOST_LINES], bad


def _table(lines: list[Line], unit: str) -> list[str]:
    total = Line(
        "Total", sum((x.ours for x in lines), Decimal(0)), sum((x.real for x in lines), Decimal(0))
    )
    rows = sorted(lines, key=lambda x: abs(x.ours - x.real), reverse=True)
    out = [f"| | Stackweight{unit} | Real{unit} | Off by |", "| --- | ---: | ---: | ---: |"]
    out.extend(f"| {quoted(x.name, 60)} | {x.ours:,} | {x.real:,} | {x.off} |" for x in rows)
    if unit:
        out.append(f"| **Total** | {total.ours:,} | {total.real:,} | {total.off} |")
    return out


def check_bill(answers: Mapping[str, str]) -> Answer:
    """Check that a comparison can be used, and show where the figures differ most."""
    missing: list[str] = []
    private = private_details("\n".join(answers.values()))
    if private:
        missing.append(
            f"⚠️ The report seems to hold {', '.join(private)}. Edit it out, then delete the old "
            "version from the edit history at the top of the issue."
        )
    costs, unread = read_lines(answers["costs"])
    measured, unread_load = read_lines(answers["load"])
    for label, bad in ((BILL["costs"], unread), (BILL["load"], unread_load)):
        missing.extend(
            f"**{label}**: {quoted(line, 80)} is not `name, Stackweight's figure, real figure`."
            for line in bad[:5]
        )
    if not costs:
        missing.append(
            f"**{BILL['costs']}** needs at least one line: `service, estimated, billed`."
        )
    if answers["currency"] != US_DOLLARS:
        missing.append("Give both figures in US dollars, so that they can be compared.")
    if not _MONTH.fullmatch(answers["month"].strip()):
        missing.append(f"**{BILL['month']}** needs a month such as `2026-11`.")
    lines: list[str] = []
    if costs:
        lines.extend(["Costs, the largest difference first:", "", *_table(costs, " (USD)"), ""])
    if measured:
        lines.extend(["Load:", "", *_table(measured, ""), ""])
    if missing:
        text = ["**Needs more**", "", *(f"- {m}" for m in missing), "", *lines]
        text.append("Edit the report to add it. Every edit is checked again.")
        return Answer(Verdict.BILL_NEEDS_MORE, "\n".join([MARK, *text]) + "\n")
    text = [
        "**Thank you, this can be used**",
        "",
        *lines,
        "A maintainer looks at the largest differences. Where a single price is wrong, a report of "
        "that price is the quickest way to a fix.",
    ]
    return Answer(Verdict.BILL, "\n".join([MARK, *text]) + "\n")
