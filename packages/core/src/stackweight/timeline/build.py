"""Reduce a routed load and its stack to the model a simulation steps through.

The router already says how much of each operation every action puts on every resource. Here
that becomes work per event at each limit, and the limits themselves get their capacity: from
the definition, the benchmark library, the machine's published size, or a documented quota. A
limit with no known capacity is not guessed; it is listed in the model's ``gaps``.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from typing import Final

from stackweight.benchmarks.model import CapacityFigure
from stackweight.benchmarks.source import BenchmarkSource
from stackweight.load.capacity import capacity_for
from stackweight.load.definitions import CompiledDefinitions
from stackweight.load.expand import RequestPlan
from stackweight.load.operations import Dimension, Operation
from stackweight.load.routing import RoutingResult
from stackweight.load.targets import resolve_target
from stackweight.load.targets_schema import Target
from stackweight.load.walk import EXTERNAL
from stackweight.models.resource import Resource
from stackweight.pricing.source import InstanceSpec, PriceSource
from stackweight.timeline.facts import value_of
from stackweight.timeline.infra import Burst, read_group, spec_of
from stackweight.timeline.links import Links, LoadGraph, number
from stackweight.timeline.model import ActionModel, Leg, LoadModel, Pool, Station
from stackweight.timeline.queueing import Order
from stackweight.timeline.rules import table_scaling
from stackweight.timeline.schema import RuntimeDef

__all__ = ["build_model"]

_INDEX: Final = re.compile(r"^(?P<base>.+)\[[^\[\]]+\]$")
_MIB: Final = 1024 * 1024
_MACHINES: Final = re.compile(
    r"^(aws_(instance|autoscaling_group|db_instance|rds_cluster|rds_cluster_instance|ecs_service"
    r"|elasticache_\w+|eks_node_group|opensearch_domain|redshift_cluster|msk_cluster"
    r"|launch_template)"
    r"|azurerm_(linux|windows|orchestrated)_virtual_machine\w*|azurerm_service_plan"
    r"|azurerm_(linux|windows)_web_app|azurerm_\w*(postgresql|mysql|mssql|mariadb|redis)\w*"
    r"|azurerm_kubernetes_cluster_node_pool"
    r"|google_compute_(instance|region_instance)\w*|google_sql_\w+|google_redis_\w+"
    r"|google_container_node_pool|google_cloud_run\w*"
    r"|kubernetes_(deployment|stateful_set|daemonset|daemon_set|replica_set|pod)\w*)$"
)
_QUEUE_TYPES: Final = re.compile(
    r"sqs_queue|servicebus_queue|servicebus_subscription|storage_queue|pubsub|kinesis_stream"
    r"|eventhub|cloudflare_queue|mq_broker|msk_cluster"
)
_NAT_TYPES: Final = ("aws_nat_gateway",)
_NO_LIMIT: Final[Mapping[str, tuple[str, ...]]] = {
    # "Standard queues support a very high, nearly unlimited number of API calls per second"
    # https://docs.aws.amazon.com/AWSSimpleQueueService/latest/SQSDeveloperGuide/quotas-messages.html
    "aws_sqs_queue": ("queue_message_per_s",),
    # It adds capacity by itself; growing too fast is the ``sharp_rise`` finding.
    # https://docs.aws.amazon.com/elasticloadbalancing/latest/application/introduction.html
    "aws_lb": ("api_request_per_s", "network_bps"),
}
"""Limits a provider says do not exist, so their absence is not a gap."""
_LABELS: Final[Mapping[str, str]] = {
    "cpu_ms_per_s": "CPU",
    "memory_mb": "memory",
    "network_bps": "bandwidth",
    "connections": "connections",
    "disk_io_per_s": "disk operations",
    "disk_bytes_per_s": "disk throughput",
    "queries": "query capacity",
    "api_request_per_s": "requests per second",
    "function_invocation_per_s": "function starts per second",
    "queue_message_per_s": "messages per second",
    "service_call_per_s": "calls per second",
    "object_get_per_s": "reads per second",
    "object_put_per_s": "writes per second",
    "db_read_per_s": "read capacity",
    "db_write_per_s": "write capacity",
    "cache_read_per_s": "reads per second",
    "cache_write_per_s": "writes per second",
}
_QUERY_DIMENSIONS: Final = (
    "db_read_per_s",
    "db_write_per_s",
    "cache_read_per_s",
    "cache_write_per_s",
)
_UNITS: Final[Mapping[str, str]] = {
    "network_bps": "B/s",
    "disk_bytes_per_s": "B/s",
    "cpu_ms_per_s": "ms/s",
    "memory_mb": "MB",
    "connections": "connections",
}


def _base(address: str) -> str:
    match = _INDEX.match(address)
    return match["base"] if match else address


class _Builder:
    def __init__(
        self,
        graph: LoadGraph,
        defs: CompiledDefinitions,
        routed: RoutingResult,
        rates: Mapping[str, float],
        benchmarks: BenchmarkSource,
        prices: PriceSource,
        stored: Mapping[str, float],
    ) -> None:
        self.graph = graph
        self.defs = defs
        self.routed = routed
        self.rates = {a: r for a, r in rates.items() if r > 0}
        self.benchmarks = benchmarks
        self.prices = prices
        self.stored = stored
        self.links = Links(graph)
        self.names = sorted(self.rates)
        self.position = {a: i for i, a in enumerate(self.names)}
        self.pools: list[Pool] = []
        self.pool_of: dict[str, int] = {}
        self.stations: list[Station] = []
        self.facts: set[str] = set()
        self.gaps: list[tuple[str, str, str]] = []
        self.runtime: dict[str, list[RuntimeDef]] = {}
        for entry in defs.doc.runtime:
            for address in resolve_target(entry.target, graph.resources):
                self.runtime.setdefault(address, []).append(entry)
        clients = defs.doc.clients
        self.service_scv = self._squared(None, "app.service_cv")
        self.wait_scv = self._squared(clients.waits, "app.wait_cv")
        self.resolved: dict[str, list[str]] = {}
        self.connection_limits: dict[int, float] = {}

    def _squared(self, given: float | None, fact_id: str) -> float:
        if given is not None:
            return given * given
        self.facts.add(fact_id)
        return value_of(fact_id) ** 2

    def matched(self, target: Target) -> list[str]:
        key = repr(target)
        found = self.resolved.get(key)
        if found is None:
            found = resolve_target(target, self.graph.resources)
            self.resolved[key] = found
        return found

    def first_pool(self, addresses: Iterable[str]) -> int:
        return next((self.pool_of[a] for a in addresses if a in self.pool_of), -1)

    # Pools -----------------------------------------------------------------------------------

    def routes(self) -> dict[str, list[str]]:
        """Return the addresses each action's requests pass, from the client inwards."""
        steps: dict[str, dict[str, list[str]]] = {}
        for hop in self.routed.hops:
            if hop.operation != Operation.API_REQUEST:
                continue
            for action in hop.by_action:
                steps.setdefault(action, {}).setdefault(hop.source, []).append(hop.target)
        out: dict[str, list[str]] = {}
        for action, following in steps.items():
            seen: list[str] = []
            layer = following.get(EXTERNAL, [])
            while layer:
                fresh = [a for a in dict.fromkeys(layer) if a not in seen]
                seen.extend(fresh)
                layer = [t for a in fresh for t in following.get(a, [])]
            out[action] = seen
        return out

    def make_pools(self, routes: Mapping[str, list[str]]) -> dict[str, list[str]]:
        """Group the loaded addresses and order the pools, callers before what they call.

        Returns:
            Where each action is handled.
        """
        loaded: dict[str, set[str]] = {}
        for (address, _), figure in self.routed.demand.items():
            if address in self.graph.resources:
                loaded.setdefault(address, set()).update(figure.by_action)
        members: dict[tuple[str, str], list[str]] = {}
        for address in sorted(loaded):
            resource = self.graph.resources[address]
            members.setdefault((_base(address), resource.type), []).append(address)
        handled: dict[str, list[str]] = {}
        rank: dict[str, int] = {}
        for action in self.names:
            route = [a for a in routes.get(action, []) if a in loaded]
            doc = self.defs.doc.actions[action]
            plan = self.defs.plans.get(action)
            if doc.runs_on is not None:
                at = [a for a in self.matched(doc.runs_on) if a in self.graph.resources]
            elif plan is not None:
                at = [a for a in self.matched(plan.at) if a in self.graph.resources]
            else:
                at = self._ends(route, action)
            handled[action] = at
            before = [a for a in route if a not in at]
            for i, address in enumerate(before):
                rank[address] = max(rank.get(address, 0), i)
            for address in at:
                rank[address] = max(rank.get(address, 0), len(before))
            for address, actions in loaded.items():
                if action in actions and address not in before and address not in at:
                    rank[address] = max(rank.get(address, 0), len(before) + 1)
        keys = sorted(members, key=lambda k: (max(rank.get(a, 0) for a in members[k]), k))
        for key in keys:
            self._add_pool(key[0], members[key])
        # A handler that no operation touches (all its work is waiting) still needs a pool.
        for at in handled.values():
            for address in at:
                if address not in self.pool_of:
                    self._add_pool(_base(address), [a for a in at if _base(a) == _base(address)])
        return handled

    def _ends(self, route: list[str], action: str) -> list[str]:
        """Return the last resources on a request's way: those that pass it to nobody."""
        passing = {
            h.source
            for h in self.routed.hops
            if h.operation == Operation.API_REQUEST and action in h.by_action
        }
        ends = [a for a in route if a not in passing]
        kinds = [a for a in ends if _MACHINES.match(self.graph.resources[a].type)]
        return kinds or ends

    def _add_pool(self, base: str, addresses: list[str]) -> None:
        groups = [
            read_group(a, self.links, self.prices, self.runtime.get(a, ()), self.stored.get(a, 0.0))
            for a in addresses
        ]
        index = len(self.pools)
        label = addresses[0] if len(addresses) == 1 else base
        group = groups[0]
        count = sum(g.instances for g in groups)
        if group.scaling is not None:
            count = min(max(count, group.scaling.min), group.scaling.max)
        pool = Pool(label, tuple(addresses), group, count)
        if group.elastic is None or group.elastic.kind == "container":
            pool.workers = group.concurrency
        for entry in self.runtime.get(addresses[0], ()):
            if entry.queue_limit is not None:
                pool.queue_limit = entry.queue_limit
        self.pools.append(pool)
        for address in addresses:
            self.pool_of[address] = index
        self.gaps.extend((label, "disk_bytes_per_s", note) for note in group.notes)
        self.facts.update(group.facts)
        if group.scaling is not None:
            self.facts.update(group.scaling.facts)
        if group.elastic is not None:
            self.facts.update(group.elastic.facts)

    # Stations --------------------------------------------------------------------------------

    def spread_of(self, pool: Pool) -> float:
        spread = self.service_scv
        for entry in self.runtime.get(pool.members[0], ()):
            if entry.variability is not None:
                spread = entry.variability**2
        return spread

    def add_station(self, station: Station) -> int:
        index = len(self.stations)
        station.label = station.label or _LABELS.get(station.dimension, station.dimension)
        station.unit = station.unit or _UNITS.get(station.dimension, "per second")
        self.stations.append(station)
        self.pools[station.pool].stations.append(index)
        if station.dimension == Dimension.CPU_MS_PER_S:
            self.pools[station.pool].cpu = index
        if station.fact is not None:
            self.facts.add(station.fact)
        return index

    def figure(self, resource: Resource, dimension: str) -> CapacityFigure | str:
        spec: InstanceSpec | None = None
        pool = self.pools[self.pool_of[resource.address]]
        if pool.group.machine is not None:
            region = self.graph.region_of(resource.address)
            spec = spec_of(pool.group.machine, resource.provider, region, self.prices)
        return capacity_for(resource, dimension, spec, self.benchmarks)

    def per_event(
        self, pool: Pool, dimension: str, routed: RoutingResult | None = None
    ) -> dict[int, float]:
        """Return the units one event of each action puts on a dimension of the pool."""
        out: dict[int, float] = {}
        for address in pool.members:
            demand = (routed or self.routed).demand.get((address, dimension))
            if demand is None:
                continue
            for action, amount in demand.by_action.items():
                if action in self.position and amount > 0:
                    i = self.position[action]
                    out[i] = out.get(i, 0.0) + amount / self.rates[action]
        return out

    def calls(self, pool: Pool, operations: Iterable[str]) -> dict[int, float]:
        """Return the calls one event of each action makes to the pool."""
        out: dict[int, float] = {}
        for address in pool.members:
            for op in operations:
                for action, rate in self.routed.op_rates.get((address, op), {}).items():
                    if action in self.position and rate > 0:
                        i = self.position[action]
                        out[i] = out.get(i, 0.0) + rate / self.rates[action]
        return out

    def make_stations(self) -> None:
        dimensions: dict[int, set[str]] = {}
        for address, dimension in self.routed.demand:
            if address in self.pool_of:
                dimensions.setdefault(self.pool_of[address], set()).add(dimension)
        for index, pool in enumerate(self.pools):
            found = dimensions.get(index, set())
            machine = _MACHINES.match(pool.group.type) is not None
            for dimension in sorted(found):
                if dimension == Dimension.STORAGE_BYTES:
                    continue
                if machine:
                    self._machine_station(index, pool, dimension)
                else:
                    self._service_station(index, pool, dimension)
            if machine:
                self._query_station(index, pool, found)
            self._lock_station(index, pool)
            if pool.group.elastic is not None and pool.group.elastic.kind == "function":
                self._function_rate(index, pool)

    def _known(self, pool: Pool, dimension: str) -> tuple[float, str] | None:
        """Return a machine's capacity on a dimension per instance, with its source."""
        resource = self.graph.resources[pool.members[0]]
        figure = self.figure(resource, dimension)
        group = pool.group
        own = {
            "cpu_ms_per_s": (group.vcpus * 1000, "vCPUs of one instance") if group.vcpus else None,
            "memory_mb": (group.memory / _MIB, "memory of one instance") if group.memory else None,
            "network_bps": (group.bandwidth, "published bandwidth") if group.bandwidth else None,
            "disk_io_per_s": (group.disk_io.ceiling, "volume") if group.disk_io else None,
            "disk_bytes_per_s": (group.disk_bytes.ceiling, "volume") if group.disk_bytes else None,
        }.get(dimension)
        set_by_hand = any(e.vcpus is not None for e in self.runtime.get(pool.members[0], ()))
        if own is not None and (
            set_by_hand or not isinstance(figure, CapacityFigure) or figure.method == "derived"
        ):
            return own
        if isinstance(figure, CapacityFigure):
            each = max(pool.instances / len(pool.members), 1.0)
            return figure.value / each, figure.entry_id
        self.gap(pool, dimension, figure)
        return None

    def gap(self, pool: Pool, dimension: str, reason: str) -> None:
        if dimension in _NO_LIMIT.get(pool.group.type, ()):
            return
        if dimension == Dimension.CPU_MS_PER_S:
            reason += "; set vcpus for it under runtime"
        self.gaps.append((pool.label, dimension, reason))

    def _machine_station(self, index: int, pool: Pool, dimension: str) -> None:
        group = pool.group
        work = self.per_event(pool, dimension)
        if not work or dimension in _QUERY_DIMENSIONS:
            return
        if dimension not in (
            "cpu_ms_per_s",
            "memory_mb",
            "network_bps",
            "connections",
            "disk_io_per_s",
            "disk_bytes_per_s",
        ):
            figure = self.figure(self.graph.resources[pool.members[0]], dimension)
            if isinstance(figure, CapacityFigure):
                self._rate(index, dimension, figure, work, per_member=True)
            return
        known = self._known(pool, dimension)
        if known is None:
            return
        capacity, source = known
        station = Station(index, dimension, "queue", capacity, source=source)
        station.spread = self.spread_of(pool)
        if dimension == "cpu_ms_per_s":
            station.servers = max(1, -int(-capacity // 1000))
            station.order = self._order(pool, "shared")
            sizes = group.cpu_credits
            if sizes is not None:
                station.burst = Burst(
                    capacity * sizes.baseline, capacity, sizes.max_credits * 60_000, "cpu credits"
                )
                station.unlimited = group.unlimited
        elif dimension == "network_bps":
            station.order = "shared"
            if group.network is not None and group.network.baseline < capacity:
                saved = (capacity - group.network.baseline) * group.network.credits
                station.burst = Burst(group.network.baseline, capacity, saved, group.network.fact)
                station.fact = group.network.fact
        elif dimension in ("disk_io_per_s", "disk_bytes_per_s"):
            burst = group.disk_io if dimension == "disk_io_per_s" else group.disk_bytes
            if burst is not None and burst.credits > 0:
                station.burst = burst
            station.fact = burst.fact if burst is not None else None
        else:
            station.kind = "held"
        for action, units in work.items():
            station.add(
                action,
                units,
                self._cpu_visits(action, pool) if dimension == "cpu_ms_per_s" else 1.0,
            )
        self.add_station(station)

    def _order(self, pool: Pool, usual: Order) -> Order:
        for entry in reversed(self.runtime.get(pool.members[0], [])):
            if entry.order is not None:
                return entry.order
        return usual

    def _cpu_visits(self, action: int, pool: Pool) -> float:
        """Return how many separate pieces of CPU work an event brings to the pool."""
        plan = self.defs.plans.get(self.names[action])
        if plan is None:
            return 1.0
        return (
            sum(
                s.share * s.times
                for s in plan.steps
                if s.do == "compute" and not set(pool.members).isdisjoint(self.matched(s.target))
            )
            or 1.0
        )

    def _query_station(self, index: int, pool: Pool, dimensions: set[str]) -> None:
        """A database's reads and writes share its hardware, so their shares add up."""
        resource = self.graph.resources[pool.members[0]]
        station = Station(index, "queries", "queue", 1.0, unit="share of capacity")
        station.servers = max(1, round(pool.group.vcpus or 1))
        station.spread = self.spread_of(pool)
        station.order = "in_order"
        sources: list[str] = []
        for dimension in _QUERY_DIMENSIONS:
            if dimension not in dimensions:
                continue
            figure = self.figure(resource, dimension)
            if isinstance(figure, str):
                if pool.cpu is None:
                    self.gap(pool, dimension, figure)
                continue
            sources.append(figure.entry_id)
            each = figure.value / max(pool.instances / len(pool.members), 1.0)
            for action, calls in self.per_event(pool, dimension).items():
                station.add(action, calls / each, calls)
        if sources:
            station.source = ", ".join(sources)
            self.add_station(station)

    def _lock_station(self, index: int, pool: Pool) -> None:
        for entry in self.runtime.get(pool.members[0], ()):
            if entry.lock is not None:
                station = Station(index, "row_lock", "queue", 1000.0, unit="ms/s", spread=1.0)
                station.label, station.source = "the busiest row", "runtime setting"
                station.per_instance = False
                share, held = entry.lock.share, entry.lock.held
                for action, calls in self.calls(pool, (Operation.DB_WRITE,)).items():
                    station.add(action, calls * share * held, calls * share)
                if station.work:
                    self.add_station(station)

    def _function_rate(self, index: int, pool: Pool) -> None:
        elastic = pool.group.elastic
        calls = self.calls(pool, (Operation.FUNCTION_INVOCATION,))
        if elastic is None or not calls:
            return
        fact_id = "lambda.rps_per_concurrency"
        capacity = elastic.high * value_of(fact_id)
        station = Station(index, "function_invocation_per_s", "rate", capacity, fact=fact_id)
        station.per_instance, station.source = False, fact_id
        for action, amount in calls.items():
            station.add(action, amount, amount)
        self.add_station(station)

    def _rate(
        self,
        index: int,
        dimension: str,
        figure: CapacityFigure,
        work: dict[int, float],
        *,
        per_member: bool = False,
    ) -> Station:
        pool = self.pools[index]
        count = len(pool.members) if per_member or "account" not in figure.scope else 1
        station = Station(index, dimension, "rate", figure.value * count)
        station.per_instance = False
        station.source = figure.entry_id
        station.is_account_limit = "account" in figure.scope
        for action, units in work.items():
            station.add(action, units, units)
        self.add_station(station)
        return station

    def _service_station(self, index: int, pool: Pool, dimension: str) -> None:
        resource = self.graph.resources[pool.members[0]]
        work = self.per_event(pool, dimension)
        if not work:
            return
        if resource.type == "aws_dynamodb_table" and dimension in (
            "db_read_per_s",
            "db_write_per_s",
        ):
            self._table(index, pool, dimension)
            return
        elastic = pool.group.elastic
        if dimension in ("cpu_ms_per_s", "function_ms_per_s", "memory_mb"):
            if elastic is None:
                figure = self.figure(resource, dimension)
                if isinstance(figure, str):
                    self.gap(pool, dimension, figure)
            return
        if (
            elastic is not None
            and elastic.kind == "function"
            and dimension in ("function_invocation_per_s", "api_request_per_s")
        ):
            return
        figure = self.figure(resource, dimension)
        if isinstance(figure, str):
            if dimension != Dimension.LOG_BYTES_PER_S:
                self.gap(pool, dimension, figure)
            return
        if dimension == "connections":
            station = Station(index, dimension, "held", figure.value, source=figure.entry_id)
            for action, units in work.items():
                station.add(action, units, 1.0)
            self.add_station(station)
            return
        if dimension == "network_bps" and "account" not in figure.scope:
            station = Station(
                index, dimension, "queue", figure.value, source=figure.entry_id, order="shared"
            )
            for action, units in work.items():
                station.add(action, units, 1.0)
            self.add_station(station)
            return
        station = self._rate(index, dimension, figure, work)
        if resource.type.startswith("aws_api"):
            saved = value_of("apigateway.burst")
            station.burst = Burst(station.capacity, float("inf"), saved, "apigateway.burst")
            station.fact = "apigateway.burst"

    def _table(self, index: int, pool: Pool, dimension: str) -> None:
        """A DynamoDB table: provisioned or on-demand throughput, and its busiest partition."""
        address = pool.members[0]
        attrs = self.links.attrs(address)
        reads = dimension == "db_read_per_s"
        op = Operation.DB_READ if reads else Operation.DB_WRITE
        units: dict[int, float] = {}
        calls = self.calls(pool, (op,))
        total = sum(calls[i] * self.rates[self.names[i]] for i in calls)
        for member in pool.members:
            counted = self.routed.request_units.get((member, op), 0.0)
            for i, amount in calls.items():
                units[i] = units.get(i, 0.0) + (amount * counted / total if total else amount)
        if attrs.get("billing_mode") == "PAY_PER_REQUEST":
            first = "dynamodb.on_demand_reads" if reads else "dynamodb.on_demand_writes"
            station = Station(index, dimension, "rate", value_of(first), fact=first)
            station.source = "on_demand"
            self.facts.update(
                ("dynamodb.on_demand_growth", "dynamodb.on_demand_window_s", "dynamodb.table_quota")
            )
        else:
            given = number(attrs.get("read_capacity" if reads else "write_capacity"))
            if given is None:
                self.gap(pool, dimension, "its provisioned capacity is not known")
                return
            kept = value_of("dynamodb.burst_s")
            station = Station(index, dimension, "rate", given, fact="dynamodb.burst_s")
            station.burst = Burst(given, float("inf"), given * kept, "dynamodb.burst_s")
            station.source = "provisioned capacity"
            name = "ReadCapacityUnits" if reads else "WriteCapacityUnits"
            station.autoscale = table_scaling(address, self.links, name)
            if station.autoscale is not None:
                self.facts.update(station.autoscale.facts)
        station.per_instance, station.unit = False, "units/s"
        for action, amount in units.items():
            station.add(action, amount, calls[action])
        self.add_station(station)
        for entry in self.runtime.get(address, ()):
            if entry.hot_key:
                fact_id = "dynamodb.partition_reads" if reads else "dynamodb.partition_writes"
                hot = Station(index, f"hot_{dimension}", "rate", value_of(fact_id), fact=fact_id)
                hot.per_instance, hot.source, hot.unit = False, fact_id, "units/s"
                hot.label = "the busiest partition key"
                for action, amount in units.items():
                    hot.add(action, amount * entry.hot_key, calls[action] * entry.hot_key)
                self.add_station(hot)

    # Actions ---------------------------------------------------------------------------------

    def make_actions(
        self, handled: Mapping[str, list[str]], routes: Mapping[str, list[str]]
    ) -> list[ActionModel]:
        self._connection_pools()
        out: list[ActionModel] = []
        for i, name in enumerate(self.names):
            doc = self.defs.doc.actions[name]
            action = ActionModel(name, self.rates[name], doc.runs_on is None)
            action.handler = self.first_pool(handled[name])
            messages = frozenset(
                a
                for (a, op), by in self.routed.op_rates.items()
                if op == Operation.QUEUE_MESSAGE
                and name in by
                and _QUEUE_TYPES.search(self.graph.resources[a].type)
            )
            if action.external:
                action.feeds = messages
            else:
                action.queues = messages
            path = [a for a in routes.get(name, []) if a not in handled[name]]
            self._path_legs(action, i, path)
            plan = self.defs.plans.get(name)
            if plan is not None:
                self._plan_legs(action, i, plan)
            else:
                self._operation_legs(action, i)
            out.append(action)
        for index, pool in enumerate(self.pools):
            here = [a for a in out if a.handler == index]
            pool.backlog_only = bool(here) and not any(a.external for a in here)
        self._outbound(out)
        return out

    def _waits(self, pool: int, action: int, *, skip_cpu: bool) -> Iterable[tuple[int, Station]]:
        """Yield the stations of ``pool`` where the action's requests take turns."""
        for index in self.pools[pool].stations if pool >= 0 else ():
            station = self.stations[index]
            if station.kind != "queue" or action not in station.work:
                continue
            if skip_cpu and index == self.pools[pool].cpu:
                continue
            yield index, station

    def _path_legs(self, action: ActionModel, i: int, path: list[str]) -> None:
        for pool in dict.fromkeys(self.pool_of[a] for a in path if a in self.pool_of):
            for index, station in self._waits(pool, i, skip_cpu=False):
                label = f"{self.pools[pool].label}: {station.label}"
                visits = station.visits[i]
                action.legs.append(Leg(label, 0.0, station=index, visits=visits, in_path=True))

    def _cpu_leg(
        self,
        action: ActionModel,
        i: int,
        base_ms: float,
        visits: float,
        share: float = 1.0,
        name: str = "CPU work",
    ) -> None:
        pool = action.handler
        station = self.pools[pool].cpu if pool >= 0 else None
        spread = self.spread_of(self.pools[pool]) if pool >= 0 else self.service_scv
        index = station if station is not None and i in self.stations[station].work else -1
        action.legs.append(
            Leg(name, base_ms, spread / max(visits, 1.0), index, visits, share, is_cpu=True)
        )

    def _plan_legs(self, action: ActionModel, i: int, plan: RequestPlan) -> None:
        steps = self.defs.doc.actions[action.name].request
        doc_steps = steps.steps if steps is not None else []
        first = len(action.legs)
        previous = -1
        seen: set[int] = set()
        for n, step in enumerate(plan.steps):
            at_handler = step.target == plan.at
            if step.do == "compute" and at_handler:
                self._cpu_leg(
                    action,
                    i,
                    step.time_ms,
                    max(step.times, 1e-9),
                    step.share,
                    step.label or "CPU work",
                )
                main = len(action.legs) - 1
            else:
                pool = self.first_pool(self.matched(step.target))
                waiting = [
                    (s, st)
                    for s, st in self._waits(pool, i, skip_cpu=False)
                    if st.dimension != "network_bps"
                ]
                name = step.label or f"{step.do.replace('_', ' ')}: {self._name(step.target, pool)}"
                works = step.do == "compute" and pool >= 0
                spread = self.spread_of(self.pools[pool]) if works else self.wait_scv
                leg = Leg(
                    name,
                    step.time_ms,
                    spread / max(step.times, 1.0),
                    visits=step.times,
                    share=step.share,
                    pool=pool,
                )
                if waiting:
                    leg.station = waiting[0][0]
                    seen.update(s for s, _ in waiting)
                self._hold_connection(action, leg, pool)
                action.legs.append(leg)
                main = len(action.legs) - 1
                for index, _ in waiting[1:]:
                    action.legs.append(
                        Leg(
                            f"{name} ({self.stations[index].label})",
                            0.0,
                            station=index,
                            visits=step.times,
                            share=step.share,
                        )
                    )
            if n and n < len(doc_steps) and doc_steps[n].alongside and previous >= first:
                action.legs[main].beside = previous
            previous = main
        for pool in range(len(self.pools)):
            if pool == action.handler:
                for index, station in self._waits(pool, i, skip_cpu=True):
                    if index not in seen and station.dimension != "pool_connections":
                        label = f"{self.pools[pool].label}: {station.label}"
                        action.legs.append(Leg(label, 0.0, station=index))

    def _name(self, target: Target, pool: int) -> str:
        if pool >= 0:
            return self.pools[pool].label
        return target if isinstance(target, str) else target.type

    def _connection(self, handler: int, pool: int) -> int:
        if handler < 0 or pool < 0 or pool not in self.pools[handler].connections:
            return -1
        for index in self.pools[handler].stations:
            station = self.stations[index]
            if station.dimension == "pool_connections" and station.towards == pool:
                return index
        return -1

    def _hold_connection(self, action: ActionModel, leg: Leg, pool: int) -> None:
        """Make ``leg`` hold a connection, and wait for one the first time."""
        index = self._connection(action.handler, pool)
        if index < 0:
            return
        leg.connections = index
        if not any(other.connections == index for other in action.legs):
            label = self.stations[index].label
            action.legs.append(Leg(f"waiting for a {label}", 0.0, station=index))

    def _operation_legs(self, action: ActionModel, i: int) -> None:
        """Build the legs of an action given as a list of operations.

        ``latency_ms`` is the whole time at rest: the CPU time is taken out of it, and the
        rest is waiting for other services. Queueing is added on top wherever it happens.
        """
        latency = self.defs.latency_ms.get(action.name)
        in_path = {leg.station for leg in action.legs}
        cpu_ms = 0.0
        amount = self.defs.amounts.get(action.name, {}).get(Operation.CPU_MS, 0.0)
        cpu_pools = [
            p for p, pool in enumerate(self.pools) if self.calls(pool, (Operation.CPU_MS,)).get(i)
        ]
        if amount > 0 and cpu_pools:
            if action.handler not in cpu_pools:
                action.handler = cpu_pools[0] if action.handler < 0 else action.handler
            cpu_ms = self.calls(self.pools[cpu_pools[0]], (Operation.CPU_MS,)).get(i, 0.0)
            if action.handler in cpu_pools:
                cpu_ms = self.calls(self.pools[action.handler], (Operation.CPU_MS,)).get(i, 0.0)
                self._cpu_leg(action, i, cpu_ms, 1.0)
        rest = (latency or 0.0) - cpu_ms
        connection = -1
        if action.handler >= 0:
            connections = [
                self._connection(action.handler, p) for p in self.pools[action.handler].connections
            ]
            connection = next((c for c in connections if c >= 0), -1)
        if rest > 0:
            leg = Leg("waiting for other services", rest, self.wait_scv)
            if connection >= 0:
                self._hold_connection(action, leg, self.stations[connection].towards)
            action.legs.append(leg)
        action.timed = latency is not None
        for pool in range(len(self.pools)):
            for index, station in self._waits(pool, i, skip_cpu=pool == action.handler):
                if index in in_path or station.dimension == "pool_connections":
                    continue
                label = f"{self.pools[pool].label}: {station.label}"
                own = Leg(label, 0.0, station=index, visits=station.visits[i], pool=pool)
                if pool != action.handler:
                    self._hold_connection(action, own, pool)
                action.legs.append(own)

    def _connection_pools(self) -> None:
        """Add a station for each connection pool the definition gives a group."""
        for index, pool in enumerate(list(self.pools)):
            for entry in self.runtime.get(pool.members[0], ()):
                for given in entry.connections:
                    target = self.first_pool(self.matched(given.to))
                    if target < 0 or target == index or target in pool.connections:
                        continue
                    pool.connections[target] = given.per_instance
                    station = Station(
                        index,
                        "pool_connections",
                        "queue",
                        given.per_instance * 1000.0,
                        given.per_instance,
                    )
                    station.label = f"connection pool to {self.pools[target].label}"
                    station.source, station.unit = "runtime setting", "ms/s"
                    station.towards = target
                    self.add_station(station)
                    accepts = self.figure(
                        self.graph.resources[self.pools[target].members[0]], "connections"
                    )
                    if isinstance(accepts, CapacityFigure):
                        members = len(self.pools[target].members)
                        self.connection_limits[target] = accepts.value * members

    def _outbound(self, actions: list[ActionModel]) -> None:
        """Add the ports a NAT gateway or a hosting plan has for each outside address."""
        gateways: Mapping[str, list[str]] = getattr(self.graph, "gateways", {})
        for i, action in enumerate(actions):
            plan = self.defs.plans.get(action.name)
            if plan is None or action.handler < 0:
                continue
            handler = self.pools[action.handler]
            here = self.graph.resources[handler.members[0]]
            for step in plan.steps:
                targets = self.matched(step.target)
                if step.do == "compute" or not targets:
                    continue
                if self.graph.resources[targets[0]].provider == here.provider:
                    continue
                reuse = all(e.reuse_connections for e in self.runtime.get(here.address, ()))
                held = step.time_ms / 1000 * step.share
                if not reuse:
                    held += value_of("appservice.snat_reclaim_s") * step.share * step.times
                if here.type.startswith(
                    ("azurerm_linux_web_app", "azurerm_windows_web_app", "azurerm_service_plan")
                ):
                    self._ports(action.handler, i, targets[0], held, "appservice.snat_ports", True)
                for gateway in gateways.get(here.address, []):
                    if self.graph.resources[gateway].type in _NAT_TYPES:
                        if gateway not in self.pool_of:
                            self._add_pool(_base(gateway), [gateway])
                        share = held / len(gateways[here.address])
                        fact_id = "nat.connections_per_destination"
                        self._ports(self.pool_of[gateway], i, targets[0], share, fact_id, False)

    def _ports(
        self, pool: int, action: int, target: str, held: float, fact_id: str, per_instance: bool
    ) -> None:
        dimension = f"ports to {target}"
        for index in self.pools[pool].stations:
            if self.stations[index].dimension == dimension:
                self.stations[index].add(action, held, 1.0)
                return
        station = Station(pool, dimension, "held", value_of(fact_id), fact=fact_id)
        station.label, station.unit = dimension, "connections"
        station.per_instance, station.source = per_instance, fact_id
        station.add(action, held, 1.0)
        self.add_station(station)

    def cold(self, routed: RoutingResult) -> dict[tuple[int, int], float]:
        """Return the work per event with an empty cache, where it is more than usual."""
        out: dict[tuple[int, int], float] = {}
        for index, station in enumerate(self.stations):
            pool = self.pools[station.pool]
            if station.dimension in ("row_lock", "pool_connections"):
                continue
            names = _QUERY_DIMENSIONS if station.dimension == "queries" else (station.dimension,)
            usual: dict[int, float] = {}
            colder: dict[int, float] = {}
            for name in names:
                for i, units in self.per_event(pool, name).items():
                    usual[i] = usual.get(i, 0.0) + units
                for i, units in self.per_event(pool, name, routed).items():
                    colder[i] = colder.get(i, 0.0) + units
            for i, units in colder.items():
                before = usual.get(i, 0.0)
                if units > before * 1.0001 and before > 0 and i in station.work:
                    out[(index, i)] = station.work[i] * units / before
        return out


def build_model(
    graph: LoadGraph,
    defs: CompiledDefinitions,
    routed: RoutingResult,
    rates: Mapping[str, float],
    benchmarks: BenchmarkSource,
    prices: PriceSource,
    *,
    cold: RoutingResult | None = None,
    stored: Mapping[str, float] | None = None,
) -> LoadModel:
    """Build the model of one scenario's load.

    Args:
        graph: The stack graph after the scenario is applied.
        defs: The compiled definitions.
        routed: Where the operations go at ``rates``.
        rates: Events per second of each action at average load.
        benchmarks: Where capacities come from.
        prices: Where published machine sizes come from.
        cold: The same routing with empty caches, when the profile empties one.
        stored: Bytes each address stores, for file systems whose speed depends on it.

    Returns:
        The model; actions with no events are left out.
    """
    builder = _Builder(graph, defs, routed, rates, benchmarks, prices, stored or {})
    routes = builder.routes()
    handled = builder.make_pools(routes)
    builder.make_stations()
    actions = builder.make_actions(handled, routes)
    if defs.doc.clients.arrivals is None:
        builder.facts.add("app.arrival_cv")
    if defs.doc.clients.timeout is None:
        builder.facts.add("client.timeout_s")
    return LoadModel(
        pools=builder.pools,
        stations=builder.stations,
        actions=actions,
        clients=defs.doc.clients,
        goals=defs.doc.goals,
        cold_work=builder.cold(cold) if cold is not None else {},
        connection_limits=builder.connection_limits,
        facts=builder.facts,
        gaps=sorted(set(builder.gaps)),
    )
