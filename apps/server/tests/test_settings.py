from pathlib import Path

import pytest
from cryptography.fernet import Fernet
from pydantic import ValidationError

from stackweight_server.errors import ConfigurationError
from stackweight_server.settings import Settings

BASE = {
    "DATABASE_URL": "postgresql://sw:pw@db:5432/sw",
    "REDIS_URL": "redis://redis:6379/0",
    "PUBLIC_BASE_URL": "https://sw.example",
}


@pytest.fixture
def env(monkeypatch: pytest.MonkeyPatch) -> pytest.MonkeyPatch:
    for key, value in BASE.items():
        monkeypatch.setenv(key, value)
    monkeypatch.setenv("SECRET_KEY_ENCRYPTION", Fernet.generate_key().decode())
    return monkeypatch


def test_reads_environment_with_defaults(env: pytest.MonkeyPatch) -> None:
    settings = Settings()  # type: ignore[call-arg]
    assert settings.session_idle_hours == 12
    assert settings.session_absolute_days == 7
    assert settings.max_upload_bytes == 209_715_200
    assert settings.agent_submissions_per_hour == 30
    assert settings.metrics_allowed_cidrs == ["127.0.0.1/32"]
    assert settings.self_service_orgs is False
    assert settings.database_url_async.startswith("postgresql+asyncpg://sw:pw@db:5432/sw")
    assert not settings.oidc_enabled
    assert not settings.smtp_enabled


def test_secret_from_file_variant(env: pytest.MonkeyPatch, tmp_path: Path) -> None:
    key = Fernet.generate_key().decode()
    secret_file = tmp_path / "key"
    secret_file.write_text(key + "\n")
    env.delenv("SECRET_KEY_ENCRYPTION")
    env.setenv("SECRET_KEY_ENCRYPTION_FILE", str(secret_file))
    db_file = tmp_path / "db"
    db_file.write_text("postgresql://other:secret@db2:5432/sw\n")
    env.delenv("DATABASE_URL")
    env.setenv("DATABASE_URL_FILE", str(db_file))
    settings = Settings()  # type: ignore[call-arg]
    assert settings.secret_key_encryption.get_secret_value() == key
    assert settings.database_url.hosts()[0]["host"] == "db2"


def test_value_and_file_variant_together_refused(env: pytest.MonkeyPatch, tmp_path: Path) -> None:
    secret_file = tmp_path / "key"
    secret_file.write_text(Fernet.generate_key().decode())
    env.setenv("SECRET_KEY_ENCRYPTION_FILE", str(secret_file))
    with pytest.raises(ConfigurationError, match="not both"):
        Settings()  # type: ignore[call-arg]


def test_unreadable_file_variant_refused(env: pytest.MonkeyPatch, tmp_path: Path) -> None:
    env.setenv("SMTP_PASSWORD_FILE", str(tmp_path / "missing"))
    with pytest.raises(ConfigurationError, match="cannot be read"):
        Settings()  # type: ignore[call-arg]


def test_bad_fernet_key_refused(env: pytest.MonkeyPatch) -> None:
    env.setenv("SECRET_KEY_ENCRYPTION", "not-a-key")
    with pytest.raises(ValidationError, match="Fernet"):
        Settings()  # type: ignore[call-arg]


def test_several_fernet_keys_for_rotation(env: pytest.MonkeyPatch) -> None:
    first, second = Fernet.generate_key().decode(), Fernet.generate_key().decode()
    env.setenv("SECRET_KEY_ENCRYPTION", f"{first}, {second}")
    settings = Settings()  # type: ignore[call-arg]
    assert settings.fernet_keys == [first.encode(), second.encode()]


def test_oidc_fields_must_be_set_together(env: pytest.MonkeyPatch) -> None:
    env.setenv("OIDC_ISSUER", "https://idp.example")
    with pytest.raises(ValidationError, match="OIDC_ISSUER"):
        Settings()  # type: ignore[call-arg]


def test_oidc_scopes_need_openid(env: pytest.MonkeyPatch) -> None:
    env.setenv("OIDC_ISSUER", "https://idp.example")
    env.setenv("OIDC_CLIENT_ID", "sw")
    env.setenv("OIDC_CLIENT_SECRET", "s")
    env.setenv("OIDC_SCOPES", '["email"]')
    with pytest.raises(ValidationError, match="openid"):
        Settings()  # type: ignore[call-arg]
    env.setenv("OIDC_SCOPES", '["openid", "email"]')
    assert Settings().oidc_enabled  # type: ignore[call-arg]


def test_bad_cidr_and_log_level_refused(env: pytest.MonkeyPatch) -> None:
    env.setenv("METRICS_ALLOWED_CIDRS", '["not-a-network"]')
    with pytest.raises(ValidationError):
        Settings()  # type: ignore[call-arg]
    env.setenv("METRICS_ALLOWED_CIDRS", '["10.0.0.0/8"]')
    env.setenv("LOG_LEVEL", "loud")
    with pytest.raises(ValidationError, match="LOG_LEVEL"):
        Settings()  # type: ignore[call-arg]
    env.setenv("LOG_LEVEL", "debug")
    assert Settings().log_level == "DEBUG"  # type: ignore[call-arg]


def test_smtp_enabled_needs_host_and_sender(env: pytest.MonkeyPatch) -> None:
    env.setenv("SMTP_HOST", "mail.example")
    assert not Settings().smtp_enabled  # type: ignore[call-arg]
    env.setenv("SMTP_FROM", "stackweight@example.com")
    assert Settings().smtp_enabled  # type: ignore[call-arg]


def test_every_setting_is_documented() -> None:
    page = Path(__file__).resolve().parents[3] / "docs/reference/server-configuration.md"
    text = page.read_text(encoding="utf-8")
    missing = [name for name in Settings.model_fields if f"`{name.upper()}`" not in text]
    assert missing == [], f"add these settings to {page.name}: {missing}"


def test_empty_variables_count_as_unset(env: pytest.MonkeyPatch) -> None:
    for name in ("MAIL_PROVIDER", "SMTP_HOST", "SMTP_PORT", "SMTP_SECURITY", "RESEND_API_KEY"):
        env.setenv(name, "")
    settings = Settings()  # type: ignore[call-arg]
    assert settings.mail_provider_effective == "none"
    assert settings.smtp_port is None and not settings.mail_enabled


def test_mail_provider_from_environment(env: pytest.MonkeyPatch) -> None:
    env.setenv("MAIL_PROVIDER", "gmail")
    with pytest.raises(ValidationError, match="app password"):
        Settings()  # type: ignore[call-arg]
    env.setenv("SMTP_USERNAME", "me@gmail.com")
    env.setenv("SMTP_PASSWORD", "abcd efgh ijkl mnop")
    settings = Settings()  # type: ignore[call-arg]
    assert settings.mail_sender == "me@gmail.com"
    assert settings.smtp_host_effective == "smtp.gmail.com"
    assert settings.smtp_port_effective == 587 and settings.smtp_security_effective == "starttls"
