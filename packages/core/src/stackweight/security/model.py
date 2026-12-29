"""What the security map holds: the running cloud as it was read, and what it shows on the code.

:class:`LiveCloud` is the small part of cloudg's output that the map needs. It is what the command
line sends to a server, so it holds no setting that could be a secret: names, identifiers, firewall
rules, findings in words, and the few settings that ``kinds.yaml`` lists.

:class:`SecurityMap` is the answer: each resource of the code with what runs for it, who can reach
it now, what the scanners found, the ways an attacker could take, and where the running cloud
differs from the code.
"""

from __future__ import annotations

import gzip
import json
from datetime import date, datetime
from typing import Annotated, Final, Literal, Self

from pydantic import BaseModel, ConfigDict, StringConstraints

from stackweight.access.model import AccessOrigin, ReachLevel

__all__ = [
    "ACTIONS",
    "LIVE_FORMAT",
    "SEVERITIES",
    "Accepted",
    "AcceptedProblem",
    "Action",
    "Difference",
    "DriftOrigin",
    "Gate",
    "LiveAccount",
    "LiveAlert",
    "LiveApplied",
    "LiveChange",
    "LiveCloud",
    "LiveFilter",
    "LiveFinding",
    "LiveLogs",
    "LiveNetworkRule",
    "LivePath",
    "LiveResource",
    "LiveRule",
    "LiveStep",
    "LiveSubnet",
    "LiveVisits",
    "MapFinding",
    "MapPath",
    "MapStep",
    "NotInCode",
    "RiskSeverity",
    "Running",
    "SecurityCounts",
    "SecurityMap",
    "SecurityProblem",
    "Verdict",
]

LIVE_FORMAT: Final = 1
"""The version of :class:`LiveCloud`. A newer one is refused by an older reader."""

type RiskSeverity = Literal["critical", "high", "medium", "low", "info"]
SEVERITIES: Final[tuple[RiskSeverity, ...]] = ("critical", "high", "medium", "low", "info")

type Verdict = Literal["holds", "refuted", "unsettled", "unchecked"]
"""Whether what another tool says holds against the facts."""

type DriftOrigin = Literal["by_hand", "not_applied", "both"]
"""Who a difference comes from: the running cloud changed, the code did, or both."""

type Action = Literal["now", "soon", "look", "fine"]
ACTIONS: Final[tuple[Action, ...]] = ("now", "soon", "look", "fine")

_Id = Annotated[str, StringConstraints(min_length=1, max_length=2048)]
_Name = Annotated[str, StringConstraints(max_length=512)]
_Text = Annotated[str, StringConstraints(max_length=4000)]
type _Setting = bool | int | float | _Name | None


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


# -- the running cloud, as it was read ----------------------------------------------------------


class LiveAccount(_Model):
    """An account, a subscription or a project that was read.

    Attributes:
        provider: ``aws``, ``azure`` or ``gcp``.
        id: Its number or name; ``None`` when cloudg does not say.
        regions: The regions that were read; empty when all of them were, or nobody says.
        steps: The steps of the reading that worked, by their name in cloudg. ``None`` when the
            file does not say, so nothing can be called missing.
        failed: The steps that did not work, or only in part.
    """

    provider: Literal["aws", "azure", "gcp"]
    id: _Name | None = None
    regions: list[_Name] = []
    steps: list[_Name] | None = None
    failed: list[_Name] = []


class LiveRule(_Model):
    """One rule of a running firewall that lets traffic in.

    Attributes:
        source: An address range, the id of a firewall, or a name such as ``Internet``.
        kind: What ``source`` is.
        ports: ``443``, ``8080-8090`` or ``all``.
        protocol: ``tcp``, ``udp``, ``icmp`` or ``all``, or its number.
        ranges: The address ranges behind the name of a list of addresses; ``None`` when they were
            not read.
    """

    source: _Id
    kind: Literal["address", "group", "service"]
    ports: _Name = "all"
    protocol: _Name = "all"
    ranges: tuple[_Name, ...] | None = None


