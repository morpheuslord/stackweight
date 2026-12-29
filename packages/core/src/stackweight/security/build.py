"""Lay the running cloud over the map from the code."""

from __future__ import annotations

import dataclasses
import functools
import operator
import re
from collections import Counter
from collections.abc import Mapping, Sequence
from datetime import UTC, date, datetime
from typing import Final

from stackweight.access import access_map
from stackweight.access.model import AccessOrigin
from stackweight.access.origins import address_origins
from stackweight.access.reader import GraphReader
from stackweight.graph.build import StackGraph
from stackweight.models.resource import Resource
from stackweight.security import problems as grouped
from stackweight.security.claims import CARDS, Claims
from stackweight.security.code_rules import rules_in
from stackweight.security.drift import Sides, differences, left_alone, older_state
from stackweight.security.evidence import moment
from stackweight.security.gates import Doors, Verdict
from stackweight.security.kinds import kinds, kinds_of_type
from stackweight.security.match import Matches, match
from stackweight.security.model import (
    SEVERITIES,
    Accepted,
    LiveAccount,
    LiveAlert,
    LiveCloud,
    LiveFinding,
    LiveResource,
    MapFinding,
    MapPath,
    MapStep,
    NotInCode,
    RiskSeverity,
    Running,
    SecurityCounts,
    SecurityMap,
)
from stackweight.security.ports import NO_PORT, Ports
from stackweight.security.worth import Worth

__all__ = ["security_map"]

_WHOLE: Final[Mapping[str, tuple[str, ...]]] = {
    "azure": ("azure_full", "resources"),
    "gcp": ("gcp_full",),
}
"""The steps of cloudg that list everything of a provider at once."""


_NO_DOOR: Final = frozenset(
    {
        *("aws/ec2:vpc", "aws/ec2:subnet", "aws/ec2:route-table", "aws/ec2:internet-gateway"),
        *("aws/ec2:natgateway", "aws/ec2:elastic-ip", "aws/ec2:transit-gateway"),
        *("aws/iam:role", "aws/iam:policy", "aws/iam:user", "aws/iam:instance-profile"),
        *("azure/microsoft.network/virtualnetworks", "azure/microsoft.network/publicipaddresses"),
        *("azure/microsoft.network/virtualnetworks/subnets", "gcp/compute.googleapis.com/Network"),
        "gcp/compute.googleapis.com/Subnetwork",
    }
)
"""What nobody connects to: cloudg marks an internet gateway as open, since it leads outside."""


_OLDER: Final = (
    "This was read by cloudg 1.0.2 or older. "
    "The map works with it, but knows less than with a newer one:"
)
_LEFT_OUT: Final[Mapping[str, str]] = {
    "aws": (
        "who gets in to buckets, queues and functions is cloudg's own word here, and where a "
        "network has Block Public Access, what is shown as open may be closed."
    ),
    "azure": "the own firewalls of databases, Redis, Service Bus and Event Hubs are not known.",
    "gcp": (
        "firewall policies, who is in an instance group and the DNS address of a cluster are not "
        "known."
    ),
}
_TOO_OLD: Final = re.compile(
    r"own firewall|firewall policy|sends to it|DNS address|IPv6|policy lets in|access policy"
)
"""What is not known because the file does not say it, in the words of the gates."""


