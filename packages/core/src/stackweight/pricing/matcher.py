"""Pick one price from a source's candidates, and cost a quantity across tiers.

Selection is deterministic: the same candidates and selector always give the same result.
"""

from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Iterable, Mapping
from decimal import Decimal, InvalidOperation
from typing import Final

from stackweight.pricing.errors import TierError
from stackweight.pricing.selector import PriceSelector
from stackweight.pricing.source import PricePoint, PriceSelection

__all__ = [
    "TierError",
    "filters_match",
    "normalise_tiers",
    "operator_attribute",
    "select_price",
    "tiered_cost",
    "wildcard_match",
]

_OPERATORS: Final = ("_not_contains", "_isuffix", "_suffix", "_prefix", "_contains", "_name")

# The region code AWS writes before most usage types: USE1-, APS3-, EU-, and the long form
# (us-east-1-) a few services use. US East (N. Virginia) often has none. Every short code but
# Ireland's ends in a digit, which tells it from a variant such as IA- (infrequent access).
_REGION_CODE: Final = re.compile(r"(?:EU|[A-Z]{2,4}\d|[a-z]{2}(?:-[a-z]+)+-\d)-")

# Parts of an AWS usage type that mark a variant of a standard price: paid extended support
# for an old engine version, the regional form of a NAT gateway, S3 object annotation
# requests, and the monthly free allowance that some price lists carry as a usage type of its
# own (``Global-Request``: 0 to 1 million at no charge), and the lower rate of a gp3a volume
# above 500 GB. When a catalog filter matches both a variant and the standard row, the standard
# row wins; the free allowance is taken off apart.
_VARIANT_MARKERS: Final = (
    "ExtendedSupport",
    "RegionalNatGateway",
    "Annotation",
    "Global-",
    ".gp3a.tier2",
)

# AWS files machines reserved ahead as Capacity Blocks among the on-demand ones, with the same
# attributes and only the operating system's licence as price: the machine is paid in advance.
# Taken for the on-demand price, a p5.48xlarge with RHEL would cost $1.84 an hour, not $56.88.
_CAPACITY_BLOCK: Final = ":CB"


def filters_match(attributes: Mapping[str, str], filters: Mapping[str, str]) -> bool:
    """Return whether ``attributes`` satisfy every filter.

    A filter key that names an attribute matches its value exactly, except that a ``*`` at
    the start or end of the wanted value matches any text there (``*-NatGateway-Hours``
    matches ``EU-NatGateway-Hours``), as catalog filter values are written. Otherwise a key
    ending in ``_suffix``, ``_prefix`` or ``_contains`` matches the end, start or any part of
    the attribute named by the rest of the key (``usagetype_suffix`` reads ``usagetype``), a
    key ending in ``_isuffix`` matches the end ignoring letter case (``-kafka.m5.large``
    matches ``APS3-Kafka.m5.large``), and a key ending in ``_not_contains`` matches when that
    attribute does not hold the text, so a catalog can leave out variants such as spot prices.
    A ``|`` between texts leaves out each of them (``Windows|Cloud``).
    A key ending in ``_name`` matches an AWS usage type by its whole name whatever region code
    stands before it: ``Endpoint-Hour`` matches ``EU-Endpoint-Hour``, not
    ``EU-Secondary-Endpoint-Hour``.
    Any other filter on a missing attribute fails, ``_not_contains`` included.

    Args:
        attributes: A price's attributes.
        filters: The filters to apply.

    Returns:
        ``True`` when every filter matches.
    """
    for key, wanted in filters.items():
        if key in attributes:
            if not wildcard_match(wanted, attributes[key]):
                return False
            continue
        if not _operator_match(attributes, key, wanted):
            return False
    return True


def wildcard_match(pattern: str, actual: str) -> bool:
    """Whether ``actual`` matches ``pattern``, where ``*`` at either end matches any text."""
    starts = pattern.startswith("*")
    ends = pattern.endswith("*") and len(pattern) > 1
    core = pattern[1 if starts else 0 : -1 if ends else None]
    if starts and ends:
        return core in actual
    if starts:
        return actual.endswith(core)
    if ends:
        return actual.startswith(core)
    return actual == pattern


def operator_attribute(key: str) -> str | None:
    """Return the attribute a filter key with an operator reads, or ``None`` without one."""
    for op in _OPERATORS:
        if key.endswith(op):
            return key[: -len(op)]
    return None


def _operator_match(attributes: Mapping[str, str], key: str, wanted: str) -> bool:
    for op in _OPERATORS:
        if key.endswith(op):
            actual = attributes.get(key[: -len(op)])
            if actual is None:
                return False
            if op == "_suffix":
                return actual.endswith(wanted)
            if op == "_isuffix":
                return actual.lower().endswith(wanted.lower())
            if op == "_prefix":
                return actual.startswith(wanted)
            if op == "_not_contains":
                return not any(part in actual for part in wanted.split("|"))
            if op == "_name":
                return _usage_name(actual, wanted)
            return wanted in actual
    return False


def _usage_name(actual: str, wanted: str) -> bool:
    if actual == wanted:
        return True
    if not actual.endswith(wanted):
        return False
    return _REGION_CODE.fullmatch(actual[: -len(wanted)]) is not None


