"""The collaborators one application instance holds, built at startup."""

from __future__ import annotations

from concurrent.futures import Executor
from dataclasses import dataclass

import httpx
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from stackweight_server.alerts.outbound import Outbound
from stackweight_server.auth.crypto import SecretBox
from stackweight_server.auth.mfa import MfaChallenges
from stackweight_server.auth.oidc import OidcService
from stackweight_server.auth.passwords import PasswordService
from stackweight_server.auth.ratelimit import RateLimiter
from stackweight_server.auth.sessions import SessionStore
from stackweight_server.evaluation.evaluator import ScenarioEvaluator
from stackweight_server.evaluation.turns import Turns
from stackweight_server.jobs.broker import JobQueue
from stackweight_server.jobs.events import JobEvents
from stackweight_server.metrics import Metrics
from stackweight_server.services.mailer import Mailer
from stackweight_server.settings import Settings


@dataclass(slots=True)
class AppServices:
    """Shared, long-lived collaborators. Request handlers get them through dependencies."""

    settings: Settings
    engine: AsyncEngine
    sessionmaker: async_sessionmaker[AsyncSession]
    redis: Redis
    metrics: Metrics
    passwords: PasswordService
    sessions: SessionStore
    rate_limiter: RateLimiter
    secret_box: SecretBox
    mfa: MfaChallenges
    http: httpx.AsyncClient
    oidc: OidcService | None
    mailer: Mailer
    outbound: Outbound
    jobs: JobQueue
    events: JobEvents
    evaluator: ScenarioEvaluator
    eval_executor: Executor
    eval_turns: Turns
