"""Server configuration, read once from environment variables and secret files.

Every field maps to an upper-case environment variable of the same name (``database_url`` is
``DATABASE_URL``). Secrets and connection URLs can also be read from a file named by
``<NAME>_FILE``, which is how Docker and Kubernetes secrets are usually mounted.
"""

from __future__ import annotations

import ipaddress
import os
from pathlib import Path
from typing import Any, ClassVar, Final, Literal

from apscheduler.triggers.cron import CronTrigger
from cryptography.fernet import Fernet
from pydantic import (
    Field,
    HttpUrl,
    PostgresDsn,
    RedisDsn,
    SecretStr,
    field_validator,
    model_validator,
)
from pydantic.fields import FieldInfo
from pydantic_settings import BaseSettings, PydanticBaseSettingsSource, SettingsConfigDict

from stackweight.providers import PRICED_PROVIDERS
from stackweight_server.errors import ConfigurationError

SCHEDULE_OFF: Final = "off"
"""The ``PRICING_SCHEDULES`` value of a provider whose prices are pulled only by hand."""

#: Fields that may also be read from ``<NAME>_FILE``.
FILE_VARIANT_FIELDS: frozenset[str] = frozenset(
    {
        "database_url",
        "redis_url",
        "secret_key_encryption",
        "gcp_pricing_api_key",
        "oidc_client_secret",
        "smtp_password",
        "resend_api_key",
        "ai_api_key",
    }
)


class FileVariantSettingsSource(PydanticBaseSettingsSource):
    """Reads ``<NAME>_FILE`` environment variables and loads the named files.

    Setting both ``NAME`` and ``NAME_FILE`` is refused, so a stale value never wins silently.
    Trailing newlines in the file are stripped.
    """

    def __init__(self, settings_cls: type[BaseSettings], environ: dict[str, str]) -> None:
        """Create the source over a snapshot of the process environment."""
        super().__init__(settings_cls)
        self._environ = environ

    def get_field_value(  # pylint: disable=unused-argument  # pydantic-settings source hook
        self,
        field: FieldInfo,  # noqa: ARG002
        field_name: str,
    ) -> tuple[Any, str, bool]:
        """Return the file contents for one field, or ``None`` when no file is named."""
        env_name = field_name.upper()
        file_var = f"{env_name}_FILE"
        path = self._environ.get(file_var)
        if not path:
            return None, field_name, False
        if self._environ.get(env_name):
            raise ConfigurationError(f"set {env_name} or {file_var}, not both")
        try:
            value = Path(path).read_text(encoding="utf-8").rstrip("\r\n")
        except OSError as exc:
            raise ConfigurationError(f"{file_var} names a file that cannot be read") from exc
        return value, field_name, False

    def __call__(self) -> dict[str, Any]:
        """Collect values for every field that supports a file variant."""
        data: dict[str, Any] = {}
        for name in FILE_VARIANT_FIELDS:
            field = self.settings_cls.model_fields[name]
            value, key, _ = self.get_field_value(field, name)
            if value is not None:
                data[key] = value
        return data


#: Outgoing mail services. ``none`` sends nothing.
MailProvider = Literal["none", "smtp", "gmail", "resend"]
#: How an SMTP connection is protected: STARTTLS upgrade, TLS from the start, or nothing.
SmtpSecurity = Literal["starttls", "tls", "none"]

#: A bare address (``sw@example.com``) or a named one (``Stackweight <sw@example.com>``).
_MAIL_FROM = r"^(?:[^<>@\r\n]*<[^<>@\s]+@[^<>@\s]+>|[^<>@\s]+@[^<>@\s]+)$"

#: Services that can write AI explanations. ``none`` turns them off.
AiProviderName = Literal["none", "openrouter", "anthropic", "openai", "ollama"]

GMAIL_SMTP_HOST = "smtp.gmail.com"
GMAIL_SMTP_PORT = 587


