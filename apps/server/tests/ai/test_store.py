"""AI settings validation and the environment's defaults."""

import pytest
from cryptography.fernet import Fernet

from stackweight_server.ai.store import (
    AiSettings,
    AiSettingsError,
    check_base_url,
    from_environment,
)
from stackweight_server.settings import Settings

BASE = {
    "database_url": "postgresql://u:p@db/sw",
    "redis_url": "redis://redis:6379/0",
    "public_base_url": "https://sw.test",
}


# Built at run time so it never reads as a real key: "test-" and filler, ending in 3456.
FAKE_KEY = "test-" + "x" * 7 + "3456"


def _settings(**values: object) -> Settings:
    return Settings(secret_key_encryption=Fernet.generate_key().decode(), **BASE, **values)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    "url",
    [
        "ftp://ollama:21",
        "file:///etc/passwd",
        "http://user:pw@ollama:11434",
        "http://ollama:11434/?x=1",
        "http://169.254.169.254",
        "http://0.0.0.0:11434",
        "ollama:11434",
    ],
)
def test_bad_base_urls(url: str) -> None:
    with pytest.raises(AiSettingsError):
        check_base_url(url)


def test_good_base_urls() -> None:
    assert check_base_url("http://ollama:11434/") == "http://ollama:11434"
    assert check_base_url(" https://192.168.1.20:11434 ") == "https://192.168.1.20:11434"
    assert check_base_url("") is None


def test_environment_seeds_the_defaults() -> None:
    assert from_environment(_settings()).source == "default"
    seeded = from_environment(
        _settings(ai_provider="openai", ai_model="gpt-test", ai_api_key=FAKE_KEY)
    )
    assert seeded.source == "environment" and seeded.enabled
    assert seeded.usable and seeded.key_last4 == "3456"
    assert FAKE_KEY[:10] not in repr(seeded)
    ollama = from_environment(_settings(ai_provider="ollama", ai_model="llama3"))
    assert ollama.usable and ollama.api_key is None


def test_missing_parts() -> None:
    def make(**kw: object) -> AiSettings:
        values: dict[str, object] = {
            "enabled": True,
            "provider": "anthropic",
            "model": "m",
            "base_url": None,
            "api_key": "k" * 10,
            "source": "saved",
        }
        values.update(kw)
        return AiSettings(**values)  # type: ignore[arg-type]

    assert make().missing() is None
    assert make(api_key=None).missing() == "No API key is saved for this provider."
    assert make(model=None).missing() == "No model is chosen."
    assert make(provider="none").missing() == "No AI provider is chosen."
    assert not make(enabled=False).usable
    assert make(api_key="short").key_last4 is None


def test_env_base_url_must_be_plain() -> None:
    with pytest.raises(ValueError, match="AI_BASE_URL"):
        _settings(ai_base_url="http://u:p@ollama:11434")
