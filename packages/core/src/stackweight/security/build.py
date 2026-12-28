"""Lay the running cloud over the map from the code."""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from typing import Final, Literal

from stackweight.access import access_map
from stackweight.access.model import AccessOrigin, Reach
from stackweight.access.origins import address_origins
from stackweight.access.reader import GraphReader
from stackweight.graph.build import StackGraph
from stackweight.models.resource import Resource
from stackweight.security.code_rules import rules_in
from stackweight.security.drift import ANYONE, Sides, differences
from stackweight.security.kinds import kinds, kinds_of_type
from stackweight.security.match import Matches, match
from stackweight.security.model import (
    SEVERITIES,
    LiveAccount,
    LiveCloud,
    LiveResource,
    MapFinding,
    MapPath,
    MapStep,
    NotInCode,
    Running,
    SecurityCounts,
    SecurityMap,
    Severity,
)

__all__ = ["security_map"]

type Answer = Literal["yes", "no", "unknown"]

_WHOLE: Final[Mapping[str, tuple[str, ...]]] = {
    "azure": ("azure_full", "resources"),
    "gcp": ("gcp_full",),
}
"""The steps of cloudg that list everything of a provider at once."""


_CARDS: Final = frozenset(
    {"aws/ec2:network-interface", "azure/microsoft.network/networkinterfaces"}
)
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


def security_map(graph: StackGraph, live: LiveCloud) -> SecurityMap:
    """Return the running cloud over the resources of ``graph``.

    Args:
        graph: The stack, as :func:`~stackweight.graph.build.build_graph` makes it.
        live: The running cloud.
    """
    reader = GraphReader(graph)
    matches = match(reader, live)
    reach = {r.address: r for r in access_map(graph)[0].reach}
    sides = Sides(reader, live, matches, reach)
    on_path = {s.id for p in live.paths for s in p.steps}
    counted: dict[str, Counter[Severity]] = {}
    for finding in live.findings:
        if finding.resource is not None:
            counted.setdefault(finding.resource, Counter())[finding.severity] += 1
    running = [
        _running(sides, r, counted, on_path)
        for r in graph.resources.values()
        if r.mode == "managed" and r.derived_from is None and r.type in kinds_of_type()
    ]
    beside, elsewhere = _beside(sides)
    found = differences(sides, running, beside)
    differs = {d.address for d in found if d.address is not None}
    running = [
        r.model_copy(update={"differs": True}) if r.address in differs else r for r in running
    ]
    return SecurityMap(
        read_at=live.read_at,
        tool=live.tool,
        accounts=live.accounts,
        counts=_counts(running, len(found), len(beside), elsewhere, live),
        resources=running,
        differences=found,
        findings=_findings(live, matches),
        paths=_paths(live, matches),
        paths_read=live.paths_read,
        not_in_code=beside,
        gaps=_gaps(graph, live),
    )


# -- each resource of the code -------------------------------------------------------------------


