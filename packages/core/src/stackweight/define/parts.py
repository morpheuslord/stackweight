"""What does the work in a system, what it uses and how work reaches it, as the code shows it.

Everything here is read, never guessed: a server gets requests because a load balancer sends
them, a function starts because a queue delivers to it, a service uses a table because its
settings name it or its role lets it. What the code leaves open stays open, and becomes a
question (:mod:`stackweight.define.questions`).
"""

from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass
from functools import cached_property
from typing import Final, Literal

from stackweight.access.build import access_map
from stackweight.access.model import RolePermission
from stackweight.access.reader import GraphReader, blocks
from stackweight.catalog.loader import Catalog
from stackweight.define.phrases import slug, unique
from stackweight.graph.build import StackGraph, build_graph
from stackweight.history.capacity import label_for
from stackweight.history.system import live_stack
from stackweight.history.words import GENERIC, labels_of, noun_of
from stackweight.kubernetes.describe import WORKLOAD_TYPES
from stackweight.kubernetes.states import ENTRY_TYPES, SERVES
from stackweight.load.balancers import RequestLine, follow, read_balancers, urls_of
from stackweight.load.fitting import Trigger, triggers
from stackweight.models.graph import EdgeKind
from stackweight.models.parsed_stack import ParsedStack
from stackweight.models.resource import Resource

__all__ = ["Delivery", "Parts", "Store", "StoreKind", "Use", "Worker", "parts_of", "stem"]

type StoreKind = Literal["database", "cache", "bucket", "queue", "topic"]

_RUNS: Final = frozenset(
    {"aws_instance", "aws_autoscaling_group", "aws_lambda_function", "aws_ecs_service"}
    | {"aws_apprunner_service", "azurerm_linux_virtual_machine", "azurerm_windows_virtual_machine"}
    | {"azurerm_linux_virtual_machine_scale_set", "azurerm_windows_virtual_machine_scale_set"}
    | {"azurerm_linux_function_app", "azurerm_windows_function_app", "azurerm_linux_web_app"}
    | {"azurerm_windows_web_app", "azurerm_container_app", "azurerm_container_app_job"}
    | {"google_compute_instance", "google_compute_instance_group_manager"}
    | {"google_compute_region_instance_group_manager", "google_cloud_run_v2_service"}
    | {"google_cloud_run_service", "google_cloudfunctions2_function"}
    | {"google_cloudfunctions_function", "cloudflare_workers_script", "vercel_project"}
    | (WORKLOAD_TYPES - {"kubernetes_daemonset"})
)
"""Types that run the application's code. A DaemonSet looks after the nodes instead."""
_FUNCTIONS: Final = re.compile(r"lambda|function|workers_script")

