from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
import yaml

REF = "https://aws.amazon.com/vpc/pricing/"

type WriteCatalog = Callable[[dict[str, Any]], Path]


@pytest.fixture
def write_catalog(tmp_path: Path) -> WriteCatalog:
    """Write a catalog directory from ``{relative path: data}`` and return its root."""

    def write(files: dict[str, Any]) -> Path:
        root = tmp_path / "catalog"
        root.mkdir(exist_ok=True)
        for rel, data in files.items():
            path = root / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            text = data if isinstance(data, str) else yaml.safe_dump(data, sort_keys=False)
            path.write_text(text, encoding="utf-8")
        return root

    return write


def _cost_model(type_name: str = "aws_nat_gateway", **component: Any) -> dict[str, Any]:
    base = {
        "id": "hours",
        "unit": "hour",
        "quantity": "730",
        "price": {"service": "AmazonEC2", "filters": {"usageType": "*NatGateway-Hours"}},
    }
    base.update(component)
    return {"type": type_name, "provider": "aws", "references": [REF], "components": [base]}


def _hidden_rule(rule_id: str = "aws.public_ipv4", **extra: Any) -> dict[str, Any]:
    rule = {
        "id": rule_id,
        "provider": "aws",
        "scope": "resource",
        "applies_to": ["aws_eip"],
        "when": "true",
        "components": [
            {
                "id": "address_hours",
                "unit": "hour",
                "quantity": "730",
                "price": {
                    "service": "AmazonVPC",
                    "filters": {"usageType": "*PublicIPv4:InUseAddress"},
                },
            }
        ],
        "explanation": "Public IPv4 addresses are charged by the hour.",
        "reference": REF,
    }
    rule.update(extra)
    return rule


@pytest.fixture
def cost_model() -> Callable[..., dict[str, Any]]:
    return _cost_model


@pytest.fixture
def hidden_rule() -> Callable[..., dict[str, Any]]:
    return _hidden_rule