class LiveNetworkRule(_Model):
    """One rule of a list that is looked at in order: the first that fits counts.

    Attributes:
        some: Whether it is only for some of the machines behind the list, and cloudg does not say
            whether this one is among them.
    """

    allow: bool
    source: _Id
    ports: _Name = "all"
    protocol: _Name = "all"
    some: bool = False


class LiveWall(_Model):
    """A list of rules that all traffic to a resource has to get through.

    Attributes:
        name: What it guards: the ``network`` around the resource, or itself (``firewall``).
        what: What people call it, as the start of a sentence: ``its firewall (web)``.
        rules: The rules in their order. What fits none of them is stopped. ``None`` when they
            were not read.
    """

    name: Literal["network", "firewall"]
    what: _Name
    rules: list[LiveNetworkRule] | None = None


class LiveDoor(_Model):
    """One way in to a resource, with everything that is on it.

    Attributes:
        name: What ``address`` is about: a public address, or a setting that lets people in.
        address: Whether the way starts at a public address; ``None`` when that was not read.
        address_note: The same in words.
        route: Whether the network sends the replies back to the internet.
        route_note: The same in words; nothing when there is no choice.
        walls: The lists of rules on the way. All of them have to let traffic in.
        listens: The ports that lead somewhere; ``None`` when every port does.
        listens_note: What was not read, when the ports are not known.
        family: The kind of address.
    """

    name: Literal["address", "setting"] = "address"
    address: bool | None = None
    address_note: _Name
    route: bool | None = True
    route_note: _Name | None = None
    walls: list[LiveWall] = []
    listens: _Name | None = None
    listens_note: _Name | None = None
    family: Literal["v4", "v6"] = "v4"


class LiveFilter(_Model):
    """A web firewall: it looks into every request, after the network let it in.

    Attributes:
        name: What people call it.
        blocks: Whether it stops what none of its rules allows; ``None`` when that was not read.
    """

    name: _Name
    blocks: bool | None = None


class LiveSubnet(_Model):
    """What decides whether traffic gets in and out of a subnet.

    Attributes:
        id: The subnet.
        network: The network it is a part of.
        cidr: Its addresses.
        outside: The kinds of address with a route to an internet gateway: ``v4``, ``v6``.
            ``None`` when its route table was not read.
        inbound: The rules for traffic coming in; ``None`` when they were not read.
        outbound: The rules for the replies going out.
        blocked: Whether the network's Block Public Access stops what the internet gateway lets
            in. Nothing when the file is of a cloudg that does not look for it.
    """

    id: _Id
    network: _Id | None = None
    cidr: _Name | None = None
    outside: list[Literal["v4", "v6"]] | None = None
    inbound: list[LiveNetworkRule] | None = None
    outbound: list[LiveNetworkRule] | None = None
    blocked: Literal["yes", "no", "unread"] | None = None


class LiveResource(_Model):
    """A resource that runs.

    Attributes:
        id: Its ARN, Azure resource id or Google Cloud name.
        kind: Its kind, as a key of ``kinds.yaml``: ``aws/ec2:instance``. Another kind is kept only
            when a finding or a path names it.
        name: What people call it.
        region: Where it runs; ``global`` when it has no region.
        account: The account it is in.
        labels: The tags that tell where it comes from: its name, and the CloudFormation stack.
        settings: The settings of ``kinds.yaml`` that both sides know.
        exposed: Whether cloudg marks it as open to the internet.
        public_address: Whether it has a public address; ``None`` when cloudg does not say.
        sixth_address: Whether it has an IPv6 address; ``None`` when cloudg does not say.
        subnets: The subnets it is in, by id; empty when it is in none, or cloudg does not say.
        listens: The ports it listens on, such as ``80, 443``; ``None`` when cloudg does not say.
        filter: The web firewall in front of it.
        sends_to: Where a load balancer sends traffic, by id, and on which ports.
        groups: The firewalls in front of it, by id. One that was not read is in no other place.
            ``None`` when cloudg does not say.
        rules: What it lets in, when it is a firewall itself; ``None`` for anything else.
        cards: Its network cards, by the short id that a flow log has: ``eni-0a1b2c3d``.
        doors: The ways in, on Azure and Google Cloud, and on AWS those that a setting decides
            about; ``None`` when they were not worked out.
        policies: The permission policies of a role, by name; ``None`` for anything else.
        admin: Whether it is a role that may do everything.
        links: The ids of what it is connected to.
        holder: What made it and looks after it, when that is no person: an auto scaling group, a
            cluster, the provider itself.
    """

    id: _Id
    kind: _Name
    name: _Name
    region: _Name = "global"
    account: _Name | None = None
    labels: dict[_Name, _Name] = {}
    settings: dict[_Name, _Setting] = {}
    exposed: bool = False
    public_address: bool | None = None
    sixth_address: bool | None = None
    subnets: list[_Id] = []
    listens: _Name | None = None
    filter: LiveFilter | None = None
    sends_to: dict[_Id, _Name] = {}
    groups: list[_Id] | None = None
    rules: list[LiveRule] | None = None
    cards: list[_Name] = []
    doors: list[LiveDoor] | None = None
    policies: list[_Name] | None = None
    admin: bool = False
    links: list[_Id] = []
    holder: _Name | None = None


