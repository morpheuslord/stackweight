"""The server gives the number that the command line gives for the same question."""

import json
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from server_support.history import HOURLY, LOAD, Repo, code, price_rows, server
from typer.testing import CliRunner

from stackweight.cli.app import app
from stackweight.pricing.snapshot_file import write_snapshot


def _said(*args: object) -> dict[str, Any]:
    done = CliRunner().invoke(app, [str(a) for a in args])
    assert done.exit_code == 0, done.output
    found: dict[str, Any] = json.loads(done.stdout)
    return found


async def test_estimate_evaluate_load_compare_scan_and_the_api(
    repo: Repo, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for name in ("URL", "PROJECT", "KEY", "KEY_FILE"):
        monkeypatch.delenv(f"STACKWEIGHT_AGENT_{name}", raising=False)
    monkeypatch.setenv("GIT_AUTHOR_NAME", "ana")
    text = code(server(), server("worker", "t3.small"))
    folder = tmp_path / "infra"
    folder.mkdir()
    (folder / "main.tf").write_text(text)
    prices = tmp_path / "aws.jsonl.gz"
    made_at = datetime(2026, 12, 1, tzinfo=UTC)
    write_snapshot(price_rows(HOURLY), prices, provider="aws", source="tests", created_at=made_at)
    load = tmp_path / "load.yaml"
    load.write_text(LOAD)
    given, asked = ("--prices", prices), ("--definitions", load, "--format", "json")

    evaluated = _said("evaluate", folder, *given, *asked)
    limits = _said("load", folder, *given, *asked)["limits"]
    change = _said("compare", folder, folder, *given, "--load", load, "--format", "json")
    totals = {
        "estimate": _said("estimate", folder, *given, "--format", "json")["totals"]["total_usd"],
        "evaluate": evaluated["estimate"]["totals"]["total_usd"],
        "compare": change["after"]["total_usd"],
    }
    (scene,) = change["scenes"]
    holds = {
        "evaluate": 100 * min(x["holds_until"] for x in evaluated["load"]["limits"]),
        "load": 100 * min(x["holds_until"] for x in limits),
        "compare": scene["after"]["holds_users"],
    }
    (folder / ".stackweight").mkdir()
    load.rename(folder / ".stackweight" / "load")
    scanned = _said("scan", *given, "--json", "-C", folder)["after"]
    totals["scan"], holds["scan"] = scanned["total_usd"], scanned["holds_users"]
    pushed = await repo.commit(text, load_yaml=LOAD)
    shown = await repo.get(f"/api/v1/scans/{pushed['id']}")
    totals["api"], holds["api"] = shown["total_usd"], shown["holds_users"]

    assert {k: Decimal(v) for k, v in totals.items()} == dict.fromkeys(totals, Decimal("21.9"))
    assert holds == dict.fromkeys(holds, pytest.approx(holds["evaluate"]))


async def test_scans_are_compared_under_the_baseline_as_the_command_does(repo: Repo) -> None:
    """The comment on a pull request names what the load was worked out for."""
    await repo.commit(code(server()), load_yaml=LOAD)
    await repo.commit(code(server(size="t3.small")), load_yaml=LOAD)
    change = await repo.get("changes?from=1&to=2")
    assert [s["name"] for s in change["scenes"]] == ["baseline"]
