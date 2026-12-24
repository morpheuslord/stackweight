"""AI explanations: instance settings for superadmins, and explanations for scan readers.

The provider only ever receives what :func:`~stackweight_server.ai.prompt.build_prompt`
builds from computed results. Logs and audit events hold metadata only: provider, model,
token counts and duration, never the prompt, the reply or the key.
"""

from __future__ import annotations

import asyncio
import uuid
from dataclasses import dataclass, replace
from typing import Literal

import structlog

from stackweight.access import access_map
from stackweight_server.ai.prompt import BuiltPrompt, Topic, build_prompt
from stackweight_server.ai.providers import (
    PROVIDER_LABELS,
    PROVIDERS,
    AiProviderError,
    Completion,
    ProviderConfig,
    ProviderName,
    complete,
    egress_host,
    list_models,
)
from stackweight_server.ai.store import AiSettings, AiSettingsError, AiSettingsStore, check_base_url
from stackweight_server.db.models import Organisation, Project, Scan
from stackweight_server.evaluation.scenario import ScenarioSpec
from stackweight_server.org_settings import OrgSettings
from stackweight_server.problems import (
    BadGatewayProblem,
    ConflictProblem,
    ForbiddenProblem,
    TooManyRequestsProblem,
    UnprocessableProblem,
)
from stackweight_server.rbac.permissions import Permission
from stackweight_server.services.context import ServiceContext
from stackweight_server.services.evaluation import EvaluationService
from stackweight_server.services.scans import ScanService

_log = structlog.get_logger(__name__)

#: Test prompts one administrator may send per sign-in rate limit window.
AI_TESTS_PER_WINDOW = 10
#: Model list lookups one administrator may make per sign-in rate limit window.
AI_MODEL_LISTS_PER_WINDOW = 30
_HOUR = 3600
TEST_SYSTEM = "You are a connection test. Answer in one short sentence."
TEST_PROMPT = "Reply with: Stackweight can reach this model."
_TEST_MAX_TOKENS = 40

type Unavailable = Literal["instance_off", "not_configured", "org_off", "agent_key"]

OFF_MESSAGE = "AI explanations are off. An administrator can turn them on in Admin settings."
ORG_OFF_MESSAGE = (
    "AI explanations are off for this organisation. An organisation admin can turn them on "
    "in the organisation's settings."
)


@dataclass(frozen=True, slots=True)
class AiChange:
    """What an administrator changes. ``None`` keeps a value.

    Attributes:
        enabled: Turn explanations on or off for the instance.
        provider: ``none`` or a provider name.
        model: The model id.
        base_url: Ollama's address; ignored for the other providers.
        api_key: A new key.
        clear_api_key: Forget the saved key.
    """

    enabled: bool | None = None
    provider: str | None = None
    model: str | None = None
    base_url: str | None = None
    api_key: str | None = None
    clear_api_key: bool = False


@dataclass(frozen=True, slots=True)
class TestOutcome:
    """The result of a test prompt."""

    ok: bool
    provider: str
    model: str | None
    reply: str | None
    duration_ms: int | None
    error: str | None


@dataclass(frozen=True, slots=True)
class Availability:
    """Whether the caller can ask for explanations on one scan, and why not."""

    available: bool
    reason: Unavailable | None
    message: str | None
    provider: str | None
    model: str | None
    host: str | None
    can_enable_org: bool


def _changed_fields(old: AiSettings, new: AiSettings) -> list[str]:
    names = ["enabled", "provider", "model", "base_url"]
    out = [n for n in names if getattr(old, n) != getattr(new, n)]
    if old.api_key != new.api_key:
        out.append("api_key")
    return out


