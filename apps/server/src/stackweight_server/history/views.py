"""What the history endpoints answer, shared by the services and the API modules."""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Annotated, Final, Literal

from pydantic import BaseModel, ConfigDict, Field

from stackweight.graph.grouping import GroupNode
from stackweight.history.model import Capacity, Change, Limit, ResourceVersion, TrafficChange
from stackweight.models.graph import EdgeKind
from stackweight.models.parsed_stack import Framework
from stackweight.models.resource import ProviderName, Resource
from stackweight.timeline.scales import Scales
from stackweight.timeline.steady import ActionLatency

MAX_DEPLOYMENTS: Final = 200
"""Most deployments the settings of one project may name."""

type DeploymentName = Annotated[str, Field(min_length=1, max_length=100)]
type Address = Annotated[str, Field(min_length=1, max_length=1000)]

type NodeStatus = Literal["added", "removed", "changed", "follows", "same"]
type EventKind = Literal["load", "prices", "update", "settings"]
type ComparisonState = Literal["none", "working", "ready", "failed"]


class AuthorOut(BaseModel):
    """Who made something. ``agent`` is a project key; a person's own key counts as them."""

    name: str
    kind: Literal["user", "agent"]


class ScanCounts(BaseModel):
    """Resources against the scan before; the first three are null until compared."""

    added: int | None = None
    changed: int | None = None
    removed: int | None = None
    resources: int = 0


class DiagramNode(Resource):
    """A resource of either side on the diagram, with what happened to it."""

    status: NodeStatus
    before_address: str | None = None
    """Its address before, when it was matched under another one."""
    before_usd: Decimal | None = None
    after_usd: Decimal | None = None


class DiagramEdge(BaseModel):
    """A link of either side. ``from`` and ``to`` are addresses in ``resources``."""

    model_config = ConfigDict(
        validate_by_name=True, validate_by_alias=True, serialize_by_alias=True
    )

    source: str = Field(alias="from")
    target: str = Field(alias="to")
    kind: EdgeKind
    attribute: str | None = None
    status: Literal["added", "removed", "same"]


class CodeLine(BaseModel):
    """One line of a hunk. ``usd`` is what the edit on it did to the month, if anything."""

    op: Literal[" ", "+", "-"]
    text: str
    step_ids: list[str] = []
    """The steps of the change this line stands for."""
    usd: Decimal | None = None


class CodeHunk(BaseModel):
    """Lines that belong together. The starts are line numbers from 1."""

    before_start: int
    after_start: int
    lines: list[CodeLine]


class CodeFile(BaseModel):
    """One file that differs."""

    path: str
    status: Literal["added", "removed", "changed"]
    hunks: list[CodeHunk]
    usd: Decimal | None = None
    """What the edits in this file did to the month; null when nothing in it has a price."""
    truncated: bool = False
    """The file has more changed lines than are shown."""


class ChangeCode(BaseModel):
    """The code between two versions.

    ``files``: the lines people wrote, because both versions kept their files. ``settings``:
    lines rebuilt from the settings that were read, because at least one did not.
    """

    source: Literal["files", "settings"]
    files: list[CodeFile]


class ChangeDiagram(BaseModel):
    """Both versions on one diagram: every resource of either side, in one place each."""

    resources: list[DiagramNode]
    edges: list[DiagramEdge]
    groups: list[GroupNode]
    security_group_hulls: dict[str, list[str]]
    traffic: list[TrafficChange] = []
    """What goes between the resources at the peak, the busiest first; empty without a load
    definition."""


class ResourceVersionOut(ResourceVersion):
    """One version in the life of a resource, with the scan it was in.

    Something that moved its price while no code changed is listed too, with its own ``kind``.
    """

    kind: Literal["scan"] | EventKind = "scan"
    scan_id: uuid.UUID
    """The scan it was in; for an event, the newest scan at the time."""
    number: int | None
    """The scan's number; null for an event."""
    branch: str | None
    author: AuthorOut | None


class MergeConflictOut(BaseModel):
    """Something both branches changed. ``key`` goes into ``choices`` with a side."""

    key: str
    """The deployment's name, or ``load``."""
    detail: str
    """What each side did, in one sentence."""
    ours: str
    """What the branch merged into has."""
    theirs: str
    """What the branch being merged has."""


class SystemSettingsBody(BaseModel):
    """How the deployments of a project fit together. Every part may be left out.

    A deployment that ``roles`` does not name is part of the live system.
    """

    model_config = ConfigDict(extra="forbid")

    roles: dict[DeploymentName, Literal["live", "copy"]] = Field(
        default_factory=dict, max_length=MAX_DEPLOYMENTS
    )
    """``copy`` marks a test or staging copy, which is never added to the live total."""
    copy_of: dict[DeploymentName, DeploymentName] = Field(
        default_factory=dict, max_length=MAX_DEPLOYMENTS
    )
    """The deployment a copy stands for, when it is one deployment and not the system."""
    order: list[DeploymentName] = Field(default_factory=list, max_length=MAX_DEPLOYMENTS)
    """The order they are deployed in, the base first."""
    owners: dict[Address, DeploymentName] = Field(default_factory=dict, max_length=2000)
    """Which deployment owns a resource that several declare, by its address, or ``both`` when
    they are two things after all."""
    clusters: dict[DeploymentName, Address] = Field(
        default_factory=dict, max_length=MAX_DEPLOYMENTS
    )
    """What a Kubernetes deployment runs on: a cluster's address, or ``eks``, ``aks``, ``gke``
    or ``self_managed``."""
    names: dict[Address, DeploymentName] = Field(default_factory=dict, max_length=MAX_DEPLOYMENTS)
    """Names for deployments, by the folder they are read from."""


