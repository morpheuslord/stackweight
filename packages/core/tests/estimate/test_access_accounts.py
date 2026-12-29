"""Twingate and Tailscale: the account is billed once, for its people."""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path

import pytest
from support.platform_prices import catalog, price_source

from stackweight.estimate.adjustments import PricingAdjustments
from stackweight.estimate.engine import EstimateEngine
from stackweight.estimate.model import Estimate
from stackweight.graph.build import build_graph
from stackweight.graph.hujson import read_hujson
from stackweight.parsers.base import ParseOptions
from stackweight.parsers.registry import parse_stack

TWINGATE = """
resource "twingate_remote_network" "a" { name = "a" }
resource "twingate_remote_network" "b" { name = "b" }
resource "twingate_connector" "a" { remote_network_id = twingate_remote_network.a.id }
resource "twingate_connector_tokens" "a" { connector_id = twingate_connector.a.id }
"""
CI = 'resource "twingate_service_account" "ci" { name = "ci" }'
KEY = 'resource "tailscale_tailnet_key" "k" { tags = ["tag:server"] }\n'


def _estimate(tmp_path: Path, code: str, usage: dict[str, dict[str, float]]) -> Estimate:
    stack = tmp_path / "stack"
    stack.mkdir()
    (stack / "main.tf").write_text(code, encoding="utf-8")
    parsed = parse_stack(stack, ParseOptions())
    assert [w for w in parsed.warnings if w.code == "unsupported_provider"] == []
    engine = EstimateEngine(catalog(), price_source(tmp_path))
    return engine.estimate(build_graph(parsed, catalog()), usage, PricingAdjustments())


def _lines(estimate: Estimate) -> list[tuple[str, str, Decimal | None]]:
    return [(i.address, i.component_id, i.monthly_usd) for i in estimate.line_items]


@pytest.mark.parametrize(
    ("code", "users", "plan", "monthly"),
    [
        (TWINGATE, 5, "starter_plan", "0"),  # Starter is free for up to 5 people
        (TWINGATE, 12, "teams_plan", "60"),  # 12 x 5
        (TWINGATE, 150, "business_plan", "1500"),  # Teams ends at 100 people: 150 x 10
        # Service accounts come with Business: 3 x 10
        (TWINGATE + CI, 3, "business_plan", "30"),
    ],
)
def test_twingate_is_billed_once_for_its_people(
    tmp_path: Path, code: str, users: int, plan: str, monthly: str
) -> None:
    usage = {"twingate_account.plan": {"access_users": float(users)}}
    lines = _lines(_estimate(tmp_path, code, usage))
    assert lines == [("twingate_account.plan", plan, Decimal(monthly))]


@pytest.mark.parametrize(
    ("code", "figures", "expected"),
    [
        (KEY, {"access_users": 6.0}, [("personal_plan", "0")]),
        (KEY, {"access_users": 10.0}, [("standard_plan", "80")]),  # 10 x 8
        # 10 x 18 on Premium, which log streaming needs, and 60 devices less the 50 included
        (
            KEY + 'resource "tailscale_logstream_configuration" "l" { log_type = "network" }',
            {"access_users": 10.0, "tagged_devices": 60.0},
            [("premium_plan", "180"), ("tagged_devices", "60")],
        ),
    ],
)
def test_tailscale_is_billed_once_for_its_people(
    tmp_path: Path, code: str, figures: dict[str, float], expected: list[tuple[str, str]]
) -> None:
    estimate = _estimate(tmp_path, code, {"tailscale_tailnet.plan": figures})
    want = [("tailscale_tailnet.plan", c, Decimal(m)) for c, m in expected]
    if "tagged_devices" in figures:
        want.insert(0, ("adjustment.tailscale", "adjustment:free_allowance", Decimal(-50)))
    assert _lines(estimate) == want


def test_people_the_code_names_are_counted(tmp_path: Path) -> None:
    users = "".join(
        f'resource "twingate_user" "u{n}" {{ email = "u{n}@example.com" }}\n' for n in range(7)
    )
    policy = """
resource "tailscale_acl" "p" {
  acl = jsonencode({
    groups = { "group:a" = ["ana@example.com", "bo@example.com"] }
    acls   = [{ action = "accept", src = ["ana@example.com", "cy@example.com"], dst = ["*:*"] }]
  })
}
"""
    stack = tmp_path / "stack"
    stack.mkdir()
    (stack / "main.tf").write_text(TWINGATE + users + policy, encoding="utf-8")
    graph = build_graph(parse_stack(stack, ParseOptions()), catalog())
    assert graph.resources["twingate_account.plan"].attributes["declared_users"].value == 7
    assert graph.resources["tailscale_tailnet.plan"].attributes["declared_users"].value == 3


def test_a_policy_with_comments_is_read() -> None:
    text = '{ // people\n "a": ["http://x", 1,], /* , */ "b": {}, }'
    assert read_hujson(text) == {"a": ["http://x", 1], "b": {}}
    assert read_hujson("not a policy") is None


def test_a_small_team_is_assumed_when_the_code_names_nobody(tmp_path: Path) -> None:
    (item,) = _estimate(tmp_path, TWINGATE, {}).line_items
    assert (item.component_id, item.monthly_usd) == ("starter_plan", Decimal(0))
    assert item.worked_out is not None
    (figure,) = item.worked_out.figures
    assert (figure.key, figure.value, figure.low, figure.high) == ("access_users", 5, 1, 25)
    assert "small team" in figure.reason
