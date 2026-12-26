"""What the test matrices share: checks with a reason, and the rules that hold for every result.

A case is a name and a function that returns checks. Each check says what came out, what was
expected and where that comes from: ``simulator`` (requests played one by one), ``by hand``
(arithmetic written into the case) or ``rule`` (something true of every system).
"""

from __future__ import annotations

import math
import time
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field

from stackweight.timeline.result import Timeline

__all__ = ["Case", "Check", "Outcome", "close", "judged", "rules", "within"]


@dataclass(frozen=True, slots=True)
class Check:
    """One comparison."""

    what: str
    ok: bool
    found: str
    expected: str
    source: str

    def __str__(self) -> str:
        """Say it on one line."""
        return f"{self.what}: {self.found}, expected {self.expected} ({self.source})"


@dataclass(frozen=True, slots=True)
class Case:
    """One named combination."""

    name: str
    expected: str
    run: Callable[[], list[Check]]
    seconds: float = 20.0
    """The most the estimate itself may take."""


@dataclass(slots=True)
class Outcome:
    """What a case did."""

    name: str
    expected: str
    checks: list[Check] = field(default_factory=list)
    error: str = ""

    @property
    def missed(self) -> list[Check]:
        return [c for c in self.checks if not c.ok]

    @property
    def ok(self) -> bool:
        return not self.error and not self.missed


def judged(case: Case) -> Outcome:
    """Run a case; an exception is a result too."""
    out = Outcome(case.name, case.expected)
    begun = time.process_time()
    try:
        out.checks = case.run()
    except Exception as exc:
        out.error = f"{type(exc).__name__}: {exc}"
    took = time.process_time() - begun
    out.checks.append(Check("time", took < 120, f"{took:.0f} s", "under 120 s", "rule"))
    return out


def _text(value: float) -> str:
    return f"{value:.4g}"


def within(
    what: str, found: float, wanted: float, share: float, source: str, least: float = 0.0
) -> Check:
    """Check that ``found`` is off by at most ``share`` of ``wanted``, or by ``least``."""
    ok = math.isfinite(found) and abs(found - wanted) <= max(share * abs(wanted), least) + 1e-12
    off = f" ({100 * (found / wanted - 1):+.1f}%)" if wanted else ""
    return Check(what, ok, _text(found) + off, f"{_text(wanted)} ± {100 * share:.0f}%", source)


def close(what: str, found: float, wanted: float, by: float, source: str) -> Check:
    """Check that ``found`` is off by at most ``by``."""
    ok = math.isfinite(found) and abs(found - wanted) <= by + 1e-12
    return Check(what, ok, _text(found), f"{_text(wanted)} ± {_text(by)}", source)


def _whole(values: Iterable[float]) -> bool:
    return all(math.isfinite(v) and v >= 0 for v in values)


def rules(timeline: Timeline) -> list[Check]:
    """Return the checks that any simulated load has to pass."""
    out: list[Check] = []

    def rule(what: str, ok: bool) -> None:
        out.append(Check(what, ok, "holds" if ok else "broken", "holds", "rule"))

    for a in timeline.actions:
        figures = [a.offered_per_s, a.attempts_per_s, a.served_per_s, a.error_rate, a.mean_ms,
                   a.p50_ms, a.p95_ms, a.p99_ms]  # fmt: skip
        rule(f"{a.action}: finite, not negative", all(_whole(f) for f in figures))
        rule(f"{a.action}: errors are a share", all(e <= 1 for e in a.error_rate))
        ordered = zip(a.p50_ms, a.p95_ms, a.p99_ms, strict=True)
        rule(f"{a.action}: percentiles in order", all(x <= y <= z + 1e-9 for x, y, z in ordered))
        if a.p95_low_ms is not None and a.p95_high_ms is not None:
            around = zip(a.p95_low_ms, a.p95_ms, a.p95_high_ms, strict=True)
            rule(f"{a.action}: range around the figure",
                 all(x <= y + 1e-6 and y <= z + 1e-6 for x, y, z in around))  # fmt: skip
    for limit in timeline.limits:
        rule(f"{limit.label}: use not negative", _whole(limit.use))
        rule(f"{limit.label}: lost is a share", all(0 <= x <= 1 for x in limit.lost))
    for pool in timeline.pools:
        rule(f"{pool.address}: serving at most what is paid",
             all(s <= p + 1e-6 for s, p in zip(pool.serving, pool.paid, strict=True))
             if pool.scales_by is not None else True)  # fmt: skip
    clients = [a for a in timeline.actions if a.external]
    if clients and len(timeline.times_s) > 1:
        step = timeline.profile.duration_s / len(timeline.times_s)
        answered = step * sum(sum(a.served_per_s) for a in clients)
        out.append(within("answered + failed = came in", answered + timeline.summary.failed,
                          timeline.summary.requests, 0.002, "rule", 1e-6))  # fmt: skip
    if timeline.cost is not None and timeline.cost.usd:
        total = sum(float(u) for u in timeline.cost.usd)
        out.append(within("cost of the hours adds up", total, float(timeline.cost.total_usd),
                          0.001, "rule", 0.01 * len(timeline.cost.usd)))  # fmt: skip
    return out


def average(values: Sequence[float], weights: Sequence[float]) -> float:
    """Return a weighted average; 0 without weights."""
    total = math.fsum(weights)
    return math.fsum(v * w for v, w in zip(values, weights, strict=True)) / total if total else 0.0
