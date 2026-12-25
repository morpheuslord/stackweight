"""Liveness, readiness and Prometheus metrics."""

from __future__ import annotations

import asyncio

from fastapi import APIRouter, Request, Response
from prometheus_client import CONTENT_TYPE_LATEST
from sqlalchemy import select, text
from sqlalchemy.exc import SQLAlchemyError

from stackweight_server.db.models import PriceSnapshot
from stackweight_server.db.models.enums import SnapshotStatus
from stackweight_server.evaluation.worker import EvaluationPool
from stackweight_server.metrics import client_allowed
from stackweight_server.problems import ForbiddenProblem, ServiceUnavailableProblem
from stackweight_server.state import AppServices

router = APIRouter(tags=["health"])

_CHECK_TIMEOUT_SECONDS = 2.0


def _services(request: Request) -> AppServices:
    services: AppServices = request.app.state.services
    return services


@router.get("/healthz", summary="Liveness")
async def healthz() -> dict[str, str]:
    """Return ``ok`` while the process is serving requests."""
    return {"status": "ok"}


async def _check_database(services: AppServices) -> bool:
    try:
        async with asyncio.timeout(_CHECK_TIMEOUT_SECONDS), services.engine.connect() as conn:
            await conn.execute(text("SELECT 1"))
    except Exception:  # pylint: disable=broad-exception-caught  # any failure: not ready
        return False
    return True


async def _check_redis(services: AppServices) -> bool:
    try:
        async with asyncio.timeout(_CHECK_TIMEOUT_SECONDS):
            await services.redis.ping()
    except Exception:  # pylint: disable=broad-exception-caught  # any failure: not ready
        return False
    return True


def _check_evaluation(services: AppServices) -> str:
    """Return ``ok``, or ``restarted`` after replacing a pool a dead process broke."""
    pool = services.eval_executor
    if isinstance(pool, EvaluationPool) and pool.broken:
        pool.recover(pool.current)
        return "restarted"
    return "ok"


@router.get(
    "/readyz",
    summary="Readiness",
    responses={503: {"description": "A dependency is not reachable"}},
)
async def readyz(request: Request) -> dict[str, str]:
    """Return ``ok`` when PostgreSQL and Redis answer, otherwise a 503 problem.

    ``evaluation`` reads ``restarted`` when the evaluation processes had stopped (a process
    was killed, usually for lack of memory) and new ones were started for the next request.
    """
    services = _services(request)
    database, redis = await asyncio.gather(_check_database(services), _check_redis(services))
    checks = {
        "database": "ok" if database else "fail",
        "redis": "ok" if redis else "fail",
        "evaluation": _check_evaluation(services),
    }
    if not (database and redis):
        raise ServiceUnavailableProblem(
            "A dependency the server needs is not reachable.", extra={"checks": checks}
        )
    return {"status": "ok", **checks}


async def _measure_prices(services: AppServices) -> None:
    """Set the age of each provider's price list; without a database the rest is still served."""
    try:
        async with services.sessionmaker() as db:
            rows = await db.execute(
                select(PriceSnapshot.provider, PriceSnapshot.activated_at).where(
                    PriceSnapshot.status == SnapshotStatus.ACTIVE
                )
            )
            found = {provider: at for provider, at in rows.all() if at is not None}
    except (SQLAlchemyError, OSError):
        return
    services.metrics.set_price_ages(found)


@router.get("/metrics", summary="Prometheus metrics", include_in_schema=False)
async def metrics(request: Request) -> Response:
    """Return metrics to clients inside ``METRICS_ALLOWED_CIDRS``; refuse everyone else."""
    services = _services(request)
    host = request.client.host if request.client else None
    if not client_allowed(host, services.settings.metrics_allowed_cidrs):
        raise ForbiddenProblem("Metrics are not available from this address.")
    await _measure_prices(services)
    return Response(services.metrics.render(), media_type=CONTENT_TYPE_LATEST)
