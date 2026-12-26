"""What one deployment uses of another, read from what the code says.

A deployment reaches another one's resources in a few ways, each of which leaves a trace:

- it reads the other's outputs: ``terraform_remote_state``, a CloudFormation import;
- it looks the resource up: a data source with its name, id or tags;
- it reads a parameter in which the other one keeps a name or an ARN;
- it names it: an ARN, a queue address, a bucket's host name, a DNS name of the other's zone,
  or a setting such as ``QUEUE_NAME`` that holds exactly its name.

Every trace is a name that can belong to one thing (:mod:`stackweight.history.identity`), and it
has to fit exactly one resource of another deployment. A link becomes an edge like the ones
inside a deployment, so placement, access and the diagram follow it, and a
:class:`~stackweight.models.parsed_stack.DeploymentLink` that says how it was found.
"""

from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass, field
from functools import cached_property
from typing import Final

from stackweight.history.identity import Identity, identities, same_scope, text_of
from stackweight.models.graph import Edge, EdgeKind
from stackweight.models.parsed_stack import (
    DeploymentLink,
    ParsedStack,
    StackOutput,
    StateStore,
    UnknownRecord,
)
from stackweight.models.resource import Resource
from stackweight.models.values import AttrValue, JSONValue, Source
from stackweight.providers import canonical_type

__all__ = ["find_links"]

_REMOTE: Final = re.compile(
    r"\$\{((?:module\.[^{}\s]*?\.)?data\.terraform_remote_state\.[A-Za-z0-9_-]+(?:\[[^\]]*\])?)"
    r"\.outputs\.([A-Za-z0-9_-]+)[^}]*\}"
)
_EXPORT: Final = re.compile(r"exported by another stack as (\S+?),? ")
_ARN: Final = re.compile(r"arn:aws[a-z-]*:([a-z0-9-]+):([a-z0-9-]*):(\d{12})?:([A-Za-z0-9_./:*-]+)")
_HOSTS: Final[tuple[tuple[re.Pattern[str], str], ...]] = (
    (re.compile(r"https?://sqs\.([a-z0-9-]+)\.amazonaws\.com/\d*/?([A-Za-z0-9_.-]+)"), "sqs"),
    (re.compile(r"()\b([a-z0-9][a-z0-9.-]{1,61}[a-z0-9])\.s3[.-][a-z0-9.-]*amazonaws\.com"), "s3"),
    (re.compile(r"()\bs3://([a-z0-9][a-z0-9.-]{1,61}[a-z0-9])"), "s3"),
    (re.compile(r"()\bgs://([a-z0-9][a-z0-9_.-]{1,220}[a-z0-9])"), "gcs"),
    (re.compile(r"()\b([a-z0-9][a-z0-9_-]+)\.storage\.googleapis\.com"), "gcs"),
    (re.compile(r"()projects/[a-z0-9:.-]+/topics/([A-Za-z0-9_.~+%-]+)"), "pubsub"),
    (re.compile(r"()projects/[a-z0-9:.-]+/subscriptions/([A-Za-z0-9_.~+%-]+)"), "pubsub_sub"),
    (re.compile(r"()\b([a-z0-9]{3,24})\.(?:blob|queue|table|file|dfs)\.core\.windows\.net"),
     "az_storage"),
    (re.compile(r"()\b([a-z0-9-]{3,50})\.documents\.azure\.com"), "az_cosmos"),
    (re.compile(r"()\b([A-Za-z0-9-]{6,50})\.servicebus\.windows\.net"), "az_bus"),
    (re.compile(r"()\b([a-z0-9-]{2,60})\.azurewebsites\.net"), "az_site"),
    (re.compile(r"()\b([a-z0-9-]{3,24})\.vault\.azure\.net"), "az_vault"),
    (re.compile(r"()\b([a-z0-9]{5,50})\.azurecr\.io"), "az_acr"),
    (re.compile(r"()\b([a-z0-9-]{1,63})\.redis\.cache\.windows\.net"), "az_redis"),
    (re.compile(r"()\b([a-z0-9-]{3,63})\.postgres\.database\.azure\.com"), "az_pg"),
    (re.compile(r"()\b([a-z0-9-]{3,63})\.mysql\.database\.azure\.com"), "az_mysql"),
    (re.compile(r"()\b([a-z0-9-]{1,63})\.database\.windows\.net"), "az_sql"),
    (re.compile(r"\b()([a-z][a-z0-9-]{0,62})\.[a-z0-9]{12}\.[a-z0-9-]+\.rds\.amazonaws\.com"),
     "rds"),
    (re.compile(r"\b()(?:master\.|replica\.)?([a-z][a-z0-9-]{0,49})\.[a-z0-9]{5,6}\."
                r"(?:[a-z0-9]+\.)?[a-z0-9]+\.cache\.amazonaws\.com"), "elasticache"),
    (re.compile(r"()\b\d{12}\.dkr\.ecr\.[a-z0-9-]+\.amazonaws\.com/([a-z0-9._/-]+)"), "ecr"),
)  # fmt: skip
"""Addresses that hold a resource's name: a region when they say one, then the name."""

