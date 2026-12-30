"""Suggest a bigger instance class for a resource that runs out of capacity.

For a resource whose busiest dimension is over the target utilisation (70% by default),
:func:`suggest_class` looks at other classes of the same resource type and reports, for
each, the capacity on that dimension, the utilisation the same peak demand would give, and
the monthly cost with current prices. It suggests the cheapest class that brings utilisation
under the target.

Candidates come from two places:

- the price list: other sizes of the same family (``db.r6g.large`` and ``db.r6g.xlarge``
  share the family ``db.r6g``), listed by the caller;
- the benchmarks: every class that a benchmark entry names for the same provider, type and
  dimension, of any family, because a measured figure is the best evidence there is.

Capacity is looked up exactly as the load engine does (:func:`~stackweight.load.capacity.
capacity_for`), so a class without a benchmark or a published size has no capacity and is
listed as unknown, never guessed. A class whose price is not found has no monthly cost and no
cost change; it is never shown as free. Demand is assumed not to depend on the class.
"""

from __future__ import annotations

import math
import re
from collections.abc import Callable, Iterable, Mapping, Sequence
from decimal import Decimal
from typing import Final

from pydantic import BaseModel, ConfigDict, Field

from stackweight.benchmarks.model import BenchmarkEntry
from stackweight.benchmarks.source import BenchmarkSource
from stackweight.catalog import Catalog
from stackweight.catalog.options import price_lookups
from stackweight.load.capacity import Band, Utilisation, band_of, capacity_for, instance_spec_of
from stackweight.load.operations import limit_words
from stackweight.models.resource import Resource
from stackweight.models.values import AttrValue, Source
from stackweight.pricing.money import Amount
from stackweight.pricing.source import PriceSource, ValueLister

__all__ = [
    "CLASS_ATTRIBUTES",
    "DEFAULT_TARGET",
    "MAX_OPTIONS",
    "ClassOption",
    "ClassSuggestion",
    "PriceOf",
    "benchmark_classes",
    "class_attribute",
    "class_family",
    "class_rank",
    "listed_classes",
    "suggest_class",
]

DEFAULT_TARGET: Final = 0.70
"""Peak utilisation a suggested class should stay at or under."""

MAX_OPTIONS: Final = 8
"""Most classes returned for comparison."""

MAX_LISTED: Final = 1000
"""Most class names read from the price list per lookup."""

CLASS_ATTRIBUTES: Final[Mapping[str, tuple[str, ...]]] = {
    "aws": ("instance_class", "instance_type", "node_type"),
    "azure": ("size", "vm_size", "sku", "sku_name"),
    "gcp": ("machine_type", "tier"),
}
"""Top-level attributes that name a resource's instance class, by provider, first set wins."""

type PriceOf = Callable[[Resource], tuple[Decimal | None, str | None]]
"""Prices one resource: its monthly cost (``None`` when unpriced) and why it is unpriced."""

_AWS_SIZES: Final = {"nano": 0, "micro": 1, "small": 2, "medium": 3, "large": 4, "xlarge": 5}
_AWS_MULTI: Final = re.compile(r"^(\d+)xlarge$")
_AZURE: Final = re.compile(r"^([A-Za-z]+_[A-Za-z]+?)(\d+)(.*)$")
_TRAILING: Final = re.compile(r"^(.*?)[-_.]?(\d+)$")


class ClassOption(BaseModel):
    """One class compared with the current one.

    Attributes:
        instance_class: The class name.
        capacity: Its capacity on the dimension, in the dimension's unit; None when unknown.
        util_peak: The utilisation the current peak demand would give; None when unknown.
        band: The load band of ``util_peak``; ``not_assessable`` without a capacity.
        meets_target: Whether ``util_peak`` is at or under the target.
        benchmark_id: The benchmark entry the capacity comes from.
        monthly_usd: The resource's monthly cost with this class; None when unpriced.
        delta_usd: ``monthly_usd`` minus the current monthly cost; None when either is unknown.
        reason: Why the capacity or the price is unknown, when one is.
    """

    model_config = ConfigDict(extra="forbid", frozen=True, allow_inf_nan=False)

    instance_class: str
    capacity: float | None
    util_peak: float | None
    band: Band
    meets_target: bool
    benchmark_id: str | None = None
    monthly_usd: Amount | None
    delta_usd: Amount | None
    reason: str | None = None


class ClassSuggestion(BaseModel):
    """A bigger class for one resource, or why there is none.

    Attributes:
        address: The resource address.
        attribute: The attribute that names the class, such as ``instance_class``.
        current_class: The class the resource has now.
        dimension: The dimension compared (the resource's busiest one unless asked).
        unit: The dimension's unit.
        demand_peak: Peak demand on the dimension.
        current_capacity: The current class's capacity on the dimension.
        current_util_peak: The current peak utilisation; None when unbounded or unknown.
        current_monthly_usd: The resource's monthly cost now; None when unpriced.
        target: The utilisation a suggested class must stay at or under.
        suggested: The cheapest class that meets the target, when one does.
        options: Bigger classes, those with a known capacity first by capacity, then the
            others by size.
        reason: Why nothing is suggested, when nothing is.
    """

    model_config = ConfigDict(extra="forbid", frozen=True, allow_inf_nan=False)

    address: str
    attribute: str | None = None
    current_class: str | None = None
    dimension: str | None = None
    unit: str | None = None
    demand_peak: float | None = None
    current_capacity: float | None = None
    current_util_peak: float | None = None
    current_monthly_usd: Amount | None = None
    target: float = Field(default=DEFAULT_TARGET, gt=0, le=1)
    suggested: ClassOption | None = None
    options: list[ClassOption] = []
    reason: str | None = None