def _running(
    sides: Sides, resource: Resource, counted: Mapping[str, Counter[Severity]], on_path: set[str]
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
    internet, ports = _internet(sides, live, reach)
    severities = counted.get(live.id, Counter())
    return Running(
        address=resource.address,
        state="running",
        id=live.id,
        name=live.name,
        found_by=by,
        internet=internet,
        ports=ports,
        code_level=level,
        lets_in=_lets_in(sides, live),
        findings={s: severities[s] for s in SEVERITIES if severities[s]},
        on_path=live.id in on_path,
    )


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


def _internet(sides: Sides, live: LiveResource, reach: Reach | None) -> tuple[Answer, str | None]:
    """Return whether the internet can reach a running resource, and on which ports."""
    if live.rules is not None or live.kind in _NO_DOOR:
        return "no", None  # what is behind a firewall or a gateway is open, not the thing itself
    firewalls = [r for r in sides.live.resources if r.id in set(live.groups)]
    open_ports = _ports(
        r.ports if r.protocol != "udp" else f"udp {r.ports}"
        for f in firewalls
        for r in rules_in(f.rules or [])
        if r.source in ANYONE
    )
    public = live.public_address
    if public is None and reach is not None:
        public = reach.public_address
    if live.internet_ports is not None and not live.exposed:
        if not live.internet_ports or public is False:
            return "no", None
        return "yes", live.internet_ports
    if live.exposed:
        return "yes", open_ports
    if not firewalls:
        said = reach is not None and reach.level == "internet" and live.public_address is None
        return ("unknown" if said else "no"), None
    if open_ports is None or public is False:
        return "no", None
    return ("yes" if public else "unknown"), open_ports


def _ports(found: Iterable[str]) -> str | None:
    names = list(dict.fromkeys(found))
    if not names:
        return None
    if "all" in names:
        return "all"
    return ", ".join(sorted(names, key=lambda n: (not n[:1].isdigit(), len(n.split("-")[0]), n)))


def _lets_in(sides: Sides, live: LiveResource) -> list[AccessOrigin]:
    out: list[AccessOrigin] = []
    groups = set(live.groups) | ({live.id} if live.rules is not None else set())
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


def _beside(sides: Sides) -> tuple[list[NotInCode], int]:
    """Return what runs beside the code's resources, and how much more the accounts hold."""
    out, elsewhere = [], 0
    for item in sides.live.resources:
        if item.id in sides.matches.by_id or item.holder is not None or item.kind not in kinds():
            continue
        near = {*item.links, *item.groups}
        beside = sorted(sides.matches.by_id[i] for i in near if i in sides.matches.by_id)
        unsure = [t for t in kinds()[item.kind].types if _unsettled(sides, t)]
        if not beside or unsure:
            elsewhere += 1
            continue
        internet, ports = _internet(sides, item, None)
        out.append(
            NotInCode(
                id=item.id,
                name=item.name,
                type=kinds()[item.kind].types[0],
                region=item.region,
                internet=internet,
                ports=ports,
                beside=beside,
            )
        )
    order = {"yes": 0, "unknown": 1, "no": 2}
    return sorted(out, key=lambda n: (order[n.internet], n.type, n.name)), elsewhere


def _unsettled(sides: Sides, type_: str) -> bool:
    """Whether a resource of the code of this type could still be any running one."""
    return any(sides.reader.graph.resources[a].type == type_ for a in sides.matches.several)


# -- findings and ways ----------------------------------------------------------------------------


def _findings(live: LiveCloud, matches: Matches) -> list[MapFinding]:
    names = {r.id: r.name for r in live.resources}
    return [
        MapFinding(
            severity=f.severity,
            title=f.title,
            advice=f.advice,
            tool=f.tool,
            code=f.code,
            address=matches.by_id.get(f.resource or ""),
            name=names.get(f.resource or ""),
        )
        for f in live.findings
    ]


def _severity(score: float) -> Severity:
    """Return cloudg's word for a score."""
    limits: tuple[tuple[float, Severity], ...] = ((9, "critical"), (7, "high"), (4, "medium"))
    return next((word for least, word in limits if score >= least), "low")


def _paths(live: LiveCloud, matches: Matches) -> list[MapPath]:
    """Return the ways over the code's resources, each once.

    A network card between a firewall and its machine says nothing more, and a way that only goes
    on from the end of another one makes that other one needless.
    """
    cards = {r.id for r in live.resources if r.kind in _CARDS}
    found: dict[tuple[str, ...], MapPath] = {}
    for path in live.paths:
        steps = [s for s in path.steps if s.id not in cards]
        found.setdefault(
            tuple(s.id for s in steps),
            MapPath(
                id=path.id,
                score=path.score,
                severity=_severity(path.score),
                target=path.target,
                steps=[
                    MapStep(name=s.name, address=matches.by_id.get(s.id), how=s.how) for s in steps
                ],
            ),
        )
    starts = {key[:n] for key in found for n in range(1, len(key))}
    return [p for key, p in found.items() if key not in starts]


# -- numbers and gaps -----------------------------------------------------------------------------


def _counts(
    running: Sequence[Running], differs: int, beside: int, elsewhere: int, live: LiveCloud
) -> SecurityCounts:
    states = Counter(r.state for r in running)
    severities = Counter(f.severity for f in live.findings)
    return SecurityCounts(
        in_code=len(running),
        running=states["running"],
        missing=states["missing"],
        unsure=states["unsure"],
        open=sum(1 for r in running if r.internet == "yes"),
        differences=differs,
        not_in_code=beside,
        elsewhere=elsewhere,
        findings={s: severities[s] for s in SEVERITIES if severities[s]},
    )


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
    if not live.paths_read:
        out.append("cloudg did not look for attack paths. Run it with --attack-paths.")
    return out
