"""What the access map holds.

Everything here is read from the stack's own rules. A rule that could not be read is
``unknown``: it is never counted as open or as closed.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict

from stackweight.private_access import AccessService

__all__ = [
    "AccessMap",
    "AccessOrigin",
    "Finding",
    "OriginKind",
    "PathCheck",
    "PrivateWay",
    "Reach",
    "ReachLevel",
    "RolePermission",
]

type OriginKind = Literal[
    "internet", "cloudflare", "cloudfront", "addresses", "network", "group", "service", "unknown"
]
type ReachLevel = Literal[
    "internet", "cloudflare", "cloudfront", "addresses", "network", "closed", "unknown"
]


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class AccessOrigin(_Model):
    """Who a rule lets in.

    Attributes:
        kind: ``internet`` (any address), ``cloudflare`` or ``cloudfront`` (only that network's
            published addresses), ``addresses`` (named public addresses), ``network``
            (private addresses), ``group`` (members of a security group), ``service`` (a named
            cloud service) or ``unknown``.
        name: The addresses, the group's address in the stack, or why it is not known.
        ports: The ports, such as ``443``, ``8080-8090`` or ``all``.
        via: The address of the rule or group that says so.
    """

    kind: OriginKind
    name: str | None = None
    ports: str = "all"
    via: str | None = None


class Reach(_Model):
    """How far a resource can be reached from.

    Attributes:
        address: The resource.
        level: The widest origin that can really connect. A resource without a public address
            is at most ``network``, whatever its rules say.
        public_address: Whether it has a public address or endpoint; ``None`` when not known.
        origins: What its rules let in.
        front: Addresses of what stands in front of it (a proxied DNS record, a CDN).
    """

    address: str
    level: ReachLevel
    public_address: bool | None = None
    origins: list[AccessOrigin] = []
    front: list[str] = []


class RolePermission(_Model):
    """What a compute resource may do through its role.

    Attributes:
        holder: The compute resource.
        role: The role, service account or binding that gives it.
        effect: ``allow`` or ``deny``.
        actions: Actions as the policy names them, such as ``s3:GetObject``.
        targets: Resources of the stack the statement covers.
        resource: The resource text of the statement when it is not a resource of the stack.
        known: ``False`` when the policy's text could not be read; ``actions`` is then empty.
        policy: Where the statement comes from.
    """

    holder: str
    role: str
    effect: Literal["allow", "deny"] = "allow"
    actions: list[str] = []
    targets: list[str] = []
    resource: str | None = None
    known: bool = True
    policy: str | None = None


class Finding(_Model):
    """Something in the rules worth a look, in plain words."""

    code: Literal[
        "origin_open",
        "admin_port_open",
        "database_open",
        "wildcard_permission",
        "path_not_allowed",
        "no_way_out",
    ]
    severity: Literal["warning", "info"]
    address: str
    message: str
    related: list[str] = []


class PathCheck(_Model):
    """Whether the rules let one resource use another.

    Attributes:
        source: The caller.
        target: What it calls.
        network: Whether a network rule lets the connection through; ``None`` when no network
            rule applies, as for a service reached over its own API.
        permission: Whether a policy allows the call; ``None`` when the service does not ask
            for one.
        reason: Why the answer is ``no`` or ``unknown``.
    """

    source: str
    target: str
    network: Literal["yes", "no", "unknown"] | None = None
    permission: Literal["yes", "no", "unknown"] | None = None
    reason: str | None = None

    @property
    def allowed(self) -> Literal["yes", "no", "unknown"]:
        """The two answers together: one ``no`` is a no, then one ``unknown`` is unknown."""
        answers = {self.network, self.permission}
        return "no" if "no" in answers else "unknown" if "unknown" in answers else "yes"


class PrivateWay(_Model):
    """A way into the network that is not open to the internet.

    Attributes:
        service: The service that lets people in: ``twingate``, ``tailscale`` or ``cloudflare``.
        address: The resource that says so, or what runs the service's program.
        who: Groups, people or accounts that may use it, by name.
        reaches: The address, name or range it leads to, as the code has it.
        ports: The ports it leads to, or ``all``.
        targets: Resources of the stack at that address or in that range.
        runs_on: Machines and containers of the stack that run the service's program.
        note: What the code leaves open, in plain words.
    """

    service: AccessService
    address: str
    who: list[str] = []
    reaches: str | None = None
    ports: str = "all"
    targets: list[str] = []
    runs_on: list[str] = []
    note: str | None = None


class AccessMap(_Model):
    """The access map of a stack: reach by address, private ways in, permissions and findings."""

    reach: list[Reach] = []
    private: list[PrivateWay] = []
    permissions: list[RolePermission] = []
    findings: list[Finding] = []

    def reach_of(self, address: str) -> Reach | None:
        """Return the reach of one resource, or ``None`` when the map does not cover it."""
        return next((r for r in self.reach if r.address == address), None)