_STORES: Final[tuple[tuple[StoreKind, re.Pattern[str]], ...]] = tuple(
    (kind, re.compile(pattern))  # type: ignore[misc]
    for kind, pattern in (
        ("cache", r"aws_elasticache_(?:cluster|replication_group|serverless_cache)"
         r"|azurerm_(?:redis_cache|managed_redis)|google_redis_(?:instance|cluster)"
         r"|google_memorystore_instance|upstash_redis_database|cloudflare_workers_kv_namespace"),
        ("database", r"aws_(?:db_instance|rds_cluster|dynamodb_table|docdb_cluster|neptune_cluster)"
         r"|azurerm_(?:postgresql|mysql)_flexible_server|azurerm_mssql_database"
         r"|azurerm_cosmosdb_account|google_sql_database_instance|google_firestore_database"
         r"|google_spanner_instance|google_bigtable_instance|google_alloydb_cluster"
         r"|supabase_project|neon_project|mongodbatlas_(?:advanced_)?cluster"
         r"|cloudflare_d1_database|planetscale_database"),
        ("bucket", r"aws_s3_bucket|azurerm_storage_account|google_storage_bucket"
         r"|cloudflare_r2_bucket"),
        ("queue", r"aws_sqs_queue|azurerm_servicebus_queue|azurerm_storage_queue"
         r"|google_pubsub_topic|aws_kinesis_stream|azurerm_eventhub|cloudflare_queue"),
        ("topic", r"aws_sns_topic|azurerm_servicebus_topic|aws_cloudwatch_event_bus"),
    )
)  # fmt: skip
_IMAGES: Final[tuple[tuple[StoreKind, re.Pattern[str]], ...]] = tuple(
    (kind, re.compile(rf"(?:^|/)(?:[a-z0-9.-]*-)?(?:{words})(?:-[a-z]+)?(?::|@|$)"))  # type: ignore[misc]
    for kind, words in (
        ("cache", "redis|valkey|memcached|dragonfly|keydb"),
        ("database", "postgres|postgresql|mysql|mariadb|percona|mongo|mongodb|cassandra|cockroach"
         "|clickhouse|elasticsearch|opensearch|timescaledb"),
        ("queue", "rabbitmq|kafka|nats|pulsar|redpanda|activemq"),
    )
)  # fmt: skip
"""Images of databases, caches and brokers that somebody runs in a cluster."""
_FRONTS: Final = re.compile(
    r"aws_(?:lb|alb|elb|apigatewayv2_api|api_gateway_rest_api|cloudfront_distribution)"
    r"|azurerm_(?:lb|application_gateway|cdn_frontdoor_profile|api_management)"
    r"|google_compute_(?:global_)?forwarding_rule"
    r"|cloudflare_(?:zone|load_balancer)"
    r"|kubernetes_(?:ingress|gateway)"
)
"""What a request passes before it reaches the code."""
_PLUMBING: Final = re.compile(
    r"aws_(?:lb|alb)_(?:listener|listener_rule|target_group|target_group_attachment)"
    r"|aws_autoscaling_attachment|aws_elb_attachment|aws_eip"
    r"|aws_apigatewayv2_(?:integration|route|stage)|aws_api_gateway_(?:integration|method|resource)"
    r"|aws_lambda_(?:permission|alias|version)"
    r"|azurerm_lb_\w+|azurerm_network_interface\w*|azurerm_cdn_frontdoor_\w+"
    r"|google_compute_(?:backend_service|region_backend_service|url_map|region_url_map"
    r"|target_https?_proxy|region_target_https?_proxy|instance_group|region_network_endpoint_group)"
    r"|cloudflare_(?:dns_record|load_balancer_pool|workers_route)|kubernetes_service|aws_route53_record"
)
"""What joins a front to the code behind it."""
_HELPERS: Final = re.compile(
    r"aws_launch_template|aws_launch_configuration|aws_ecs_task_definition"
    r"|google_compute_(?:region_)?instance_template|kubernetes_(?:config_map|secret)"
)
"""What holds the settings of the thing that runs."""

_TOLD: Final = re.compile(
    r"(?:^|[_-])(?:dlq|dead|failed|deadletter)|deadletter|dead[_-]?letter", re.I
)
"""Queues for what went wrong. Nothing an application does every day ends there."""
_SUPPORT: Final = re.compile(
    r"(?:^|[_-])(?:bastion|jump|nat|vpn|proxy|monitor\w*|prometheus|grafana|loki|jenkins|runner"
    r"|ansible|backup|k3s|node|control|master)(?:$|[_-])",
    re.I,
)
"""Machines that no user's request ends at."""

_READS: Final = re.compile(
    r"(?:^|[:.])(?:\*|get|list|read|query|scan|batchget|select|consume)", re.I
)
_WRITES: Final = re.compile(
    r"(?:^|[:.])(?:\*|put|post|write|insert|update|batchwrite|create|delete|send|publish|enqueue)",
    re.I,
)
_ROLE_READS: Final = re.compile(
    r"reader|viewer|receiver|subscriber|user|owner|contributor|admin", re.I
)
_ROLE_WRITES: Final = re.compile(
    r"contributor|owner|admin|sender|publisher|creator|writer|user", re.I
)
_TAKES: Final = re.compile(r"receive|consume|getrecords|subscriber|subscribe|:\*|^\*", re.I)
_GIVES: Final = re.compile(r"send|publish|putrecord|publisher|sender", re.I)

_MOST_STEPS: Final = 8
_MOST_PAIRS: Final = 4000
"""Most pairs of machine and store whose network rules are looked at."""
_INDEX: Final = re.compile(r"\[[^\]]*\]$")


@dataclass(frozen=True, slots=True)
class Store:
    """Somewhere data or messages are kept.

    Attributes:
        key: Its name for scripts, unique in the system.
        label: Its name for people.
        target: How a load file names it: an address, or a pattern for several like it.
        kind: What it is.
        members: The addresses it stands for.
        deployment: The deployment that declares it, when there are several.
        urls: Requests that the balancers' own rules send there, when the rules tell requests
            apart.
    """

    key: str
    label: str
    target: str
    kind: StoreKind
    members: frozenset[str]
    deployment: str | None


