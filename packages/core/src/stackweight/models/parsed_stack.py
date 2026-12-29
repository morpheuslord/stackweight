"""The parser output shared by the server, the agent and the engines."""

from __future__ import annotations

import json
from collections import Counter
from datetime import datetime
from typing import Annotated, Any, Final, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from stackweight.models.graph import Edge
from stackweight.models.resource import ProviderName, Resource
from stackweight.models.values import Origin

SCHEMA_VERSION: Final = "1.1"
"""The version this release writes. 1.1 added ``frameworks`` and the newer stack kinds."""

type SchemaVersion = Literal["1.0", "1.1"]
"""Every version this release reads."""

SCHEMA_VERSIONS: Final = ("1.0", "1.1")
"""The versions of :data:`SchemaVersion`."""

type Framework = Literal[
    "terraform", "ansible", "cloudformation", "cdk", "arm", "bicep", "kubernetes"
]
"""An infrastructure format the parsers read."""


class UnknownRecord(BaseModel):
    """A value the parser could not determine, listed so the user can see or fill it.

    ``attribute`` is ``"count"`` for an unknown instance count. ``variable`` is set when the
    attribute's expression was exactly ``var.<name>``; ``depends_on_vars`` lists every
    variable the expression read.
    """

    model_config = ConfigDict(extra="forbid")

    address: str | None
    attribute: str | None
    reason: str
    fillable: bool
    variable: str | None = None
    depends_on_vars: list[str] = Field(default_factory=list)


class InventoryStats(BaseModel):
    """File counts for the scanned stack."""

    model_config = ConfigDict(extra="forbid")

    files_total: int
    files_parsed: int
    files_skipped: int
    config_tasks: int = 0


def _is_none(value: object) -> bool:
    return value is None


def _is_empty(value: object) -> bool:
    return value == []


def _is_one(value: object) -> bool:
    return value == 1


def _can_miss(schema: dict[str, Any]) -> None:
    """Drop the default, so that a reader of the JSON knows that the field can be missing."""
    schema.pop("default")


class StackWarning(BaseModel):
    """A problem that did not stop the parse, such as a syntax error in one file.

    Attributes:
        code: What sort of problem it is.
        message: What happened and what to do about it.
        origin: Where in the code.
        what: The short name of the thing it is about, such as ``module network``.
        count: How many of them there are.
        deployment: The deployment it is about, when the stack has several.
    """

    model_config = ConfigDict(extra="forbid")

    code: str
    message: str
    origin: Origin | None = None
    what: Annotated[str | None, Field(exclude_if=_is_none, json_schema_extra=_can_miss)] = None
    count: Annotated[int, Field(ge=1, exclude_if=_is_one, json_schema_extra=_can_miss)] = 1
    deployment: Annotated[str | None, Field(exclude_if=_is_none, json_schema_extra=_can_miss)] = (
        None
    )


def with_slashes(root: str) -> str:
    r"""Return a root as every system writes it, also when Windows wrote it down.

    Until 1.0.2 a root with a folder in it was kept there as ``cloudformation\site.yaml``.
    """
    return root.replace("\\", "/") if "\\" in root and "/" not in root else root


class Deployment(BaseModel):
    """One part of the system that is deployed by itself: a root of one framework.

    Attributes:
        name: Its name in the system, unique in the stack, such as ``base`` or ``photos``.
        root: The directory or file it is read from, relative to the stack.
        framework: What it is written in.
        providers: The clouds and platforms its resources are on, the largest first.
        platform: The service a Kubernetes deployment runs on (``eks``, ``aks``, ``gke`` or
            ``self_managed``), when it is known.
        role: ``live`` for a part of the live system, ``copy`` for a test or staging copy of it. A
            copy has a total and a load of its own and is never added to the live one.
        copy_of: The deployment a copy stands for, when it is one deployment and not the system.
        kept_from: The version this deployment was carried over from, because it could not be read
            this time.
        environment: The environment it was read for, when a person picked one.
    """

    model_config = ConfigDict(extra="forbid")

    name: str
    root: str
    framework: Framework
    providers: list[ProviderName] = Field(default_factory=list)
    platform: Literal["eks", "aks", "gke", "self_managed"] | None = None
    role: Literal["live", "copy"] = "live"
    copy_of: str | None = None
    kept_from: str | None = None
    environment: Annotated[str | None, Field(exclude_if=_is_none, json_schema_extra=_can_miss)] = (
        None
    )


class ValueSet(BaseModel):
    """A setting of the system's size that an environment's values change.

    Attributes:
        address: The resource, or what a value file adds.
        attribute: The setting, such as ``max_size``; ``count`` for the number of instances and
            ``None`` for a resource that is only there with these values.
        value: What the values make it.
        now: What it is as the stack was read; ``None`` when that is not known.
        scales: The resource whose number of instances it is about, when that is another one.
    """

    model_config = ConfigDict(extra="forbid")

    address: str
    attribute: str | None = None
    value: str | None = None
    now: str | None = None
    scales: str | None = None


