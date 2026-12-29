"""Write a report about a resource of a real stack, without saying whose stack it is."""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass
from decimal import Decimal
from typing import Any, Final

import yaml

from stackweight.catalog import Catalog
from stackweight.errors import StackweightError
from stackweight.estimate.model import Estimate, LineItem, UnpricedReason
from stackweight.graph.build import StackGraph
from stackweight.models.resource import Resource
from stackweight.models.values import Source
from stackweight.pricing.snapshot_source import SnapshotPriceSource
from stackweight.providers import PLATFORMS, provider_label
from stackweight.reports.case import Case, CaseError, estimate_case
from stackweight.reports.correction import same_amount
from stackweight.reports.forms import (
    CLOUDS,
    NO_PRICE,
    PER_MONTH,
    PER_UNIT,
    UNIT_PRICE_WRONG,
    US_DOLLARS,
)
from stackweight.reports.private import LEFT_OUT, public_settings
from stackweight.version import __version__

__all__ = ["FillError", "Filled", "bill_answers", "price_answers"]

_FILLED_IN: Final = frozenset({Source.UNKNOWN, Source.DEFAULT, Source.ASSUMED})
"""Values that the catalog adds again by itself, or that are not there."""
_ASKS: Final = f"{UnpricedReason.UNKNOWN_INPUT.value}: "
_WRITTEN: Final = re.compile(r"'([^'\n]{1,80})'|\"([^\"\n]{1,80})\"")


class FillError(StackweightError):
    """A report can't be written for what was asked. The message says what to do."""


@dataclass(frozen=True)
class Filled:
    """A report, and what its author should know before sending it.

    Attributes:
        answers: The answers by the id of their field.
        notes: What was left out, and whether the case alone gives the same figure.
    """

    answers: dict[str, str]
    notes: list[str]


def _known_words(resource: Resource, catalog: Catalog, prices: SnapshotPriceSource) -> set[str]:
    """Return the words that the catalog and the price list use for this type, in lower case."""
    model = catalog.cost_model(resource.type)
    texts = [model.model_dump_json(exclude={"references"})] if model is not None else []
    texts.extend(rule.model_dump_json() for rule in catalog.defaults(resource.type))
    words = {
        (one or two).lower()
        for text in texts
        for one, two in _WRITTEN.findall(text.replace('\\"', "'"))
    }
    if model is None:
        return words
    for component in model.components:
        for key in component.price.filters:
            values = prices.attribute_values(
                resource.provider,
                component.price.service,
                key,
                region=None,
                filters={},
                limit=5_000,
            )
            words.update(v.lower() for v in values)
    return words


def _read_settings(resource: Resource, items: Iterable[LineItem]) -> dict[str, Any]:
    """Return the settings that a price was worked out from, as the code has them."""
    read = {name.partition(".")[0] for item in items for name in item.input_sources}
    return {
        name: value.value
        for name, value in sorted(resource.attributes.items())
        if name in read and value.source not in _FILLED_IN and value.value is not None
    }


def _plain(value: Decimal | None) -> str:
    if value is None:
        return "no price"
    text = f"{value:.12f}".rstrip("0").rstrip(".")
    return text or "0"


def _yaml(data: object) -> str:
    return yaml.safe_dump(data, sort_keys=False, allow_unicode=False).rstrip() if data else ""


def _items_of(estimate: Estimate, address: str) -> list[LineItem]:
    return [i for i in estimate.line_items if i.address == address]


def _one(items: list[LineItem], charge: str | None) -> LineItem | None:
    named = [i for i in items if charge in (i.component_id, i.rule_id)] if charge else items
    if charge and not named:
        known = ", ".join(i.component_id for i in items) or "none"
        msg = f"it has no charge called {charge}; its charges are: {known}"
        raise FillError(msg)
    return named[0] if len(named) == 1 else None


def _compared(
    items: list[LineItem], case: Case, name: str, catalog: Catalog, prices: SnapshotPriceSource
) -> str:
    """Say whether the public settings alone give the figures of the stack."""
    try:
        alone = _items_of(estimate_case(case, catalog, prices), name)
    except CaseError as exc:
        return f"the settings alone can't be priced ({exc}): add what is missing by hand"
    figures = {i.component_id: i.monthly_usd for i in alone}
    for item in items:
        if item.rule_id is not None:
            continue
        other = figures.get(item.component_id)
        same = item.monthly_usd == other or (
            item.monthly_usd is not None
            and other is not None
            and same_amount(other, item.monthly_usd)
        )
        if not same:
            return (
                f"with these settings alone, {item.component_id} comes to {_plain(other)} a month "
                f"and not {_plain(item.monthly_usd)}: a setting that was left out changes it, "
                "so add it by hand if it isn't private"
            )
    return "these settings alone give the same figures as your stack"


