"""``--fail-if``: reading limits, checking them, and ending a build."""

from decimal import Decimal
from pathlib import Path

import pytest
from support.fixture_snapshot import PHOTO_SHOP, photo_shop_snapshots
from typer.testing import CliRunner

from stackweight.cli.app import app
from stackweight.cli.gate import EXIT_LIMIT, Figures, GateError, broken, parse_gate, parse_gates


def figures(cost: str | None = "1100", users: float | None = 1410, **more: object) -> Figures:
    before = {"cost_before": Decimal(1000), "users_before": 2000.0} | more
    return Figures(Decimal(cost) if cost else None, users, **before)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("limit", "passed"),
    [
        ("cost>+10%", False),
        ("cost>=+10%", True),
        ("cost > +9.9 %", True),
        ("cost>+99", True),
        ("cost>+$100", False),
        ("cost>1,099", True),
        ("COST>1.1k", False),
        ("cost<1000", False),
        ("cost<-5%", False),
        ("users<1000", False),
        ("users<1.5k", True),
        ("users<-20%", True),
        ("holds<-600", False),
    ],
)
def test_a_limit_is_kept_or_passed(limit: str, passed: bool) -> None:
    assert bool(broken([parse_gate(limit)], figures())) is passed


def test_the_line_gives_the_figures() -> None:
    lines = broken(parse_gates(["cost>+5%", "cost>1000", "users<1500", "cost>+50"]), figures())
    assert lines == [
        "cost>+5%: $1,000 to $1,100, +10.0%",
        "cost>1000: it costs $1,100",
        "users<1500: it holds 1,410 users",
        "cost>+50: $1,000 to $1,100",
    ]


def test_what_is_not_known_does_not_pass_as_good() -> None:
    gates = parse_gates(["cost>+10%", "cost>5000", "users<10"])
    assert [line.split(": ")[1] for line in broken(gates, figures(None, None))] == [
        "the cost is not known",
        "the cost is not known",
        "how many users it holds is not known",
    ]
    assert "there is no load, or it reaches no limit" in broken(gates, figures(users=None))[-1]
    assert broken(gates[:1], figures(cost_before=None)) != []


def test_a_first_version_has_nothing_to_compare_with() -> None:
    first = Figures(Decimal(3000), 900, first=True)
    assert broken(parse_gates(["cost>+1%", "users<-1%"]), first) == []
    assert len(broken(parse_gates(["cost>2500", "users<1000"]), first)) == 2


def test_from_nothing_to_something_is_over_any_share() -> None:
    assert broken([parse_gate("cost>+1000%")], figures(cost_before=Decimal(0)))
    assert not broken([parse_gate("cost<-5%")], figures(cost_before=Decimal(0)))


@pytest.mark.parametrize(
    "text", ["", "cost", "cost>", "cost>10%", "price==5", "speed>3", "cost>+-3", "users<1e3", "%"]
)
def test_what_is_no_limit(text: str) -> None:
    with pytest.raises(GateError, match="--fail-if"):
        parse_gate(text)


def test_compare_ends_a_build(tmp_path: Path) -> None:
    prices = [t for f in photo_shop_snapshots(tmp_path) for t in ("--prices", str(f))]
    text = ["compare", str(PHOTO_SHOP), str(PHOTO_SHOP), *prices, "--copy", "staging"]
    fine = CliRunner().invoke(app, [*text, "--fail-if", "cost>+10%"])
    assert fine.exit_code == 0, fine.output
    over = CliRunner().invoke(app, [*text, "--fail-if", "cost>1", "--fail-if", "users<5"])
    assert over.exit_code == EXIT_LIMIT
    assert "limit passed: cost>1: it costs $" in over.stderr
    assert "limit passed: users<5: how many users it holds is not known" in over.stderr
    tagged = CliRunner().invoke(app, [*text, "--require-tag", "Name for aws_instance"])
    assert tagged.exit_code == 0, tagged.output
    bare = CliRunner().invoke(app, [*text, "--require-tag", "owner for aws_instance"])
    assert bare.exit_code == EXIT_LIMIT
    assert "tags to fix: " in bare.stderr
    wrong = CliRunner().invoke(app, [*text, "--fail-if", "cost"])
    assert wrong.exit_code == 2
    assert "is not a limit" in wrong.stderr
