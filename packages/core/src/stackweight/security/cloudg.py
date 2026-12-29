"""Read what cloudg wrote about the running cloud.

`cloudg <https://github.com/morpheuslord/cloudg>`_ is an open-source tool that maps AWS, Azure and
Google Cloud accounts. :func:`read_cloudg` takes the folder it wrote and keeps what the security
map needs: names, identifiers, firewall rules, the findings in words, the ways an attacker could
take. Everything else stays behind: a setting is only kept when ``kinds.yaml`` lists it, and what
a finding quotes as evidence is dropped.

The files are treated as hostile: they are read as plain JSON, with a limit on their size.
"""

from __future__ import annotations

import contextlib
import itertools
import json
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final, cast

from stackweight.characters import storable
from stackweight.errors import StackweightError
from stackweight.hiding.values import hide_message
from stackweight.security import assets as facts
from stackweight.security import policies
from stackweight.security.assets import Asset, text
from stackweight.security.azure import Azure
from stackweight.security.google import Google
from stackweight.security.kinds import kinds
from stackweight.security.model import (
    LiveAccount,
    LiveCloud,
    LiveDoor,
    LiveFinding,
    LivePath,
    LiveResource,
    LiveStep,
    RiskSeverity,
)
from stackweight.security.networks import Networks
from stackweight.security.topics import merged

__all__ = ["INTERNET", "MAX_FILE_BYTES", "CloudgError", "read_cloudg"]

MAX_FILE_BYTES: Final = 500_000_000
"""The largest file read. The map of an account with 100,000 resources is about half of it."""

MAX_FINDINGS: Final = 20_000
"""The most findings kept, the most severe first."""

INTERNET: Final = "internet"
"""The id of the start of a way that begins outside."""

_INVENTORY: Final = ("inventory-map.json", "findings.json")
_BY_PROVIDER: Final = tuple(f"inventory-{p}.json" for p in ("aws", "azure", "gcp"))
_FINDINGS: Final = ("findings.json", "raw-findings.json", "paths-findings.json")
_SEVERITY: Final[Mapping[str, RiskSeverity]] = {
    "CRITICAL": "critical",
    "HIGH": "high",
    "MEDIUM": "medium",
    "LOW": "low",
    "INFO": "info",
}
_ORDER: Final = {name: i for i, name in enumerate(_SEVERITY.values())}
_ANYONE: Final = frozenset({"0.0.0.0/0", "::/0", "*", "internet"})
_HOW: Final[Mapping[str, str]] = {
    "SECURITY_GROUP_RULE": "a firewall rule lets it in",
    "NACL_RULE": "a network rule lets it in",
    "INTERNET_EXPOSED": "it is open to the internet",
    "ATTACHED_TO": "it is behind that firewall",
    "ROUTE": "traffic is sent on to it",
    "LOAD_BALANCER_TARGET": "the load balancer sends traffic to it",
    "CONTAINS": "it is inside",
    "PEERING": "the two networks are joined",
    "INVOKES": "it is called from there",
    "ASSUMES_ROLE": "it runs with that role",
    "RUNS_AS": "it runs with that role",
    "GRANTS_ACCESS": "it was given access",
    "IAM_TRUST": "it is trusted to take the role",
    "TRUSTS": "it trusts the one before",
    "MEMBER_OF": "it is a member",
    "CAN_ASSUME": "it may take that role",
    "CAN_IMPERSONATE": "it may act as that identity",
    "CAN_CREATE_KEY": "it may make a key for that identity",
    "CAN_PASS_ROLE": "it may give that role to something new",  # nosec B105  # a right, no password
    "CAN_DEPLOY_AS": "it may start something that runs with that role",
    "CAN_CONTROL_WORKLOAD": "it may run code there",
    "CAN_ADD_CREDENTIAL": "it may add a way to sign in",
    "CAN_ADD_MEMBER": "it may add a member",
    "CAN_GRANT_ROLE": "it may give itself that role",
    "CAN_MODIFY_POLICY": "it may change what is allowed",
    "CAN_RESET_" + "PASSWORD": "it may set a new password",
    "CAN_READ_" + "SECRETS": "it may read the secrets",
    "CAN_ELEVATE": "it may raise its own rights",
    "CAN_FEDERATE": "it may sign in from outside",
    "ADMIN_TO": "it may do everything there",
}
"""What a step of a way means, by cloudg's name for it."""


class CloudgError(StackweightError):
    """What cloudg wrote is not there, or cannot be read."""


@dataclass(slots=True)
class _Read:
    """The files that were found, and the resources in them by cloudg's id."""

    files: dict[str, Any] = field(default_factory=dict)
    assets: dict[str, Asset] = field(default_factory=dict)
    edges: list[Mapping[str, Any]] = field(default_factory=list)

    def objects(self, name: str, key: str) -> Iterator[Mapping[str, Any]]:
        """Yield the objects of a list in a file; a file that is a list is that list."""
        found = self.files.get(name)
        rows = found.get(key) if isinstance(found, Mapping) else found
        if isinstance(rows, list):
            yield from (r for r in rows if isinstance(r, Mapping))


