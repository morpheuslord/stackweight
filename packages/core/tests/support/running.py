"""A running cloud in cloudg's file format, written by hand where no real output is at hand."""

from __future__ import annotations

import json
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

from stackweight.graph.build import StackGraph, build_graph
from stackweight.parsers.base import ParseOptions
from stackweight.parsers.registry import parse_stack
from stackweight.security import SecurityMap, read_cloudg, security_map
from support.platform_prices import catalog

SHOP = Path(__file__).parents[1] / "fixtures" / "security" / "shop"
"""A small shop on AWS, what cloudg 1.0.2 wrote about it, and what it wrote after people had
changed things by hand. The account is a simulated one."""

READ = "2026-12-28T10:00:00"
EVERY_STEP = {
    "aws": ["ec2", "vpc", "subnets", "security_groups", "s3", "rds", "sqs", "iam_roles", "lambda"],
    "azure": ["azure_full"],
    "gcp": ["gcp_full"],
}
SUBSCRIPTION = "/subscriptions/0000/resourceGroups/shop/providers"


def asset(provider: str, identifier: str, name: str, **more: Any) -> dict[str, Any]:
    """Return a resource as cloudg lists it; what is no column of its own is metadata."""
    columns = {
        k: more.pop(k) for k in ("region", "account_id", "tags", "is_internet_exposed") if k in more
    }
    return {
        "id": f"key-{identifier}",
        "arn": identifier,
        "name": name,
        "provider": provider.upper(),
        "region": "eu-west-1",
        "account_id": "123456789012",
        "tags": {},
        "metadata": more,
        "collected_at": READ,
        "is_internet_exposed": False,
        **columns,
    }


def edge(source: str, target: str, kind: str = "REFERENCES", **more: Any) -> dict[str, Any]:
    """Return a connection between two resources, by their identifiers."""
    return {
        "source_id": f"key-{source}",
        "target_id": f"key-{target}",
        "edge_type": kind,
        "properties": more,
    }


def write(
    folder: Path,
    assets: Iterable[Mapping[str, Any]],
    edges: Iterable[Mapping[str, Any]] = (),
    *,
    steps: Mapping[str, Mapping[str, str]] | None = None,
    regions: Mapping[str, list[str]] | None = None,
    **files: Any,
) -> Path:
    """Write what cloudg would, and return the folder. ``files`` are its other files."""
    rows = list(assets)
    providers = {str(a["provider"]).lower() for a in rows}
    worked = steps or {p: dict.fromkeys(EVERY_STEP[p], "SUCCESS") for p in providers}
    document = {
        "schema_version": "1.0",
        "regions": regions or {},
        "assets": rows,
        "edges": list(edges),
        "coverage": [
            {
                "provider": provider,
                "services": [{"service": s, "status": how} for s, how in services.items()],
            }
            for provider, services in worked.items()
        ],
    }
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "inventory-map.json").write_text(json.dumps(document), encoding="utf-8")
    for name, content in files.items():
        path = folder / f"{name.replace('_', '-')}.json"
        path.write_text(json.dumps(content), encoding="utf-8")
    return folder


def code(folder: Path, text: str, name: str = "main.tf") -> StackGraph:
    """Return the graph of a stack that is one file."""
    folder.mkdir(parents=True, exist_ok=True)
    (folder / name).write_text(text, encoding="utf-8")
    return build_graph(parse_stack(folder, ParseOptions()), catalog())


def shop_map(state: str) -> SecurityMap:
    """Return the map of the shop, ``clean`` or ``changed``."""
    graph = build_graph(parse_stack(SHOP, ParseOptions()), catalog())
    return security_map(graph, read_cloudg(SHOP / state))


def told(found: SecurityMap) -> list[tuple[str, str]]:
    """Return the differences as their kind and their sentence."""
    return [(d.kind, d.message) for d in found.differences]
