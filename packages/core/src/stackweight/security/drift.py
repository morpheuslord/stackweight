"""Find where the running cloud differs from the code."""

from __future__ import annotations

from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Final

from stackweight.access.model import Reach
from stackweight.access.reader import GraphReader, blocks, strings
from stackweight.models.resource import Resource
from stackweight.models.values import Source
from stackweight.security.code_rules import CodeRules, code_rules, covers, rule_text, rules_in
from stackweight.security.evidence import Evidence
from stackweight.security.kinds import kinds
from stackweight.security.match import Matches
from stackweight.security.model import (
    Difference,
    DriftOrigin,
    LiveApplied,
    LiveCloud,
    LiveResource,
    LiveRule,
    NotInCode,
    RiskSeverity,
    Running,
)

__all__ = ["ANYONE", "HOLDS_DATA", "Sides", "differences", "left_alone", "older_state", "spoken"]

ANYONE: Final = frozenset({"0.0.0.0/0", "::/0"})
_INSIDE: Final = frozenset({"network", "closed", "addresses", "cloudflare", "cloudfront"})
HOLDS_DATA: Final = frozenset(
    {
        *("aws_db_instance", "aws_rds_cluster", "aws_rds_cluster_instance", "aws_s3_bucket"),
        *("aws_redshift_cluster", "aws_docdb_cluster", "aws_neptune_cluster"),
        *("aws_opensearch_domain", "aws_elasticache_cluster", "aws_elasticache_replication_group"),
        *("azurerm_mssql_server", "azurerm_postgresql_flexible_server", "azurerm_redis_cache"),
        *("azurerm_mysql_flexible_server", "azurerm_storage_account", "azurerm_cosmosdb_account"),
        *("google_sql_database_instance", "google_storage_bucket", "google_redis_instance"),
    }
)
"""What holds data."""

_MATTERS: Final[Mapping[tuple[str, bool], RiskSeverity]] = {
    ("storage_encrypted", False): "high",
    ("publicly_accessible", True): "high",
    ("public_blob_access", True): "medium",
}
"""Settings whose running value matters for security; any other difference is ``low``."""


@dataclass(slots=True)
class Sides:
    """The code and the running cloud, with what is what."""

    reader: GraphReader
    live: LiveCloud
    matches: Matches
    reach: Mapping[str, Reach]
    logs: Evidence = field(init=False)

    def __post_init__(self) -> None:
        """Weigh the logs that came with the running cloud."""
        self.logs = Evidence(self.live)


def spoken(value: object) -> str:
    """Return a setting as people say it: ``yes`` for ``True``."""
    return "yes" if value is True else "no" if value is False else str(value)


def _on(ports: str | None) -> str:
    """Return the ports of an opening as the end of a sentence."""
    if not ports:
        return ""
    if ports == "all":
        return " on every port"
    return f" on {'ports' if any(c in ports for c in ',-') else 'port'} {ports}"


def differences(
    sides: Sides, running: Sequence[Running], beside: Sequence[NotInCode]
) -> list[Difference]:
    """Return every difference, the most severe first."""
    found = [
        *_exposed(sides, running),
        *_rules(sides),
        *_missing(sides, running),
        *_not_in_code(beside),
        *_settings(sides),
        *_policies(sides),
    ]
    found = [_told(d) for d in found if not _left_alone(sides.reader, d)]
    order = {s: i for i, s in enumerate(("critical", "high", "medium", "low", "info"))}
    kinds_ = ("exposed", "opened", "not_in_code", "missing", "changed", "closed")
    return sorted(
        found,
        key=lambda d: (
            order[d.severity],
            kinds_.index(d.kind),
            d.address or d.name or "",
            d.message,
        ),
    )


def _left_alone(reader: GraphReader, found: Difference) -> bool:
    """Whether the code says that Terraform is to leave this as it runs (``ignore_changes``).

    A rule that lets in anyone is told all the same: it is no less open for that.
    """
    if found.address is None or found.kind not in ("opened", "closed", "changed"):
        return False
    if found.source in ANYONE and found.kind == "opened":
        return False
    names = reader.known(reader.graph.resources[found.address], "ignore_changes")
    if not isinstance(names, list):
        return False
    if found.kind == "changed":
        return found.setting != "policy" and not {"all", found.setting}.isdisjoint(names)
    return not _RULES.isdisjoint(names)


