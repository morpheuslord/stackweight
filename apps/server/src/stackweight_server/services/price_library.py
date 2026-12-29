"""The price library: what each provider's snapshots hold, and the price rows themselves.

Instance administrators see every snapshot kept, the disk the prices take, what each
snapshot covers and can search the rows. Every signed-in user can read the row a line item
was priced with (``row``), since price rows are the providers' public prices and hold
nothing of any organisation's.

Searches run with a statement time limit, because a filter that matches millions of rows
must not hold a database connection for long.
"""

from __future__ import annotations

import base64
import binascii
import json
import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any, Final, Literal

from apscheduler.triggers.cron import CronTrigger
from pydantic import BaseModel
from sqlalchemy import Text, cast, collate, func, or_, select, text, tuple_
from sqlalchemy.exc import DBAPIError

from stackweight.providers import PRICED_PROVIDERS, PricedProvider, provider_label
from stackweight_server.db.models import Price, PriceSnapshot
from stackweight_server.db.models.enums import PriceTerm, SnapshotStatus
from stackweight_server.pricing.regions import regions_limit
from stackweight_server.problems import (
    BadRequestProblem,
    NotFoundProblem,
    UnprocessableProblem,
)
from stackweight_server.rbac.permissions import Permission
from stackweight_server.services.context import ServiceContext
from stackweight_server.services.pricing import SnapshotOut

SEARCH_TIMEOUT_MS: Final = 5_000
"""Longest a price search may run before it is stopped."""
COVERAGE_TIMEOUT_MS: Final = 30_000
"""Longest counting the rows of an older snapshot (one without counts in ``meta``) may run."""
MAX_LIMIT: Final = 100
STALLED_AFTER: Final = timedelta(hours=6)
"""A snapshot still building after this long has died with its worker (as the scheduler)."""

SOURCES: Final[dict[str, str]] = {
    "aws": "AWS Price List bulk files",
    "azure": "Azure Retail Prices API",
    "gcp": "Google Cloud Billing Catalog API",
}
PAGES_SOURCE: Final = "Published pricing pages"
"""Where the prices of a provider without a price list come from."""

# The attributes shown beside each row, per provider, in this order when present.
KEY_ATTRIBUTES: Final[dict[str, tuple[str, ...]]] = {
    "aws": (
        "instanceType",
        "productFamily",
        "usagetype",
        "operation",
        "location",
        "operatingSystem",
        "tenancy",
        "capacitystatus",
        "preInstalledSw",
        "databaseEngine",
        "deploymentOption",
        "volumeApiName",
        "storageClass",
        "purchaseOption",
        "leaseContractLength",
    ),
    "azure": (
        "armSkuName",
        "productName",
        "skuName",
        "meterName",
        "serviceFamily",
        "location",
        "type",
        "reservationTerm",
    ),
    "gcp": ("resourceFamily", "resourceGroup", "usageType", "usageUnitDescription"),
}
PAGE_ATTRIBUTES: Final = ("source", "price", "plan", "size", "base_region", "billing_step")
"""The attributes shown beside a price read from a published page."""
_DESCRIPTION_KEYS: Final = ("priceDescription", "description", "meterName", "productName")
_USAGE_KEYS: Final = ("usagetype", "usageType", "meterName")


class ScheduleOut(BaseModel):
    """When the scheduler next downloads prices."""

    cron: str
    timezone: Literal["UTC"] = "UTC"
    next_runs: list[datetime]
    """The next three runs; empty when the expression cannot be read."""


class ServicePricesOut(BaseModel):
    """How current the prices of one service in a snapshot are."""

    service: str
    state: Literal["read", "unchanged", "partly", "kept", "missing"]
    """``read``; ``unchanged`` when the provider has published nothing new since; ``partly``
    when some regions could not be read; ``kept`` when none could and the last known prices are
    still in use; ``missing`` when there are none."""
    read_at: datetime | None
    """When the oldest of these prices was read, or was last seen to be current."""
    why: str | None = None
    """What went wrong, when something did."""