def _load(path: Path) -> Any:  # noqa: ANN401
    try:
        if path.stat().st_size > MAX_FILE_BYTES:
            msg = f"{path} is larger than {MAX_FILE_BYTES // 1_000_000} MB"
            raise CloudgError(msg)
        return storable(json.loads(path.read_bytes()))
    except (OSError, ValueError, RecursionError) as exc:
        msg = f"{path} can't be read as JSON: {exc}"
        raise CloudgError(msg) from None


def _files(where: Path) -> dict[str, Any]:
    if where.is_file():
        folder, first = where.parent, where.name
        if first not in (*_INVENTORY, *_BY_PROVIDER):
            msg = f"{where} is not a file with resources that cloudg writes; give the folder"
            raise CloudgError(msg)
    else:
        folder, first = where, None
    names = dict.fromkeys(
        [
            *([first] if first else []),
            *(_INVENTORY if first is None else ()),
            *_FINDINGS,
            *(_BY_PROVIDER if first is None else ()),
            "attack-paths.json",
            "identity-graph.json",
        ]
    )
    return {n: _load(folder / n) for n in names if (folder / n).is_file()}


def _refused(inventory: object) -> str | None:
    """Return why a step failed, of a map with nothing in it: often there was no sign-in."""
    records = inventory.get("coverage") if isinstance(inventory, Mapping) else None
    for record in records if isinstance(records, list) else ():
        services = record.get("services") if isinstance(record, Mapping) else None
        for step in services if isinstance(services, list) else ():
            if isinstance(step, Mapping) and isinstance(step.get("error"), str) and step["error"]:
                return hide_message(step["error"])[:300]
    return None


def _gather(where: Path) -> _Read:
    out = _Read(_files(where))
    main = next(
        (n for n in (*_INVENTORY, *_BY_PROVIDER) if any(out.objects(n, "assets"))),
        None,
    )
    if main is None:
        refused = _refused(out.files.get("inventory-map.json"))
        if refused is not None:
            msg = f"cloudg could read nothing of the account. The first reason: {refused}"
            raise CloudgError(msg)
        msg = (
            f"there is no map of a cloud in {where}. Run cloudg first, for example: "
            f"cloudg map -p aws --regions eu-west-1 --attack-paths --exact-reachability -o {where}"
        )
        raise CloudgError(msg)
    mains = [n for n in _BY_PROVIDER if n in out.files] if main in _BY_PROVIDER else [main]
    for name in mains:
        for row in out.objects(name, "assets"):
            asset = Asset.of(row)
            if asset is not None:
                out.assets[asset.key] = asset
        out.edges.extend(out.objects(name, "edges"))
    # Every run of cloudg gives a resource another key, and its other files may be from another
    # run: a key they use leads to the same resource by its identifier.
    by_id = {a.id: a for a in out.assets.values()}
    for name in _INVENTORY:
        if name not in mains:
            for row in out.objects(name, "assets"):
                asset = Asset.of(row)
                if asset is not None and asset.id in by_id:
                    out.assets.setdefault(asset.key, by_id[asset.id])
    return out


def read_cloudg(where: Path) -> LiveCloud:
    """Return the running cloud that cloudg wrote down in a folder, or in one of its files.

    Raises:
        CloudgError: There is no map in the folder, or a file cannot be read.
    """
    read = _gather(where)
    own = {a.id: a for a in read.assets.values()}
    findings = _findings(read)
    paths = _paths(read)
    named = {f.resource for f in findings} | {s.id for p in paths for s in p.steps}
    links = list(_links(read))
    around = facts.Around.of(own.values(), links, dict(_lists(read)))
    inventory = read.files.get("inventory-map.json")
    accounts = _accounts(inventory if isinstance(inventory, Mapping) else {}, own.values())
    whole = not any("route_tables" in a.failed for a in accounts)
    managed = not any("network_manager" in a.failed for a in accounts)
    networks = Networks.of(own.values(), links, whole=whole)
    domains = policies.names(links)
    ways = {
        "aws": lambda asset: policies.doors(asset, domains),
        "azure": Azure.of(own.values(), managed=managed).doors,
        "gcp": Google.of(own.values(), links).doors,
    }
    kept, others = [], 0
    for asset in own.values():
        if asset.kind not in kinds() and asset.id not in named:
            others += 1
            continue
        kept.append(_resource(asset, around, networks, ways.get(asset.provider, _no_doors)))
    return LiveCloud(
        read_at=max((a.read_at for a in own.values() if a.read_at), default=datetime.now(UTC)),
        accounts=accounts,
        resources=sorted(kept, key=lambda r: (r.kind, r.id)),
        subnets=networks.facts(),
        findings=findings,
        paths=paths,
        paths_read="paths" in (read.files.get("attack-paths.json") or {}),
        others=others,
        older=_is_older(own.values()),
    )