def class_attribute(resource: Resource) -> tuple[str, str] | None:
    """Return the attribute that names the resource's class and its value, if one is known."""
    for name in CLASS_ATTRIBUTES.get(resource.provider, ()):
        attr = resource.attributes.get(name)
        if attr is not None and not attr.is_unknown and isinstance(attr.value, str) and attr.value:
            return name, attr.value
    return None


def class_family(provider: str, name: str) -> str:
    """Return the family of a class name: the name without its size.

    ``db.r6g.large`` is in ``db.r6g``, ``n2-standard-4`` in ``n2-standard`` and
    ``Standard_D4s_v5`` in ``Standard_D*s_v5``. A name with no size part is its own family.
    """
    if provider == "aws" and "." in name:
        return name.rsplit(".", 1)[0]
    if provider == "azure" and (match := _AZURE.match(name)):
        return f"{match[1]}*{match[3]}".lower()
    if match := _TRAILING.match(name):
        return match[1]
    return name


def class_rank(provider: str, name: str) -> float | None:
    """Return a number that orders the sizes of one family, smallest first; None if unknown."""
    if provider == "aws" and "." in name:
        size = name.rsplit(".", 1)[1]
        if size in _AWS_SIZES:
            return float(_AWS_SIZES[size])
        if match := _AWS_MULTI.match(size):
            return 4.0 + int(match[1])
        return 1e6 if size == "metal" else None
    if provider == "azure" and (match := _AZURE.match(name)):
        return float(match[2])
    if match := _TRAILING.match(name):
        return float(match[2])
    return None


def benchmark_classes(
    entries: Iterable[BenchmarkEntry], resource: Resource, attribute: str, dimension: str
) -> list[str]:
    """Return the classes that benchmark entries name for the resource's type and dimension."""
    out: set[str] = set()
    for entry in entries:
        if entry.dimension.value != dimension:
            continue
        if entry.match.get("provider") != resource.provider:
            continue
        if entry.match.get("type") != resource.type:
            continue
        value = entry.match.get(attribute)
        if isinstance(value, str) and value:
            out.add(value)
    return sorted(out)


def listed_classes(
    catalog: Catalog, prices: PriceSource, resource: Resource, attribute: str, region: str | None
) -> list[str]:
    """Return the class names the price list holds for the resource's type, in its region.

    Empty when the price source cannot list values or no price filter takes the attribute.
    """
    if not isinstance(prices, ValueLister):
        return []
    model = catalog.cost_model(resource.type)
    if model is None:
        return []
    names: set[str] = set()
    for lookup in price_lookups(model, attribute):
        names.update(
            prices.attribute_values(
                resource.provider,
                lookup.service,
                lookup.key,
                region=region,
                filters=lookup.filters,
                limit=MAX_LISTED,
            )
        )
    return sorted(names)


def _with_class(resource: Resource, attribute: str, name: str) -> Resource:
    attributes = dict(resource.attributes)
    attributes[attribute] = AttrValue(value=name, source=Source.OVERRIDE)
    return resource.model_copy(update={"attributes": attributes})


def _busiest(utils: Sequence[Utilisation], dimension: str | None) -> Utilisation | None:
    assessable = [u for u in utils if u.assessable]
    if dimension is not None:
        return next((u for u in assessable if u.dimension == dimension), None)
    if not assessable:
        return None
    return max(
        assessable,
        key=lambda u: (math.inf if u.util_peak is None else u.util_peak, u.dimension),
    )


def _pct(value: float) -> str:
    return f"{round(value * 100)}%"


