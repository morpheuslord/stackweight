"""Many price rows of one service, region and term, kept small and found fast.

A region's machine prices are tens of thousands of rows of some 25 attributes each. As models
they take about three kilobytes a row, and reading them all for every lookup takes longer than
the rest of an estimate. :class:`PriceRows` keeps the columns a lookup needs in plain lists and
reaches the rows of a filter through an index of the attribute it names, built when a filter
first names it. An index only narrows the search: every row it gives is still checked with
:func:`~stackweight.pricing.matcher.filters_match`.
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from decimal import Decimal
from typing import Final

from stackweight.pricing.fetchers.base import PriceRow
from stackweight.pricing.matcher import filters_match, operator_attribute, wildcard_match
from stackweight.pricing.source import PricePoint

__all__ = ["PriceRows"]

_FREE_START: Final = Decimal(0)

type _Names = dict[str, int]
"""Attribute names in a row's order, each with its position in the row's values."""


class PriceRows:
    """Price rows in the order they were added.

    Args:
        layouts: The attribute layouts seen so far. Rows of one price list share a few hundred
            of them, so the caller passes the same mapping to every group.
    """

    __slots__ = ("_index", "_layouts", "_names", "_prices", "_skus", "_starts", "_units", "_values")

    def __init__(self, layouts: dict[tuple[str, ...], _Names]) -> None:
        """Start without rows."""
        self._layouts = layouts
        self._skus: list[str] = []
        self._units: list[str] = []
        self._prices: list[Decimal] = []
        self._starts: list[tuple[Decimal, Decimal | None] | None] = []
        self._names: list[_Names] = []
        self._values: list[tuple[str, ...]] = []
        self._index: dict[str, dict[str, list[int]]] = {}

    def add(self, row: PriceRow) -> None:
        """Keep what a lookup needs of ``row``."""
        names = tuple(row.attributes)
        layout = self._layouts.get(names)
        if layout is None:
            layout = self._layouts[names] = {name: i for i, name in enumerate(names)}
        whole = row.tier_end is None and row.tier_start == 0
        self._skus.append(row.sku)
        self._units.append(row.unit)
        self._prices.append(row.usd_per_unit)
        self._starts.append(None if whole else (row.tier_start, row.tier_end))
        self._names.append(layout)
        self._values.append(tuple(row.attributes.values()))
        if self._index:
            self._index = {}

    def attributes(self, position: int) -> dict[str, str]:
        """Return the attributes of the row at ``position``."""
        return dict(zip(self._names[position], self._values[position], strict=True))

    def find(self, unit: str | None, filters: Mapping[str, str], snapshot: str) -> list[PricePoint]:
        """Return the prices in ``unit`` (any when ``None``) that match, in the rows' order."""
        out: list[PricePoint] = []
        for position, attributes in self.matching(filters, unit):
            start, end = self._starts[position] or (_FREE_START, None)
            out.append(
                PricePoint(
                    sku=self._skus[position],
                    usd_per_unit=self._prices[position],
                    unit=self._units[position],
                    tier_start=start,
                    tier_end=end,
                    attributes=attributes,
                    snapshot_id=snapshot,
                )
            )
        return out

    def matching(
        self, filters: Mapping[str, str], unit: str | None = None
    ) -> Iterator[tuple[int, dict[str, str]]]:
        """Yield position and attributes of each row that matches, in the rows' order."""
        for position in self._candidates(filters):
            if unit is not None and self._units[position] != unit:
                continue
            attributes = self.attributes(position)
            if filters_match(attributes, filters):
                yield position, attributes

    def with_value(self, attribute: str, value: str) -> list[int]:
        """Return the positions of the rows whose ``attribute`` is ``value``."""
        return self._values_of(attribute).get(value, [])

    def _candidates(self, filters: Mapping[str, str]) -> list[int] | range:
        """Return the positions that may match: every match is among them."""
        exact = [
            self.with_value(key, wanted)
            for key, wanted in filters.items()
            if "*" not in wanted and operator_attribute(key) is None
        ]
        if exact:
            return min(exact, key=len)
        for key, wanted in filters.items():
            return self._like(key, wanted)
        return range(len(self._skus))

    def _like(self, key: str, wanted: str) -> list[int]:
        """Return the rows whose ``key`` matches a pattern, or an operator on its attribute."""
        found: list[int] = []
        for value, positions in self._values_of(key).items():
            if wildcard_match(wanted, value):
                found.extend(positions)
        base = operator_attribute(key)
        if base is not None:
            for value, positions in self._values_of(base).items():
                if filters_match({base: value}, {key: wanted}):
                    found.extend(positions)
        return sorted(set(found))

    def _values_of(self, attribute: str) -> dict[str, list[int]]:
        """Return the index of ``attribute``: the positions of its rows by value."""
        index = self._index.get(attribute)
        if index is None:
            index = {}
            for position, (names, values) in enumerate(zip(self._names, self._values, strict=True)):
                at = names.get(attribute)
                if at is not None:
                    index.setdefault(values[at], []).append(position)
            self._index[attribute] = index
        return index