def left_alone(sides: Sides) -> int:
    """Return how many differences are not told because the code says so."""
    return sum(_left_alone(sides.reader, d) for d in (*_rules(sides), *_settings(sides)))


_RULES: Final = frozenset({"all", "ingress", "security_rule", "allow", "source_ranges"})
"""The arguments that hold the rules of a firewall."""

_BY_HAND: Final = {
    "opened": "It was added by hand.",
    "closed": "It was taken away by hand.",
    "missing": "It was deleted by hand.",
    "changed": "It was changed by hand.",
}
_HARMLESS: Final = frozenset({"closed", "missing", "changed"})


def _told(found: Difference) -> Difference:
    """Return a difference that says where it comes from.

    What only waits for the code to be applied is no drift. It is still open until then, so only
    what lets nobody in loses its severity.
    """
    if found.origin == "both":
        said = "Both changed since the code was applied last."
    elif found.origin == "not_applied":
        said = "The code was changed and is not applied yet."
    elif found.origin == "by_hand":
        added = found.setting == "policy"
        said = _BY_HAND["opened" if added else found.kind]
    else:
        return found
    waits = found.origin == "not_applied" and found.kind in _HARMLESS and found.setting != "policy"
    return found.model_copy(
        update={
            "message": f"{found.message} {said}",
            "severity": "info" if waits else found.severity,
        }
    )


def _exposed(sides: Sides, running: Iterable[Running]) -> Iterator[Difference]:
    for item in running:
        if item.internet != "yes" or item.code_level not in _INSIDE:
            continue
        store = sides.reader.graph.resources[item.address].type in HOLDS_DATA
        said = {
            "cloudflare": "only Cloudflare may reach it",
            "cloudfront": "only CloudFront may reach it",
            "addresses": "only named addresses may reach it",
        }.get(str(item.code_level), "nobody outside may reach it")
        yield Difference(
            kind="exposed",
            severity="critical" if store else "high",
            address=item.address,
            id=item.id,
            name=item.name,
            message=(
                f"{item.address} is open to the internet{_on(item.ports)}. In the code, {said}."
            ),
        )


# -- firewalls ----------------------------------------------------------------------------------


def _rules(sides: Sides) -> Iterator[Difference]:
    for address, code in code_rules(sides.reader).items():
        live = sides.matches.live(address)
        if live is None or live.rules is None:
            continue
        there = [_by_address(sides, r) for r in rules_in(live.rules)]
        behind = sorted(
            sides.matches.by_id[r.id]
            for r in sides.live.resources
            if live.id in (r.groups or ()) and r.id in sides.matches.by_id
        )
        applied = (sides.live.applied or {}).get(address)
        yield from _opened(address, live, code, there, behind, applied)
        yield from _closed(address, live, code, there, behind, applied)


def _by_address(sides: Sides, rule: LiveRule) -> LiveRule:
    """Return a running rule that names another firewall by its address in the code."""
    if rule.kind != "group" or rule.source not in sides.matches.by_id:
        return rule
    return rule.model_copy(update={"source": sides.matches.by_id[rule.source]})


def _opened(
    address: str,
    live: LiveResource,
    code: CodeRules,
    there: Sequence[LiveRule],
    behind: list[str],
    applied: LiveApplied | None,
) -> Iterator[Difference]:
    for rule in there:
        if any(covers(r, rule) for r in code.rules):
            continue
        if not code.whole and rule.source not in ANYONE:
            continue  # it can be the rule of the code that could not be read
        yield Difference(
            kind="opened",
            severity=("high" if behind else "medium") if rule.source in ANYONE else "medium",
            address=address,
            id=live.id,
            name=live.name,
            message=f"{address} lets in {_short(rule)}. No rule in the code does.",
            running=_short(rule),
            affects=behind,
            ports=rule.ports if rule.protocol != "udp" else f"udp {rule.ports}",
            source=rule.source,
            origin=_who_opened(rule, applied),
        )