class Settings(BaseSettings):
    """All server configuration.

    Every field is documented in ``docs/reference/server-configuration.md`` with its
    environment variable and default; a test fails when a field is missing there.
    """

    model_config: ClassVar[SettingsConfigDict] = SettingsConfigDict(
        extra="ignore",
        case_sensitive=False,
        env_prefix="",
        validate_default=True,
        # An empty variable counts as unset, so compose files can pass ${NAME:-} through.
        env_ignore_empty=True,
        # An error about one setting must not print the others, which hold passwords.
        hide_input_in_errors=True,
    )

    # Connections and keys.
    database_url: PostgresDsn = Field(repr=False)
    redis_url: RedisDsn = Field(repr=False)
    secret_key_encryption: SecretStr
    public_base_url: HttpUrl

    # Sessions and authentication.
    session_idle_hours: int = Field(default=12, ge=1, le=24 * 30)
    session_absolute_days: int = Field(default=7, ge=1, le=90)
    login_attempts_per_window: int = Field(default=10, ge=1)
    login_window_seconds: int = Field(default=900, ge=60)
    mfa_token_minutes: int = Field(default=5, ge=1, le=30)
    session_remember_days: int = Field(default=30, ge=1, le=90)

    # Ingestion limits.
    max_request_body_bytes: int = Field(default=10_485_760, ge=1024)
    max_upload_bytes: int = Field(default=209_715_200, ge=1)
    max_agent_payload_bytes: int = Field(default=67_108_864, ge=1)
    max_agent_payload_decompressed_bytes: int = Field(default=536_870_912, ge=1)
    parse_timeout_seconds: int = Field(default=300, ge=1)
    upload_dir: Path = Path("/data/uploads")
    eval_workers: int = Field(default=0, ge=0)
    eval_processes: bool = True
    max_benchmark_import_bytes: int = Field(default=8_388_608, ge=1, le=16_777_216)
    max_definitions_bytes: int = Field(default=1_048_576, ge=1024)
    events_retention_hours: int = Field(default=24, ge=1, le=24 * 30)
    evaluation_cache_minutes: int = Field(default=60, ge=0, le=24 * 60 * 7)

    # Pricing.
    gcp_pricing_api_key: SecretStr | None = None
    pricing_refresh_cron: str = "0 2 * * *"
    pricing_schedules: dict[str, str] = {}
    pricing_regions: list[str] | None = None
    pricing_keep_snapshots: int = Field(default=3, ge=1)
    max_price_import_bytes: int = Field(default=4_294_967_296, ge=1)

    # OpenID Connect single sign-on.
    oidc_issuer: HttpUrl | None = None
    oidc_client_id: str | None = None
    oidc_client_secret: SecretStr | None = None
    oidc_scopes: list[str] = Field(default_factory=lambda: ["openid", "email", "profile"])
    oidc_provider_name: str = Field(default="oidc", min_length=1, max_length=64)

    # Outgoing mail.
    mail_provider: MailProvider | None = None
    mail_from: str | None = Field(default=None, max_length=320, pattern=_MAIL_FROM)
    smtp_host: str | None = None
    smtp_port: int | None = Field(default=None, ge=1, le=65535)
    smtp_username: str | None = None
    smtp_password: SecretStr | None = None
    smtp_security: SmtpSecurity | None = None
    smtp_from: str | None = Field(default=None, max_length=320, pattern=_MAIL_FROM)
    smtp_starttls: bool = True
    resend_api_key: SecretStr | None = None

    # Alerts.
    alerts_poll_seconds: int = Field(default=10, ge=0, le=3600)

    # AI explanations (optional; administrators change them in Admin settings).
    ai_provider: AiProviderName | None = None
    ai_model: str | None = Field(default=None, min_length=1, max_length=200)
    ai_api_key: SecretStr | None = None
    ai_base_url: HttpUrl | None = None
    ai_timeout_seconds: int = Field(default=45, ge=5, le=300)
    ai_max_output_tokens: int = Field(default=900, ge=64, le=8000)
    ai_requests_per_hour: int = Field(default=30, ge=1, le=10_000)

    # Instance behaviour.
    self_service_orgs: bool = False
    agent_submissions_per_hour: int = Field(default=30, ge=1)
    changes_per_hour: int = Field(default=120, ge=1)
    migrate_on_start: bool = True
    metrics_allowed_cidrs: list[str] = Field(default_factory=lambda: ["127.0.0.1/32"])
    log_level: str = "INFO"

    @classmethod
    def settings_customise_sources(  # pylint: disable=unused-argument  # pydantic hook
        cls,
        settings_cls: type[BaseSettings],
        init_settings: PydanticBaseSettingsSource,
        env_settings: PydanticBaseSettingsSource,
        dotenv_settings: PydanticBaseSettingsSource,  # noqa: ARG003
        file_secret_settings: PydanticBaseSettingsSource,  # noqa: ARG003
    ) -> tuple[PydanticBaseSettingsSource, ...]:
        """Use constructor arguments, then ``*_FILE`` files, then plain environment variables."""
        return (
            init_settings,
            FileVariantSettingsSource(settings_cls, dict(os.environ)),
            env_settings,
        )

    @field_validator("secret_key_encryption")
    @classmethod
    def _check_fernet_keys(cls, value: SecretStr) -> SecretStr:
        keys = [k.strip() for k in value.get_secret_value().split(",") if k.strip()]
        if not keys:
            raise ValueError("SECRET_KEY_ENCRYPTION must hold at least one Fernet key")
        for key in keys:
            try:
                Fernet(key.encode("ascii"))
            except (ValueError, UnicodeEncodeError) as exc:
                raise ValueError(
                    "SECRET_KEY_ENCRYPTION must be Fernet keys (32 url-safe base64 bytes), "
                    "separated by commas"
                ) from exc
        return value

    @field_validator("pricing_schedules")
    @classmethod
    def _check_schedules(cls, value: dict[str, str]) -> dict[str, str]:
        for provider, cron in value.items():
            if provider not in PRICED_PROVIDERS:
                raise ValueError(
                    f"PRICING_SCHEDULES names {provider[:20]!r}; the providers are "
                    + ", ".join(PRICED_PROVIDERS)
                )
            if cron != SCHEDULE_OFF:
                CronTrigger.from_crontab(cron, timezone="UTC")
        return value

    @field_validator("metrics_allowed_cidrs")
    @classmethod
    def _check_cidrs(cls, value: list[str]) -> list[str]:
        for cidr in value:
            ipaddress.ip_network(cidr, strict=False)
        return value

    @field_validator("log_level")
    @classmethod
    def _check_log_level(cls, value: str) -> str:
        upper = value.upper()
        if upper not in {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}:
            raise ValueError("LOG_LEVEL must be DEBUG, INFO, WARNING, ERROR or CRITICAL")
        return upper

    @model_validator(mode="after")
    def _check_oidc(self) -> Settings:
        oidc = (self.oidc_issuer, self.oidc_client_id, self.oidc_client_secret)
        if any(v is not None for v in oidc) and not all(v is not None for v in oidc):
            raise ValueError(
                "OIDC_ISSUER, OIDC_CLIENT_ID and OIDC_CLIENT_SECRET must be set together"
            )
        if self.oidc_issuer is not None and "openid" not in self.oidc_scopes:
            raise ValueError("OIDC_SCOPES must include openid")
        return self

    @model_validator(mode="after")
    def _check_mail(self) -> Settings:
        provider = self.mail_provider_effective
        if provider == "smtp":
            if not self.smtp_host:
                raise ValueError("MAIL_PROVIDER=smtp needs SMTP_HOST")
            if self.mail_sender is None:
                raise ValueError("MAIL_PROVIDER=smtp needs MAIL_FROM (or SMTP_FROM)")
            if (self.smtp_username is None) != (self.smtp_password is None):
                raise ValueError("set SMTP_USERNAME and SMTP_PASSWORD together, or neither")
        elif provider == "gmail":
            username = self.smtp_username or ""
            if not username or self.smtp_password is None:
                raise ValueError(
                    "MAIL_PROVIDER=gmail needs SMTP_USERNAME (the Gmail or Workspace address) "
                    "and SMTP_PASSWORD (a 16-character app password)"
                )
            if "@" not in username:
                raise ValueError("MAIL_PROVIDER=gmail needs SMTP_USERNAME to be an email address")
        elif provider == "resend":
            if self.resend_api_key is None or not self.resend_api_key.get_secret_value():
                raise ValueError("MAIL_PROVIDER=resend needs RESEND_API_KEY")
            if self.mail_sender is None:
                raise ValueError(
                    "MAIL_PROVIDER=resend needs MAIL_FROM, on a domain verified in Resend"
                )
        return self

    @field_validator("ai_base_url")
    @classmethod
    def _check_ai_base_url(cls, value: HttpUrl | None) -> HttpUrl | None:
        if value is not None and (value.username or value.password or value.query):
            raise ValueError("AI_BASE_URL must be a plain http or https URL, without a login")
        return value

    def pricing_cron(self, provider: str) -> str | None:
        """Return when ``provider``'s prices are pulled, or ``None`` when only by hand."""
        cron = self.pricing_schedules.get(provider, self.pricing_refresh_cron)
        return None if cron == SCHEDULE_OFF else cron

    @property
    def mail_provider_effective(self) -> MailProvider:
        """The mail service in use.

        ``MAIL_PROVIDER`` when it is set. Otherwise ``smtp`` when ``SMTP_HOST`` and a sender
        are set, as in releases before ``MAIL_PROVIDER`` existed, and ``none`` when not.
        """
        if self.mail_provider is not None:
            return self.mail_provider
        return "smtp" if self.smtp_host and (self.mail_from or self.smtp_from) else "none"

    @property
    def mail_sender(self) -> str | None:
        """The From address: ``MAIL_FROM``, then ``SMTP_FROM``, then the Gmail account."""
        sender = self.mail_from or self.smtp_from
        if sender is None and self.mail_provider_effective == "gmail":
            return self.smtp_username
        return sender

    @property
    def smtp_host_effective(self) -> str | None:
        """The SMTP host, ``smtp.gmail.com`` for Gmail unless ``SMTP_HOST`` overrides it."""
        if self.mail_provider_effective == "gmail":
            return self.smtp_host or GMAIL_SMTP_HOST
        return self.smtp_host

    @property
    def smtp_port_effective(self) -> int:
        """The SMTP port: ``SMTP_PORT``, else 465 for TLS and 587 otherwise."""
        if self.smtp_port is not None:
            return self.smtp_port
        if self.mail_provider_effective == "gmail":
            return GMAIL_SMTP_PORT
        return 465 if self.smtp_security_effective == "tls" else 587

    @property
    def smtp_security_effective(self) -> SmtpSecurity:
        """``SMTP_SECURITY``, else STARTTLS for Gmail and the older ``SMTP_STARTTLS`` flag."""
        if self.smtp_security is not None:
            return self.smtp_security
        if self.mail_provider_effective == "gmail":
            return "starttls"
        return "starttls" if self.smtp_starttls else "none"

    @property
    def oidc_enabled(self) -> bool:
        """Whether single sign-on is configured."""
        return self.oidc_issuer is not None

    @property
    def mail_enabled(self) -> bool:
        """Whether outgoing mail is configured, whatever the provider."""
        return self.mail_provider_effective != "none"

    @property
    def smtp_enabled(self) -> bool:
        """Older name of ``mail_enabled``."""
        return self.mail_enabled

    @property
    def database_url_async(self) -> str:
        """The database URL with the asyncpg driver selected for SQLAlchemy."""
        url = str(self.database_url)
        scheme, _, rest = url.partition("://")
        return f"postgresql+asyncpg://{rest}" if scheme.startswith("postgres") else url

    @property
    def database_url_sync(self) -> str:
        """The database URL in the plain ``postgresql://`` form the psycopg driver reads."""
        url = str(self.database_url)
        scheme, _, rest = url.partition("://")
        return f"postgresql://{rest}" if scheme.startswith("postgres") else url

    @property
    def fernet_keys(self) -> list[bytes]:
        """Encryption keys, primary first."""
        raw = self.secret_key_encryption.get_secret_value()
        return [k.strip().encode("ascii") for k in raw.split(",") if k.strip()]