class LiveFinding(_Model):
    """Something a scanner found, in its own words. What it quotes as evidence is left out."""

    severity: RiskSeverity
    title: _Text
    advice: _Text | None = None
    tool: _Name
    code: _Name | None = None
    resource: _Id | None = None


class LiveStep(_Model):
    """One resource on a way that an attacker could take, and how it is reached.

    Attributes:
        id: The resource, or a name such as ``internet``.
        name: What people call it.
        how: What the step before does to get here, in words; ``None`` at the start.
        sure: Whether the step holds without a condition that nobody checked.
    """

    id: _Id
    name: _Name
    how: _Text | None = None
    sure: bool = True


class LivePath(_Model):
    """A way from the outside, or from an identity, to something worth having.

    Attributes:
        id: cloudg's id of it, the same in every run.
        score: From 0 to 10; it ranks the ways and is no probability.
        target: What kind of thing is at its end, in cloudg's words: ``data_store``.
    """

    id: _Name
    score: float
    target: _Name
    steps: list[LiveStep]


class LiveApplied(_Model):
    """What a Terraform state remembers of a resource from the last time the code was applied.

    Nothing else is taken from a state, which holds passwords as well.

    Attributes:
        settings: The settings of ``kinds.yaml``, by their name in the code.
        rules: What the code let into a firewall, each rule with a resource of its own. A rule for
            another firewall names its address in the code.
        inline: The rules noted with the firewall itself. When the code gives it none, Terraform
            writes down here whatever it found, so they do not say who made them.
        policies: The policies that the code gave a role, by name.
        seen: Those noted with the role itself, like ``inline``.
    """

    settings: dict[_Name, _Setting] = {}
    rules: list[LiveRule] = []
    inline: list[LiveRule] = []
    policies: list[_Name] = []
    seen: list[_Name] = []


class LiveVisits(_Model):
    """Connections from the internet that got in on one port, as a log counts them.

    Attributes:
        resource: What they got to.
        log: ``flow`` for a network's flow log, ``requests`` for a load balancer's own log.
        port: Such as ``22`` or ``udp 53``.
        visits: How many there were.
        sources: From how many addresses. The addresses are not kept.
        first: When the first one started.
        last: When the last one ended.
    """

    resource: _Id
    log: Literal["flow", "requests"]
    port: _Name
    visits: int
    sources: int
    first: datetime
    last: datetime


class LiveChange(_Model):
    """A change that somebody made, as the log of the cloud's own calls has it.

    Attributes:
        resource: What was changed.
        what: The call, such as ``AuthorizeSecurityGroupIngress``.
        by: Who made it: a user, a role with the name of its session, or a service.
        at: When.
        settings: The names of what the call set, without the values.
        policy: The policy it is about.
        rules: The firewall rules it is about.
    """

    resource: _Id
    what: _Name
    by: _Name
    at: datetime
    settings: list[_Name] = []
    policy: _Name | None = None
    rules: list[LiveRule] = []