def price_answers(
    graph: StackGraph,
    estimate: Estimate,
    usage: dict[str, dict[str, Any]],
    address: str,
    catalog: Catalog,
    prices: SnapshotPriceSource,
    *,
    charge: str | None = None,
) -> Filled:
    """Fill in the report of a wrong price for one resource.

    Only settings that the price was worked out from are written, and of those only numbers,
    choices and names that the provider gave. The address becomes ``this``.

    Args:
        graph: The stack's graph.
        estimate: Its estimate.
        usage: The usage figures the estimate was made with.
        address: The resource.
        catalog: The catalog of the estimate.
        prices: The prices of the estimate.
        charge: The charge that is wrong, as the COMPONENT column names it.

    Raises:
        FillError: When there is no such resource or charge, or its platform has no price list.
    """
    resource = graph.resources.get(address)
    if resource is None:
        msg = f"the stack has no resource called {address}; take the name from stackweight estimate"
        raise FillError(msg)
    if provider_label(resource.provider) not in CLOUDS:
        msg = f"there is no price list of {provider_label(resource.provider)} to compare with"
        raise FillError(msg)
    if resource.provider not in prices.headers:
        label = provider_label(resource.provider)
        msg = f"there is no price file for {label}; get one with stackweight prices fetch first"
        raise FillError(msg)
    items = _items_of(estimate, address)
    one = _one(items, charge)
    settings, lost = public_settings(
        _read_settings(resource, items), _known_words(resource, catalog, prices)
    )
    region = resource.placement.region.value
    regional = PLATFORMS[resource.provider].regional and isinstance(region, str)
    figures = {k: v for k, v in usage.get(address, {}).items() if isinstance(v, int | float)}
    name = f"{resource.type}.this"
    notes = [f"{where} was left out, because it may be private" for where in lost]
    case = Case(
        region=str(region) if regional else None,
        stack={name: _without_lost(settings)},
        usage={name: figures} if figures else {},
    )
    moved = [i.model_copy(update={"address": name}) for i in items]
    if one is None and len(items) > 1:
        charges = ", ".join(i.component_id for i in items)
        notes.append(f"it has several charges: name the wrong one with --charge ({charges})")
    asked = sorted({i.reason for i in items if i.reason and i.reason.startswith(_ASKS)})
    notes.extend(f"no price without a figure from you, with --usage: {reason}" for reason in asked)
    notes.append(_compared(moved, case, name, catalog, prices))
    by_unit = one is not None and one.unit_price_usd is not None
    whole = [i.monthly_usd for i in items]
    known = [m for m in whole if m is not None]
    said = one.unit_price_usd if by_unit and one else (sum(known, Decimal(0)) if known else None)
    header = prices.headers.get(resource.provider)
    answers = {
        "problem": NO_PRICE if said is None else UNIT_PRICE_WRONG if by_unit else "",
        "cloud": provider_label(resource.provider),
        "type": resource.type,
        "region": str(region) if regional else "",
        "settings": _yaml(case.stack[name]),
        "usage": _yaml(figures),
        "charge": one.component_id if one else "",
        "per": PER_UNIT if by_unit or said is None else PER_MONTH,
        "stackweight": f"{_plain(said)} per {one.unit}" if by_unit and one else _plain(said),
        "currency": US_DOLLARS,
        "version": __version__,
        "prices_from": header.created_at.date().isoformat() if header else "",
    }
    return Filled(answers, notes)


def _without_lost(value: Any) -> Any:  # noqa: ANN401 - plain settings
    if isinstance(value, dict):
        return {k: _without_lost(v) for k, v in value.items() if v != LEFT_OUT}
    if isinstance(value, list):
        return [_without_lost(v) for v in value if v != LEFT_OUT]
    return value


def bill_answers(estimate: Estimate, prices: SnapshotPriceSource) -> dict[str, str]:
    """Fill in the comparison with a real bill: one line for each service, to complete."""
    services = sorted(estimate.totals.by_service.items(), key=lambda pair: pair[1], reverse=True)
    lines = [f"{name}, {cost:.2f}, " for name, cost in services if cost]
    count = len(estimate.resource_states)
    size = next(text for most, text in SIZES if count <= most)
    dates = sorted(h.created_at.date() for h in prices.headers.values())
    return {
        "clouds": ", ".join(provider_label(p) for p in estimate.totals.by_provider),
        "size": size,
        "costs": "\n".join(lines),
        "currency": US_DOLLARS,
        "version": __version__,
        "prices_from": dates[0].isoformat() if dates else "",
    }


SIZES: Final = (
    (10, "Up to 10 resources"),
    (50, "11 to 50 resources"),
    (200, "51 to 200 resources"),
    (10**9, "More than 200 resources"),
)
"""The choices for the size of a stack."""
