"""One or a few resources with their settings, enough to work their price out again."""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any, Final

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from stackweight.catalog import Catalog
from stackweight.errors import StackweightError
from stackweight.estimate.adjustments import PricingAdjustments
from stackweight.estimate.engine import EstimateEngine
from stackweight.estimate.files import exact_decimals, load_usage, validation_problems
from stackweight.estimate.model import Estimate, UsageMap
from stackweight.graph.build import build_graph
from stackweight.models.graph import Edge, EdgeKind
from stackweight.models.parsed_stack import SCHEMA_VERSION, InventoryStats, ParsedStack
from stackweight.models.resource import Placement, Resource, with_region_code
from stackweight.models.values import AttrValue, Source
from stackweight.pricing.source import PriceSource
from stackweight.providers import GLOBAL_REGION, PLATFORMS, provider_of_type
from stackweight.version import __version__
from stackweight.yamlsafe import YamlLoadError, load_yaml

__all__ = ["Case", "CaseError", "estimate_case", "read_settings", "read_yaml"]

MAX_TEXT: Final = 20_000
"""The longest settings or usage text that is read."""
MAX_RESOURCES: Final = 20
_ADDRESS: Final = re.compile(r"[a-z][a-z0-9]*_[a-z0-9_]{1,100}\.[A-Za-z0-9_-]{1,60}")
_REGION: Final = r"^[A-Za-z][A-Za-z0-9 -]{1,40}$"


def _provider(address: str) -> str | None:
    return provider_of_type(address.partition(".")[0])


class CaseError(StackweightError):
    """A case cannot be rebuilt. The message says what is missing or wrong, for its author."""