_ARN_FAMILIES: Final[Mapping[str, tuple[str, str]]] = {
    "s3": ("s3", ""),
    "sqs": ("sqs", ""),
    "sns": ("sns", ""),
    "dynamodb": ("dynamodb", "table/"),
    "kinesis": ("kinesis", "stream/"),
    "firehose": ("firehose", "deliverystream/"),
    "lambda": ("lambda", "function:"),
    "rds": ("rds", "db:"),
    "es": ("opensearch", "domain/"),
    "logs": ("log_group", "log-group:"),
    "secretsmanager": ("secret", "secret:"),
    "ssm": ("ssm", "parameter"),
    "eks": ("eks", "cluster/"),
    "ecs": ("ecs", "cluster/"),
    "ecr": ("ecr", "repository/"),
    "iam": ("iam_role", "role/"),
    "states": ("sfn", "stateMachine:"),
}
_HINTS: Final[tuple[tuple[re.Pattern[str], frozenset[str]], ...]] = tuple(
    (re.compile(pattern, re.I), frozenset(families))
    for pattern, families in (
        (r"bucket", ("s3", "gcs", "r2")),
        (r"queue", ("sqs", "az_bus")),
        (r"topic", ("sns", "pubsub")),
        (r"subscription", ("pubsub_sub",)),
        (r"table", ("dynamodb",)),
        (r"stream", ("kinesis", "firehose")),
        (r"function|lambda", ("lambda", "gcf", "az_site")),
        (r"cluster", ("eks", "ecs", "aks", "gke", "msk", "rds_cluster")),
        (r"secret", ("secret",)),
        (r"parameter|param\b|ssm", ("ssm",)),
        (r"storage_?account", ("az_storage",)),
        (r"log_?group", ("log_group",)),
        (r"database|db_|instance_identifier", ("rds", "cloudsql", "rds_cluster")),
    )
)
"""What a setting's own name says it holds the name of."""

_NAME_LOOKUPS: Final[Mapping[str, tuple[str, ...]]] = {
    "aws_lb": ("name",),
    "aws_db_instance": ("db_instance_identifier", "identifier"),
    "aws_rds_cluster": ("cluster_identifier",),
    "aws_elasticache_cluster": ("cluster_id",),
    "aws_elasticache_replication_group": ("replication_group_id",),
    "aws_eks_cluster": ("name",),
    "aws_ecs_cluster": ("cluster_name",),
}
"""Data sources that take the name under another setting than the resource does."""
_NOT_A_USE: Final = frozenset(
    {"tags", "tags_all", "labels", "effective_labels", "description", "name"}
)
_RECORDS: Final = frozenset(
    {"aws_route53_record", "cloudflare_record", "cloudflare_dns_record", "google_dns_record_set"}
    | {"azurerm_dns_a_record", "azurerm_dns_cname_record"}
)
_HOST: Final = re.compile(r"\b((?:[a-z0-9](?:[a-z0-9-]*[a-z0-9])?\.){1,8}[a-z]{2,24})\b", re.I)
_CLOUDS: Final = frozenset({"aws", "azure", "gcp"})
_MAX_TEXT: Final = 20_000