def security_map(
    graph: StackGraph,
    live: LiveCloud,
    accepted: Sequence[Accepted] = (),
    today: date | None = None,
    worth: Mapping[str, Worth] | None = None,
) -> SecurityMap:
    """Return the running cloud over the resources of ``graph``.

    Args:
        graph: The stack, as :func:`~stackweight.graph.build.build_graph` makes it.
        live: The running cloud.
        accepted: The problems that somebody leaves as they are.
        today: The day for which they hold; the current one unless given.
        worth: What the estimate says that each resource costs and carries, by its address.
    """
    reader = GraphReader(graph)
    matches = match(reader, live)
    access = access_map(graph)[0]
    reach = {r.address: r for r in access.reach}
    sides = Sides(reader, live, matches, reach)
    internet = _Internet(sides)
    claims = Claims(live, internet.doors, internet.fronts)
    kept = [f for f in live.findings if claims.finding(f)[0] != "refuted"]
    ways = _paths(live, matches, claims)
    on_path = {s.address for p in ways if p.verdict != "refuted" for s in p.steps}
    counted: dict[str, Counter[RiskSeverity]] = {}
    for finding in kept:
        if finding.resource is not None:
            counted.setdefault(finding.resource, Counter())[finding.severity] += 1
    denied = {f.resource for f in live.findings if f not in kept}
    running = [
        _running(sides, r, internet, denied).model_copy(
            update={"on_path": r.address in on_path, "findings": _by_severity(sides, r, counted)}
        )
        for r in graph.resources.values()
        if r.mode == "managed" and r.derived_from is None and r.type in kinds_of_type()
    ]
    beside, elsewhere = _beside(sides, internet)
    found = sides.logs.authors(differences(sides, running, beside))
    differs = {d.address for d in found if d.address is not None}
    running = [
        r.model_copy(update={"differs": True}) if r.address in differs else r for r in running
    ]
    findings = _findings(live, matches, claims)
    held, left = grouped.without_accepted(
        grouped.problems(
            sides, running, beside, found, findings, ways, worth or {}, access.private
        ),
        _together(accepted, live.accepted),
        today or datetime.now(UTC).date(),
    )
    return SecurityMap(
        read_at=live.read_at,
        tool=live.tool,
        accounts=live.accounts,
        counts=_counts(running, kept, live).model_copy(
            update={
                "differences": len(found),
                "not_in_code": len(beside),
                "elsewhere": elsewhere,
                "expected": sum(
                    1 for r in live.resources if r.holder and r.id not in matches.by_id
                ),
                "problems": grouped.counts(held),
            }
        ),
        problems=held,
        accepted=left,
        resources=running,
        differences=found,
        findings=findings,
        paths=ways,
        paths_read=live.paths_read,
        not_in_code=beside,
        alerts=_alerts(live),
        gaps=[*_gaps(graph, live), *_older(sides), *_ignored(sides), *_logs(live)],
    )


def _alerts(live: LiveCloud) -> list[LiveAlert]:
    """Return what GVA's rules say about the logs, the worst first."""
    rows = live.logs.alerts if live.logs is not None else []
    return sorted(rows, key=lambda a: (SEVERITIES.index(a.severity), a.title))


def _together(own: Sequence[Accepted], sent: Sequence[Accepted]) -> list[Accepted]:
    """Return the one list of what may stay: the project's, and the file next to the code.

    Where both have a problem, the file counts, because it is reviewed with the code.
    """
    in_code = {a.key: a.model_copy(update={"with_code": True}) for a in sent}
    return [*(a for a in own if a.key not in in_code), *in_code.values()]


# -- each resource of the code -------------------------------------------------------------------


class _Internet:
    """Whether the internet reaches each running resource, straight or through a load balancer."""

    def __init__(self, sides: Sides) -> None:
        ways = Doors(sides.live)
        self.doors: dict[str, Verdict] = {}
        for item in sides.live.resources:
            reach = sides.reach.get(sides.matches.by_id.get(item.id, ""))
            found = ways.verdict(item, reach.public_address if reach is not None else None)
            if found is None and item.exposed and item.kind not in _NO_DOOR:
                note = f"{sides.live.tool} marks it as open to the internet, and nothing checked it"
                found = Verdict("unknown", note)
            if found is not None:
                if (
                    sides.live.older
                    and found.internet == "unknown"
                    and _TOO_OLD.search(found.because)
                ):
                    note = f"{found.because}, because only a cloudg newer than 1.0.2 writes it down"
                    found = dataclasses.replace(found, because=note)
                self.doors[item.id] = _settled(found, *sides.logs.lately(item.id))
        self.behind: dict[str, dict[str, Ports]] = {}
        for item in sides.live.resources:
            fronts = ways.behind(item) if item.kind == "aws/ec2:instance" else {}
            is_open = {i: p for i, p in fronts.items() if self.of(i).internet == "yes"}
            if is_open:
                self.behind[item.id] = is_open
        self.fronts = {
            i: functools.reduce(operator.or_, ports.values()) for i, ports in self.behind.items()
        }

    def of(self, identifier: str) -> Verdict:
        """Return the answer for a resource; nobody connects to a network or a role."""
        return self.doors.get(identifier) or Verdict("no", "nobody connects to it")


