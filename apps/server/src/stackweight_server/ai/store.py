"""The instance's AI settings: the saved row, or the environment's defaults until one is saved."""

from __future__ import annotations

import ipaddress
import uuid
from dataclasses import dataclass, replace
from datetime import datetime
from typing import Literal

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from stackweight_server.ai.providers import PROVIDERS, ProviderConfig, ProviderName
from stackweight_server.auth.crypto import SecretBox, SecretBoxError
from stackweight_server.db.models import AiSettingsRecord
from stackweight_server.settings import Settings

type SettingsSource = Literal["saved", "environment", "default"]


class AiSettingsError(ValueError):
    """A setting is not valid. The message is safe to show."""


@dataclass(frozen=True, slots=True)
class AiSettings:
    """The instance's AI settings, with the key in plain text only in memory.

    Attributes:
        enabled: Whether explanations may be requested at all (organisations opt in too).
        provider: ``none`` or a provider name.
        model: The model id.
        base_url: Ollama's address.
        api_key: The key, or ``None``.
        source: Where the settings come from: saved by an administrator, the environment's
            ``AI_*`` variables, or nothing at all.
        updated_at: When an administrator last saved them.
        updated_by: Who did.
    """

    enabled: bool
    provider: str
    model: str | None
    base_url: str | None
    api_key: str | None
    source: SettingsSource
    updated_at: datetime | None = None
    updated_by: uuid.UUID | None = None

    def __repr__(self) -> str:
        """Never show the key."""
        return f"AiSettings(provider={self.provider!r}, model={self.model!r})"

    @property
    def key_last4(self) -> str | None:
        """The key's last four characters, the only part ever shown."""
        return self.api_key[-4:] if self.api_key and len(self.api_key) >= 8 else None

    def missing(self) -> str | None:
        """Why the settings cannot be used, or ``None`` when they can."""
        if self.provider not in PROVIDERS:
            return "No AI provider is chosen."
        if not self.model:
            return "No model is chosen."
        if self.provider != "ollama" and not self.api_key:
            return "No API key is saved for this provider."
        return None

    def provider_config(self) -> ProviderConfig | None:
        """The call settings, or ``None`` while something is missing."""
        if self.missing() is not None or self.model is None:
            return None
        provider: ProviderName = self.provider  # type: ignore[assignment]
        return ProviderConfig(provider, self.model, self.api_key, self.base_url)

    @property
    def usable(self) -> bool:
        """Turned on and complete."""
        return self.enabled and self.missing() is None


def check_base_url(value: str | None) -> str | None:
    """Return a clean Ollama URL, or raise when it is not a plain http or https address.

    Raises:
        AiSettingsError: Another scheme, a login, a query or fragment, or no host.
    """
    if value is None or not value.strip():
        return None
    text = value.strip()
    if len(text) > 2048:
        raise AiSettingsError("The base URL is too long.")
    try:
        url = httpx.URL(text)
    except httpx.InvalidURL as exc:
        raise AiSettingsError("The base URL is not a valid URL.") from exc
    if url.scheme not in ("http", "https"):
        raise AiSettingsError("The base URL must start with http:// or https://.")
    if not url.host:
        raise AiSettingsError("The base URL needs a host, for example http://ollama:11434.")
    if url.userinfo or url.query or url.fragment:
        raise AiSettingsError("The base URL cannot hold a login, a query or a fragment.")
    _check_host(url.host)
    return str(url).rstrip("/")


def _check_host(host: str) -> None:
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return
    if address.is_link_local or address.is_multicast or address.is_unspecified:
        raise AiSettingsError(
            "The base URL points at a link-local, multicast or unspecified address."
        )


def from_environment(settings: Settings) -> AiSettings:
    """The settings the ``AI_*`` variables give, used until an administrator saves some."""
    provider = settings.ai_provider or "none"
    if provider == "none":
        return AiSettings(False, "none", None, None, None, "default")
    key = settings.ai_api_key.get_secret_value() if settings.ai_api_key else None
    base = str(settings.ai_base_url) if settings.ai_base_url else None
    return AiSettings(
        enabled=True,
        provider=provider,
        model=settings.ai_model,
        base_url=check_base_url(base) if provider == "ollama" else None,
        api_key=key or None,
        source="environment",
    )


class AiSettingsStore:
    """Reads and writes the one settings row.

    Args:
        db: The request's session.
        box: Seals and opens the API key.
        settings: The server settings, for the environment's defaults.
    """

    def __init__(self, db: AsyncSession, box: SecretBox, settings: Settings) -> None:
        """Keep the collaborators."""
        self.db = db
        self.box = box
        self.settings = settings

    async def _row(self, *, lock: bool = False) -> AiSettingsRecord | None:
        query = select(AiSettingsRecord).limit(1)
        if lock:
            query = query.with_for_update()
        return (await self.db.execute(query)).scalar_one_or_none()

    async def load(self) -> AiSettings:
        """The settings in force: the saved row, else the environment's defaults."""
        row = await self._row()
        if row is None:
            return from_environment(self.settings)
        key: str | None = None
        if row.api_key_enc:
            try:
                key = self.box.open(row.api_key_enc).decode("utf-8")
            except (SecretBoxError, UnicodeDecodeError):
                key = None
        return AiSettings(
            enabled=row.enabled,
            provider=row.provider,
            model=row.model,
            base_url=row.base_url,
            api_key=key,
            source="saved",
            updated_at=row.updated_at,
            updated_by=row.updated_by,
        )

    async def save(self, new: AiSettings, *, by: uuid.UUID) -> AiSettings:
        """Write ``new`` as the saved settings, sealing the key. Does not commit."""
        row = await self._row(lock=True)
        if row is None:
            row = AiSettingsRecord(singleton=True)
            self.db.add(row)
        row.enabled = new.enabled
        row.provider = new.provider
        row.model = new.model
        row.base_url = new.base_url
        row.api_key_enc = self.box.seal(new.api_key.encode("utf-8")) if new.api_key else None
        row.api_key_last4 = new.key_last4
        row.updated_by = by
        await self.db.flush()
        await self.db.refresh(row)
        return replace(new, source="saved", updated_at=row.updated_at, updated_by=by)