class SnapshotDetailOut(SnapshotOut):
    """A snapshot with what the Prices page shows about it."""

    origin: str
    """Where the rows came from, in words: the provider's official source or the file."""
    finished_at: datetime | None
    failure: str | None
    """Why a failed load stopped, in plain words."""
    stalled: bool
    """Still building long after the worker would have finished; the worker likely died."""
    forced: bool
    services: int
    problems: list[str]
    """Prices that their published page did not give, one sentence each."""
    kept_rows: int
    """Rows carried over from the snapshot before, for prices that could not be read."""
    service_prices: list[ServicePricesOut]
    """How current each service's prices are; empty for imported files and published pages."""
    estimated_bytes: int | None
    """This snapshot's share of the table and index size, by its row count."""


class ProviderLibraryOut(BaseModel):
    """One provider's snapshots."""

    provider: PricedProvider
    label: str
    """The provider's name in words, such as ``MongoDB Atlas``."""
    source: str
    configured: bool
    not_configured: str | None
    """Why the scheduler does not download this provider, when it does not."""
    regions_limit: list[str] | None
    """``PRICING_REGIONS``, when it limits the regions downloaded."""
    schedule: ScheduleOut | None
    """When this provider is next pulled; ``None`` when only by hand."""
    active: SnapshotDetailOut | None
    running: SnapshotDetailOut | None
    """A load in progress; the worker does not report how far it has got."""
    snapshots: list[SnapshotDetailOut]
    """Every snapshot kept, newest first, the active one included."""
    estimated_bytes: int
    """The provider's share of the table and index size, by row count."""


class DiskOut(BaseModel):
    """Disk used by the ``prices`` table."""

    table_bytes: int
    index_bytes: int
    total_bytes: int


class LibraryOut(BaseModel):
    """Everything the Pulls section of the Prices page shows."""

    providers: list[ProviderLibraryOut]
    schedule: ScheduleOut
    keep_snapshots: int
    disk: DiskOut


class CoverageCountOut(BaseModel):
    """Rows of one service or region."""

    name: str
    rows: int
    count: int
    """For a service, the regions it has rows in; for a region, its services."""


class CoverageOut(BaseModel):
    """What one snapshot holds, by service and by region."""

    provider: PricedProvider
    snapshot_id: uuid.UUID
    row_count: int
    services: list[CoverageCountOut]
    regions: list[CoverageCountOut]
    regions_limit: list[str] | None
    missing_regions: list[str]
    """Regions named in ``PRICING_REGIONS`` that have no rows in this snapshot."""
    estimated_bytes: int | None


class PriceRowOut(BaseModel):
    """One price row."""

    id: uuid.UUID
    snapshot_id: uuid.UUID
    provider: str
    service: str
    sku: str
    region: str
    unit: str
    usd_per_unit: Decimal
    tier_start: Decimal | None
    tier_end: Decimal | None
    term: PriceTerm
    effective_from: datetime | None
    description: str | None
    usage_type: str | None
    key_attributes: dict[str, str]
    attributes: dict[str, Any]


class PriceSearchOut(BaseModel):
    """A page of price rows, ordered by SKU."""

    snapshot_id: uuid.UUID
    rows: list[PriceRowOut]
    next_cursor: str | None
    elapsed_ms: int


class PriceRowsOut(BaseModel):
    """The rows of one SKU (one per tier) and the snapshot they belong to."""

    snapshot: SnapshotOut
    rows: list[PriceRowOut]


def next_runs(cron: str, count: int = 3, now: datetime | None = None) -> list[datetime]:
    """Return the next ``count`` fire times of a five-field cron expression, in UTC."""
    try:
        trigger = CronTrigger.from_crontab(cron, timezone="UTC")
    except ValueError:
        return []
    out: list[datetime] = []
    at = now or datetime.now(UTC)
    previous: datetime | None = None
    for _ in range(count):
        fire = trigger.get_next_fire_time(previous, at)
        if fire is None:
            break
        out.append(fire.astimezone(UTC))
        previous = fire
        at = fire + timedelta(seconds=1)
    return out