def _settled(found: Verdict, seen: Ports, last: datetime | None) -> Verdict:
    """Settle an open question with who got in: that a way was open is proven by its use."""
    ports = seen & found.maybe if found.maybe else seen
    if found.internet != "unknown" or not ports or last is None:
        return found
    note = f"somebody on the internet got in on {ports.text()}, last on {moment(last)}"
    return Verdict("yes", note, ports, found.maybe - ports, found.gates)


def _disputed(
    sides: Sides, live: LiveResource, door: Verdict, *, denied: bool, fronts: Ports
) -> str | None:
    """Return what somebody else says against a closed answer."""
    if door.internet != "no" or not door.gates:
        return None
    seen, last = sides.logs.lately(live.id)
    seen -= fronts  # a load balancer can pass a visitor's own address on
    if seen and last is not None:
        return (
            f"the logs show the internet getting in on {seen.text()} until {moment(last)}: it was "
            "closed since then, or something was not read right"
        )
    if live.exposed or denied:
        return f"{sides.live.tool} says that the internet reaches it"
    return None


def _by_severity(
    sides: Sides, resource: Resource, counted: Mapping[str, Counter[RiskSeverity]]
) -> dict[RiskSeverity, int]:
    live = sides.matches.live(resource.address)
    found = counted.get(live.id, Counter()) if live is not None else Counter[RiskSeverity]()
    return {s: found[s] for s in SEVERITIES if found[s]}


def _running(
    sides: Sides, resource: Resource, internet: _Internet, denied: set[str | None]
) -> Running:
    reach = sides.reach.get(resource.address)
    level = reach.level if reach is not None else None
    found = sides.matches.by_address.get(resource.address)
    if found is None:
        why = _why_unsure(sides, resource)
        return Running(
            address=resource.address,
            state="unsure" if why else "missing",
            why=why,
            code_level=level,
        )
    live, by = found
    door = internet.of(live.id)
    return Running(
        address=resource.address,
        state="running",
        id=live.id,
        name=live.name,
        found_by=by,
        internet=door.internet,
        ports=door.ports.text() or None,
        because=door.because if live.id in internet.doors else None,
        gates=list(door.gates),
        through=[_name_of(sides, i) for i in internet.behind.get(live.id, ())],
        disputed=_disputed(
            sides,
            live,
            door,
            denied=live.id in denied,
            fronts=internet.fronts.get(live.id, NO_PORT),
        ),
        used=sides.logs.said(live.id, resource.address, door.ports.text() or None),
        code_level=level,
        lets_in=_lets_in(sides, live),
    )


def _name_of(sides: Sides, identifier: str) -> str:
    known = sides.matches.by_id.get(identifier)
    return known or next(r.name for r in sides.live.resources if r.id == identifier)


def _why_unsure(sides: Sides, resource: Resource) -> str | None:
    """Return why nobody can say that a resource is missing; ``None`` when it is."""
    several = sides.matches.several.get(resource.address)
    if several:
        return f"{several} running resources could be it, and nothing tells which one is"
    accounts = [a for a in sides.live.accounts if a.provider == resource.provider]
    if resource.type.startswith("kubernetes_"):
        steps = [s for a in sides.live.accounts for s in a.steps or []]
        if not any(s.startswith("kubernetes:") for s in steps):
            return "cloudg did not read what runs in the cluster"
    elif not accounts:
        return "cloudg did not read this provider"
    elif why := next((w for a in accounts if (w := _not_read(sides, resource, a))), None):
        return why
    if resource.conditional:
        return "the code only makes it under a condition"
    if resource.address not in sides.matches.named and _some_free(sides, resource):
        return "it has no name in the code, and nothing it is linked to tells which one it is"
    return None