class AiAdminService:
    """The instance's AI settings. Every method needs ``instance.settings.update``."""

    def __init__(self, ctx: ServiceContext) -> None:
        """Keep the context and the settings store."""
        self.ctx = ctx
        services = ctx.services
        self.store = AiSettingsStore(ctx.db, services.secret_box, services.settings)

    def _require(self) -> None:
        self.ctx.authorizer.require_instance(
            self.ctx.principal, Permission.INSTANCE_SETTINGS_UPDATE
        )

    async def get(self) -> AiSettings:
        """The settings in force."""
        self._require()
        return await self.store.load()

    async def update(self, change: AiChange) -> AiSettings:
        """Apply ``change`` and save; audit which fields changed, never their values.

        Raises:
            UnprocessableProblem: The provider is unknown or the base URL is not valid.
        """
        self._require()
        user_id = self.ctx.user_id
        old = await self.store.load()
        provider = change.provider if change.provider is not None else old.provider
        if provider != "none" and provider not in PROVIDERS:
            raise UnprocessableProblem("Choose OpenRouter, Anthropic, OpenAI, Ollama or none.")
        new = replace(old, provider=provider)
        if change.enabled is not None:
            new = replace(new, enabled=change.enabled)
        if change.model is not None:
            model = change.model.strip()
            new = replace(new, model=model or None)
        if provider != old.provider and change.model is None:
            new = replace(new, model=None)
        if change.base_url is not None:
            try:
                new = replace(new, base_url=check_base_url(change.base_url))
            except AiSettingsError as exc:
                raise UnprocessableProblem(str(exc), extra={"code": "invalid_base_url"}) from exc
        if provider != "ollama":
            new = replace(new, base_url=None)
        if change.clear_api_key or (provider != old.provider and change.api_key is None):
            new = replace(new, api_key=None)
        if change.api_key is not None and change.api_key.strip():
            new = replace(new, api_key=change.api_key.strip())
        if provider == "none":
            new = replace(new, enabled=False, model=None, api_key=None, base_url=None)
        changed = _changed_fields(old, new)
        if old.source == "saved" and not changed:
            return old
        saved = await self.store.save(new, by=user_id)
        await self.ctx.audit(
            "instance.ai.updated",
            "ai_settings",
            None,
            org_id=None,
            data={"changed": changed, "provider": saved.provider, "enabled": saved.enabled},
        )
        await self.ctx.commit()
        return saved

    async def _limit(self, name: str, limit: int, what: str) -> None:
        services = self.ctx.services
        key = f"{name}:{self.ctx.user_id}"
        window = services.settings.login_window_seconds
        if not await services.rate_limiter.hit(key, limit, window):
            raise TooManyRequestsProblem(
                f"Too many {what}. Wait and try again.",
                headers={"Retry-After": str(await services.rate_limiter.retry_after(key))},
            )

    async def models(
        self, provider: str, *, base_url: str | None, api_key: str | None
    ) -> list[str]:
        """List the provider's models, with ``api_key`` or the saved key for that provider.

        Raises:
            UnprocessableProblem: The provider is unknown or the base URL is not valid.
            BadGatewayProblem: The provider refused or could not be reached.
        """
        self._require()
        if provider not in PROVIDERS:
            raise UnprocessableProblem("Choose OpenRouter, Anthropic, OpenAI or Ollama.")
        await self._limit("ai-models", AI_MODEL_LISTS_PER_WINDOW, "model lookups")
        current = await self.store.load()
        key = api_key.strip() if api_key and api_key.strip() else None
        if key is None and current.provider == provider:
            key = current.api_key
        url: str | None = None
        if provider == "ollama":
            try:
                url = check_base_url(base_url) if base_url else current.base_url
            except AiSettingsError as exc:
                raise UnprocessableProblem(str(exc), extra={"code": "invalid_base_url"}) from exc
        elif provider != "openrouter" and key is None:
            raise UnprocessableProblem(
                "Enter the API key to list this provider's models.",
                extra={"code": "api_key_needed"},
            )
        name: ProviderName = provider
        config = ProviderConfig(name, "", key, url)
        try:
            return await list_models(self.ctx.services.http, config)
        except AiProviderError as exc:
            raise BadGatewayProblem(str(exc), extra={"code": "provider_error"}) from exc

    async def test(self) -> TestOutcome:
        """Send a short fixed prompt with the saved settings; audit the outcome."""
        self._require()
        await self._limit("ai-test", AI_TESTS_PER_WINDOW, "test prompts")
        current = await self.store.load()
        config = current.provider_config()
        outcome: TestOutcome
        if config is None:
            outcome = TestOutcome(
                False, current.provider, current.model, None, None, current.missing()
            )
        else:
            settings = self.ctx.services.settings
            try:
                done = await complete(
                    self.ctx.services.http,
                    config,
                    system=TEST_SYSTEM,
                    prompt=TEST_PROMPT,
                    max_tokens=_TEST_MAX_TOKENS,
                    timeout=float(settings.ai_timeout_seconds),
                )
                outcome = TestOutcome(
                    True, config.provider, done.model, done.text[:300], done.duration_ms, None
                )
            except AiProviderError as exc:
                outcome = TestOutcome(False, config.provider, config.model, None, None, str(exc))
        await self.ctx.audit(
            "instance.ai.tested",
            "ai_settings",
            None,
            org_id=None,
            data={"provider": outcome.provider, "model": outcome.model, "ok": outcome.ok},
        )
        await self.ctx.commit()
        return outcome


