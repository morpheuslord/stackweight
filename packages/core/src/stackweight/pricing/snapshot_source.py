"""A price source over snapshot files, for the command line and for offline use.

:meth:`SnapshotPriceSource.load` reads one snapshot file per provider in full (the hash and
row count are checked before any price is used) and keeps the rows in memory, indexed by
provider, service, region and term. Lookups never fall back to another region.

Machine sizes (:meth:`SnapshotPriceSource.instance_spec`) come from the price rows'
attributes where the provider publishes them there: AWS price lists carry ``vcpu``,
``memory``, ``networkPerformance`` and ``dedicatedEbsThroughput`` for each instance type.
Azure and GCP price lists do not, so their sizes come from the published size files shipped
with the package (:mod:`stackweight.pricing.published_specs`).
"""

from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Final

from stackweight.pricing.errors import PricingError
from stackweight.pricing.fetchers.base import PriceRow
from stackweight.pricing.matcher import filters_match
from stackweight.pricing.published_specs import PUBLISHED_PROVIDERS, published_spec
from stackweight.pricing.snapshot_file import SnapshotHeader, read_snapshot
from stackweight.pricing.source import InstanceSpec, PricePoint, PriceQuery

__all__ = ["SnapshotPriceSource", "snapshot_id"]

type _Key = tuple[str, str, str, str]
"""Provider, service, region and term."""

_NUMBER: Final = r"([0-9]+(?:\.[0-9]+)?)"
_MEMORY: Final = re.compile(rf"^{_NUMBER}\s*GiB$")
_NETWORK: Final = re.compile(rf"(?:^|\s){_NUMBER}\s*(Gigabit|Megabit)$")
_EBS: Final = re.compile(rf"(?:^|\s){_NUMBER}\s*Mbps$")


def snapshot_id(header: SnapshotHeader) -> str:
    """Return the id that line items record for prices from the snapshot with ``header``.

    The id is ``<provider>-<created_at as YYYYMMDDTHHMMSSZ>-<first 12 hex digits of the
    rows' SHA-256>``, so two different snapshots never share an id.
    """
    stamp = header.created_at.strftime("%Y%m%dT%H%M%SZ")
    return f"{header.provider}-{stamp}-{header.sha256_of_rows[:12]}"