class DeploymentUse(BaseModel):
    """Something one deployment takes from another."""

    deployment: str
    address: str
    label: str


class DeploymentOut(BaseModel):
    """One deployment of the system, as the scan read it."""

    name: str
    root: str
    framework: Framework
    providers: list[ProviderName]
    platform: Literal["eks", "aks", "gke", "self_managed"] | None
    """What a Kubernetes deployment runs on."""
    cluster: str | None
    """The cluster it was put on in the settings."""
    role: Literal["live", "copy"]
    copy_of: str | None
    kept_from: str | None
    """The scan it was carried over from, because it could not be read."""
    resources: int
    total_usd: Decimal | None
    """Its share of the monthly total, without the data it sends to another cloud, which is
    under ``crossings`` (for a copy, its own total); null before the first estimate."""
    uses: list[DeploymentUse]
    scaling: list[Scales] = []
    """Its parts that can scale, with their bounds; empty before the first estimate."""


class OverlapChoice(BaseModel):
    """One deployment that could own an overlap."""

    deployment: str
    address: str


class OverlapOut(BaseModel):
    """The same real thing, declared by several deployments and counted once."""

    address: str
    """The resource that counts."""
    label: str
    owner: str
    """The deployment that has it."""
    choices: list[OverlapChoice]
    """Every deployment that declares it."""
    reason: str
    decided: bool
    """Whether a person chose the owner."""
    usd: Decimal | None


class CloudCrossing(BaseModel):
    """Data that goes from one cloud to another."""

    source: ProviderName
    target: ProviderName
    gb_per_month: float
    adds_ms: float | None
    """The round trip between them; null when a region is not known."""
    usd: Decimal | None
    """What it costs a month; null when a price is missing."""


class DeploymentsOut(BaseModel):
    """The deployments of the newest scan on a branch, and how they fit together."""

    scan_id: uuid.UUID | None
    """The scan they were read in; null for a project without one."""
    number: int | None
    read_at: datetime | None
    version: int
    """Version of the settings, also in the ``ETag``."""
    settings: SystemSettingsBody
    deployments: list[DeploymentOut]
    overlaps: list[OverlapOut]
    crossings: list[CloudCrossing]
    shared_usd: Decimal | None
    """What belongs to no single deployment: free allowances (negative) and charges for the
    whole account. With the live deployments and the crossings it adds up to ``total_usd``."""
    total_usd: Decimal | None
    """The live system: copies left out, overlaps counted once."""


class CopyOut(BaseModel):
    """A test or staging copy: a system of its own, never added to the live one."""

    name: str
    framework: Framework
    copy_of: str | None
    total_usd: Decimal | None
    """Null when no part of it has a price."""
    coverage: float
    resources: int
    capacity: Capacity | None
    """What it holds under the project's load; null without load definitions."""


class FlowInput(BaseModel):
    """One number of the load definition that the flow follows."""

    name: str
    title: str
    value: float
    default: float
    unit: str | None = None


class FlowHop(BaseModel):
    """One thing an action sets off, or one crossing between clouds."""

    id: str
    parent: str | None
    """The hop that set it off."""
    level: int
    """How deep it is, from 0."""
    kind: Literal["resource", "crossing"]
    action: str
    """The action it belongs to: the one asked for, or one that this sets off."""
    address: str | None
    """The resource, the first of several like ones, or null for a crossing."""
    addresses: list[str]
    """All of the like ones."""
    label: str
    deployment: str | None
    provider: ProviderName | None
    calls: float
    """How many times it happens for one event of the action."""
    per_s: float
    """How many times a second, at the peak."""
    detail: str
    """What is sent or done, in a few words."""
    used: float | None
    """Share of its fullest limit in use at the peak, by everything; 1 is full."""
    own_used: float | None
    """The part of ``used`` that this hop brings."""
    limit: Limit | None
    adds_ms: float | None
    """Time it adds to the answer, for a crossing or a waited step."""
    waits: bool
    """Whether the user waits for it."""
    usd: Decimal | None
    """The action's share of what it costs a month; null when that is not known."""
    fixed: bool = False
    """It costs the same however busy it is."""


class FlowOut(BaseModel):
    """One action, followed through every deployment and cloud it touches."""

    action: str
    title: str
    actions: list[str]
    """Every action of the load definition."""
    scale: float
    per_s: float
    """How often the action happens at the peak."""
    inputs: list[FlowInput]
    hops: list[FlowHop]
    total_usd: Decimal
    calls_per_s: float
    """Everything it sets off together, a second."""
    waited_ms: float | None
    """How long whoever started it waits when nothing queues; null when it is not said."""
    answer: ActionLatency | None = None
    """How long its answers take at the peak, queues included; null when nobody waits for it, and
    when the flow is asked for at another ``scale``."""
    over: list[str]
    """Ids of the hops over their limit, the fullest first."""
    unpriced: list[str]
    """Names of what has a part without a known price."""
    notes: list[str] = []


__all__ = [
    "AuthorOut",
    "Change",
    "ChangeCode",
    "ChangeDiagram",
    "CloudCrossing",
    "CodeFile",
    "CodeHunk",
    "CodeLine",
    "ComparisonState",
    "CopyOut",
    "DeploymentOut",
    "DeploymentUse",
    "DeploymentsOut",
    "DiagramEdge",
    "DiagramNode",
    "EventKind",
    "FlowHop",
    "FlowInput",
    "FlowOut",
    "MergeConflictOut",
    "NodeStatus",
    "OverlapChoice",
    "OverlapOut",
    "ResourceVersionOut",
    "ScanCounts",
    "SystemSettingsBody",
]
