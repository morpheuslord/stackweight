"""AI explanations: instance settings for superadmins and explanations of a scan's results."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter
from pydantic import BaseModel, Field, SecretStr

from stackweight_server.ai.prompt import Topic
from stackweight_server.ai.providers import PROVIDER_LABELS, egress_host
from stackweight_server.ai.store import AiSettings, SettingsSource
from stackweight_server.api.v1.deps import Context
from stackweight_server.api.v1.schemas import StrictModel
from stackweight_server.evaluation.scenario import ScenarioSpec
from stackweight_server.services.ai import (
    AiAdminService,
    AiChange,
    AiExplainService,
    ExplainRequest,
    Unavailable,
)
from stackweight_server.settings import AiProviderName

router = APIRouter(tags=["ai"])

type ModelProvider = Literal["openrouter", "anthropic", "openai", "ollama"]


class AiSettingsOut(BaseModel):
    """The instance's AI settings. The API key is never returned, only its last four."""

    enabled: bool
    """Whether explanations can be asked for. Each organisation must turn them on too."""
    provider: AiProviderName
    provider_label: str
    model: str | None
    base_url: str | None
    """Ollama's address; empty for the hosted providers, which use their official hosts."""
    api_key_set: bool
    api_key_last4: str | None
    source: SettingsSource
    """``saved`` in Admin settings, ``environment`` (the ``AI_*`` variables) or ``default``."""
    egress_host: str | None
    """The host the API server must reach."""
    missing: str | None
    """What is still needed before explanations work, or ``None``."""
    updated_at: datetime | None

    @classmethod
    def of(cls, s: AiSettings) -> AiSettingsOut:
        """Build from the settings in force."""
        return cls(
            enabled=s.enabled,
            provider=s.provider,  # type: ignore[arg-type]
            provider_label=PROVIDER_LABELS.get(s.provider, s.provider),
            model=s.model,
            base_url=s.base_url,
            api_key_set=s.api_key is not None,
            api_key_last4=s.key_last4,
            source=s.source,
            egress_host=egress_host(s.provider, s.base_url),
            missing=s.missing() if s.provider != "none" else None,
            updated_at=s.updated_at,
        )


class AiSettingsIn(StrictModel):
    """Changes to the AI settings. Fields left out keep their value."""

    enabled: bool | None = None
    provider: AiProviderName | None = None
    model: Annotated[str, Field(max_length=200)] | None = None
    base_url: Annotated[str, Field(max_length=2048)] | None = None
    """Ollama's address, http:// or https://, for example http://ollama:11434."""
    api_key: Annotated[SecretStr, Field(max_length=1000)] | None = None
    """A new key. Leave it out to keep the saved one."""
    clear_api_key: bool = False


class AiModelsIn(StrictModel):
    """Which provider to list models for. The saved key is used when none is given."""

    provider: ModelProvider
    base_url: Annotated[str, Field(max_length=2048)] | None = None
    api_key: Annotated[SecretStr, Field(max_length=1000)] | None = None


class AiModelsOut(BaseModel):
    """The model ids the provider offers."""

    models: list[str]


class AiTestOut(BaseModel):
    """The outcome of a test prompt."""

    ok: bool
    provider: str
    model: str | None
    reply: str | None
    duration_ms: int | None
    error: str | None
    """Why it failed. Safe to show; never holds the key or the provider's raw answer."""


class AiStatusOut(BaseModel):
    """Whether the caller can ask for explanations on a scan."""

    available: bool
    reason: Unavailable | None
    message: str | None
    provider: str | None
    provider_label: str | None
    model: str | None
    egress_host: str | None
    can_enable_org: bool
    """Whether the caller may turn explanations on for the scan's organisation."""


class ExplainIn(StrictModel):
    """What to explain, under the scenario as the workspace holds it."""

    topic: Topic
    scenario: ScenarioSpec = Field(default_factory=ScenarioSpec)
    address: Annotated[str, Field(min_length=1, max_length=1024)] | None = None
    """The resource in focus, for ``resource`` (and to put first for other topics)."""
    question: Annotated[str, Field(max_length=500)] | None = None
    """The question, for ``question``."""

    def request(self) -> ExplainRequest:
        """As the service takes it."""
        return ExplainRequest(self.topic, self.scenario, self.address, self.question)


class ExplainPreviewOut(BaseModel):
    """Exactly what would be sent to the provider."""

    provider: str
    provider_label: str
    model: str
    egress_host: str | None
    system: str
    prompt: str
    chars: int
    truncated: bool


class ExplainOut(BaseModel):
    """The provider's explanation and its metadata."""

    text: str
    provider: str
    provider_label: str
    model: str
    input_tokens: int | None
    output_tokens: int | None
    duration_ms: int
    truncated: bool
    """Whether rows were left out of the context to keep it short."""


_ADMIN: dict[int | str, dict[str, Any]] = {403: {"description": "Needs instance administration"}}


@router.get(
    "/admin/ai", summary="Read the AI explanation settings", tags=["admin"], responses=_ADMIN
)
async def get_ai_settings(ctx: Context) -> AiSettingsOut:
    """Return the provider, model and base URL, and only the key's last four characters.

    Needs ``instance.settings.update``.
    """
    return AiSettingsOut.of(await AiAdminService(ctx).get())


