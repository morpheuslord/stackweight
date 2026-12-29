"""Print the price list services that the built-in catalog reads, one per line.

The release workflow fetches only these services into the release price snapshots, since a
snapshot needs no service that no cost model or hidden-cost rule prices.

Usage: ``python -I tools/ci/release_price_services.py aws``
"""

from __future__ import annotations

import sys

from stackweight.catalog.loader import Catalog
from stackweight.pricing.services import needed_services

PROVIDERS = ("aws", "azure", "gcp")


def services(catalog: Catalog, provider: str) -> list[str]:
    """Return the sorted service names that ``provider``'s cost models and rules price."""
    return sorted(needed_services(catalog, provider))


def main(argv: list[str]) -> int:
    """Print the services for the provider named in ``argv``."""
    if len(argv) != 1 or argv[0] not in PROVIDERS:
        sys.stderr.write(f"usage: release_price_services.py {{{','.join(PROVIDERS)}}}\n")
        return 2
    names = services(Catalog.load_builtin(), argv[0])
    if not names:
        sys.stderr.write(f"the catalog prices no {argv[0]} service\n")
        return 1
    sys.stdout.write("".join(f"{name}\n" for name in names))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
