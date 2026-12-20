"""Price snapshot status for everyone signed in, refresh and import for instance admins."""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import AsyncIterator
from datetime import datetime
from typing import Literal

from pydantic import BaseModel
from sqlalchemy import select

from stackweight_server.db.models import PriceSnapshot
from stackweight_server.db.models.enums import SnapshotStatus
from stackweight_server.ingest.bodies import (
    UnsupportedMediaTypeProblem,
    check_declared_length,
    remove_quietly,
    too_large,
)
from stackweight_server.rbac.permissions import Permission
from stackweight_server.services.context import ServiceContext

Provider = Literal["aws", "azure", "gcp"]
PROVIDERS: tuple[Provider, ...] = ("aws", "azure", "gcp")
GZIP_MAGIC = b"\x1f\x8b"


class SnapshotOut(BaseModel):
    """One price snapshot."""

    id: uuid.UUID
    provider: str
    status: SnapshotStatus
    source: str
    started_at: datetime
    activated_at: datetime | None
    row_count: int

    @classmethod
    def of(cls, snapshot: PriceSnapshot) -> SnapshotOut:
        """Build from a row."""
        return cls(
            id=snapshot.id,
            provider=snapshot.provider,
            status=snapshot.status,
            source=snapshot.source,
            started_at=snapshot.started_at,
            activated_at=snapshot.activated_at,
            row_count=snapshot.row_count,
        )


class ProviderStatusOut(BaseModel):
    """The prices one provider is answered from, and the latest load attempt."""

    provider: Provider
    active: SnapshotOut | None
    latest: SnapshotOut | None


async def _write_gzip(stream: AsyncIterator[bytes], path: str, limit: int) -> int:
    size = 0
    head = b""
    with open(path, "xb") as handle:
        async for chunk in stream:
            size += len(chunk)
            if size > limit:
                raise too_large(limit, "snapshot file")
            if len(head) < 2:
                head += chunk[: 2 - len(head)]
            handle.write(chunk)
    if not head.startswith(GZIP_MAGIC):
        raise UnsupportedMediaTypeProblem(
            "The file is not a gzip snapshot file.", extra={"code": "not_gzip"}
        )
    return size


class PricingService:
    """Pricing endpoints.

    Args:
        ctx: The caller, database session and authoriser.
    """

    def __init__(self, ctx: ServiceContext) -> None:
        """Keep the context."""
        self.ctx = ctx

    def _require_admin(self) -> None:
        self.ctx.authorizer.require_instance(
            self.ctx.principal, Permission.INSTANCE_PRICING_REFRESH
        )

    async def status(self) -> list[ProviderStatusOut]:
        """Return the active and latest snapshot of each provider."""
        self.ctx.user_id  # noqa: B018 - agent keys may not read this
        out = []
        for provider in PROVIDERS:
            rows = await self.ctx.db.execute(
                select(PriceSnapshot)
                .where(PriceSnapshot.provider == provider)
                .order_by(PriceSnapshot.started_at.desc(), PriceSnapshot.id.desc())
            )
            snapshots = list(rows.scalars())
            active = next((s for s in snapshots if s.status is SnapshotStatus.ACTIVE), None)
            out.append(
                ProviderStatusOut(
                    provider=provider,
                    active=SnapshotOut.of(active) if active else None,
                    latest=SnapshotOut.of(snapshots[0]) if snapshots else None,
                )
            )
        return out

    async def refresh(self, providers: list[Provider], *, force: bool) -> list[str]:
        """Queue a refresh of each provider; return the message ids."""
        self.ctx.authorizer.require_instance(
            self.ctx.principal, Permission.INSTANCE_PRICING_REFRESH
        )
        jobs = self.ctx.services.jobs
        ids = [
            await asyncio.to_thread(jobs.refresh_prices, provider, force=force)
            for provider in dict.fromkeys(providers)
        ]
        await self.ctx.audit(
            "pricing.refresh_requested",
            "pricing",
            None,
            org_id=None,
            data={"providers": list(dict.fromkeys(providers)), "force": force},
        )
        await self.ctx.commit()
        return ids

    async def import_upload(
        self, stream: AsyncIterator[bytes], content_length: str | None, *, force: bool
    ) -> str:
        """Store an uploaded snapshot file and queue its import; return the message id."""
        self.ctx.authorizer.require_instance(
            self.ctx.principal, Permission.INSTANCE_PRICING_REFRESH
        )
        settings = self.ctx.services.settings
        limit = settings.max_price_import_bytes
        check_declared_length(content_length, limit, "snapshot file")
        settings.upload_dir.mkdir(parents=True, exist_ok=True)
        name = f"prices-{uuid.uuid4().hex}.jsonl.gz"
        path = settings.upload_dir / name
        try:
            size = await _write_gzip(stream, str(path), limit)
        except BaseException:
            remove_quietly(path)
            raise
        message = await asyncio.to_thread(self.ctx.services.jobs.import_prices, name, force=force)
        await self.ctx.audit(
            "pricing.import_requested",
            "pricing",
            None,
            org_id=None,
            data={"size_bytes": size, "force": force},
        )
        await self.ctx.commit()
        return message