def normalise_tiers(points: Iterable[PricePoint]) -> list[PricePoint] | None:
    """Order one price's tiers and fill open tier ends from the next tier's start.

    Args:
        points: Tiers of one SKU and unit, in any order.

    Returns:
        The tiers in order with every tier but the last closed, or ``None`` when they do not
        form a contiguous range starting at zero.
    """
    ordered = sorted(points, key=lambda p: p.tier_start)
    if not ordered or ordered[0].tier_start != 0:
        return None
    out: list[PricePoint] = []
    for current, following in zip(ordered, [*ordered[1:], None], strict=True):
        if following is None:
            out.append(current)
            break
        end = current.tier_end if current.tier_end is not None else following.tier_start
        if end != following.tier_start or end <= current.tier_start:
            return None
        closed = (
            current if current.tier_end == end else current.model_copy(update={"tier_end": end})
        )
        out.append(closed)
    return out


def _tie_key(value: str | None) -> tuple[int, Decimal, str]:
    if value is None:
        return (2, Decimal(0), "")
    try:
        number = Decimal(value)
    except InvalidOperation:
        return (1, Decimal(0), value)
    if not number.is_finite():
        return (1, Decimal(0), value)
    return (0, number, "")


def _is_variant(point: PricePoint) -> bool:
    usage = point.attributes.get("usagetype", "")
    return any(marker in usage for marker in _VARIANT_MARKERS)


def select_price(candidates: list[PricePoint], selector: PriceSelector) -> PriceSelection | None:
    """Choose one price for ``selector`` from a source's candidates.

    Steps: keep candidates whose unit matches ``selector.unit`` (when set) and whose
    attributes match ``selector.filters``, without AWS Capacity Blocks, which are paid in
    advance; group them into prices by SKU and unit, dropping groups whose tiers do not form a
    contiguous range from zero; then order the prices by each ``tie_break`` attribute (lowest
    first, numbers compared as numbers, a missing attribute last), then prices for fewer regions
    first (Google lists one price for Asia and another for Mumbai, and Mumbai pays its own), then
    standard rows before variants whose usage type names extended support, a regional NAT gateway
    or annotation requests, then prices that charge before ones that are $0 in every tier (a price
    list files what is waived for some customers next to what everyone pays), then by the first
    tier's unit price, then by SKU. The first wins and the rest are recorded as alternatives.

    Args:
        candidates: Prices from :meth:`PriceSource.find` for the resource's region.
        selector: The component's selector.

    Returns:
        The chosen price, or ``None`` when nothing usable matched.
    """
    groups: dict[tuple[str, str], list[PricePoint]] = defaultdict(list)
    for p in candidates:
        if selector.unit is not None and p.unit != selector.unit:
            continue
        if not filters_match(p.attributes, selector.filters):
            continue
        if p.attributes.get("operation", "").endswith(_CAPACITY_BLOCK):
            continue
        group = groups[(p.sku, p.unit)]
        # Azure lists one meter under each name its size has had, with the same price.
        if all(
            (q.tier_start, q.tier_end, q.usd_per_unit) != (p.tier_start, p.tier_end, p.usd_per_unit)
            for q in group
        ):
            group.append(p)
    prices = [tiers for group in groups.values() if (tiers := normalise_tiers(group))]
    if not prices:
        return None

    def order(tiers: list[PricePoint]) -> tuple[object, ...]:
        first = tiers[0]
        keys = tuple(_tie_key(first.attributes.get(name)) for name in selector.tie_break)
        waived = all(t.usd_per_unit == 0 for t in tiers)
        return (
            *keys,
            _tie_key(first.attributes.get("regionCount")),
            _is_variant(first),
            waived,
            first.usd_per_unit,
            first.sku,
            first.unit,
        )

    prices.sort(key=order)
    chosen = prices[0]
    alternatives = sorted({t[0].sku for t in prices[1:]} - {chosen[0].sku})
    return PriceSelection(tiers=chosen, alternatives=alternatives)


def tiered_cost(quantity: Decimal, tiers: list[PricePoint]) -> Decimal:
    """Cost ``quantity`` units across ordered tiers.

    Each tier prices the part of the quantity between its start (inclusive) and end
    (exclusive). Open tier ends are filled from the next tier's start.

    Args:
        quantity: Units used in the month; must not be negative.
        tiers: One price's tiers, as in :attr:`PriceSelection.tiers`.

    Returns:
        The cost in USD, exact.

    Raises:
        TierError: When the quantity is negative, the tiers are empty, not contiguous from
            zero, or end before the quantity does.
    """
    if quantity < 0:
        msg = f"quantity must not be negative, got {quantity}"
        raise TierError(msg)
    ordered = normalise_tiers(tiers)
    if ordered is None:
        msg = "price tiers do not form a contiguous range starting at zero"
        raise TierError(msg)
    last_end = ordered[-1].tier_end
    if last_end is not None and quantity > last_end:
        msg = f"quantity {quantity} is past the last price tier, which ends at {last_end}"
        raise TierError(msg)
    total = Decimal(0)
    for tier in ordered:
        if quantity <= tier.tier_start:
            break
        upper = quantity if tier.tier_end is None else min(quantity, tier.tier_end)
        total += (upper - tier.tier_start) * tier.usd_per_unit
    return total
