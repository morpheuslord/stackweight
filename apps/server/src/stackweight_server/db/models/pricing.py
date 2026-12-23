"""Price snapshots and price rows."""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import BigInteger, DateTime, ForeignKey, Index, Numeric, String, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from stackweight_server.db.base import Base, Keyed
from stackweight_server.db.models.enums import (
    PriceTerm,
    SnapshotSource,
    SnapshotStatus,
    text_enum,
)


class PriceSnapshot(Keyed, Base):
    """One complete download or import of a provider's prices."""

    __tablename__ = "price_snapshots"

    provider: Mapped[str] = mapped_column(String(16), nullable=False, index=True)
    status: Mapped[SnapshotStatus] = mapped_column(
        text_enum(SnapshotStatus, "snapshot_status"), nullable=False
    )
    source: Mapped[SnapshotSource] = mapped_column(
        text_enum(SnapshotSource, "snapshot_source"), nullable=False
    )
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    activated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    row_count: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    meta: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)


class Price(Keyed, Base):
    """One price for one SKU, region, unit, tier and term."""

    __tablename__ = "prices"
    __table_args__ = (
        Index("ix_prices_lookup", "snapshot_id", "provider", "service", "region"),
        # The attributes nearly every price filter names (see pricing/pg_source.py). With
        # every AWS region loaded, EC2 alone has about 270,000 rows per region.
        Index(
            "ix_prices_instance_type",
            "snapshot_id",
            "service",
            "region",
            text("(attributes ->> 'instanceType')"),
        ),
        Index(
            "ix_prices_product_family",
            "snapshot_id",
            "service",
            "region",
            text("(attributes ->> 'productFamily')"),
        ),
        # One row by SKU, for the Admin > Prices page and a line item's "Price used".
        Index("ix_prices_sku", "sku", postgresql_using="hash"),
    )

    snapshot_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("price_snapshots.id", ondelete="CASCADE"), nullable=False
    )
    provider: Mapped[str] = mapped_column(String(16), nullable=False)
    service: Mapped[str] = mapped_column(String(128), nullable=False)
    sku: Mapped[str] = mapped_column(String(255), nullable=False)
    region: Mapped[str] = mapped_column(String(64), nullable=False)
    unit: Mapped[str] = mapped_column(String(64), nullable=False)
    usd_per_unit: Mapped[Decimal] = mapped_column(Numeric(20, 10), nullable=False)
    tier_start: Mapped[Decimal | None] = mapped_column(Numeric(20, 6))
    tier_end: Mapped[Decimal | None] = mapped_column(Numeric(20, 6))
    term: Mapped[PriceTerm] = mapped_column(text_enum(PriceTerm, "price_term"), nullable=False)
    attributes: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    effective_from: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
