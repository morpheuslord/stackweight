"""A price source backed by fixture files, for tests only.

Reads every ``*.jsonl`` file in a directory. Each line is a JSON object with ``kind``:

- ``"price"``: ``provider``, ``service``, ``region``, ``term``, ``sku``, ``unit``,
  ``usd_per_unit`` (a string), optional ``tier_start``/``tier_end`` (strings) and
  ``attributes``.
- ``"instance_spec"``: ``provider``, ``region``, ``instance_type``, ``vcpu``, ``memory_gib``,
  ``network_gbps``, ``ebs_mbps``.

The prices in these files are made up for tests and are not real provider prices.
"""

from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict

from stackweight.pricing.matcher import filters_match
from stackweight.pricing.money import NonNegativeAmount
from stackweight.pricing.source import InstanceSpec, PricePoint, PriceQuery, PriceSource, Term


class _PriceLine(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: Literal["price"]
    provider: str
    service: str
    region: str
    term: Term
    sku: str
    unit: str
    usd_per_unit: NonNegativeAmount
    tier_start: NonNegativeAmount = Decimal(0)
    tier_end: NonNegativeAmount | None = None
    attributes: dict[str, str]


class _SpecLine(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: Literal["instance_spec"]
    provider: str
    region: str
    instance_type: str
    vcpu: int
    memory_gib: float
    network_gbps: float | None
    ebs_mbps: float | None


class FixturePriceSource(PriceSource):
    """A :class:`PriceSource` over the fixture files in ``directory``."""

    def __init__(self, directory: Path) -> None:
        self._prices: list[_PriceLine] = []
        self._specs: dict[tuple[str, str, str], InstanceSpec] = {}
        for path in sorted(directory.glob("*.jsonl")):
            for raw in path.read_text(encoding="utf-8").splitlines():
                if not raw.strip():
                    continue
                data = json.loads(raw, parse_float=Decimal)
                if data.get("kind") == "instance_spec":
                    spec = _SpecLine.model_validate(data)
                    self._specs[(spec.provider, spec.region, spec.instance_type)] = InstanceSpec(
                        vcpu=spec.vcpu,
                        memory_gib=spec.memory_gib,
                        network_gbps=spec.network_gbps,
                        ebs_mbps=spec.ebs_mbps,
                    )
                else:
                    self._prices.append(_PriceLine.model_validate(data))

    def find(self, query: PriceQuery) -> list[PricePoint]:
        return [
            PricePoint(
                sku=line.sku,
                usd_per_unit=line.usd_per_unit,
                unit=line.unit,
                tier_start=line.tier_start,
                tier_end=line.tier_end,
                attributes=line.attributes,
                snapshot_id=self.snapshot_id(line.provider),
            )
            for line in self._prices
            if line.provider == query.provider
            and line.service == query.service
            and line.region == query.region
            and line.term == query.term
            and (query.unit is None or line.unit == query.unit)
            and filters_match(line.attributes, query.filters)
        ]

    def snapshot_id(self, provider: str) -> str:
        return f"fixture-{provider}"

    def instance_spec(self, provider: str, instance_type: str, region: str) -> InstanceSpec | None:
        return self._specs.get((provider, region, instance_type))
