"""Mark the Lambda functions that have provisioned concurrency.

AWS gives no free tier to them (https://aws.amazon.com/lambda/pricing/, read 26 December 2026), and
the code asks for it on a resource of its own, which names the function, an alias or a version.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Final

from stackweight.catalog.activation import plain_attributes
from stackweight.models.graph import Edge, EdgeKind
from stackweight.models.resource import Resource
from stackweight.models.values import AttrValue, Source

__all__ = ["READY", "with_ready_functions"]

READY: Final = "provisioned_concurrency"
"""Whether a function keeps environments ready."""
_CONFIG: Final = "aws_lambda_provisioned_concurrency_config"
_FUNCTION: Final = "aws_lambda_function"
_PLACES: Final = ("aws_lambda_alias", "aws_lambda_version")


def with_ready_functions(
    resources: Mapping[str, Resource], edges: Iterable[Edge]
) -> dict[str, Resource]:
    """Return ``resources`` with a mark on each function that keeps environments ready."""
    out = dict(resources)
    configs = {
        a: own
        for a, r in out.items()
        if r.type == _CONFIG
        and (own := plain_attributes(r.attributes)).get("provisioned_concurrent_executions") != 0
    }
    if not configs:
        return out
    named: dict[str, list[str]] = {}
    for edge in edges:
        if edge.kind is EdgeKind.REFERENCE and edge.target in out:
            named.setdefault(edge.source, []).append(edge.target)
    by_name = {
        name: a
        for a, r in out.items()
        if r.type == _FUNCTION
        and isinstance(name := plain_attributes(r.attributes).get("function_name"), str)
    }
    for config, own in sorted(configs.items()):
        near = named.get(config, [])
        # An alias names the function in turn.
        near = near + [b for a in near if out[a].type in _PLACES for b in named.get(a, ())]
        found = {a for a in near if out[a].type == _FUNCTION}
        name = own.get("function_name")
        if isinstance(name, str) and name in by_name:
            found.add(by_name[name])
        mark = AttrValue(value=True, source=Source.DERIVED, reason=f"from {config}")
        for address in found:
            old = out[address]
            out[address] = old.model_copy(update={"attributes": {**old.attributes, READY: mark}})
    return out