class Case(BaseModel):
    """What to price: resources, where they are and how they are used.

    Attributes:
        region: Where the resources are, as the provider names it. Not needed for a platform
            without regions.
        stack: Settings by address (``aws_nat_gateway.this``), with Terraform's names. A value
            ``{ref: <address>}`` refers to another resource of the case.
        usage: Monthly usage figures by address.
        adjustments: Project settings, such as the hours of the month. The free allowances of
            an account are left out unless they are switched on here.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    region: str | None = Field(default=None, pattern=_REGION)
    stack: dict[str, dict[str, Any]] = Field(min_length=1, max_length=MAX_RESOURCES)
    usage: dict[str, dict[str, float]] = {}
    adjustments: dict[str, Any] = {}

    @field_validator("stack")
    @classmethod
    def _addresses(cls, stack: dict[str, dict[str, Any]]) -> dict[str, dict[str, Any]]:
        for address in stack:
            if not _ADDRESS.fullmatch(address) or _provider(address) is None:
                msg = f"{address[:80]!r} is not a resource type that Stackweight knows"
                raise ValueError(msg)
        return stack

    @property
    def provider(self) -> str:
        """The provider of the first resource."""
        return _provider(next(iter(self.stack))) or ""


def read_yaml(text: str, what: str, longest: int = MAX_TEXT) -> Any:  # noqa: ANN401 - plain YAML data
    """Read a short YAML text from a report as plain data.

    Raises:
        CaseError: When it is too long or not YAML.
    """
    try:
        return load_yaml(text, max_bytes=longest, max_aliases=5, max_depth=20)
    except YamlLoadError as exc:
        msg = f"{what} cannot be read as YAML: {str(exc).splitlines()[0][:200]}"
        raise CaseError(msg) from None


def read_settings(kind: str, region: str | None, settings: str, usage: str) -> Case:
    """Build a case from the answers of a report.

    Args:
        kind: The resource type.
        region: The region, or ``None``.
        settings: YAML with the settings of one resource, or settings by address for several.
        usage: YAML with monthly figures, of the one resource or by address.

    Raises:
        CaseError: When an answer cannot be read.
    """
    named = f"{kind.strip()}.this"
    stack = _by_address(read_yaml(settings, "the settings"), named, "the settings")
    figures = _by_address(read_yaml(usage, "the usage figures"), named, "the usage figures")
    if strangers := sorted(set(figures) - set(stack)):
        msg = f"the usage figures name {strangers[0][:80]!r}, which is not in the settings"
        raise CaseError(msg)
    try:
        return Case(region=region, stack=stack, usage=_known_figures(figures))
    except ValidationError as exc:
        raise CaseError(validation_problems(exc)[:300]) from None


def _known_figures(figures: dict[str, dict[str, Any]]) -> dict[str, dict[str, float]]:
    try:
        usage = load_usage(json.dumps(figures))
    except (StackweightError, TypeError, ValueError) as exc:
        msg = f"the usage figures: {str(exc)[:200]}"
        raise CaseError(msg) from None
    return {a: {k: v for k, v in f.items() if isinstance(v, float)} for a, f in usage.items()}


def _by_address(data: object, named: str, what: str) -> dict[str, dict[str, Any]]:
    if data is None:
        return {named: {}}
    if not isinstance(data, dict) or not all(isinstance(k, str) for k in data):
        msg = f"{what} must be written as name: value, one on each line"
        raise CaseError(msg)
    if not data or not all(_ADDRESS.fullmatch(k) for k in data):
        return {named: data}
    if not all(v is None or isinstance(v, dict) for v in data.values()):
        msg = f"{what}: below each resource, write name: value, one on each line"
        raise CaseError(msg)
    return {k: v or {} for k, v in data.items()}


def _subnets(attributes: Mapping[str, Any]) -> dict[str, AttrValue]:
    named = attributes.get("subnet_ids")
    return {"subnet_id": AttrValue(value=named, source=Source.CODE)} if named else {}


def _parsed(case: Case) -> ParsedStack:
    items: list[Resource] = []
    edges: list[Edge] = []
    for address, attributes in case.stack.items():
        kind, _, name = address.partition(".")
        provider = provider_of_type(kind)
        if provider is None:  # the model has checked it
            raise CaseError(kind)
        values: dict[str, AttrValue] = {}
        for key, value in attributes.items():
            if isinstance(value, dict) and set(value) == {"ref"}:
                target = str(value["ref"])
                if target not in case.stack:
                    msg = f"{address}.{key} refers to a resource that is not in the settings"
                    raise CaseError(msg)
                edges.append(
                    Edge(source=address, target=target, kind=EdgeKind.REFERENCE, attribute=key)
                )
                values[key] = AttrValue.unknown("known after apply")
            else:
                values[key] = AttrValue(value=value, source=Source.CODE)
        region = case.region if PLATFORMS[provider].regional else GLOBAL_REGION
        if region is None:
            msg = "the region is missing"
            raise CaseError(msg)
        place = Placement(
            region=AttrValue(value=region, source=Source.CODE), **_subnets(attributes)
        )
        items.append(
            with_region_code(
                Resource(
                    address=address,
                    provider=provider,
                    type=kind,
                    name=name,
                    attributes=values,
                    placement=place,
                )
            )
        )
    return ParsedStack(
        schema_version=SCHEMA_VERSION,
        tool_version=__version__,
        stack_kind="terraform",
        created_at=datetime.now(UTC),
        resources=items,
        edges=edges,
        unknowns=[],
        inventory=InventoryStats(files_total=0, files_parsed=0, files_skipped=0),
        warnings=[],
    )


def estimate_case(case: Case, catalog: Catalog, prices: PriceSource) -> Estimate:
    """Price a case.

    Raises:
        CaseError: When a setting has a form that nothing in the catalog can read.
    """
    try:
        settings = PricingAdjustments.model_validate(
            exact_decimals(
                {"free_allowances": False, "worked_out_usage": False, **case.adjustments}
            )
        )
        graph = build_graph(_parsed(case), catalog)
        usage: UsageMap = {address: dict(figures) for address, figures in case.usage.items()}
        return EstimateEngine(catalog, prices).estimate(graph, usage, settings)
    except ValidationError as exc:
        raise CaseError(validation_problems(exc)[:300]) from None