def failure_text(meta: dict[str, Any]) -> str:
    """Say in plain words why a load failed, from what the loader stored in ``meta``."""
    reasons = [str(r) for r in meta.get("reasons") or []]
    kind = str(meta.get("error_type") or "")
    if reasons:
        return (
            "The new prices could not be used, so the previous snapshot stayed in use: "
            + "; ".join(reasons[:5])
            + "."
        )
    if kind in {"ConnectError", "ConnectTimeout", "ReadTimeout", "TimeoutException"}:
        return "The pricing worker could not reach the provider's price list."
    if kind in {"HTTPStatusError", "FetchError"}:
        return "The provider's price list answered with an error or an unreadable file."
    if kind == "SnapshotCorrupt":
        return "The snapshot file is damaged or does not match its header."
    if kind == "TimeLimitExceeded":
        return "The download took longer than the pricing job's time limit."
    if kind:
        return f"The load stopped with an error ({kind[:60]}). The pricing worker log has details."
    return "The load stopped before it finished. The pricing worker log has details."


def _origin(snapshot: PriceSnapshot) -> str:
    if snapshot.source == "import":
        name = str((snapshot.meta or {}).get("file_source") or "").strip()
        return f"Imported file ({name})" if name else "Imported file"
    return SOURCES.get(snapshot.provider, PAGES_SOURCE)


def _text(value: object) -> str | None:
    return value if isinstance(value, str) and value else None


def _first(attributes: dict[str, Any], keys: tuple[str, ...]) -> str | None:
    for key in keys:
        if found := _text(attributes.get(key)):
            return found
    return None


def row_out(price: Price) -> PriceRowOut:
    """Build the output of one price row."""
    attributes = dict(price.attributes or {})
    keys = KEY_ATTRIBUTES.get(price.provider, PAGE_ATTRIBUTES)
    return PriceRowOut(
        id=price.id,
        snapshot_id=price.snapshot_id,
        provider=price.provider,
        service=price.service,
        sku=price.sku,
        region=price.region,
        unit=price.unit,
        usd_per_unit=price.usd_per_unit,
        tier_start=price.tier_start,
        tier_end=price.tier_end,
        term=price.term,
        effective_from=price.effective_from,
        description=_first(attributes, _DESCRIPTION_KEYS),
        usage_type=_first(attributes, _USAGE_KEYS),
        key_attributes={k: str(attributes[k]) for k in keys if _text(attributes.get(k))},
        attributes=attributes,
    )


def encode_cursor(sku: str, row_id: uuid.UUID) -> str:
    """Return an opaque cursor that resumes after the row ``(sku, row_id)``."""
    raw = json.dumps([sku, str(row_id)], separators=(",", ":")).encode()
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def decode_cursor(cursor: str) -> tuple[str, uuid.UUID]:
    """Read a cursor from :func:`encode_cursor`.

    Raises:
        BadRequestProblem: The cursor is not one this server wrote.
    """
    try:
        raw = base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4))
        sku, row_id = json.loads(raw)
        return str(sku), uuid.UUID(str(row_id))
    except (ValueError, TypeError, binascii.Error) as exc:
        raise BadRequestProblem(
            "The page cursor is not valid. Start the search again.",
            extra={"code": "bad_cursor"},
        ) from exc


def _like(value: str) -> str:
    return "%" + value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