@router.put(
    "/admin/ai",
    summary="Change the AI explanation settings",
    tags=["admin"],
    responses={**_ADMIN, 422: {"description": "Unknown provider or invalid base URL"}},
)
async def put_ai_settings(body: AiSettingsIn, ctx: Context) -> AiSettingsOut:
    """Save the settings. The key is sealed with ``SECRET_KEY_ENCRYPTION``.

    The audit log names the fields that changed, never the key. Changing the provider drops
    the model and key unless new ones are given. Needs ``instance.settings.update``.
    """
    change = AiChange(
        enabled=body.enabled,
        provider=body.provider,
        model=body.model,
        base_url=body.base_url,
        api_key=body.api_key.get_secret_value() if body.api_key else None,
        clear_api_key=body.clear_api_key,
    )
    return AiSettingsOut.of(await AiAdminService(ctx).update(change))


@router.post(
    "/admin/ai/models",
    summary="List a provider's models",
    tags=["admin"],
    responses={
        **_ADMIN,
        422: {"description": "Unknown provider, no key, or invalid base URL"},
        429: {"description": "Too many lookups"},
        502: {"description": "The provider refused or could not be reached"},
    },
)
async def ai_models(body: AiModelsIn, ctx: Context) -> AiModelsOut:
    """Ask the provider which models the key can use. Nothing is saved.

    Needs ``instance.settings.update``.
    """
    key = body.api_key.get_secret_value() if body.api_key else None
    models = await AiAdminService(ctx).models(body.provider, base_url=body.base_url, api_key=key)
    return AiModelsOut(models=models)


@router.post(
    "/admin/ai/test",
    summary="Send a test prompt",
    tags=["admin"],
    responses={**_ADMIN, 429: {"description": "Too many test prompts"}},
)
async def ai_test(ctx: Context) -> AiTestOut:
    """Send a short fixed prompt with the saved settings and report what happened.

    A provider failure is not an HTTP error: ``ok`` is false and ``error`` says why. No scan
    data is sent. Needs ``instance.settings.update``.
    """
    o = await AiAdminService(ctx).test()
    return AiTestOut(
        ok=o.ok,
        provider=o.provider,
        model=o.model,
        reply=o.reply,
        duration_ms=o.duration_ms,
        error=o.error,
    )


@router.get("/scans/{scan_id}/ai-status", summary="Can I ask for AI explanations here?")
async def ai_status(scan_id: uuid.UUID, ctx: Context) -> AiStatusOut:
    """Whether the instance and the scan's organisation have explanations turned on."""
    a = await AiExplainService(ctx).status(scan_id)
    return AiStatusOut(
        available=a.available,
        reason=a.reason,
        message=a.message,
        provider=a.provider,
        provider_label=PROVIDER_LABELS.get(a.provider) if a.provider else None,
        model=a.model,
        egress_host=a.host,
        can_enable_org=a.can_enable_org,
    )


_EXPLAIN_ERRORS: dict[int | str, dict[str, Any]] = {
    403: {"description": "Agent keys cannot ask"},
    409: {"description": "Explanations are off, or the address is not in the scan"},
}


@router.post(
    "/scans/{scan_id}/explain/preview",
    summary="Show what an explanation would send",
    responses=_EXPLAIN_ERRORS,
)
async def explain_preview(scan_id: uuid.UUID, body: ExplainIn, ctx: Context) -> ExplainPreviewOut:
    """Build the exact text an explanation sends, without sending it.

    It holds the scan's resources (address, type, provider, region, size class), the links
    between them and the computed estimate, load and bottlenecks; never file contents, other
    attribute values, secrets or people's details.
    """
    built, config = await AiExplainService(ctx).preview(scan_id, body.request())
    return ExplainPreviewOut(
        provider=config.provider,
        provider_label=PROVIDER_LABELS[config.provider],
        model=config.model,
        egress_host=egress_host(config.provider, config.base_url),
        system=built.system,
        prompt=built.prompt,
        chars=len(built.system) + len(built.prompt),
        truncated=built.truncated,
    )


@router.post(
    "/scans/{scan_id}/explain",
    summary="Explain a scan's results in plain language",
    responses={
        **_EXPLAIN_ERRORS,
        429: {"description": "Too many explanations this hour"},
        502: {"description": "The provider refused, failed or timed out"},
    },
)
async def explain(scan_id: uuid.UUID, body: ExplainIn, ctx: Context) -> ExplainOut:
    """Ask the instance's AI provider to explain the computed results.

    The explanation only describes figures Stackweight already computed; it never changes the
    estimate. The request is what ``/explain/preview`` shows. Limited to ``AI_REQUESTS_PER_HOUR``
    per person.
    """
    e = await AiExplainService(ctx).explain(scan_id, body.request())
    return ExplainOut(
        text=e.text,
        provider=e.provider,
        provider_label=PROVIDER_LABELS.get(e.provider, e.provider),
        model=e.model,
        input_tokens=e.input_tokens,
        output_tokens=e.output_tokens,
        duration_ms=e.duration_ms,
        truncated=e.truncated,
    )
