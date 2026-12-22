"""Where the allowed values of a resource attribute are listed in a price list.

A cost model component whose price filter takes an attribute as is
(``instanceType: "${attrs.instance_type}"``) names the price attribute that lists the
attribute's values, and its other fixed filters narrow the rows (``productFamily: Compute
Instance``). ``region`` lists the regions that have prices for the type's services.
Attributes that no filter takes directly have no list.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Final

from stackweight.catalog.schema import CostModel

__all__ = ["PriceLookup", "price_lookups"]

_DIRECT: Final = re.compile(r"^\$\{attrs\.([A-Za-z_][A-Za-z0-9_]*)\}$")


@dataclass(frozen=True, slots=True)
class PriceLookup:
    """Where one attribute's values are listed in the price table.

    Attributes:
        service: The service code.
        key: The price attribute, or ``region``.
        filters: The component's fixed filters.
    """

    service: str
    key: str
    filters: dict[str, str] = field(default_factory=dict)


def price_lookups(model: CostModel, attribute: str) -> list[PriceLookup]:
    """Return where the values of ``attribute`` of ``model``'s type can be listed."""
    out: list[PriceLookup] = []
    seen: set[tuple[str, str]] = set()
    for component in model.components:
        selector = component.price
        fixed = {k: v for k, v in selector.filters.items() if "${" not in v}
        if attribute == "region":
            keys = ["region"]
        else:
            keys = [
                key
                for key, value in selector.filters.items()
                if (match := _DIRECT.match(value)) and match.group(1) == attribute
            ]
        for key in keys:
            if (selector.service, key) in seen:
                continue
            seen.add((selector.service, key))
            out.append(PriceLookup(selector.service, key, fixed if key != "region" else {}))
    return out
