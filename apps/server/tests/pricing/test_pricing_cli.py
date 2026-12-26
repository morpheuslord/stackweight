from datetime import date
from decimal import Decimal
from pathlib import Path

from redis import Redis
from typer.testing import CliRunner

from stackweight.pricing.fetchers.base import PriceRow
from stackweight.pricing.snapshot_file import write_snapshot
from stackweight_server.cli import app as cli_app
from stackweight_server.settings import Settings


def _env(settings: Settings) -> dict[str, str]:
    return {
        "DATABASE_URL": str(settings.database_url),
        "REDIS_URL": str(settings.redis_url),
        "SECRET_KEY_ENCRYPTION": settings.secret_key_encryption.get_secret_value(),
        "PUBLIC_BASE_URL": str(settings.public_base_url),
    }


def test_pricing_import_cli(settings: Settings, tmp_path: Path) -> None:
    row = PriceRow(
        provider="gcp",
        service="Compute Engine",
        sku="X",
        region="us-central1",
        unit="h",
        usd_per_unit=Decimal("0.5"),
        term="on_demand",
        attributes={},
        effective_from=date(2026, 12, 1),
    )
    good = tmp_path / "gcp.jsonl.gz"
    write_snapshot([row], good, provider="gcp", source="test")
    bad = tmp_path / "bad.jsonl.gz"
    bad.write_bytes(b"nope")
    runner = CliRunner()
    result = runner.invoke(cli_app, ["pricing", "import", str(good)], env=_env(settings))
    assert result.exit_code == 0, result.output
    assert "Activated gcp snapshot" in result.output and "1 rows" in result.output
    # Like a pull in the app, it has the scans people watch worked out again.
    assert "worked out again with these prices" in result.output
    waiting = Redis.from_url(str(settings.redis_url)).hvals("dramatiq:default.DQ.msgs")
    assert any(b"reprice_baselines" in message and b"gcp" in message for message in waiting)
    failed = runner.invoke(cli_app, ["pricing", "import", str(bad)], env=_env(settings))
    assert failed.exit_code == 1


def test_the_prices_count_when_the_queue_cannot_be_reached(
    settings: Settings, tmp_path: Path
) -> None:
    row = PriceRow(
        provider="gcp", service="Compute Engine", sku="X", region="us-central1", unit="h",
        usd_per_unit=Decimal("0.5"), term="on_demand", attributes={},
        effective_from=date(2026, 12, 1),
    )  # fmt: skip
    path = tmp_path / "gcp.jsonl.gz"
    write_snapshot([row], path, provider="gcp", source="test")
    away = _env(settings) | {"REDIS_URL": "redis://127.0.0.1:1/0"}
    result = CliRunner().invoke(cli_app, ["pricing", "import", str(path)], env=away)
    assert result.exit_code == 0, result.output
    assert "Activated gcp snapshot" in result.output
    assert "not queued to be worked out again" in result.output


def test_pricing_refresh_cli_rejects_unknown_provider(settings: Settings) -> None:
    runner = CliRunner()
    result = runner.invoke(cli_app, ["pricing", "refresh", "oracle"], env=_env(settings))
    assert result.exit_code == 2
    gcp = runner.invoke(cli_app, ["pricing", "refresh", "gcp"], env=_env(settings))
    assert gcp.exit_code == 1 and "GCP_PRICING_API_KEY" in gcp.output
