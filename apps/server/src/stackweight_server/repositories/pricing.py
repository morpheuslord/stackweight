"""Price snapshots and price rows."""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import func, insert, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from stackweight_server.db.models import Price, PriceSnapshot
from stackweight_server.db.models.enums import PriceTerm, SnapshotSource, SnapshotStatus


@dataclass(frozen=True, slots=True)
class PriceRow:
    """One price to store in a snapshot."""

    provider: str
    service: str
    sku: str
    region: str
    unit: str
    usd_per_unit: Decimal
    term: PriceTerm
    attributes: dict[str, Any] = field(default_factory=dict)
    tier_start: Decimal | None = None
    tier_end: Decimal | None = None
    effective_from: datetime | None = None


class PriceRepository:
    """Reads and writes price snapshots and their rows."""

    def __init__(self, session: AsyncSession) -> None:
        """Use ``session`` for every query."""
        self.session = session

    async def add_snapshot(self, provider: str, source: SnapshotSource) -> PriceSnapshot:
        """Start a snapshot in the ``building`` state."""
        snapshot = PriceSnapshot(
            provider=provider,
            status=SnapshotStatus.BUILDING,
            source=source,
            started_at=func.now(),
            row_count=0,
            meta={},
        )
        self.session.add(snapshot)
        await self.session.flush()
        await self.session.refresh(snapshot)
        return snapshot

    async def add_prices(self, snapshot_id: uuid.UUID, rows: Sequence[PriceRow]) -> int:
        """Insert price rows into a snapshot and add them to its row count.

        Returns:
            How many rows were inserted.
        """
        if not rows:
            return 0
        await self.session.execute(
            insert(Price),
            [
                {
                    "snapshot_id": snapshot_id,
                    "provider": r.provider,
                    "service": r.service,
                    "sku": r.sku,
                    "region": r.region,
                    "unit": r.unit,
                    "usd_per_unit": r.usd_per_unit,
                    "tier_start": r.tier_start,
                    "tier_end": r.tier_end,
                    "term": r.term,
                    "attributes": r.attributes,
                    "effective_from": r.effective_from,
                }
                for r in rows
            ],
        )
        await self.session.execute(
            update(PriceSnapshot)
            .execution_options(synchronize_session="fetch")
            .where(PriceSnapshot.id == snapshot_id)
            .values(row_count=PriceSnapshot.row_count + len(rows))
        )
        return len(rows)

    async def activate(self, snapshot_id: uuid.UUID) -> None:
        """Make a snapshot the active one for its provider and supersede the previous one."""
        snapshot = await self.session.get(PriceSnapshot, snapshot_id)
        if snapshot is None:
            return
        await self.session.execute(
            update(PriceSnapshot)
            .execution_options(synchronize_session="fetch")
            .where(
                PriceSnapshot.provider == snapshot.provider,
                PriceSnapshot.status == SnapshotStatus.ACTIVE,
                PriceSnapshot.id != snapshot_id,
            )
            .values(status=SnapshotStatus.SUPERSEDED)
        )
        await self.session.execute(
            update(PriceSnapshot)
            .execution_options(synchronize_session="fetch")
            .where(PriceSnapshot.id == snapshot_id)
            .values(status=SnapshotStatus.ACTIVE, activated_at=func.now())
        )
        await self.session.flush()

    async def active_snapshot(self, provider: str) -> PriceSnapshot | None:
        """Return the active snapshot of a provider."""
        result = await self.session.execute(
            select(PriceSnapshot)
            .where(
                PriceSnapshot.provider == provider,
                PriceSnapshot.status == SnapshotStatus.ACTIVE,
            )
            .execution_options(populate_existing=True)
        )
        return result.scalar_one_or_none()