@dataclass(slots=True)
class _Index:
    """The managed resources of every deployment by what names them."""

    by_name: dict[tuple[str, str], list[tuple[Resource, Identity]]] = field(
        default_factory=lambda: defaultdict(list)
    )
    by_tag: dict[tuple[str, str], list[Resource]] = field(default_factory=lambda: defaultdict(list))
    hosts: dict[str, Resource] = field(default_factory=dict)

    @classmethod
    def of(cls, resources: Iterable[Resource]) -> _Index:
        index = cls()
        for resource in resources:
            if resource.mode != "managed" or resource.derived_from is not None:
                continue
            for identity in identities(resource, common=True):
                index.by_name[identity.family, identity.value].append((resource, identity))
            for tag in ("Name", "name"):
                value = _tag(resource, tag)
                if value is not None:
                    index.by_tag[canonical_type(resource.type), value].append(resource)
            if resource.type in _RECORDS:
                name = text_of(resource.attributes.get("name"))
                if name and "." in name:
                    index.hosts.setdefault(name.lower().rstrip("."), resource)
        return index

    def other(self, resource: Resource, wanted: Identity) -> Resource | None:
        """Return the one resource of another deployment with this identity."""
        found = [
            r
            for r, identity in self.by_name.get((wanted.family, wanted.value), ())
            if same_scope(identity, wanted)
        ]
        # Something of this name in the same deployment is what the code means.
        if any(r.deployment == resource.deployment for r in found):
            return None
        owners = {r.deployment for r in found}
        return found[0] if found and len(owners) == len(found) else None


def _tag(resource: Resource, key: str) -> str | None:
    tags = resource.attributes.get("tags")
    if tags is None or not isinstance(tags.value, dict):
        return None
    value = tags.value.get(key)
    return value if isinstance(value, str) and value and "${" not in value else None


def _texts(value: JSONValue, name: str) -> Iterator[tuple[str, str]]:
    """Yield ``(setting, text)`` for every text of a value; ``[{name, value}]`` lists too."""
    if isinstance(value, str):
        yield name, value[:_MAX_TEXT]
    elif isinstance(value, list):
        for item in value:
            yield from _texts(item, name)
    elif isinstance(value, dict):
        named = value.get("name") or value.get("key") or value.get("Name")
        for key, item in value.items():
            own = isinstance(named, str) and key.lower() in ("value", "values")
            yield from _texts(item, str(named) if own else key)