def _not_read(sides: Sides, resource: Resource, account: LiveAccount) -> str | None:
    kind = kinds()[kinds_of_type()[resource.type][0]]
    if account.steps is None:
        return "cloudg's file does not say what it looked at"
    wanted = (kind.step,) if kind.step is not None else _WHOLE.get(account.provider, ())
    if not any(s in account.steps for s in wanted):
        return "cloudg could not read all resources of this kind"
    region = resource.placement.region.value
    if kind.whole_account or not account.regions or not isinstance(region, str):
        return None
    seen = {r.region for r in sides.live.resources if r.kind.startswith(f"{account.provider}/")}
    if region in account.regions or (account.provider != "aws" and region in seen):
        return None
    return f"cloudg did not read the region {region}"


def _some_free(sides: Sides, resource: Resource) -> bool:
    wanted = kinds_of_type()[resource.type]
    return any(
        r.kind in wanted and r.id not in sides.matches.by_id and r.holder is None
        for r in sides.live.resources
    )


def _lets_in(sides: Sides, live: LiveResource) -> list[AccessOrigin]:
    out: list[AccessOrigin] = []
    groups = set(live.groups or ()) | ({live.id} if live.rules is not None else set())
    for firewall in sides.live.resources:
        if firewall.id not in groups:
            continue
        via = sides.matches.by_id.get(firewall.id, firewall.name)
        for rule in rules_in(firewall.rules or []):
            ports = rule.ports if rule.protocol != "udp" else f"udp {rule.ports}"
            if rule.kind == "group":
                name = sides.matches.by_id.get(rule.source, rule.source.rpartition("/")[2])
                out.append(AccessOrigin(kind="group", name=name, ports=ports, via=via))
            else:
                out.extend(address_origins(sides.reader, [rule.source], ports, via))
    return list(dict.fromkeys(out))


# -- what is not in the code ----------------------------------------------------------------------


def _beside(sides: Sides, internet: _Internet) -> tuple[list[NotInCode], int]:
    """Return what runs beside the code's resources, and how much more the accounts hold."""
    out, elsewhere = [], 0
    for item in sides.live.resources:
        if item.id in sides.matches.by_id or item.holder is not None or item.kind not in kinds():
            continue
        near = {*item.links, *(item.groups or ())}
        beside = sorted(sides.matches.by_id[i] for i in near if i in sides.matches.by_id)
        unsure = [t for t in kinds()[item.kind].types if _unsettled(sides, t)]
        if not beside or unsure:
            elsewhere += 1
            continue
        door = internet.of(item.id)
        out.append(
            NotInCode(
                id=item.id,
                name=item.name,
                type=kinds()[item.kind].types[0],
                region=item.region,
                internet=door.internet,
                ports=door.ports.text() or None,
                because=door.because if item.id in internet.doors else None,
                beside=beside,
            )
        )
    order = {"yes": 0, "unknown": 1, "no": 2}
    return sorted(out, key=lambda n: (order[n.internet], n.type, n.name)), elsewhere


def _unsettled(sides: Sides, type_: str) -> bool:
    """Whether a resource of the code of this type could still be any running one."""
    return any(sides.reader.graph.resources[a].type == type_ for a in sides.matches.several)


# -- findings and ways ----------------------------------------------------------------------------


def _findings(live: LiveCloud, matches: Matches, claims: Claims) -> list[MapFinding]:
    names = {r.id: r.name for r in live.resources}
    order = {"refuted": 1}
    judged = sorted(
        ((f, *claims.finding(f)) for f in live.findings), key=lambda j: order.get(j[1], 0)
    )
    return [
        MapFinding(
            verdict=verdict,
            why=why,
            severity=f.severity,
            title=f.title,
            advice=f.advice,
            tool=f.tool,
            code=f.code,
            address=matches.by_id.get(f.resource or ""),
            name=names.get(f.resource or ""),
        )
        for f, verdict, why in judged
    ]