class SnapshotPriceSource:
    """A :class:`~stackweight.pricing.source.PriceSource` over snapshot files in memory.

    Build it with :meth:`load`.

    Args:
        headers: The snapshot header per provider.
        rows: Every price row, all of them for a provider in ``headers``.
    """

    def __init__(self, headers: Mapping[str, SnapshotHeader], rows: Iterable[PriceRow]) -> None:
        """Index the rows."""
        self.headers: dict[str, SnapshotHeader] = dict(sorted(headers.items()))
        self._ids = {provider: snapshot_id(h) for provider, h in self.headers.items()}
        self._rows: dict[_Key, list[PriceRow]] = defaultdict(list)
        for row in rows:
            if row.provider not in self.headers:
                msg = f"price row for {row.provider} without a snapshot header"
                raise PricingError(msg)
            self._rows[(row.provider, row.service, row.region, row.term)].append(row)
        self._specs: dict[tuple[str, str], dict[str, InstanceSpec]] = {}

    @classmethod
    def load(cls, paths: Iterable[Path]) -> SnapshotPriceSource:
        """Read snapshot files, one per provider, and return a source over them.

        Args:
            paths: Snapshot files written by
                :func:`~stackweight.pricing.snapshot_file.write_snapshot`.

        Returns:
            The price source.

        Raises:
            SnapshotCorrupt: When a file is damaged or does not match its header.
            PricingError: When two files hold prices for the same provider.
        """
        headers: dict[str, SnapshotHeader] = {}
        rows: list[PriceRow] = []
        for path in paths:
            header, iterator = read_snapshot(path)
            file_rows = list(iterator)  # reading to the end checks the hash and closes the file
            if header.provider in headers:
                msg = f"two price snapshots for {header.provider}; give one file per provider"
                raise PricingError(msg)
            rows.extend(file_rows)
            headers[header.provider] = header
        return cls(headers, rows)

    @property
    def providers(self) -> tuple[str, ...]:
        """The providers that have a snapshot, sorted."""
        return tuple(self.headers)

    def find(self, query: PriceQuery) -> list[PricePoint]:
        """Return every price matching ``query`` in the query's region, in file order."""
        snapshot = self._ids.get(query.provider)
        if snapshot is None:
            return []
        key = (query.provider, query.service, query.region, query.term)
        return [
            PricePoint(
                sku=row.sku,
                usd_per_unit=row.usd_per_unit,
                unit=row.unit,
                tier_start=row.tier_start,
                tier_end=row.tier_end,
                attributes=row.attributes,
                snapshot_id=snapshot,
            )
            for row in self._rows.get(key, ())
            if (query.unit is None or row.unit == query.unit)
            and filters_match(row.attributes, query.filters)
        ]

    def attribute_values(
        self,
        provider: str,
        service: str,
        key: str,
        *,
        region: str | None,
        filters: Mapping[str, str],
        limit: int,
    ) -> list[str]:
        """Return the distinct values of one price attribute, sorted, at most ``limit``.

        ``key`` ``region`` lists the regions; ``region`` keeps only that region's rows.
        """
        values: set[str] = set()
        for (row_provider, row_service, row_region, _term), rows in self._rows.items():
            if row_provider != provider or row_service != service:
                continue
            if region is not None and row_region != region:
                continue
            for row in rows:
                if not filters_match(row.attributes, filters):
                    continue
                value = row_region if key == "region" else row.attributes.get(key)
                if value:
                    values.add(value)
        return sorted(values)[:limit]

    def snapshot_id(self, provider: str) -> str:
        """Return the id of ``provider``'s snapshot.

        Raises:
            PricingError: When no snapshot was loaded for ``provider``.
        """
        try:
            return self._ids[provider]
        except KeyError:
            msg = f"no price snapshot for {provider}"
            raise PricingError(msg) from None

    def instance_spec(self, provider: str, instance_type: str, region: str) -> InstanceSpec | None:
        """Return the published size of ``instance_type`` in ``region``, or ``None``.

        AWS sizes come from the AWS price rows for ``region``; a type whose rows lack a whole
        number of vCPUs or a memory size in GiB gives ``None``. Azure and GCP sizes come from
        the published size files and do not depend on the region. Other providers, and
        names no file lists, give ``None``.
        """
        if provider in PUBLISHED_PROVIDERS:
            return published_spec(provider, instance_type)
        if provider != "aws":
            return None
        specs = self._specs.get((provider, region))
        if specs is None:
            specs = self._aws_specs(region)
            self._specs[(provider, region)] = specs
        return specs.get(instance_type)

    def _aws_specs(self, region: str) -> dict[str, InstanceSpec]:
        out: dict[str, InstanceSpec] = {}
        for (provider, _service, row_region, _term), rows in sorted(self._rows.items()):
            if provider != "aws" or row_region != region:
                continue
            for row in rows:
                name = row.attributes.get("instanceType")
                if name and name not in out and (spec := _aws_spec(row.attributes)) is not None:
                    out[name] = spec
        return out


def _aws_spec(attributes: Mapping[str, str]) -> InstanceSpec | None:
    vcpu = attributes.get("vcpu", "")
    memory = _MEMORY.match(attributes.get("memory", "").strip())
    if not vcpu.isdigit() or memory is None:
        return None
    return InstanceSpec(
        vcpu=int(vcpu),
        memory_gib=float(memory.group(1)),
        network_gbps=_network_gbps(attributes.get("networkPerformance", "")),
        ebs_mbps=_ebs_mbps(attributes.get("dedicatedEbsThroughput", "")),
    )


def _network_gbps(text: str) -> float | None:
    found = _NETWORK.search(text.strip())
    if found is None:
        return None
    value = float(found.group(1))
    return value if found.group(2) == "Gigabit" else value / 1000


def _ebs_mbps(text: str) -> float | None:
    found = _EBS.search(text.strip())
    return float(found.group(1)) if found is not None else None
