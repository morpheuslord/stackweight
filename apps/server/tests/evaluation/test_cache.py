"""The Redis cache of unsaved evaluation results."""

from collections.abc import AsyncIterator
from decimal import Decimal

import pytest
from redis.asyncio import Redis

from stackweight.estimate.coverage import compute_coverage, compute_totals
from stackweight.estimate.model import Estimate
from stackweight.load.sweep import Sweep, SweepPoint
from stackweight_server.evaluation.cache import CACHE_PREFIX, OutputCache
from stackweight_server.evaluation.evaluator import EvaluationOutput


def _output() -> EvaluationOutput:
    estimate = Estimate(
        line_items=[],
        resource_states={},
        resource_reasons={},
        totals=compute_totals([]),
        coverage=compute_coverage({}, {}),
        snapshot_ids={},
    )
    point = SweepPoint(scale=0.5, total_usd=Decimal("6.25"), util_peak={"a|cpu_ms_per_s": 0.4})
    return EvaluationOutput(estimate=estimate, sweep=Sweep(points=[point]), notes=["note"])


@pytest.fixture
async def redis(redis_url: str) -> AsyncIterator[Redis]:
    client = Redis.from_url(redis_url)
    yield client
    await client.aclose()


async def test_round_trip_with_expiry(redis: Redis) -> None:
    cache = OutputCache(redis, 60)
    assert await cache.get("d1") is None
    await cache.put("d1", _output())
    assert await cache.get("d1") == _output()
    ttl = await redis.ttl(CACHE_PREFIX + "d1")
    assert 0 < ttl <= 60


async def test_disabled_keeps_nothing(redis: Redis) -> None:
    cache = OutputCache(redis, 0)
    assert not cache.enabled
    await cache.put("d2", _output())
    assert await redis.exists(CACHE_PREFIX + "d2") == 0
    assert await cache.get("d2") is None


async def test_damaged_entry_is_a_miss(redis: Redis) -> None:
    await redis.set(CACHE_PREFIX + "d3", b"not zlib")
    assert await OutputCache(redis, 60).get("d3") is None


async def test_unreachable_redis_is_a_miss() -> None:
    client = Redis.from_url("redis://127.0.0.1:1/0", socket_connect_timeout=0.2)
    cache = OutputCache(client, 60)
    try:
        assert await cache.get("d4") is None
        await cache.put("d4", _output())  # logged, not raised
    finally:
        await client.aclose()