def suggest_class(
    resource: Resource,
    region: str | None,
    utils: Sequence[Utilisation],
    listed: Sequence[str],
    benchmarks: BenchmarkSource,
    prices: PriceSource,
    price_of: PriceOf,
    *,
    dimension: str | None = None,
    target: float = DEFAULT_TARGET,
    limit: int = MAX_OPTIONS,
) -> ClassSuggestion:
    """Suggest the cheapest bigger class that brings utilisation under ``target``.

    Args:
        resource: The resource as the scenario's graph holds it.
        region: Its region, for published instance sizes.
        utils: Its utilisation figures, one per dimension.
        listed: Class names the price list holds for its type; other families are ignored.
        benchmarks: Where capacities come from (with any project entries).
        prices: Used for published instance sizes.
        price_of: Prices the resource with a given class.
        dimension: The dimension to relieve; the busiest assessable one when None.
        target: The utilisation a suggested class must stay at or under.
        limit: Most classes returned.

    Returns:
        The suggestion, with the classes compared and, when nothing is suggested, why.
    """
    base = ClassSuggestion(address=resource.address, target=target)
    found = class_attribute(resource)
    if found is None:
        return base.model_copy(
            update={"reason": f"{resource.type} names no instance class, so it cannot be resized."}
        )
    attribute, current_class = found
    base = base.model_copy(update={"attribute": attribute, "current_class": current_class})
    busiest = _busiest(utils, dimension)
    if busiest is None or busiest.capacity is None:
        what = f"{limit_words(dimension)} on {resource.address}" if dimension else resource.address
        return base.model_copy(
            update={
                "dimension": dimension,
                "reason": f"No capacity figure applies to {what}, so a bigger class "
                "cannot be compared.",
            }
        )
    demand = busiest.demand.per_s_peak
    current_cap = busiest.capacity.value
    base = base.model_copy(
        update={
            "dimension": busiest.dimension,
            "unit": busiest.capacity.unit,
            "demand_peak": demand,
            "current_capacity": current_cap,
            "current_util_peak": busiest.util_peak,
        }
    )
    if busiest.util_peak is not None and busiest.util_peak <= target:
        words = limit_words(busiest.dimension)
        return base.model_copy(
            update={
                "reason": f"{words[:1].upper()}{words[1:]} at peak: {_pct(busiest.util_peak)} of "
                f"the limit, already at or under the {_pct(target)} target."
            }
        )
    current_monthly, _ = price_of(resource)
    base = base.model_copy(update={"current_monthly_usd": current_monthly})
    family = class_family(resource.provider, current_class)
    rank = class_rank(resource.provider, current_class)
    entries = getattr(benchmarks, "entries", None)
    measured = benchmark_classes(
        entries if isinstance(entries, list) else [], resource, attribute, busiest.dimension
    )
    same_family = {n for n in listed if class_family(resource.provider, n) == family}
    names = (same_family | set(measured)) - {current_class}
    if not names:
        return base.model_copy(
            update={
                "reason": f"No other {attribute} for {resource.type} is in the price list "
                "or the benchmarks."
            }
        )
    known: list[ClassOption] = []
    unknown: list[tuple[float, ClassOption]] = []
    for name in sorted(names):
        candidate = _with_class(resource, attribute, name)
        spec = instance_spec_of(candidate, region, prices)
        cap = capacity_for(candidate, busiest.dimension, spec, benchmarks)
        if isinstance(cap, str):
            other_rank = class_rank(resource.provider, name)
            if name not in same_family or rank is None or other_rank is None:
                continue
            if other_rank <= rank:
                continue
            monthly, _ = price_of(candidate)
            unknown.append(
                (
                    other_rank,
                    ClassOption(
                        instance_class=name,
                        capacity=None,
                        util_peak=None,
                        band="not_assessable",
                        meets_target=False,
                        monthly_usd=monthly,
                        delta_usd=_delta(monthly, current_monthly),
                        reason=f"capacity unknown: {cap}",
                    ),
                )
            )
            continue
        if cap.value <= current_cap:
            continue
        util = demand / cap.value
        monthly, why = price_of(candidate)
        known.append(
            ClassOption(
                instance_class=name,
                capacity=cap.value,
                util_peak=util,
                band=band_of(util),
                meets_target=util <= target,
                benchmark_id=cap.entry_id,
                monthly_usd=monthly,
                delta_usd=_delta(monthly, current_monthly),
                reason=None if monthly is not None else f"price unknown: {why or 'not priced'}",
            )
        )
    known.sort(key=lambda o: (o.capacity or 0.0, o.instance_class))
    unknown.sort(key=lambda item: (item[0], item[1].instance_class))
    fits = [o for o in known if o.meets_target]
    suggested = (
        min(
            fits,
            key=lambda o: (
                o.monthly_usd is None,
                o.monthly_usd if o.monthly_usd is not None else Decimal(0),
                o.capacity or 0.0,
            ),
        )
        if fits
        else None
    )
    options = known[:limit]
    if suggested is not None and suggested not in options:
        options = [*options[: limit - 1], suggested]
    options += [o for _, o in unknown][: max(0, limit - len(options))]
    reason = None
    if suggested is None:
        if not known:
            reason = (
                f"No benchmark or published size gives the {busiest.dimension} capacity of a "
                f"bigger {attribute}, so none is suggested."
            )
        else:
            largest = max(known, key=lambda o: o.capacity or 0.0)
            reason = (
                f"No {attribute} with a known capacity brings {busiest.dimension} under "
                f"{_pct(target)}; the largest, {largest.instance_class}, reaches "
                f"{_pct(largest.util_peak or 0.0)}."
            )
    return base.model_copy(update={"suggested": suggested, "options": options, "reason": reason})


def _delta(monthly: Decimal | None, current: Decimal | None) -> Decimal | None:
    if monthly is None or current is None:
        return None
    return monthly - current