@dataclass(frozen=True, slots=True)
class Use:
    """One thing a worker uses, and which way."""

    store: Store
    reads: bool
    writes: bool


@dataclass(frozen=True, slots=True)
class Delivery:
    """A way work reaches something, as the code shows it.

    Attributes:
        way: What the work passes, first to last; empty for a schedule.
        schedule: The schedule as written, for one that has one.
        pushed: The cloud starts the worker by itself. Otherwise it asks for its work.
    """

    way: tuple[Store, ...]
    schedule: str | None = None
    pushed: bool = True


@dataclass(frozen=True, slots=True)
class Worker:
    """Something that runs the application's code: servers, a function, a service.

    Attributes:
        key: Its name for scripts, unique in the system.
        label: Its name for people.
        target: How a load file names it.
        members: The addresses it stands for.
        function: It is billed for the time it runs.
        support: Its name says that no request ends there, such as a bastion.
        path: What a request passes on the way to it, from the user inwards.
        open: The code lets users call it, through ``path`` or directly.
        deliveries: What starts it.
        uses: What it is known to use, other than what starts it.
        deployment: The deployment that declares it, when there are several.
    """

    key: str
    label: str
    target: str
    members: frozenset[str]
    function: bool
    support: bool
    path: tuple[str, ...]
    open: bool
    deliveries: tuple[Delivery, ...]
    uses: tuple[Use, ...]
    deployment: str | None
    urls: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class Parts:
    """A system, seen as what works and what it uses."""

    stack: ParsedStack
    graph: StackGraph
    workers: tuple[Worker, ...]
    stores: tuple[Store, ...]

    @property
    def names(self) -> dict[str, str]:
        """What people call each worker, by its key."""
        return {w.key: w.label for w in self.workers}


def stem(address: str) -> str:
    """Return an address without its index."""
    return _INDEX.sub("", address)


def _plain_name(resource: Resource) -> str:
    """Return the name in the code; an object of Kubernetes has its own after the namespace."""
    return resource.name.rpartition("/")[2].replace("_", "-").strip("-") or resource.type


def _kind_of(type_name: str) -> StoreKind | None:
    return next((kind for kind, pattern in _STORES if pattern.fullmatch(type_name)), None)


def _store_kind(resource: Resource) -> StoreKind | None:
    """Return what a resource keeps, for a workload by the image it runs."""
    if resource.type not in WORKLOAD_TYPES:
        return _kind_of(resource.type)
    containers = resource.attributes.get("containers")
    images = [str(c.get("image")) for c in blocks(containers.value if containers else None)]
    for kind, pattern in _IMAGES:
        if any(pattern.search(image) for image in images[:1]):
            return kind
    return None


def _runs_code(resource: Resource) -> bool:
    return resource.type in _RUNS and _store_kind(resource) is None


def _groups(resources: Iterable[Resource]) -> dict[str, list[Resource]]:
    out: dict[str, list[Resource]] = defaultdict(list)
    for resource in resources:
        out[stem(resource.address)].append(resource)
    return out


def _target(group: str, members: list[Resource]) -> str:
    indexed = any(r.address != group for r in members)
    return f"{group}[*]" if indexed else group