@dataclass(frozen=True, slots=True)
class Explanation:
    """An explanation and its metadata."""

    text: str
    provider: str
    model: str
    input_tokens: int | None
    output_tokens: int | None
    duration_ms: int
    truncated: bool


@dataclass(frozen=True, slots=True)
class ExplainRequest:
    """What to explain."""

    topic: Topic
    scenario: ScenarioSpec
    address: str | None = None
    question: str | None = None


class AiExplainService:
    """Explanations of one scan's computed results, for people who can read the scan."""

    def __init__(self, ctx: ServiceContext) -> None:
        """Keep the context and the collaborators."""
        self.ctx = ctx
        services = ctx.services
        self.store = AiSettingsStore(ctx.db, services.secret_box, services.settings)
        self.scans = ScanService(ctx)

    async def _org(self, scan: Scan) -> Organisation | None:
        project = await self.ctx.db.get(Project, scan.project_id)
        return await self.ctx.db.get(Organisation, project.org_id) if project else None

    async def _availability(self, scan: Scan) -> tuple[Availability, AiSettings]:
        current = await self.store.load()
        org = await self._org(scan)
        can_enable = False
        if org is not None and self.ctx.principal.user_id is not None:
            perms = await self.ctx.authorizer.org_permissions(self.ctx.principal, org.id)
            can_enable = Permission.ORG_SETTINGS_UPDATE in perms
        reason: Unavailable | None = None
        message: str | None = None
        if self.ctx.principal.user_id is None:
            reason, message = "agent_key", "Agent keys cannot ask for explanations."
        elif not current.enabled or current.provider == "none":
            reason, message = "instance_off", OFF_MESSAGE
        elif current.missing() is not None:
            reason, message = "not_configured", OFF_MESSAGE
        elif org is None or not OrgSettings.of(org.settings).ai_explanations:
            reason, message = "org_off", ORG_OFF_MESSAGE
        on = current.enabled and current.provider in PROVIDERS
        return (
            Availability(
                available=reason is None,
                reason=reason,
                message=message,
                provider=current.provider if on else None,
                model=current.model if on else None,
                host=egress_host(current.provider, current.base_url) if on else None,
                can_enable_org=can_enable,
            ),
            current,
        )

    async def status(self, scan_id: uuid.UUID) -> Availability:
        """Whether explanations can be asked for on this scan."""
        scan = await self.scans.require_scan(scan_id, Permission.SCAN_READ)
        availability, _ = await self._availability(scan)
        return availability

    async def _build(
        self, scan_id: uuid.UUID, request: ExplainRequest
    ) -> tuple[BuiltPrompt, ProviderConfig]:
        scan = await self.scans.require_scan(scan_id, Permission.SCAN_READ)
        availability, current = await self._availability(scan)
        config = current.provider_config()
        if not availability.available or config is None:
            if availability.reason == "agent_key":
                raise ForbiddenProblem(
                    availability.message, extra={"code": "agent_key_not_allowed"}
                )
            raise ConflictProblem(
                availability.message or OFF_MESSAGE,
                extra={"code": f"ai_{availability.reason or 'not_configured'}"},
            )
        if request.topic == "question" and not (request.question or "").strip():
            raise UnprocessableProblem("Type a question about this scan.")
        evaluation = EvaluationService(self.ctx)
        result, _ = await evaluation.evaluate_inline(scan_id, request.scenario)
        output = result.output
        _, stack = await evaluation.runner.stack_of(scan)
        graph = await evaluation.drawn(scan, request.scenario.definition_set_version_id)
        known = {*graph.resources, *(r.address for r in stack.resources)} | {
            r.address for r in request.scenario.added_resources
        }
        if request.address and request.address not in known:
            raise ConflictProblem(f"The scan has no resource {request.address}.")
        notes = await evaluation.unpriced_notes(output.estimate)
        built = build_prompt(
            topic=request.topic,
            stack=stack,
            estimate=output.estimate,
            load=output.load,
            unpriced=notes,
            inputs=request.scenario.load_inputs,
            overrides=request.scenario.overrides,
            toggles=request.scenario.toggles,
            added=request.scenario.added_resources,
            rules=await asyncio.to_thread(lambda: access_map(graph)[0]),
            checks=output.access,
            address=request.address,
            question=request.question,
        )
        return built, config

    async def preview(
        self, scan_id: uuid.UUID, request: ExplainRequest
    ) -> tuple[BuiltPrompt, ProviderConfig]:
        """Exactly what an explanation would send, without sending it."""
        return await self._build(scan_id, request)

    async def explain(self, scan_id: uuid.UUID, request: ExplainRequest) -> Explanation:
        """Send the built prompt to the provider and return its answer.

        Raises:
            TooManyRequestsProblem: The caller used up ``AI_REQUESTS_PER_HOUR``.
            BadGatewayProblem: The provider refused, failed or timed out.
        """
        built, config = await self._build(scan_id, request)
        services = self.ctx.services
        settings = services.settings
        key = f"ai-explain:{self.ctx.user_id}"
        if not await services.rate_limiter.hit(key, settings.ai_requests_per_hour, _HOUR):
            raise TooManyRequestsProblem(
                "You have asked for many explanations in the last hour. Wait and try again.",
                headers={"Retry-After": str(await services.rate_limiter.retry_after(key))},
            )
        try:
            done: Completion = await complete(
                services.http,
                config,
                system=built.system,
                prompt=built.prompt,
                max_tokens=settings.ai_max_output_tokens,
                timeout=float(settings.ai_timeout_seconds),
            )
        except AiProviderError as exc:
            _log.warning(
                "ai.explain.failed",
                provider=config.provider,
                model=config.model,
                topic=request.topic,
                prompt_chars=len(built.prompt),
            )
            raise BadGatewayProblem(str(exc), extra={"code": "provider_error"}) from exc
        _log.info(
            "ai.explain",
            provider=config.provider,
            model=done.model,
            topic=request.topic,
            prompt_chars=len(built.prompt),
            usage_in=done.input_tokens,
            usage_out=done.output_tokens,
            duration_ms=done.duration_ms,
        )
        return Explanation(
            text=done.text,
            provider=config.provider,
            model=done.model,
            input_tokens=done.input_tokens,
            output_tokens=done.output_tokens,
            duration_ms=done.duration_ms,
            truncated=built.truncated,
        )


def provider_label(provider: str | None) -> str | None:
    """The provider's display name."""
    return PROVIDER_LABELS.get(provider, provider) if provider else None