def _severity(score: float) -> RiskSeverity:
    """Return cloudg's word for a score."""
    limits: tuple[tuple[float, RiskSeverity], ...] = ((9, "critical"), (7, "high"), (4, "medium"))
    return next((word for least, word in limits if score >= least), "low")


def _paths(live: LiveCloud, matches: Matches, claims: Claims) -> list[MapPath]:
    """Return the ways over the code's resources, each once.

    A network card between a firewall and its machine says nothing more, and a way that only goes
    on from the end of another one makes that other one needless.
    """
    cards = {r.id for r in live.resources if r.kind in CARDS}
    found: dict[tuple[str, ...], MapPath] = {}
    for path in live.paths:
        steps = [s for s in path.steps if s.id not in cards]
        verdict, why = claims.paths[path.id]
        found.setdefault(
            tuple(s.id for s in steps),
            MapPath(
                id=path.id,
                score=path.score,
                severity=_severity(path.score),
                target=path.target,
                verdict=verdict,
                why=why,
                steps=[
                    MapStep(name=s.name, address=matches.by_id.get(s.id), how=s.how) for s in steps
                ],
            ),
        )
    starts = {key[:n] for key in found for n in range(1, len(key))}
    kept = [p for key, p in found.items() if key not in starts]
    return sorted(kept, key=lambda p: p.verdict == "refuted")


# -- numbers and gaps -----------------------------------------------------------------------------


def _counts(
    running: Sequence[Running], kept: Sequence[LiveFinding], live: LiveCloud
) -> SecurityCounts:
    states = Counter(r.state for r in running)
    severities = Counter(f.severity for f in kept)
    return SecurityCounts(
        in_code=len(running),
        running=states["running"],
        missing=states["missing"],
        unsure=states["unsure"],
        open=sum(1 for r in running if r.internet == "yes"),
        refuted=len(live.findings) - len(kept),
        findings={s: severities[s] for s in SEVERITIES if severities[s]},
    )


def _older(sides: Sides) -> list[str]:
    behind = older_state(sides)
    if not behind:
        return []
    many = "setting is" if behind == 1 else "settings are"
    return [
        f"The Terraform state is old: {behind} {many} the same in the code and the running cloud, "
        "and something else in the state. Give a newer one."
    ]


def _ignored(sides: Sides) -> list[str]:
    count = left_alone(sides)
    if not count:
        return []
    said = "1 difference is" if count == 1 else f"{count} differences are"
    return [f"{said} not shown, because the code tells Terraform to ignore them (ignore_changes)."]


def _logs(live: LiveCloud) -> list[str]:
    if live.logs is None:
        return []
    names = {"vpc_flow": "flow logs", "alb": "load balancer logs", "cloudtrail": "CloudTrail"}
    said = ", ".join(names.get(k, k) for k in live.logs.kinds)
    out = [
        f"The logs ({said}) go from {moment(live.logs.first)} to {moment(live.logs.last)}. What is "
        "not in them says nothing: a way that nobody used is as open as any other."
    ]
    if not live.logs.whole:
        out.append("There were more logs than are read at once, so the counts are too low.")
    return out


def _gaps(graph: StackGraph, live: LiveCloud) -> list[str]:
    """Say what cloudg did not look at, for the kinds of resource that the code has."""
    out = []
    used = {k for r in graph.resources.values() for k in kinds_of_type().get(r.type, ())}
    steps = {s for k in used if (s := kinds()[k].step) is not None}
    for account in live.accounts:
        where = f" in {account.id}" if account.id else ""
        if account.steps is None:
            out.append(
                f"The file does not say what cloudg looked at{where}, so nothing is called missing."
            )
        failed = sorted(steps & set(account.failed))
        if failed:
            out.append(f"cloudg could not read everything{where}: {', '.join(failed)}.")
    if live.older:
        clouds = {a.provider for a in live.accounts}
        out.append(" ".join([_OLDER, *(t for c, t in _LEFT_OUT.items() if c in clouds)]))
    if not live.paths_read:
        out.append("cloudg did not look for attack paths. Run it with --attack-paths.")
    return [*out, *live.missed]