class _Finder:
    def __init__(self, stack: ParsedStack) -> None:
        self.stack = stack
        self.index = _Index.of(stack.resources)
        self.links: dict[tuple[str, str], DeploymentLink] = {}
        self.known: dict[tuple[str, str], AttrValue] = {}
        self.outputs: dict[tuple[str, str], StackOutput] = {
            (o.deployment or "", o.name): o for o in stack.outputs
        }
        self.uses: dict[str, list[Edge]] = defaultdict(list)
        self.kept: dict[str, list[str]] | None = None
        for edge in stack.edges:
            self.uses[edge.target].append(edge)
        order = {d.name: i for i, d in enumerate(stack.deployments)}
        # A copy reads what the live system has, never the other way round.
        self.order = order
        self.read = self._states()

    def link(self, source: Resource, target: Resource, attribute: str | None, why: str) -> None:
        if source.deployment == target.deployment or source.address == target.address:
            return
        self.links.setdefault(
            (source.address, target.address),
            DeploymentLink(
                source=source.address, target=target.address, attribute=attribute, reason=why
            ),
        )

    # -- outputs -------------------------------------------------------------------------------

    def _states(self) -> dict[tuple[str, str], str]:
        """Return the deployment whose state each remote state data source reads."""
        own: dict[str, list[str]] = defaultdict(list)
        for state in self.stack.states:
            if state.read_by is None and state.store is not None and state.deployment:
                own[state.store].append(state.deployment)
        found: dict[tuple[str, str], str] = {}
        for state in self.stack.states:
            if state.read_by is None or state.deployment is None:
                continue
            owners = own.get(state.store, []) if state.store is not None else []
            owners = [o for o in owners if o != state.deployment]
            if len(owners) == 1:
                found[state.deployment, _local(state.read_by)] = owners[0]
        return found

    def _output(self, deployment: str, reader: str, name: str) -> StackOutput | None:
        owner = self.read.get((deployment, reader))
        if owner is not None:
            return self.outputs.get((owner, name))
        if not self._undecided(deployment, reader):
            return None
        # The code leaves the place open (a partial backend): the one other deployment that
        # has an output of this name.
        found = [o for (d, n), o in self.outputs.items() if n == name and d != deployment]
        return found[0] if len(found) == 1 else None

    def _undecided(self, deployment: str, reader: str) -> bool:
        """Whether a state is read, but where it is or whose it is was not written down."""
        mine: list[StateStore] = [
            s
            for s in self.stack.states
            if s.deployment == deployment and s.read_by and _local(s.read_by) == reader
        ]
        if not mine:
            return False
        nameless = any(s.read_by is None and s.store is None for s in self.stack.states)
        return mine[0].store is None or nameless

    def from_outputs(self, resource: Resource) -> None:
        """Follow the outputs of other deployments that a resource's settings read."""
        here = resource.deployment or ""
        for name, value in resource.attributes.items():
            if not value.is_unknown:
                continue
            whole = value.value if isinstance(value.value, str) else None
            for _, text in _texts(value.value, name):
                if "terraform_remote_state" not in text:
                    continue
                for match in _REMOTE.finditer(text):
                    output = self._output(here, match[1], match[2])
                    if output is not None:
                        self._follow(resource, name, output, whole == match[0])
            if value.reason and "exported by another stack" in value.reason:
                for match in _EXPORT.finditer(value.reason + " "):
                    named = [
                        o
                        for (d, n), o in self.outputs.items()
                        if n == match[1].strip("'\"") and d != here
                    ]
                    if len(named) == 1:
                        self._follow(resource, name, named[0], whole=False)

    def _follow(self, resource: Resource, name: str, output: StackOutput, whole: bool) -> None:
        by_address = self.by_address
        for address in output.targets:
            target = by_address.get(address)
            if target is not None:
                self.link(resource, target, name, f"reads the output {output.name}")
        if whole and output.value is not None and "${" not in output.value:
            self.known[resource.address, name] = AttrValue(
                value=output.value, source=Source.DERIVED
            )

    @cached_property
    def by_address(self) -> Mapping[str, Resource]:
        """The stack's resources by address."""
        return {r.address: r for r in self.stack.resources}

    # -- lookups -------------------------------------------------------------------------------

    def from_lookup(self, data: Resource) -> None:
        """Follow a data source to the resource it looks up, for everything that uses it."""
        target, why = self._looked_up(data)
        if target is None:
            return
        self.link(data, target, None, why)
        for edge in self.uses.get(data.address, ()):
            user = self.by_address.get(edge.source)
            if user is not None:
                self.link(user, target, edge.attribute, why)
                for held in self._held_by(target):
                    said = f"reads it from the parameter {text_of(target.attributes.get('name'))}"
                    self.link(user, held, edge.attribute, said)

    def _held_by(self, parameter: Resource) -> list[Resource]:
        """Return the resources whose name, address or ARN a parameter keeps for others."""
        if parameter.type != "aws_ssm_parameter":
            return []
        if self.kept is None:
            self.kept = defaultdict(list)
            for edge in self.stack.edges:
                if edge.attribute == "value":
                    self.kept[edge.source].append(edge.target)
        found = (self.by_address.get(a) for a in self.kept.get(parameter.address, ()))
        return [r for r in found if r is not None and r.mode == "managed"]

    def _looked_up(self, data: Resource) -> tuple[Resource | None, str]:
        kind = canonical_type(data.type)
        for identity in self._names_of(data, kind):
            found = self.index.other(data, identity)
            if found is not None:
                return found, f"both name the {identity.noun} {identity.value}"
        name = _tag(data, "Name") or _filter(data, "tag:Name")
        if name is None:
            return None, ""
        tagged = self.index.by_tag.get((kind, name), [])
        if len(tagged) == 1 and tagged[0].deployment != data.deployment:
            return tagged[0], f"both have the tag Name {name}"
        return None, ""

    def _names_of(self, data: Resource, kind: str) -> Iterator[Identity]:
        yield from identities(data, common=True)
        for key in _NAME_LOOKUPS.get(kind, ()):
            value = data.attributes.get(key)
            if text_of(value) is not None and value is not None:
                sample = data.model_copy(
                    update={"attributes": {**data.attributes, _own_key(kind): value}}
                )
                yield from identities(sample, common=True)

    # -- names in settings ---------------------------------------------------------------------

    def from_text(self, resource: Resource) -> None:
        """Follow the names, ARNs and host names a resource's settings hold."""
        for attribute, value in resource.attributes.items():
            if attribute in _NOT_A_USE or value.value is None:
                continue
            for key, text in _texts(value.value, attribute):
                if len(text) < 3 or text.isdigit():
                    continue
                for wanted in _mentioned(text):
                    self._named(resource, attribute, wanted)
                for wanted in self._hinted(resource, attribute, key, text):
                    self._named(resource, attribute, wanted)
                self._hosts(resource, attribute, text)

    def _named(self, resource: Resource, attribute: str, wanted: Identity) -> None:
        found = self.index.other(resource, wanted)
        if found is not None:
            said = f"names the {_noun(found)} {wanted.value}"
            self.link(resource, found, attribute, said)

    def _hinted(
        self, resource: Resource, attribute: str, key: str, text: str
    ) -> Iterator[Identity]:
        """Yield what a plain name can stand for in a setting such as ``cluster_name``.

        One name can belong to a cluster on each cloud. Something of this name in the same
        deployment is what the code means, whichever kind it is. A resource's own argument
        names something of its own cloud; what a program is told in a variable can be anywhere.
        """
        wanted = list(_hints(text, key))
        named = [r for w in wanted for r, _ in self.index.by_name.get((w.family, w.value), ())]
        if any(r.deployment == resource.deployment for r in named):
            return
        own = key == attribute and resource.provider in _CLOUDS
        for identity in wanted:
            found = self.index.other(resource, identity)
            if found is None or (
                own and found.provider in _CLOUDS and found.provider != resource.provider
            ):
                continue
            yield identity

    def _hosts(self, resource: Resource, attribute: str, text: str) -> None:
        if not self.index.hosts or "." not in text or resource.type in _RECORDS:
            return
        for host in _HOST.findall(text):
            record = self.index.hosts.get(host.lower())
            if record is None or record.deployment == resource.deployment:
                continue
            behind = [
                r
                for e in self.stack.edges
                if e.source == record.address
                and (r := self.by_address.get(e.target)) is not None
                and not r.type.endswith("_zone")
                and r.mode == "managed"
            ]
            self.link(resource, (behind or [record])[0], attribute, f"calls {host.lower()}")