def _closed(
    address: str,
    live: LiveResource,
    code: CodeRules,
    there: Sequence[LiveRule],
    behind: list[str],
    applied: LiveApplied | None,
) -> Iterator[Difference]:
    for rule in code.rules:
        if any(covers(r, rule) for r in there):
            continue
        if rule.kind != "address" and any(
            r.kind != "address" and r.ports == rule.ports for r in there
        ):
            continue  # the same rule, with a source that was not matched
        yield Difference(
            kind="closed",
            severity="low",
            address=address,
            id=live.id,
            name=live.name,
            message=f"The code lets {_short(rule)} into {address}. The running one does not.",
            in_code=_short(rule),
            affects=behind,
            ports=rule.ports if rule.protocol != "udp" else f"udp {rule.ports}",
            source=rule.source,
            origin=_who_closed(rule, applied),
        )


def _who_opened(rule: LiveRule, applied: LiveApplied | None) -> DriftOrigin | None:
    """Return who a running rule comes from that is not in the code.

    One that was applied was taken out of the code since. One that Terraform only came across, on
    a firewall whose rules are resources of their own, can be from anybody.
    """
    if applied is None:
        return None
    if any(covers(r, rule) for r in applied.rules):
        return "not_applied"
    return None if any(covers(r, rule) for r in applied.inline) else "by_hand"


def _who_closed(rule: LiveRule, applied: LiveApplied | None) -> DriftOrigin | None:
    if applied is None:
        return None
    known = any(covers(r, rule) for r in (*applied.rules, *applied.inline))
    return "by_hand" if known else "not_applied"


def _short(rule: LiveRule) -> str:
    source = rule.source.rpartition("/")[2] if rule.source.startswith("arn:") else rule.source
    return rule_text(rule.model_copy(update={"source": source}))


# -- what is there and what is not ----------------------------------------------------------------


def _missing(sides: Sides, running: Iterable[Running]) -> Iterator[Difference]:
    for item in running:
        if item.state == "missing":
            origin: DriftOrigin | None = None
            if sides.live.applied is not None:
                origin = "by_hand" if item.address in sides.live.applied else "not_applied"
            names = _name(sides.reader, item.address)
            called = f" ({names})" if names else ""
            yield Difference(
                kind="missing",
                severity="medium",
                address=item.address,
                message=f"{item.address}{called} is in the code and does not run.",
                origin=origin,
            )


def _name(reader: GraphReader, address: str) -> str | None:
    resource = reader.graph.resources[address]
    for name in ("name", "bucket", "identifier", "function_name", "cluster_identifier"):
        value = reader.known(resource, name)
        if isinstance(value, str) and value:
            return value
    return None


def _not_in_code(beside: Iterable[NotInCode]) -> Iterator[Difference]:
    for item in beside:
        is_open = item.internet == "yes"
        tail = f" It is open to the internet{_on(item.ports)}." if is_open else ""
        yield Difference(
            kind="not_in_code",
            severity="high" if is_open else "low",
            id=item.id,
            name=item.name,
            message=(
                f"{item.name} ({item.type}) runs beside this stack and is not in the code.{tail}"
            ),
            affects=item.beside,
        )


# -- settings -------------------------------------------------------------------------------------


def _settings(sides: Sides) -> Iterator[Difference]:
    for address, (live, _) in sides.matches.by_address.items():
        kind = kinds().get(live.kind)
        resource = sides.reader.graph.resources[address]
        for name, there in kind.same.items() if kind is not None else ():
            wanted, found = _wanted(sides.reader, resource, name), live.settings.get(there)
            if wanted is None or found is None or _agree(name, wanted, found):
                continue
            severity: RiskSeverity = "low"
            if isinstance(found, bool):
                severity = _MATTERS.get((there, found), "low")
            yield Difference(
                kind="changed",
                severity=severity,
                address=address,
                id=live.id,
                name=live.name,
                message=(
                    f"{address} runs with {name} {spoken(found)}. The code says {spoken(wanted)}."
                ),
                setting=name,
                in_code=spoken(wanted),
                running=spoken(found),
                origin=_who_set(name, wanted, found, (sides.live.applied or {}).get(address)),
            )