class LiveAlert(_Model):
    """What a rule of GVA's own says about the logs, for everybody it is about together.

    Attributes:
        code: The rule.
        severity: How bad GVA takes it to be.
        title: What happened, in the words of the rule.
        times: How many different people, machines or sources it is about.
        by: The users and roles among them, by name. Addresses are not kept.
    """

    code: _Name
    severity: RiskSeverity
    title: _Name
    times: int
    by: list[_Name] = []


class LiveLogs(_Model):
    """What logs add up to. The logs themselves are not kept.

    Attributes:
        first: The time of the first record.
        last: The time of the last one.
        kinds: The kinds of log that were read.
        records: How many records there were.
        whole: Whether everything was read, and no limit ended it before.
        watched: From when to when a log looked at each resource, also when nobody came.
        visits: Who got in.
        changes: Who changed what.
        alerts: What the rules of GVA say.
    """

    first: datetime
    last: datetime
    kinds: list[_Name] = []
    records: int = 0
    whole: bool = True
    watched: dict[_Id, tuple[datetime, datetime]] = {}
    visits: list[LiveVisits] = []
    changes: list[LiveChange] = []
    alerts: list[LiveAlert] = []


class Accepted(_Model):
    """A problem that somebody looked at and leaves as it is.

    It holds for the problem as it was then: with other words, which is what another port or another
    resource makes of it, or when it is more pressing now, it is a problem again.

    Attributes:
        key: The problem's key.
        title: Its title then.
        action: What there was to do about it then.
        reason: Why it may stay.
        until: The last day on which it may; ``None`` for as long as nothing changes.
        with_code: Whether it is in the file next to the code, where it is taken back too.
    """

    key: _Name
    title: _Text
    action: Action
    reason: Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=500)]
    until: date | None = None
    with_code: bool = False


class LiveCloud(_Model):
    """The running cloud, as cloudg read it.

    Attributes:
        format: The version of this format.
        tool: What read it.
        read_at: When it was read.
        accounts: What was read.
        resources: What runs.
        subnets: The networks that the resources are in.
        findings: What the scanners found.
        paths: The ways an attacker could take, the most likely first.
        paths_read: Whether cloudg looked for such ways at all.
        missed: What a full scan was asked to look at and could not, in words.
        others: How many resources of kinds that the map does not know were left out.
        addresses: The running resource of an address of the code, by its id, where a Terraform
            state said so.
        applied: What the state remembers of each address; ``None`` when no state was given.
        logs: What logs say; ``None`` when none were read.
        older: Whether it was read by cloudg 1.0.2 or older, which leaves out what decides some of
            the answers.
        accepted: The problems that the file next to the code leaves as they are. It is sent with
            a reading, so that the terminal and the web app go by one list.
    """

    format: Literal[1] = LIVE_FORMAT
    tool: _Name = "cloudg"
    read_at: datetime
    accounts: list[LiveAccount] = []
    resources: list[LiveResource] = []
    subnets: list[LiveSubnet] = []
    findings: list[LiveFinding] = []
    paths: list[LivePath] = []
    paths_read: bool = False
    missed: list[_Name] = []
    others: int = 0
    addresses: dict[_Id, _Id] = {}
    applied: dict[_Id, LiveApplied] | None = None
    logs: LiveLogs | None = None
    older: bool = False
    accepted: list[Accepted] = []

    def packed(self) -> bytes:
        """Return it as compressed JSON, for sending and keeping, without its defaults."""
        held = {"format": self.format, **self.model_dump(mode="json", exclude_defaults=True)}
        raw = json.dumps(held, separators=(",", ":")).encode("utf-8", "surrogatepass")
        return gzip.compress(raw, 6, mtime=0)

    @classmethod
    def unpacked(cls, packed: bytes) -> Self:
        """Return what :meth:`packed` made."""
        return cls.model_validate_json(gzip.decompress(packed))


# -- the map ------------------------------------------------------------------------------------


