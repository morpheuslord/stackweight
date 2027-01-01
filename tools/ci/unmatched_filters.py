"""Say which price filters of the catalog find no row in a pulled price list.

A provider renames its services and meters without notice, and a filter that finds nothing
leaves a cost unknown. This compares every filter of one provider's cost models with a price
list and prints each filter that no row matches, with the closest names that the list has. It
also prints each that only matches prices outside any region, such as Azure's "Global", and does
not say so: an estimate looks in the region of the resource and never finds them. A
filter that nobody has compared with real rows yet (it has no ``filters_checked``) is printed
with the names and units it did find. No amount is printed.

A part of a filter that comes from the code (``${attrs.sku}``) stands for any text here.

Usage: ``python -I tools/ci/unmatched_filters.py azure prices.jsonl.gz``
"""

from __future__ import annotations

import difflib
import re
import sys
from collections import defaultdict
from pathlib import Path

from stackweight.catalog.loader import Catalog
from stackweight.pricing.fetchers.azure import PLACELESS_REGIONS
from stackweight.pricing.matcher import filters_match
from stackweight.pricing.selector import PriceSelector
from stackweight.pricing.snapshot_file import read_snapshot

SHOWN = 6
"""The most names printed for one filter."""

NAMES = {
    "aws": ("usagetype", "operation"),
    "azure": ("productName", "skuName", "meterName"),
    "gcp": ("description",),
}
"""The attributes that name a price, by provider."""

UNIT = "unit of the row"
"""The attribute that keeps a row's unit here; no price list has one of this name."""

REGION = "region of the row"
"""The attribute that keeps a row's region here."""

OUTSIDE = {"azure": {*PLACELESS_REGIONS, "global"}}
"""The regions of a price list that are no place, where an estimate looks only when told to."""

Rows = list[dict[str, str]]

_TEMPLATE = re.compile(r"\$\{[^{}]*\}")


def matching(rows: Rows, selector: PriceSelector) -> Rows:
    """Return the attributes of ``rows`` that ``selector`` can find."""
    fixed = {k: v for k, v in selector.filters.items() if "${" not in v}
    open_ended = {
        k: re.compile(".*".join(re.escape(part) for part in _TEMPLATE.split(v)))
        for k, v in selector.filters.items()
        if "${" in v
    }
    return [
        row
        for row in rows
        if filters_match(row, fixed)
        and all(k not in row or p.fullmatch(row[k]) for k, p in open_ended.items())
    ]


def names(rows: Rows, provider: str) -> list[str]:
    """Return the different names of ``rows`` with their units, sorted."""
    keys = (*NAMES[provider], UNIT)
    return sorted({" | ".join(row.get(k, "") for k in keys) for row in rows})


def report(provider: str, prices: Path) -> tuple[list[str], int]:
    """Return the lines to print and how many filters found nothing."""
    selectors = [
        (f"{model.type} {component.id}", component.price, component.filters_checked is not None)
        for model in Catalog.load_builtin().cost_models()
        if model.provider == provider
        for component in model.components
        if component.price is not None and "${" not in component.price.service
    ]
    services = {selector.service for _, selector, _ in selectors}
    by_service: defaultdict[str, Rows] = defaultdict(list)
    _, rows = read_snapshot(prices)
    for row in rows:
        if row.service in services:
            by_service[row.service].append({**row.attributes, UNIT: row.unit, REGION: row.region})
    lines: list[str] = []
    missing = 0
    for name, selector, checked in selectors:
        known = by_service[selector.service]
        rows_found = matching(known, selector)
        found = names(rows_found, provider)
        regions = {row[REGION] for row in rows_found}
        if found and selector.region is None and regions <= OUTSIDE.get(provider, set()):
            missing += 1
            where = ", ".join(sorted(regions))
            lines.append(
                f"{name}: only outside any region ({where}), and the filter does not say so"
            )
            continue
        if found and checked:
            continue
        if found:
            lines.append(f"{name}: never compared, finds {'; '.join(found[:SHOWN])}")
            continue
        missing += 1
        wanted = " | ".join(selector.filters.get(k, "") for k in NAMES[provider])
        close = difflib.get_close_matches(wanted, names(known, provider), n=SHOWN, cutoff=0.3)
        near = "; ".join(close) if close else f"nothing close in {len(known)} rows"
        lines.append(f"{name}: no row of {selector.service} for {selector.filters}; near: {near}")
    return lines, missing


def main(argv: list[str]) -> int:
    """Print the filters that find nothing; 1 when there is any."""
    if len(argv) != 2 or argv[0] not in NAMES:
        sys.stderr.write(f"usage: unmatched_filters.py {{{','.join(NAMES)}}} PRICES\n")
        return 2
    lines, missing = report(argv[0], Path(argv[1]))
    sys.stdout.write("".join(f"{line}\n" for line in lines))
    sys.stdout.write(f"{missing} filters found no price\n")
    return 1 if missing else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