def _own_key(kind: str) -> str:
    return {
        "aws_db_instance": "identifier",
        "aws_rds_cluster": "cluster_identifier",
        "aws_elasticache_cluster": "cluster_id",
        "aws_elasticache_replication_group": "replication_group_id",
    }.get(kind, "name")


def _filter(data: Resource, wanted: str) -> str | None:
    """Return the one value a data source's ``filter`` blocks ask of ``wanted``."""
    value = data.attributes.get("filter")
    blocks = value.value if value is not None else None
    for block in blocks if isinstance(blocks, list) else []:
        if not isinstance(block, dict) or block.get("name") != wanted:
            continue
        values = block.get("values")
        if isinstance(values, list) and len(values) == 1 and isinstance(values[0], str):
            text = values[0]
            return None if "*" in text or "${" in text else text
    return None


def _noun(resource: Resource) -> str:
    return next((i.noun for i in identities(resource, common=True)), "resource")


def _mentioned(text: str) -> Iterator[Identity]:
    """Yield the identities a text names in full: an ARN, a queue's address, a host name."""
    if "arn:aws" in text:
        for service, region, _, rest in _ARN.findall(text):
            known = _ARN_FAMILIES.get(service)
            if known is None:
                continue
            family, prefix = known
            if not rest.startswith(prefix):
                continue
            name = rest.removeprefix(prefix)
            if family == "log_group":
                name = name.removesuffix(":*")
            elif family in ("s3", "dynamodb"):
                name = name.partition("/")[0]
            elif family == "lambda":
                name = name.partition(":")[0]
            elif family == "secret":  # AWS adds a dash and six characters
                name = re.sub(r"-(?:[A-Za-z0-9]{6}|\?{6}|\*)$", "", name)
            if name and "*" not in name:
                yield Identity(family, name, "region", region, family)
    if "." in text or "/" in text:
        for pattern, family in _HOSTS:
            for region, name in pattern.findall(text):
                plain = name.partition(":")[0] if family == "ecr" else name
                yield Identity(family, plain, "region", region, family)