def older_state(sides: Sides) -> int:
    """Return how many settings are the same in code and cloud, and something else in the state."""
    count = 0
    for address, applied in (sides.live.applied or {}).items():
        live, resource = sides.matches.live(address), sides.reader.graph.resources.get(address)
        kind = kinds().get(live.kind) if live is not None else None
        if live is None or resource is None or kind is None:
            continue
        for name, before in applied.settings.items():
            wanted, found = (
                _wanted(sides.reader, resource, name),
                live.settings.get(kind.same[name]),
            )
            if wanted is not None and found is not None and _agree(name, wanted, found):
                count += not _agree(name, before, found)
    return count


def _who_set(
    name: str, wanted: object, found: object, applied: LiveApplied | None
) -> DriftOrigin | None:
    """Return who changed a setting, from what it was when the code was applied last."""
    before = applied.settings.get(name) if applied is not None else None
    if before is None:
        return None
    if _agree(name, wanted, before):
        return "by_hand"
    return "not_applied" if _agree(name, before, found) else "both"


def _wanted(reader: GraphReader, resource: Resource, name: str) -> object:
    """Return the value that the code gives a setting; a guess of the parser is none."""
    value = resource.attributes.get(name)
    if value is None or value.source in (Source.ASSUMED, Source.HIDDEN, Source.UNKNOWN):
        return None
    return reader.known(resource, name)


def _agree(name: str, wanted: object, found: object) -> bool:
    if isinstance(found, bool) or isinstance(wanted, bool):
        return str(wanted).lower() == str(found).lower()
    one, other = str(wanted).casefold(), str(found).casefold()
    if name == "engine_version":
        # The provider installs minor versions by itself.
        return other == one or other.startswith(f"{one}.") or one.startswith(f"{other}.")
    try:
        return float(one) == float(other)
    except ValueError:
        return one == other


# -- what a role may do ---------------------------------------------------------------------------


def _policies(sides: Sides) -> Iterator[Difference]:
    """Find policies that somebody gave a role by hand."""
    for role in sides.reader.of_type("aws_iam_role"):
        live = sides.matches.live(role.address)
        if live is None or live.policies is None:
            continue
        known = _code_policies(sides.reader, role)
        if known is None:
            continue
        for name in live.policies:
            if name in known:
                continue
            all_of_it = " With it, the role may do everything." if live.admin else ""
            yield Difference(
                kind="changed",
                severity="critical" if live.admin else "medium",
                address=role.address,
                id=live.id,
                name=live.name,
                message=(
                    f"{role.address} has the policy {name}, which is not in the code.{all_of_it}"
                ),
                setting="policy",
                running=name,
                origin=_who_attached(name, (sides.live.applied or {}).get(role.address)),
            )


def _who_attached(name: str, applied: LiveApplied | None) -> DriftOrigin | None:
    if applied is None or name in applied.seen:
        return None
    return "not_applied" if name in applied.policies else "by_hand"


def _code_policies(reader: GraphReader, role: Resource) -> set[str] | None:
    """Return the names of a role's policies, or ``None`` when one of them is not known."""
    out: set[str] = set()
    managed = reader.tree(role, "managed_policy_arns")
    if reader.unknown_reason(role, "managed_policy_arns"):
        return None
    out.update(a.rpartition("/")[2] for a in strings(managed))
    for block in [*blocks(reader.tree(role, "inline_policy"))]:
        name = block.get("name")
        if not isinstance(name, str) or "${" in name:
            return None
        out.add(name)
    if reader.unknown_reason(role, "inline_policy") and not blocks(
        reader.tree(role, "inline_policy")
    ):
        return None
    for policy in _of_role(reader, role, "aws_iam_role_policy"):
        name = reader.known(policy, "name")
        if not isinstance(name, str):
            return None
        out.add(name)
    for attached in _of_role(reader, role, "aws_iam_role_policy_attachment"):
        found = reader.known(attached, "policy_arn")
        if isinstance(found, str):
            out.add(found.rpartition("/")[2])
            continue
        named = [
            reader.known(reader.graph.resources[a], "name")
            for a in reader.references(attached, "policy_arn")
        ]
        names = [n for n in named if isinstance(n, str)]
        if not names:
            return None
        out.update(names)
    return out


def _of_role(reader: GraphReader, role: Resource, type_: str) -> list[Resource]:
    name = reader.known(role, "name")
    referring = {r.address for r in reader.referrers(role.address, type_)}
    return [
        r
        for r in reader.of_type(type_)
        if r.address in referring or (name is not None and reader.known(r, "role") == name)
    ]
