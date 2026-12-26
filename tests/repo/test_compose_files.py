"""The two deployments start PostgreSQL with the same script and the same images."""

from pathlib import Path
from typing import Any

import yaml

DEPLOY = Path(__file__).resolve().parents[2] / "deploy"


def _compose(setup: str) -> dict[str, Any]:
    loaded: dict[str, Any] = yaml.safe_load((DEPLOY / setup / "compose.yaml").read_text())
    return loaded


def test_komodo_carries_the_same_postgres_script() -> None:
    # Komodo gets one pasted file, so the script is inside it, with every $ doubled for Compose.
    inside: str = _compose("komodo")["configs"]["postgres.sh"]["content"]
    assert inside.replace("$$", "$") == (DEPLOY / "compose" / "postgres.sh").read_text()
    assert "$" not in inside.replace("$$", "")


def test_both_deployments_run_the_same_databases() -> None:
    images = [
        {name: service["image"] for name, service in _compose(setup)["services"].items()}
        for setup in ("compose", "komodo")
    ]
    for service in ("postgres", "postgres-backup", "postgres-restore", "redis"):
        assert images[0][service] == images[1][service]


def test_the_old_data_is_only_ever_mounted_read_only() -> None:
    for setup in ("compose", "komodo"):
        services = _compose(setup)["services"]
        for name in ("postgres", "postgres-backup", "postgres-restore"):
            old = [str(v) for v in services[name]["volumes"] if ":/postgres-16" in str(v)]
            assert len(old) == 1
            assert old[0].endswith(":/postgres-16:ro")
