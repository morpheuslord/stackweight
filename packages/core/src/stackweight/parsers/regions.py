"""The region of resources whose code leaves it to whoever runs it.

``provider "aws" {}`` without a region is common: the region comes from the environment of the
person or the pipeline. Prices need one, so it can be given per provider.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Final

from stackweight.models.parsed_stack import ParsedStack
from stackweight.models.values import AttrValue, Source
from stackweight.providers import PRICED_PROVIDERS

__all__ = ["DEFAULT_REGION_REASON", "apply_default_regions", "without_region"]

DEFAULT_REGION_REASON: Final = "project default region"
"""Reason recorded on a region filled in from the project settings."""


def without_region(stack: ParsedStack) -> list[str]:
    """Return the priced clouds with a managed resource whose region the stack does not say."""
    found = {
        r.provider
        for r in stack.resources
        if r.mode == "managed" and r.provider in PRICED_PROVIDERS and r.placement.region.is_unknown
    }
    return sorted(found)


def apply_default_regions(
    stack: ParsedStack,
    regions: Iterable[tuple[str, str]],
    reason: str = DEFAULT_REGION_REASON,
) -> ParsedStack:
    """Return ``stack`` with each unknown region filled in, by provider.

    Only resources whose region is unknown and whose provider has a default change. The
    value is marked ``default`` so every source badge shows that the stack did not say it.
    The stack is returned unchanged (the same object) when nothing applies.
    """
    by_provider = dict(regions)
    if not by_provider:
        return stack
    changed = False
    resources = []
    for resource in stack.resources:
        region = by_provider.get(resource.provider)
        if region is None or not resource.placement.region.is_unknown:
            resources.append(resource)
            continue
        value = AttrValue(value=region, source=Source.DEFAULT, reason=reason)
        placement = resource.placement.model_copy(update={"region": value})
        resources.append(resource.model_copy(update={"placement": placement}))
        changed = True
    return stack.model_copy(update={"resources": resources}) if changed else stack