_SINCE: Final[Mapping[str, tuple[str, ...]]] = {
    "ec2:subnet": ("internet_gateway_block_mode",),
    "ec2:instance": ("ipv6_addresses",),
    "s3:": ("public_statements",),
    "microsoft.dbforpostgresql/flexibleservers": ("firewall_rules",),
    "microsoft.dbformysql/flexibleservers": ("firewall_rules",),
    "microsoft.cache/redis": ("firewall_rules",),
    "compute.googleapis.com/Instance": ("created_by",),
}
"""What cloudg writes down since the release after 1.0.2, for kinds that most accounts have."""


def _is_older(assets: Iterable[Asset]) -> bool:
    """Whether a cloudg that leaves out what decides some answers wrote the files."""
    known = [
        any(name in a.metadata for name in _SINCE[a.native])
        for a in assets
        if a.native in _SINCE and not a.metadata.get("summary_only")
    ]
    return bool(known) and not any(known)


def _no_doors(_: Asset) -> None:
    """A Kubernetes cluster is not looked at."""


def _lists(read: _Read) -> Iterator[tuple[str, tuple[str, ...]]]:
    """Yield the prefix lists that firewall rules name, from the edges: AWS's own are only there."""
    for edge in read.edges:
        said = edge.get("properties")
        if not isinstance(said, Mapping) or said.get("source_kind") != "prefix_list":
            continue
        ranges = facts.strings(said.get("prefix_list_cidrs"))
        name = text(said.get("prefix_list_id"), 100)
        if name and said.get("resolved") is True and not said.get("truncated"):
            yield name, tuple(ranges)


def _resource(
    asset: Asset,
    around: facts.Around,
    networks: Networks,
    doors: Callable[[Asset], list[LiveDoor] | None],
) -> LiveResource:
    kind = kinds().get(asset.kind)
    return LiveResource(
        id=asset.id,
        kind=asset.kind[:512],
        name=asset.name,
        region=asset.region,
        account=asset.account,
        labels=facts.labels(asset),
        settings=facts.settings(asset, kind.same.values() if kind else ()),
        exposed=asset.exposed,
        public_address=around.public_address(asset),
        sixth_address=around.sixth_address(asset),
        subnets=networks.of_asset(asset),
        listens=networks.listens(asset),
        filter=around.filter(asset),
        sends_to=networks.sends_to(asset),
        groups=around.groups(asset),
        rules=facts.rules(asset, around),
        cards=sorted(around.cards.get(asset.id, ())),
        doors=doors(asset),
        policies=facts.policies(asset),
        admin=asset.metadata.get("is_admin") is True,
        links=around.links(asset),
        holder=around.holder(asset),
    )


def _links(read: _Read) -> Iterator[tuple[Asset, Asset, str]]:
    """Yield what is connected, without the edge from an account to everything in it."""
    for edge in read.edges:
        properties = edge.get("properties")
        if isinstance(properties, Mapping) and properties.get("hierarchy"):
            continue
        source = read.assets.get(str(edge.get("source_id")))
        target = read.assets.get(str(edge.get("target_id")))
        if source is not None and target is not None and source is not target:
            yield source, target, str(edge.get("edge_type"))


# -- what the scanners found --------------------------------------------------------------------


def _findings(read: _Read) -> list[LiveFinding]:
    by_id = {a.id for a in read.assets.values()}
    found: dict[tuple[object, ...], LiveFinding] = {}
    for name in _FINDINGS:
        for row in read.objects(name, "findings"):
            if row.get("is_suppressed") is True:
                continue
            item = _finding(row, read.assets, by_id)
            if item is not None:
                found.setdefault((item.resource, item.code or item.title, item.title), item)
    exact = {f.resource for f in found.values() if f.code == "CLOUDG-NET-002"}
    kept = [
        # The same port, looked at once more with every rule on the way.
        f
        for f in found.values()
        if not (f.code == "CLOUDG-NET-001" and f.resource in exact)
    ]
    kept = merged(kept)
    kept.sort(key=lambda f: (_ORDER[f.severity], f.code or "", f.title, f.resource or ""))
    return kept[:MAX_FINDINGS]