class PriceLibraryService:
    """The price library endpoints.

    Args:
        ctx: The caller, database session and authoriser.
    """

    def __init__(self, ctx: ServiceContext) -> None:
        """Keep the context."""
        self.ctx = ctx

    def _require_admin(self) -> None:
        self.ctx.require_user()
        self.ctx.authorizer.require_instance(
            self.ctx.principal, Permission.INSTANCE_PRICING_REFRESH
        )

    async def _disk(self) -> DiskOut:
        row = (
            await self.ctx.db.execute(
                text(
                    "SELECT pg_table_size('prices'), pg_indexes_size('prices'), "
                    "pg_total_relation_size('prices')"
                )
            )
        ).one()
        return DiskOut(table_bytes=int(row[0]), index_bytes=int(row[1]), total_bytes=int(row[2]))

    async def library(self) -> LibraryOut:
        """Return every kept snapshot per provider, the schedule and the disk used."""
        self._require_admin()
        settings = self.ctx.services.settings
        snapshots = list(
            (
                await self.ctx.db.execute(
                    select(PriceSnapshot).order_by(
                        PriceSnapshot.started_at.desc(), PriceSnapshot.id.desc()
                    )
                )
            ).scalars()
        )
        disk = await self._disk()
        stored = sum(s.row_count for s in snapshots if s.status is not SnapshotStatus.BUILDING)
        now = datetime.now(UTC)

        def share(rows: int) -> int:
            return round(disk.total_bytes * rows / stored) if stored else 0

        def detail(s: PriceSnapshot) -> SnapshotDetailOut:
            meta = s.meta or {}
            building = s.status is SnapshotStatus.BUILDING
            return SnapshotDetailOut(
                **SnapshotOut.of(s).model_dump(),
                origin=_origin(s),
                finished_at=None if building else s.updated_at,
                failure=failure_text(meta) if s.status is SnapshotStatus.FAILED else None,
                stalled=building and now - s.started_at > STALLED_AFTER,
                forced=bool(meta.get("forced")),
                services=len(meta.get("service_rows") or {}),
                problems=[str(p) for p in meta.get("problems") or []],
                kept_rows=int(meta.get("kept") or 0),
                service_prices=[
                    ServicePricesOut(service=service, **state)
                    for service, state in sorted((meta.get("service_states") or {}).items())
                ],
                estimated_bytes=None if building else share(s.row_count),
            )

        providers = []
        for provider in PRICED_PROVIDERS:
            own = [s for s in snapshots if s.provider == provider]
            active = next((s for s in own if s.status is SnapshotStatus.ACTIVE), None)
            running = next((s for s in own if s.status is SnapshotStatus.BUILDING), None)
            gcp_missing = provider == "gcp" and settings.gcp_pricing_api_key is None
            providers.append(
                ProviderLibraryOut(
                    provider=provider,
                    label=provider_label(provider),
                    source=SOURCES.get(provider, PAGES_SOURCE),
                    configured=not gcp_missing,
                    not_configured=(
                        "Google Cloud prices need a Cloud Billing API key in "
                        "GCP_PRICING_API_KEY. Until one is set they are not downloaded; a "
                        "snapshot file can still be imported."
                        if gcp_missing
                        else None
                    ),
                    regions_limit=regions_limit(settings, provider),
                    schedule=(
                        ScheduleOut(cron=cron, next_runs=next_runs(cron))
                        if not gcp_missing and (cron := settings.pricing_cron(provider))
                        else None
                    ),
                    active=detail(active) if active else None,
                    running=detail(running) if running else None,
                    snapshots=[detail(s) for s in own],
                    estimated_bytes=share(
                        sum(s.row_count for s in own if s.status is not SnapshotStatus.BUILDING)
                    ),
                )
            )
        return LibraryOut(
            providers=providers,
            schedule=ScheduleOut(
                cron=settings.pricing_refresh_cron,
                next_runs=next_runs(settings.pricing_refresh_cron),
            ),
            keep_snapshots=settings.pricing_keep_snapshots,
            disk=disk,
        )

    async def _snapshot(
        self, provider: PricedProvider, snapshot_id: uuid.UUID | None
    ) -> PriceSnapshot:
        query = select(PriceSnapshot).where(PriceSnapshot.provider == provider)
        if snapshot_id is None:
            query = query.where(PriceSnapshot.status == SnapshotStatus.ACTIVE)
        else:
            query = query.where(PriceSnapshot.id == snapshot_id)
        snapshot = (await self.ctx.db.execute(query)).scalars().first()
        if snapshot is None:
            raise NotFoundProblem(
                "No such snapshot."
                if snapshot_id
                else f"There are no active {provider_label(provider)} prices yet.",
                extra={"code": "snapshot_not_found"},
            )
        return snapshot

    async def _timeout(self, ms: int) -> None:
        # Like SET LOCAL: set_config(..., true) lasts until the end of this request's
        # transaction. The value goes in as a bound parameter, never into the SQL text.
        await self.ctx.db.execute(
            select(func.set_config("statement_timeout", f"{int(ms)}ms", True))
        )

    async def coverage(
        self, provider: PricedProvider, snapshot_id: uuid.UUID | None
    ) -> CoverageOut:
        """Return the rows of a snapshot (the active one by default) by service and region."""
        self._require_admin()
        snapshot = await self._snapshot(provider, snapshot_id)
        meta = snapshot.meta or {}
        counts: dict[str, dict[str, int]] | None = meta.get("region_rows")
        if not isinstance(counts, dict):
            counts = await self._count_regions(snapshot)
        services: list[CoverageCountOut] = []
        regions: dict[str, list[int]] = {}
        for service, by_region in sorted(counts.items()):
            services.append(
                CoverageCountOut(name=service, rows=sum(by_region.values()), count=len(by_region))
            )
            for region, n in by_region.items():
                entry = regions.setdefault(region, [0, 0])
                entry[0] += n
                entry[1] += 1
        settings = self.ctx.services.settings
        limit = regions_limit(settings, provider)
        disk = await self._disk()
        stored = (
            await self.ctx.db.execute(
                select(func.coalesce(func.sum(PriceSnapshot.row_count), 0)).where(
                    PriceSnapshot.status != SnapshotStatus.BUILDING
                )
            )
        ).scalar_one()
        return CoverageOut(
            provider=provider,
            snapshot_id=snapshot.id,
            row_count=snapshot.row_count,
            services=services,
            regions=[
                CoverageCountOut(name=name, rows=v[0], count=v[1])
                for name, v in sorted(regions.items())
            ],
            regions_limit=limit,
            missing_regions=sorted(set(limit or []) - set(regions)),
            estimated_bytes=(
                round(disk.total_bytes * snapshot.row_count / int(stored)) if stored else None
            ),
        )

    async def _count_regions(self, snapshot: PriceSnapshot) -> dict[str, dict[str, int]]:
        """Count an older snapshot's rows by service and region once, and keep the counts."""
        await self._timeout(COVERAGE_TIMEOUT_MS)
        try:
            rows = (
                await self.ctx.db.execute(
                    select(Price.service, Price.region, func.count())
                    .where(Price.snapshot_id == snapshot.id)
                    .group_by(Price.service, Price.region)
                )
            ).all()
        except DBAPIError as exc:
            raise _timed_out(exc, "Counting this snapshot's rows took too long.") from exc
        counts: dict[str, dict[str, int]] = {}
        for service, region, n in rows:
            counts.setdefault(str(service), {})[str(region)] = int(n)
        snapshot.meta = {**(snapshot.meta or {}), "region_rows": counts}
        await self.ctx.commit()
        return counts

    async def search(
        self,
        *,
        provider: PricedProvider,
        snapshot_id: uuid.UUID | None = None,
        service: str | None = None,
        region: str | None = None,
        sku: str | None = None,
        q: str | None = None,
        term: PriceTerm | None = None,
        limit: int = 50,
        cursor: str | None = None,
    ) -> PriceSearchOut:
        """Return a page of price rows matching every filter given, ordered by SKU.

        Raises:
            UnprocessableProblem: Only the provider was given, or the search ran too long.
        """
        self._require_admin()
        service, region, sku, q = (
            (v.strip() or None) if v else None for v in (service, region, sku, q)
        )
        if not (service or region or sku):
            raise UnprocessableProblem(
                "Choose a service or a region, or give a SKU, as well as the provider. "
                "A search across every price of a provider takes too long.",
                extra={"code": "search_too_broad"},
            )
        snapshot = await self._snapshot(provider, snapshot_id)
        query = select(Price).where(Price.snapshot_id == snapshot.id, Price.provider == provider)
        if service:
            query = query.where(Price.service == service)
        if region:
            query = query.where(Price.region == region)
        if sku:
            query = query.where(Price.sku == sku)
        if term:
            query = query.where(Price.term == term)
        if q:
            pattern = _like(q)
            document = cast(Price.attributes, Text)
            # Ignoring case by the rules of a language takes PostgreSQL more than twice as
            # long, over a quarter of a million rows for EC2 in one region.
            searched = collate(document, "C") if q.isascii() else document
            query = query.where(
                or_(
                    searched.ilike(pattern, escape="\\"),
                    Price.sku.ilike(pattern, escape="\\"),
                )
            )
        if cursor:
            after_sku, after_id = decode_cursor(cursor)
            query = query.where(tuple_(Price.sku, Price.id) > tuple_(after_sku, after_id))
        size = max(1, min(limit, MAX_LIMIT))
        query = query.order_by(Price.sku, Price.id).limit(size + 1)
        await self._timeout(SEARCH_TIMEOUT_MS)
        started = datetime.now(UTC)
        try:
            found = list((await self.ctx.db.execute(query)).scalars())
        except DBAPIError as exc:
            raise _timed_out(
                exc,
                "The search took longer than five seconds. Choose a service and a region, "
                "or search for a SKU.",
            ) from exc
        elapsed = round((datetime.now(UTC) - started).total_seconds() * 1000)
        page = found[:size]
        more = len(found) > size
        return PriceSearchOut(
            snapshot_id=snapshot.id,
            rows=[row_out(p) for p in page],
            next_cursor=encode_cursor(page[-1].sku, page[-1].id) if more and page else None,
            elapsed_ms=elapsed,
        )

    async def rows(
        self, provider: PricedProvider, sku: str, snapshot_id: uuid.UUID | None
    ) -> PriceRowsOut:
        """Return every row (tier) of one SKU in a snapshot, the active one by default.

        Any signed-in user may read these: a line item names the SKU it was priced with, and
        the row is the provider's public price.
        """
        self.ctx.require_user()
        snapshot = await self._snapshot(provider, snapshot_id)
        await self._timeout(SEARCH_TIMEOUT_MS)
        try:
            found = (
                await self.ctx.db.execute(
                    select(Price)
                    .where(Price.sku == sku, Price.snapshot_id == snapshot.id)
                    .order_by(Price.tier_start.asc().nulls_first(), Price.id)
                    .limit(MAX_LIMIT)
                )
            ).scalars()
        except DBAPIError as exc:
            raise _timed_out(exc, "Looking up the price row took too long.") from exc
        rows = [row_out(p) for p in found]
        if not rows:
            raise NotFoundProblem(
                "That SKU is not in this snapshot. A newer download may have replaced it.",
                extra={"code": "price_not_found"},
            )
        return PriceRowsOut(snapshot=SnapshotOut.of(snapshot), rows=rows)


def _timed_out(exc: DBAPIError, message: str) -> Exception:
    """Turn a statement time-out into a plain problem; re-raise anything else."""
    code = getattr(exc.orig, "sqlstate", None) or getattr(exc.orig, "pgcode", None)
    if code == "57014" or "statement timeout" in str(exc.orig).lower():
        return UnprocessableProblem(message, extra={"code": "search_timeout"})
    return exc