class Gate(_Model):
    """One thing that has to be open for the internet to reach a resource.

    Attributes:
        name: What it is: its public ``address``, the ``route`` of its subnet, the ``network``
            rules of its subnet, the ``firewall`` in front of it, what it ``listens`` on, a
            web ``filter`` in front of it, or a ``setting`` of a service that has no network of
            its own.
        state: ``unknown`` when it was not read. That is never taken for closed.
        ports: The ports that get through.
        note: What was found, in words.
        source: Who says so: the running cloud, cloudg's own judgement, or the code where the
            running cloud does not say.
    """

    name: Literal["address", "route", "network", "firewall", "listens", "filter", "setting"]
    state: Literal["open", "closed", "unknown"]
    ports: str | None = None
    note: str
    source: Literal["live", "cloudg", "code"] = "live"


class Running(_Model):
    """What runs for one resource of the code.

    Attributes:
        address: The resource of the code.
        state: ``running``; ``missing`` when cloudg looked where it should be and it is not there;
            ``unsure`` when nothing says which running resource it is, or cloudg did not look.
        why: Why it is unsure, in words.
        id: The running resource.
        name: What people call it.
        found_by: How the two were matched: by the Terraform ``state``, by the CloudFormation
            ``stack``, by ``name``, or by ``links`` to resources that were matched already.
        internet: Whether the internet can reach it now, straight.
        ports: The ports that are open to the internet, such as ``22, 443``.
        because: Why the answer is what it is, in a sentence.
        gates: What was looked at for the answer, in the order that traffic passes it.
        through: The load balancers that the internet reaches it through, by their address in the
            code or their name.
        disputed: What another tool says that this answer contradicts.
        code_level: The widest origin that the code lets in; ``None`` when the code does not say.
        lets_in: What its firewalls let in now.
        findings: How many findings it has of each severity.
        differs: Whether it differs from the code.
        on_path: Whether it is on a way that an attacker could take.
        used: What the logs say about connections from the internet to it.
    """

    address: str
    state: Literal["running", "missing", "unsure"]
    why: str | None = None
    id: str | None = None
    name: str | None = None
    found_by: Literal["state", "stack", "name", "links"] | None = None
    internet: Literal["yes", "no", "unknown"] = "unknown"
    ports: str | None = None
    because: str | None = None
    gates: list[Gate] = []
    through: list[str] = []
    disputed: str | None = None
    code_level: ReachLevel | None = None
    lets_in: list[AccessOrigin] = []
    findings: dict[RiskSeverity, int] = {}
    differs: bool = False
    on_path: bool = False
    used: str | None = None


class Difference(_Model):
    """One way in which the running cloud differs from the code.

    Attributes:
        kind: ``exposed`` (the internet reaches it, and the code says that it cannot), ``opened``
            (a firewall lets in something that the code does not), ``closed`` (the code lets in
            something that the firewall does not), ``missing``, ``not_in_code`` or ``changed`` (a
            setting has another value).
        severity: How much it matters.
        address: The resource of the code; ``None`` for something that is not in the code.
        id: The running resource.
        name: What people call the running resource.
        message: What differs, in a sentence.
        setting: The setting, for ``changed``.
        in_code: Its value in the code.
        running: Its value in the running cloud.
        affects: Resources of the code behind a firewall that was opened.
        ports: The ports that were opened or closed.
        source: Who a rule lets in, as an address range or a name.
        origin: Where the difference comes from, when a Terraform state tells: ``by_hand`` (the
            cloud changed after the code was applied), ``not_applied`` (the code changed since), or
            ``both``.
        by: Who made the change, when a log says.
        at: When they made it.
    """

    kind: Literal["exposed", "opened", "closed", "missing", "not_in_code", "changed"]
    severity: RiskSeverity
    address: str | None = None
    id: str | None = None
    name: str | None = None
    message: str
    setting: str | None = None
    in_code: str | None = None
    running: str | None = None
    affects: list[str] = []
    ports: str | None = None
    source: str | None = None
    origin: DriftOrigin | None = None
    by: str | None = None
    at: datetime | None = None


class MapFinding(_Model):
    """A finding, with the resource of the code it is about.

    Attributes:
        verdict: Whether it holds against what was read: ``holds``, ``refuted``, ``unsettled``
            when something was not read, or ``unchecked`` when it is about something else.
        why: Why it was refuted or is not settled.
    """

    severity: RiskSeverity
    title: str
    advice: str | None = None
    tool: str
    code: str | None = None
    address: str | None = None
    name: str | None = None
    verdict: Verdict = "unchecked"
    why: str | None = None