def _finding(
    row: Mapping[str, Any], assets: Mapping[str, Asset], known: set[str]
) -> LiveFinding | None:
    title = hide_message(text(row.get("title"), 500))
    severity = _SEVERITY.get(str(row.get("severity")).upper())
    if not title or severity is None:
        return None
    asset = assets.get(str(row.get("resource_id")))
    named = (text(row.get(k), 2048) for k in ("resource_arn", "resource_id"))
    resource = asset.id if asset is not None else next((n for n in named if n in known), None)
    return LiveFinding(
        severity=severity,
        title=title,
        advice=hide_message(text(row.get("remediation"), 2000)) or None,
        tool=text(row.get("source_tool"), 100) or "cloudg",
        code=text(row.get("source_finding_id"), 200) or None,
        resource=resource,
    )


# -- the ways an attacker could take ------------------------------------------------------------


def _paths(read: _Read) -> list[LivePath]:
    out = []
    unsure = {
        (str(e.get("source")), str(e.get("target")))
        for e in read.objects("identity-graph.json", "edges")
        if e.get("possibly_denied") is True or e.get("pim_eligible") is True
    }
    for row in read.objects("attack-paths.json", "paths"):
        nodes = [str(n) for n in row.get("nodes") or [] if isinstance(n, str)]
        edges = [e for e in row.get("edges") or [] if isinstance(e, Mapping)]
        score = row.get("score")
        whole = len(nodes) > 1 and len(edges) == len(nodes) - 1
        if not whole or not isinstance(score, int | float):
            continue
        hows = [None, *(_how(e) for e in edges)]
        sure = [True, *(e.get("confidence") in (None, "", "definite") for e in edges)]
        sure = [s and (n not in unsure) for s, n in zip(sure, [None, *_pairs(nodes)], strict=True)]
        out.append(
            LivePath(
                id=text(row.get("id"), 100) or "-".join(nodes)[:100],
                score=min(max(float(score), 0.0), 10.0),
                target=text(row.get("target_class"), 100) or "selected_type",
                steps=[
                    _step(n, h, read.assets).model_copy(update={"sure": s})
                    for n, h, s in zip(nodes, hows, sure, strict=True)
                ],
            )
        )
    return out


def _pairs(nodes: Sequence[str]) -> list[tuple[str, str]]:
    return list(itertools.pairwise(nodes))


def _step(node: str, how: str | None, assets: Mapping[str, Asset]) -> LiveStep:
    asset = assets.get(node)
    if asset is not None:
        return LiveStep(id=asset.id, name=asset.name, how=how)
    if node in _ANYONE or node.startswith(("gcp-public:", "aws-any-")):
        return LiveStep(id=INTERNET, name="the internet", how=how)
    kind, _, name = node.partition(":")
    if kind == "aws-account-admin":
        return LiveStep(id=node[:2048], name=f"administrator of account {name}"[:512], how=how)
    words = kind.replace("-", " ").replace("_", " ")
    return LiveStep(id=node[:2048], name=text(f"{words} {name}".strip(), 512), how=how)


def _how(edge: Mapping[str, Any]) -> str:
    label = text(edge.get("label"), 100)
    if edge.get("reversed") is True and label == "CONTAINS":
        return "it holds the one before"
    return _HOW.get(label, label.replace("_", " ").lower())


# -- what was read ------------------------------------------------------------------------------


def _accounts(document: Mapping[str, Any], assets: Iterable[Asset]) -> list[LiveAccount]:
    """Return what cloudg read, with the steps that worked, from the map's own record."""
    seen: dict[tuple[str, str | None], set[str]] = {}
    for asset in assets:
        if asset.provider in ("aws", "azure", "gcp") and not asset.metadata.get("external"):
            seen.setdefault((asset.provider, asset.account), set()).add(asset.region)
    regions = document.get("regions")
    asked = regions if isinstance(regions, Mapping) else {}
    worked, failed = _steps(document.get("coverage"))
    out = []
    for provider, account in sorted(seen, key=lambda k: (k[0], k[1] or "")):
        if account is None and any(p == provider and a for p, a in seen):
            continue
        listed = asked.get(provider)
        steps = worked.get(provider)
        out.append(
            LiveAccount(
                provider=cast("Any", provider),
                id=account,
                regions=[text(r, 100) for r in listed] if isinstance(listed, list) else [],
                steps=sorted(steps) if steps is not None else None,
                failed=sorted(failed.get(provider, ())),
            )
        )
    return out


def _steps(coverage: object) -> tuple[dict[str, set[str]], dict[str, set[str]]]:
    """Return the steps that worked everywhere, and those that failed somewhere, per provider."""
    worked: dict[str, set[str]] = {}
    failed: dict[str, set[str]] = {}
    for record in coverage if isinstance(coverage, list) else []:
        with contextlib.suppress(AttributeError, TypeError):
            provider = str(record["provider"]).lower()
            for service in record["services"]:
                name = text(service["service"], 100)
                side = worked if service["status"] == "SUCCESS" else failed
                side.setdefault(provider, set()).add(name)
            worked.setdefault(provider, set())
    return {p: names - failed.get(p, set()) for p, names in worked.items()}, failed