def _hints(text: str, key: str) -> Iterator[Identity]:
    """Yield what a text that is only a name may name, going by the setting it is in."""
    if " " not in text and "${" not in text and "://" not in text and len(text) >= 4:
        for hint, families in _HINTS:
            if hint.search(key):
                for family in sorted(families):
                    yield Identity(family, text, "region", "", family)


def _local(address: str) -> str:
    head, mark, rest = address.partition(":")
    return rest if mark and "[" not in head else address


def find_links(stack: ParsedStack) -> ParsedStack:
    """Return ``stack`` with the links between its deployments, as edges and as records.

    A setting whose whole value is another deployment's output gets that value when it is
    known, marked as derived.
    """
    finder = _Finder(stack)
    for resource in stack.resources:
        if resource.deployment is None:
            continue
        finder.from_outputs(resource)
        if resource.mode == "data":
            finder.from_lookup(resource)
        else:
            finder.from_text(resource)
    links = [finder.links[k] for k in sorted(finder.links)]
    edges = [
        Edge(source=link.source, target=link.target, kind=EdgeKind.REFERENCE,
             attribute=link.attribute)
        for link in links
    ]  # fmt: skip
    if not finder.known:
        return stack.model_copy(update={"links": links, "edges": [*stack.edges, *edges]})
    resources: list[Resource] = []
    for resource in stack.resources:
        given = {n: v for (a, n), v in finder.known.items() if a == resource.address}
        resources.append(
            resource.model_copy(update={"attributes": {**resource.attributes, **given}})
            if given
            else resource
        )
    unknowns: list[UnknownRecord] = [
        u for u in stack.unknowns if (u.address or "", u.attribute or "") not in finder.known
    ]
    return stack.model_copy(
        update={
            "links": links,
            "edges": [*stack.edges, *edges],
            "resources": resources,
            "unknowns": unknowns,
        }
    )