class Environment(BaseModel):
    """One environment a deployment can be read for, and the values behind it.

    Attributes:
        name: Its name, as the code writes it.
        files: The files behind it. Names only; what they hold is never kept here.
        deployment: The deployment, when the stack has several; ``None`` also for files that no
            deployment reads.
        status: ``picked`` by a person, ``default`` when the code itself uses it, or ``unused``.
        setting: The variable or parameter that takes its name, when there is one.
        unread: Why its values can't be read, when they can't.
        sets: What its values change about counts and scaling, for one that is not in use.
    """

    model_config = ConfigDict(extra="forbid")

    name: str
    files: list[str] = Field(default_factory=list)
    deployment: str | None = None
    status: Literal["picked", "default", "unused"] = "unused"
    setting: str | None = None
    unread: str | None = None
    sets: list[ValueSet] = Field(default_factory=list)


class Overlap(BaseModel):
    """The same real thing declared by two deployments. It is counted once, for its owner.

    Attributes:
        address: The resource that counts.
        others: The same thing, as other deployments declare it.
        reason: How it was recognised, such as "both are the bucket shop-media".
        decided: Whether a person chose the owner; otherwise the first deployment has it.
    """

    model_config = ConfigDict(extra="forbid")

    address: str
    others: list[str]
    reason: str
    decided: bool = False


class StackOutput(BaseModel):
    """A value one root offers to others: a Terraform output or a CloudFormation export.

    Attributes:
        name: The output's name, or the export's.
        value: Its text when it is known, or as written (``${aws_sqs_queue.events.url}``).
        targets: The resources it is read from.
        deployment: The deployment that offers it, when the stack has several.
    """

    model_config = ConfigDict(extra="forbid")

    name: str
    value: str | None = None
    targets: list[str] = Field(default_factory=list)
    deployment: str | None = None


class StateStore(BaseModel):
    """Where a Terraform root keeps its state, or the state of another root it reads.

    Attributes:
        store: The place, such as ``s3:tf-state/infra.tfstate``; ``None`` when the code does
            not say. Only names are kept, never credentials.
        read_by: The data source that reads it; ``None`` for the root's own state.
        deployment: The deployment, when the stack has several.
    """

    model_config = ConfigDict(extra="forbid")

    store: str | None
    read_by: str | None = None
    deployment: str | None = None


class DeploymentLink(BaseModel):
    """One deployment using something another one declares.

    Attributes:
        source: The resource that uses it.
        target: The resource it uses, in another deployment.
        attribute: The setting that names it.
        reason: How the two were joined, such as "output queue_url" or "both name the queue
            shop-events".
    """

    model_config = ConfigDict(extra="forbid")

    source: str
    target: str
    attribute: str | None = None
    reason: str


class ParsedStack(BaseModel):
    """The canonical graph of one stack: resources, edges, unknowns and warnings.

    ``stack_kind`` is the framework, or ``mixed`` for more than one; ``frameworks`` names them
    all. A document of schema version 1.0 has no ``frameworks``. ``links`` are the uses one
    deployment makes of another; ``outputs`` and ``states`` are what they were found with.
    ``environments`` are the environments the code has values for, the one in use among them.
    """

    model_config = ConfigDict(extra="forbid", serialize_by_alias=True)

    schema_version: SchemaVersion
    tool_version: str
    stack_kind: Framework | Literal["mixed"]
    frameworks: list[Framework] = Field(default_factory=list)
    deployments: list[Deployment] = Field(default_factory=list)
    overlaps: list[Overlap] = Field(default_factory=list)
    links: list[DeploymentLink] = Field(default_factory=list)
    outputs: list[StackOutput] = Field(default_factory=list)
    states: list[StateStore] = Field(default_factory=list)
    created_at: datetime
    resources: list[Resource]
    edges: list[Edge]
    unknowns: list[UnknownRecord]
    inventory: InventoryStats
    warnings: list[StackWarning]
    environments: Annotated[
        list[Environment], Field(exclude_if=_is_empty, json_schema_extra=_can_miss)
    ] = []

    @model_validator(mode="after")
    def _from_windows(self) -> Self:
        """Read a stack that 1.0.2 or older wrote on Windows as every other system writes it.

        The roots had backslashes there and the addresses below them slashes, so no resource was
        in its deployment.
        """
        for deployment in self.deployments:
            root = with_slashes(deployment.root)
            if root == deployment.root:
                continue
            deployment.root = root
            start = "" if deployment.framework == "terraform" else f"{deployment.framework}."
            mine = [
                r
                for r in self.resources
                if r.deployment is None and r.address.startswith(f"{start}{root}:")
            ]
            for resource in mine:
                resource.deployment = deployment.name
            if not deployment.providers:
                counts = Counter(r.provider for r in mine if r.mode == "managed")
                deployment.providers = [name for name, _ in counts.most_common()]
        return self

    def resource(self, address: str) -> Resource:
        """Return the resource with ``address``.

        Raises:
            KeyError: when no resource has that address.
        """
        for item in self.resources:
            if item.address == address:
                return item
        raise KeyError(address)

    def to_canonical_json(self) -> bytes:
        """Serialise with sorted keys, no insignificant whitespace, UTF-8 encoded."""
        data = self.model_dump(mode="json", by_alias=True)
        return json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode(
            "utf-8"
        )