class _Finder:
    def __init__(self, stack: ParsedStack, graph: StackGraph) -> None:
        self.stack = stack
        self.graph = graph
        self.reader = GraphReader(graph)
        order = {d.name: i for i, d in enumerate(stack.deployments)}
        self.order = lambda r: (order.get(r.deployment or "", 0), r.address)
        self.labels = labels_of(stack.resources)
        self.out: dict[str, set[str]] = defaultdict(set)
        self.back: dict[str, set[str]] = defaultdict(set)
        for edge in graph.edges:
            if edge.kind in (EdgeKind.REFERENCE, EdgeKind.NETWORK) and edge.source != edge.target:
                self.out[edge.source].add(edge.target)
                self.back[edge.target].add(edge.source)
        self.keys: set[str] = set()
        counted = (
            r
            for r in graph.resources.values()
            if r.mode == "managed"
            and r.derived_from is None
            and (r.type in _RUNS or _store_kind(r) is not None)
        )
        self.called = self._names(_groups(sorted(counted, key=self.order)))

    # -- stores ------------------------------------------------------------------------------

    def _names(self, groups: Mapping[str, list[Resource]]) -> dict[str, str]:
        """Return a label for each group: its own name while that tells it from the others."""
        out: dict[str, str] = {}
        plain = {g: _plain_name(m[0]) for g, m in groups.items()}
        for group, members in groups.items():
            first = members[0]
            name, deployment = plain[group], first.deployment
            same = [g for g, n in plain.items() if n.lower() == name.lower()]
            if name.lower() in GENERIC:
                alone = len(members) == 1 and first.address == group
                name = label_for(first.address if alone else group, self.labels)
            elif len(same) > 1:
                noun = noun_of(first.type)
                nouns = [noun_of(groups[g][0].type) for g in same]
                if nouns.count(noun) == 1:
                    name = f"{name} {noun}"
                elif deployment and [groups[g][0].deployment for g in same].count(deployment) == 1:
                    name = f"{name} in {deployment}"
                else:
                    name = self.labels[first.address]
            out[group] = name
        return out

    def _named(self, group: str) -> tuple[str, str]:
        """Return the key and the label of a group of like resources."""
        label = self.called[group]
        key = unique(slug(label), self.keys)
        self.keys.add(key)
        return key, label

    def stores(self) -> list[Store]:
        found = [
            r
            for r in self.graph.resources.values()
            if r.mode == "managed" and r.derived_from is None and _store_kind(r) is not None
            and not _is_replica(r)
        ]  # fmt: skip
        out = []
        for group, members in _groups(sorted(found, key=self.order)).items():
            kind = _store_kind(members[0])
            if kind is None or (kind in ("queue", "topic") and _TOLD.search(members[0].name)):
                continue
            key, label = self._named(group)
            addresses = frozenset(r.address for r in members)
            out.append(
                Store(
                    key, label, _target(group, members), kind, addresses, members[0].deployment
                )
            )  # fmt: skip
        return out

    # -- workers -----------------------------------------------------------------------------

    def workers(self, stores: list[Store]) -> list[Worker]:
        by_address = {a: s for s in stores for a in s.members}
        found = [
            r
            for r in self.graph.resources.values()
            if r.mode == "managed" and r.derived_from is None and _runs_code(r)
        ]
        groups = _groups(sorted(found, key=self.order))
        fronts = {g: self._path([r.address for r in m]) for g, m in groups.items()}
        starts = self._starts()
        uses = {g: self._uses([r.address for r in m], by_address) for g, m in groups.items()}
        self._by_network(groups, uses, by_address)
        out = []
        urls = self._urls()
        for group, members in groups.items():
            key, label = self._named(group)
            addresses = frozenset(r.address for r in members)
            pushed = list(_deliveries(starts, addresses, by_address))
            first = {d.way[-1].key for d in pushed if d.way}
            path, served = fronts[group]
            taken = [
                u for u in uses[group].values() if u.store.kind == "queue" and u.reads
                and u.store.key not in first and not (served and u.writes)
            ]  # fmt: skip
            if (timed := _cron(members[0])) is not None:
                pushed.append(Delivery((), timed, pushed=False))
            deliveries = [*pushed, *(self._pulled(u.store, starts, by_address) for u in taken)]
            passed = {s.key for d in deliveries for s in d.way if s.kind in ("queue", "topic")}
            sources = {s.key for d in deliveries for s in d.way} - passed
            out.append(
                Worker(
                    key=key,
                    label=label,
                    target=_target(group, members),
                    members=addresses,
                    function=_FUNCTIONS.search(members[0].type) is not None,
                    support=_SUPPORT.search(members[0].name) is not None,
                    path=path,
                    open=served,
                    deliveries=tuple(deliveries),
                    uses=tuple(
                        # What a table or a bucket sets off does not write there again.
                        Use(u.store, reads=True, writes=False) if u.store.key in sources else u
                        for _, u in sorted(uses[group].items())
                        if u.store.key not in passed
                    ),
                    deployment=members[0].deployment,
                    urls=tuple(u for u, at in urls if not addresses.isdisjoint(at)),
                )
            )
        return out

    def _urls(self) -> list[tuple[str, frozenset[str]]]:
        """Return the requests that rules name, with what handles them, when not all are alike."""
        balancers = read_balancers(self.graph)
        found: list[tuple[str, frozenset[str]]] = []
        for url, entry in urls_of(balancers):
            ways = follow(balancers, RequestLine.read(url), [entry]).ways
            if follow(balancers, RequestLine.read(url)).ways:  # it says enough by itself
                handled = (a for w in ways if not w.answered and not w.mirror for a in w.at)
                found.append((url, frozenset(handled)))
        return found if len({at for _, at in found}) > 1 else []

    def _path(self, addresses: list[str]) -> tuple[tuple[str, ...], bool]:
        """Return what stands in front of a worker, from the user inwards, and whether any does."""
        path: list[str] = []
        here = set(addresses)
        for _ in range(3):  # a CDN, a gateway and a load balancer at most
            front = self._front(here, {*path, *addresses})
            if front is None:
                break
            path.insert(0, front)
            here = {front}
        direct = any(
            self.graph.resources[a].type == "aws_lambda_function_url"
            for s in addresses
            for a in self.back[s]
            if a in self.graph.resources
        )
        return tuple(path), bool(path) or direct

    def _front(self, start: set[str], passed: set[str]) -> str | None:
        """Walk through listeners, target groups and the like to the nearest front."""
        seen, edge = set(start), set(start)
        for _ in range(_MOST_STEPS):
            around = {n for a in edge for n in self._around(a)} - seen
            fronts = sorted(
                a
                for a in around
                if (r := self.graph.resources.get(a)) is not None
                and _FRONTS.fullmatch(r.type)
                and r.mode == "managed"
                and r.derived_from is None
                and a not in passed
            )
            if fronts:
                return fronts[0]
            seen |= around
            edge = {
                a
                for a in around
                if (r := self.graph.resources.get(a)) is not None and _PLUMBING.fullmatch(r.type)
            }
            if not edge:
                return None
        return None

    def _around(self, address: str) -> Iterator[str]:
        yield from self.back[address]
        resource = self.graph.resources.get(address)
        # A machine names its target group, and an attachment names both ends.
        if resource is not None and (resource.type in _RUNS or _PLUMBING.fullmatch(resource.type)):
            yield from self.out[address]
        yield from self._served.get(address, ())

    @cached_property
    def _served(self) -> dict[str, list[str]]:
        """Kubernetes entries by the workloads that answer for them."""
        found: dict[str, list[str]] = defaultdict(list)
        for r in self.graph.resources.values():
            served = r.attributes.get(SERVES) if r.type in ENTRY_TYPES else None
            for target in served.value if served and isinstance(served.value, list) else ():
                found[str(target)].append(r.address)
        return found

    # -- what starts what ---------------------------------------------------------------------

    def _starts(self) -> dict[str, list[Trigger]]:
        into: dict[str, list[Trigger]] = defaultdict(list)
        for t in triggers(self.graph):
            into[t.target].append(t)
        for edge in self.graph.edges:  # a CloudFormation bucket names what it notifies
            source = self.graph.resources.get(edge.source)
            if (
                source is not None
                and _kind_of(source.type) == "bucket"
                and (edge.attribute or "").startswith("notification")
            ):
                into[edge.target].append(Trigger(edge.source, edge.target, edge.source))
        return into

    def _pulled(
        self, store: Store, starts: Mapping[str, list[Trigger]], by_address: Mapping[str, Store]
    ) -> Delivery:
        """Return the way to a queue that something reads by itself."""
        before = [d.way for d in _deliveries(starts, store.members, by_address) if d.way]
        return Delivery((*(before[0] if len(before) == 1 else ()), store), pushed=False)

    # -- what uses what -----------------------------------------------------------------------

    def _uses(self, addresses: list[str], stores: Mapping[str, Store]) -> dict[str, Use]:
        """Return what settings and roles say a worker uses."""
        out: dict[str, Use] = {}

        def add(store: Store, reads: bool, writes: bool) -> None:
            old = out.get(store.key)
            out[store.key] = Use(
                store,
                reads or (old is not None and old.reads),
                writes or (old is not None and old.writes),
            )

        for permission in self._permissions:
            if permission.holder not in addresses or permission.effect != "allow":
                continue
            for target in permission.targets:
                if (found := stores.get(target)) is not None and permission.known:
                    add(found, *_ways(permission.actions, found.kind))
        named: set[str] = set()
        for address in addresses:
            resource = self.graph.resources[address]
            failed = set(self.reader.references(resource, "dead_letter_config"))
            helpers = [
                h
                for h in self.out[address]
                if h in self.graph.resources and _HELPERS.fullmatch(self.graph.resources[h].type)
            ]
            named |= {t for a in (address, *helpers) for t in self.out[a]} - failed
        for target in sorted(named):
            found = stores.get(target)
            if found is None or found.key in out:
                continue
            # A setting names a queue without saying whether messages go in or come out.
            add(found, True, True)
        return out

    @cached_property
    def _permissions(self) -> list[RolePermission]:
        return access_map(self.graph)[0].permissions

    def _by_network(
        self,
        groups: Mapping[str, list[Resource]],
        uses: Mapping[str, dict[str, Use]],
        stores: Mapping[str, Store],
    ) -> None:
        """Add the databases and caches whose firewall lets a worker in by name."""
        targets = [(a, s) for a, s in stores.items() if s.kind in ("database", "cache")]
        pairs = [
            (g, m[0].address, a, s)
            for g, m in groups.items()
            for a, s in targets
            if s.key not in uses[g] and s.deployment == m[0].deployment
        ]
        if not pairs or len(pairs) > _MOST_PAIRS:
            return
        _, checks = access_map(self.graph, [(w, a) for _, w, a, _ in pairs])
        for (group, _, _, store), check in zip(pairs, checks, strict=True):
            if check.network == "yes" and check.permission is None:
                uses[group][store.key] = Use(store, reads=True, writes=True)


