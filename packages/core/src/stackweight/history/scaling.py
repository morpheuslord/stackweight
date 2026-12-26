"""What two versions say about scaling, where they differ."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from decimal import Decimal
from typing import Final

from stackweight.history.model import ScalingChange
from stackweight.history.words import money
from stackweight.timeline.scales import Scales, Trigger, figure

__all__ = ["scaling_changes", "scaling_sentence"]

_MOST: Final = 40
_LISTED: Final = 3


def _bounds(side: Scales) -> str:
    if side.high is None:
        return f"{figure(side.low)} {side.unit} or more"
    return f"{figure(side.low)} to {figure(side.high)} {side.unit}"


def _causes(side: Scales) -> list[str]:
    return [t.text for t in side.triggers]


def _settings(side: Scales) -> tuple[object, ...]:
    """Return what makes two versions of one part scale differently."""
    return (side.unit, side.low, side.high, _causes(side), side.warm, side.spot, side.to_zero)


def _listed(texts: Sequence[str]) -> str:
    more = len(texts) - _LISTED
    return "; ".join(texts[:_LISTED]) + (f" and {more} more" if more > 0 else "")


def _top(side: Scales) -> str:
    return "no limit" if side.high is None else figure(side.high)


def _by_kind(triggers: Sequence[Trigger], kind: str) -> list[str]:
    return [t.text for t in triggers if (t.kind == "plan") == (kind == "plan")]


def _moved(before: Scales, after: Scales) -> list[str]:
    out: list[str] = []
    if before.high != after.high:
        out.append(f"most {_top(before)} to {_top(after)} {after.unit}")
    if before.low != after.low:
        noun = "" if out else f" {after.unit}"
        out.append(f"fewest {figure(before.low)} to {figure(after.low)}{noun}")
    for kind in ("rule", "plan"):
        was, now = _by_kind(before.triggers, kind), _by_kind(after.triggers, kind)
        if was == now:
            continue
        fresh, gone = [t for t in now if t not in was], [t for t in was if t not in now]
        if fresh:
            said = f"changes with {_listed(fresh)}" if kind == "rule" else _listed(fresh)
            out.append(said + (f", was {_listed(gone)}" if gone else ""))
        elif gone:
            out.append(f"{'no longer' if kind == 'plan' else 'not on'} {_listed(gone)}")
    if before.warm != after.warm:
        out.append(f"kept warm {figure(before.warm)} to {figure(after.warm)}")
    if before.spot != after.spot:
        out.append(f"spot {before.spot:.0%} to {after.spot:.0%}")
    if before.to_zero != after.to_zero:
        out.append("goes to none without work" if after.to_zero else "never goes to none")
    return out


def _text(before: Scales | None, after: Scales | None) -> str:
    if before is None and after is not None:
        causes = _causes(after)
        return f"scales now, {_bounds(after)}" + (f": {_listed(causes)}" if causes else "")
    if after is None and before is not None:
        return f"does not scale any more, was {_bounds(before)}"
    if before is None or after is None:
        return ""
    return ", ".join(_moved(before, after))


def _full(side: Scales | None, other: Scales | None) -> Decimal | None:
    """Return the monthly cost with every instance it may have, or has when it can't scale."""
    if side is None:
        if other is None or other.usd_per_month is None:
            return None
        there = other.now if other.now is not None else other.low
        return Decimal(repr(there)) * other.usd_per_month
    if side.high is None or side.usd_per_month is None:
        return None
    return Decimal(repr(side.high)) * side.usd_per_month


def scaling_changes(
    before: Sequence[Scales],
    after: Sequence[Scales],
    labels: Mapping[str, str],
    there: tuple[frozenset[str], frozenset[str]],
) -> list[ScalingChange]:
    """Return the parts whose scaling differs, those that cost more at their peak first.

    Args:
        before: How the parts of the earlier version scale, under the later version's addresses.
        after: The same of the later version.
        labels: Short names by address.
        there: The addresses of each version. What a part that is only in one of them costs is told
            elsewhere, so it has no difference here.
    """
    sides = [{(s.address, s.unit): s for s in side} for side in (before, after)]
    out: list[ScalingChange] = []
    for key in sorted(sides[0].keys() | sides[1].keys()):
        old, new = sides[0].get(key), sides[1].get(key)
        if old is not None and new is not None and _settings(old) == _settings(new):
            continue
        text = _text(old, new)
        if not text:
            continue
        was, now = _full(old, new), _full(new, old)
        both = key[0] in there[0] and key[0] in there[1]
        usd = (now - was).quantize(Decimal("0.01")) if (
            both and was is not None and now is not None
        ) else None  # fmt: skip
        out.append(
            ScalingChange(
                address=key[0], label=labels.get(key[0], key[0]), text=text,
                before=old, after=new, usd_at_most=usd,
            )
        )  # fmt: skip
    out.sort(key=lambda c: (-abs(c.usd_at_most or Decimal(0)), c.address))
    return out[:_MOST]


def scaling_sentence(change: ScalingChange) -> str:
    """Return one change in a line: ``api: most 4 to 12 instances, up to $210 more a month``."""
    usd = change.usd_at_most
    if not usd:
        return f"{change.label}: {change.text}"
    word = "more" if usd > 0 else "less"
    return f"{change.label}: {change.text}: up to {money(abs(usd))} {word} a month at the peak"
