"""A price source over snapshot files, for the command line and for offline use.

:meth:`SnapshotPriceSource.load` reads one snapshot file per provider in full (the hash and
row count are checked before any price is used) and keeps the rows in memory, grouped by
provider, service, region and term (:mod:`stackweight.pricing.price_rows`). Lookups never fall
back to another region.

Machine sizes (:meth:`SnapshotPriceSource.instance_spec`) come from the price rows'
attributes where the provider publishes them there: AWS price lists carry ``vcpu``,
``memory``, ``networkPerformance`` and ``dedicatedEbsThroughput`` for each instance type.
Azure and GCP price lists do not, so their sizes come from the published size files shipped
with the package (:mod:`stackweight.pricing.published_specs`).
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Final

from stackweight.pricing.errors import PricingError
from stackweight.pricing.fetchers.base import PriceRow
from stackweight.pricing.price_rows import PriceRows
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
        self.headers: dict[str, SnapshotHeader] = {}
        self._ids: dict[str, str] = {}
        self._rows: dict[_Key, PriceRows] = {}
        self._layouts: dict[tuple[str, ...], dict[str, int]] = {}
        self._specs: dict[tuple[str, str], InstanceSpec | None] = {}
        for _, header in sorted(headers.items()):
            self._add_header(header)
        self._add_rows(rows)

    def _add_header(self, header: SnapshotHeader) -> None:
        self.headers[header.provider] = header
        self._ids[header.provider] = snapshot_id(header)

    def _add_rows(self, rows: Iterable[PriceRow]) -> None:
        for row in rows:
            key = (row.provider, row.service, row.region, row.term)
            group = self._rows.get(key)
            if group is None:
                if row.provider not in self.headers:
                    msg = f"price row for {row.provider} without a snapshot header"
                    raise PricingError(msg)
                group = self._rows[key] = PriceRows(self._layouts)
            group.add(row)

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
        source = cls({}, ())
        for path in paths:
            header, rows = read_snapshot(path)
            if header.provider in source.headers:
                msg = f"two price snapshots for {header.provider}; give one file per provider"
                raise PricingError(msg)
            source._add_header(header)
            source._add_rows(rows)  # reading to the end checks the hash and closes the file
        source.headers = dict(sorted(source.headers.items()))
        return source

    @property
    def providers(self) -> tuple[str, ...]:
        """The providers that have a snapshot, sorted."""
        return tuple(self.headers)

    def has_service(self, provider: str, service: str | None) -> bool:
        """Return whether ``provider``'s file holds any price of ``service``, or is there."""
        if service is None:
            return provider in self._ids
        return any(key[:2] == (provider, service) for key in self._rows)

    def find(self, query: PriceQuery) -> list[PricePoint]:
        """Return every price matching ``query`` in the query's region, in file order."""
        snapshot = self._ids.get(query.provider)
        if snapshot is None:
            return []
        rows = self._rows.get((query.provider, query.service, query.region, query.term))
        return rows.find(query.unit, query.filters, snapshot) if rows is not None else []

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
            for _, attributes in rows.matching(filters):
                value = row_region if key == "region" else attributes.get(key)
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
        asked = (region, instance_type)
        if asked not in self._specs:
            self._specs[asked] = self._aws_size(instance_type, region)
        return self._specs[asked]

    def _aws_size(self, instance_type: str, region: str) -> InstanceSpec | None:
        """Return the size in the first row of the type that gives one."""
        for provider, service, row_region, term in sorted(self._rows):
            if provider != "aws" or row_region != region:
                continue
            rows = self._rows[(provider, service, row_region, term)]
            for position in rows.with_value("instanceType", instance_type):
                spec = _aws_spec(rows.attributes(position))
                if spec is not None:
                    return spec
        return None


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
