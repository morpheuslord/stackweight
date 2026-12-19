from datetime import UTC, datetime
from pathlib import Path

import pytest

from stackweight.models.values import Source
from stackweight.parsers.terraform.evaluator import TerraformEvaluator
from stackweight.parsers.terraform.functions import default_registry
from stackweight.parsers.terraform.scope import Provenance, Scope

SCAN_TIME = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)


def make_evaluator(root: Path | None = None) -> TerraformEvaluator:
    return TerraformEvaluator(default_registry(root or Path("/nonexistent-root"), SCAN_TIME))


@pytest.fixture
def ev() -> TerraformEvaluator:
    return make_evaluator()


@pytest.fixture
def scope() -> Scope:
    var = {
        "env": "prod",
        "n": 3,
        "list": ["a", "b"],
        "map": {"a": 1},
        "objs": [{"name": "x"}, {"name": "y"}],
        "flag": True,
        "k": "dyn",
    }
    prov = {
        f"var.{k}": Provenance(sources=frozenset({Source.VARIABLE}), variables=frozenset({k}))
        for k in var
    }
    return Scope(
        var=var,
        local={"cidrs": ["10.0.0.0/24", "10.0.1.0/24"], "base": 10},
        provenance=prov,
        resources={"aws_subnet": {"a": {"cidr_block": "10.0.0.0/24"}}},
        path={"module": ".", "root": ".", "cwd": "."},
        terraform={"workspace": "default"},
    )
