import io
import json

import structlog
from cryptography.fernet import Fernet

from stackweight_server.logging import configure_logging
from stackweight_server.settings import Settings

FAKE_KEY = "swk_abc123_" + "A" * 52


def _settings() -> Settings:
    return Settings(
        database_url="postgresql://sw:pw@db/sw",  # type: ignore[arg-type]
        redis_url="redis://redis:6379/0",  # type: ignore[arg-type]
        secret_key_encryption=Fernet.generate_key().decode(),  # type: ignore[arg-type]
        public_base_url="https://sw.example",  # type: ignore[arg-type]
    )


def test_logs_redact_tokens() -> None:
    stream = io.StringIO()
    configure_logging(_settings(), stream=stream)
    log = structlog.get_logger("test")
    log.info(
        f"agent used {FAKE_KEY}",
        password="hunter2-secret",
        detail={"session_token": "t0k3n", "nested": [f"Bearer {FAKE_KEY}"]},
        Authorization="Bearer abc",
        note=f"key was {FAKE_KEY}",
        raw=b"bytes",
        count=3,
    )
    output = stream.getvalue()
    assert FAKE_KEY not in output
    assert "hunter2-secret" not in output
    assert "t0k3n" not in output
    assert "Bearer abc" not in output
    record = json.loads(output)
    assert record["password"] == "[redacted]"
    assert record["count"] == 3
    assert record["raw"] == "[redacted]"
    assert record["level"] == "info"
    assert "timestamp" in record


def test_log_level_threshold() -> None:
    stream = io.StringIO()
    settings = _settings().model_copy(update={"log_level": "WARNING"})
    configure_logging(settings, stream=stream)
    structlog.get_logger("test").info("quiet")
    assert stream.getvalue() == ""
