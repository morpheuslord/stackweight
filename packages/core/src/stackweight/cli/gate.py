"""Limits a change must keep: ``--fail-if "cost>+10%"`` or ``--fail-if "users<1000"``.

A limit names a figure, a comparison and an amount. An amount with a sign is a change against
the version before (``+10%``, ``+50``, ``-5%``); one without is the figure itself (``2500``).
A figure that cannot be worked out at all fails its limit, so a build does not pass because the
prices or the load are missing. Parts without a price are named beside the result. Only a first
version, which has nothing before it, keeps every limit on a change.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from decimal import Decimal
from typing import Annotated, Final, Literal

import typer

from stackweight.errors import StackweightError
from stackweight.history.model import Change
from stackweight.history.plain import whole_users
from stackweight.history.words import money, number

__all__ = [
    "EXIT_LIMIT",
    "FailIf",
    "Figures",
    "Gate",
    "GateError",
    "broken",
    "end_if_broken",
    "figures_of",
    "parse_gate",
    "parse_gates",
]

EXIT_LIMIT: Final = 5
"""Exit code when a ``--fail-if`` limit is passed or a ``--require-tag`` tag is missing."""

type Metric = Literal["cost", "users"]

_METRICS: Final[dict[str, Metric]] = {
    **{"cost": "cost", "price": "cost", "total": "cost"},
    **{"users": "users", "holds": "users"},
}
_GATE: Final = re.compile(
    r"\s*([a-z]+)\s*(>=|<=|>|<)\s*([+-])?\s*\$?\s*(\d[\d,_]*(?:\.\d+)?|\.\d+)\s*(k|m)?\s*(%)?\s*",
    re.I,
)
_TIMES: Final = {"": 1, "k": 1000, "m": 1_000_000}

FailIf = Annotated[
    list[str] | None,
    typer.Option(
        "--fail-if",
        help='End with exit code 5 when a limit is passed: "cost>+10%" or "cost>+50" against the '
        'version before, "cost>2500" for the monthly total, "users<1000" for the users it holds. '
        "Repeat for more.",
        metavar="LIMIT",
    ),
]


class GateError(StackweightError):
    """A limit cannot be read."""

    exit_code = 2


@dataclass(frozen=True, slots=True)
class Gate:
    """One limit.

    Attributes:
        text: As it was given.
        metric: ``cost`` is dollars a month, ``users`` the users the system holds.
        above: The limit is passed by going above it; otherwise by going below.
        reached: Reaching it is enough to pass it.
        amount: The figure, or the change when ``change`` is set; a percentage in percent.
        change: It is measured against the version before.
        percent: The change is a share of the figure before.
    """

    text: str
    metric: Metric
    above: bool
    reached: bool
    amount: Decimal
    change: bool
    percent: bool

    def passed(self, value: Decimal) -> bool:
        """Whether a figure, or a change, is over the limit."""
        if value == self.amount:
            return self.reached
        return value > self.amount if self.above else value < self.amount


@dataclass(frozen=True, slots=True)
class Figures:
    """What a version costs and holds, and the one before it.

    Attributes:
        cost: Dollars a month; ``None`` when nothing could be priced.
        users: Users it holds; ``None`` without a load that has a limit.
        cost_before: The cost before; ``None`` when it is not known.
        users_before: The users held before; ``None`` when that is not known.
        first: There is no version before.
        unpriced: What has no price, so the cost is at least this.
    """

    cost: Decimal | None
    users: float | None
    cost_before: Decimal | None = None
    users_before: float | None = None
    first: bool = False
    unpriced: Sequence[str] = ()


def parse_gate(text: str) -> Gate:
    """Read one limit.

    Raises:
        GateError: It is not written like one, or it can never be measured.
    """
    match = _GATE.fullmatch(text)
    metric = _METRICS.get(match[1].lower()) if match is not None else None
    if match is None or metric is None:
        msg = f'--fail-if {text!r} is not a limit; write "cost>+10%", "cost>2500" or "users<1000"'
        raise GateError(msg)
    sign, percent = match[3], match[6] is not None
    if percent and sign is None:
        msg = f"--fail-if {text!r}: say a change with a sign, such as +{match[4]}% or -{match[4]}%"
        raise GateError(msg)
    amount = Decimal(re.sub(r"[,_]", "", match[4])) * _TIMES[(match[5] or "").lower()]
    return Gate(
        text=text.strip(),
        metric=metric,
        above=match[2].startswith(">"),
        reached=match[2].endswith("="),
        amount=-amount if sign == "-" else amount,
        change=sign is not None,
        percent=percent,
    )


def parse_gates(texts: Iterable[str] | None) -> list[Gate]:
    """Read every ``--fail-if``.

    Raises:
        GateError: One of them is no limit.
    """
    return [parse_gate(t) for t in texts or ()]


def _shown(metric: Metric, value: Decimal) -> str:
    return money(value) if metric == "cost" else f"{number(whole_users(value))} users"


def _check(gate: Gate, figures: Figures) -> str | None:
    """Return why a limit is not kept, or ``None`` when it is."""
    if gate.change and figures.first:
        return None
    if gate.metric == "cost":
        now, before = figures.cost, figures.cost_before
        missing = "the cost is not known"
    else:
        now = None if figures.users is None else Decimal(repr(figures.users))
        before = None if figures.users_before is None else Decimal(repr(figures.users_before))
        missing = "how many users it holds is not known: there is no load, or it reaches no limit"
    if now is None:
        return f"{gate.text}: {missing}"
    if not gate.change:
        if not gate.passed(now):
            return None
        verb = "costs" if gate.metric == "cost" else "holds"
        return f"{gate.text}: it {verb} {_shown(gate.metric, now)}"
    if before is None:
        return f"{gate.text}: the version before has no such figure to compare with"
    change = now - before
    words = f"{_shown(gate.metric, before)} to {_shown(gate.metric, now)}"
    if not gate.percent:
        return f"{gate.text}: {words}" if gate.passed(change) else None
    if before == 0:
        # From nothing to something is more than any share of it.
        over = change > 0 and gate.above
        return f"{gate.text}: {words}" if over else None
    share = change / before * 100
    return f"{gate.text}: {words}, {share:+.1f}%" if gate.passed(share) else None


def broken(gates: Iterable[Gate], figures: Figures) -> list[str]:
    """Return a line for each limit that is not kept, with the figures that say so."""
    return [line for gate in gates if (line := _check(gate, figures)) is not None]


def figures_of(change: Change) -> Figures:
    """Return the figures of a comparison: its totals, and the users of its first scenario."""
    scene = change.scenes[0] if change.scenes else None
    priced = change.after.coverage > 0 or change.after.resources == 0
    return Figures(
        cost=change.after.total_usd if priced and not change.lost_price else None,
        users=scene.after.holds_users if scene is not None else None,
        cost_before=change.before.total_usd
        if change.before.coverage > 0 or change.before.resources == 0
        else None,
        users_before=scene.before.holds_users if scene is not None else None,
        unpriced=[*change.after.unpriced, *change.after.left_out],
    )


def end_if_broken(gates: Sequence[Gate], figures: Figures, *, already: bool = False) -> None:
    """Print the limits that are not kept and end with :data:`EXIT_LIMIT`; do nothing otherwise.

    Args:
        gates: The limits.
        figures: What they are held against.
        already: Something else is not right, so end in any case.

    Raises:
        typer.Exit: A limit is not kept, or ``already`` is set.
    """
    lines = broken(gates, figures)
    if gates and figures.unpriced and any(g.metric == "cost" for g in gates):
        missing = ", ".join(figures.unpriced[:5]) + (" ..." if len(figures.unpriced) > 5 else "")
        typer.echo(f"note: the cost leaves out what has no price: {missing}", err=True)
    if not lines and not already:
        return
    for line in lines:
        typer.echo(f"limit passed: {line}", err=True)
    raise typer.Exit(code=EXIT_LIMIT)