def _cron(resource: Resource) -> str | None:
    """Return the schedule of a job that carries its own."""
    if resource.type != "kubernetes_cron_job":
        return None
    schedule = resource.attributes.get("schedule")
    known = schedule is not None and isinstance(schedule.value, str)
    return str(schedule.value) if schedule is not None and known else None


def _is_replica(resource: Resource) -> bool:
    source = resource.attributes.get("replicate_source_db")
    return source is not None and source.value is not None


def _ways(actions: Iterable[str], kind: StoreKind) -> tuple[bool, bool]:
    """Return whether actions of a policy, or the names of roles, read and write."""
    listed = list(actions)
    if kind in ("queue", "topic"):
        return any(_TAKES.search(a) for a in listed), any(_GIVES.search(a) for a in listed)
    roles = [a for a in listed if ":" not in a and a != "*"]
    if roles:
        return any(_ROLE_READS.search(a) for a in roles), any(_ROLE_WRITES.search(a) for a in roles)
    return any(_READS.search(a) for a in listed), any(_WRITES.search(a) for a in listed)


def _deliveries(
    starts: Mapping[str, list[Trigger]], wanted: Iterable[str], stores: Mapping[str, Store]
) -> Iterator[Delivery]:
    """Yield each way that ends at one of ``wanted``, from where its events begin."""
    waiting: list[tuple[str, tuple[Store, ...]]] = [(a, ()) for a in sorted(wanted)]
    seen: set[tuple[str, ...]] = set()
    while waiting:
        address, way = waiting.pop(0)
        for trigger in starts.get(address, ()):
            if not trigger.source:
                if trigger.schedule is not None:
                    yield Delivery(way, trigger.schedule)
                continue
            store = stores.get(trigger.source)
            if store is None or store in way or len(way) >= _MOST_STEPS:
                continue
            found = (store, *way)
            if tuple(s.key for s in found) in seen:
                continue
            seen.add(tuple(s.key for s in found))
            before = len([t for t in starts.get(trigger.source, ()) if t.source in stores])
            if before == 0:
                yield Delivery(found)
            waiting.append((trigger.source, found))


def parts_of(stack: ParsedStack, catalog: Catalog | None = None) -> Parts:
    """Return what works in the live system of ``stack``, and what it uses.

    Args:
        stack: The whole system. Copies are left out, and what two deployments declare is seen
            once.
        catalog: The catalog; the one shipped when not given.
    """
    live = live_stack(stack)
    graph = build_graph(live, catalog if catalog is not None else Catalog.load_builtin())
    finder = _Finder(live, graph)
    stores = finder.stores()
    return Parts(live, graph, tuple(finder.workers(stores)), tuple(stores))