class MapStep(_Model):
    """A step of an attacker's way, with the resource of the code it is at."""

    name: str
    address: str | None = None
    how: str | None = None


class MapPath(_Model):
    """A way that an attacker could take, over the resources of the code.

    Attributes:
        verdict: Whether it holds against what was read, step by step. It is as sure as its
            weakest step.
        why: Why it was refuted or is not settled.
    """

    id: str
    score: float
    severity: RiskSeverity
    target: str
    steps: list[MapStep]
    verdict: Verdict = "unchecked"
    why: str | None = None


class NotInCode(_Model):
    """Something that runs beside the code's own resources and is not in it.

    Attributes:
        beside: The resources of the code it is connected to.
    """

    id: str
    name: str
    type: str
    region: str
    internet: Literal["yes", "no", "unknown"] = "unknown"
    ports: str | None = None
    because: str | None = None
    beside: list[str] = []


class SecurityProblem(_Model):
    """Everything that comes from one cause, as one thing to look at.

    Attributes:
        key: The same in every reading while the cause is there.
        action: What to do about it: ``now``, ``soon``, ``look`` (at it, and decide) or ``fine``
            (nothing gets through as it is).
        title: What is wrong, in a sentence.
        sure: Whether everything that decides was read.
        missing: What was not read, when it is not sure.
        why: Why it matters, or why it does not.
        fix: What puts it right.
        breaks: What of this stack stops working when that is done, unless it gets a rule of its own
            first.
        keeps: Who of this stack still gets in afterwards, when somebody uses it.
        origin: Where it comes from, as for a difference.
        resources: The resources of the code it is about.
        names: What it is about that is not in the code.
        differences: Its lines in the map's ``differences``, counted from 0.
        findings: Its lines in ``findings``.
        paths: Its lines in ``paths``.
    """

    key: str
    action: Action
    title: str
    sure: bool = True
    missing: list[str] = []
    why: list[str] = []
    fix: str | None = None
    breaks: list[str] = []
    keeps: str | None = None
    origin: DriftOrigin | None = None
    resources: list[str] = []
    names: list[str] = []
    differences: list[int] = []
    findings: list[int] = []
    paths: list[int] = []


class AcceptedProblem(_Model):
    """A problem that is there and accepted, with why."""

    problem: SecurityProblem
    reason: str
    until: date | None = None
    with_code: bool = False


class SecurityCounts(_Model):
    """The map in numbers.

    Attributes:
        elsewhere: What runs in the same accounts with no connection to the code's resources.
        refuted: Findings and ways of other tools that do not hold. They are not in ``findings``.
        expected: What runs without being in the code, as it should: machines of a scaling group,
            and what a cluster or the provider makes by itself.
        problems: How many problems there are for each thing to do.
    """

    in_code: int = 0
    running: int = 0
    missing: int = 0
    unsure: int = 0
    open: int = 0
    differences: int = 0
    not_in_code: int = 0
    elsewhere: int = 0
    refuted: int = 0
    expected: int = 0
    findings: dict[RiskSeverity, int] = {}
    problems: dict[Action, int] = {}


class SecurityMap(_Model):
    """The running cloud over the map from the code.

    ``problems`` has none that somebody accepted; those are in ``accepted``, and are not counted.
    """

    read_at: datetime
    tool: str
    accounts: list[LiveAccount] = []
    counts: SecurityCounts = SecurityCounts()
    problems: list[SecurityProblem] = []
    accepted: list[AcceptedProblem] = []
    resources: list[Running] = []
    differences: list[Difference] = []
    findings: list[MapFinding] = []
    paths: list[MapPath] = []
    paths_read: bool = False
    not_in_code: list[NotInCode] = []
    alerts: list[LiveAlert] = []
    gaps: list[str] = []

    def of(self, address: str) -> Running | None:
        """Return what runs for a resource of the code."""
        return next((r for r in self.resources if r.address == address), None)
