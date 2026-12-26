"""The limits of each group: what it can run out of, and how each action uses it."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Final

from stackweight.benchmarks.model import CapacityFigure
from stackweight.load.operations import Dimension, Operation
from stackweight.timeline.facts import value_of
from stackweight.timeline.grouping import MACHINES, Grouping
from stackweight.timeline.infra import Burst
from stackweight.timeline.links import at, number
from stackweight.timeline.model import Growth, Pool, Station
from stackweight.timeline.queueing import Order
from stackweight.timeline.readers.azure_units import COSMOS_PARENTS, cosmos_scaling
from stackweight.timeline.readers.units import Units
from stackweight.timeline.rules import table_scaling

__all__ = ["Limits"]

_MIB: Final = 1024 * 1024
_NO_LIMIT: Final[Mapping[str, tuple[str, ...]]] = {
    # "Standard queues support a very high, nearly unlimited number of API calls per second"
    # https://docs.aws.amazon.com/AWSSimpleQueueService/latest/SQSDeveloperGuide/quotas-messages.html
    "aws_sqs_queue": ("queue_message_per_s",),
    # It adds capacity by itself; growing too fast is the ``sharp_rise`` finding.
    # https://docs.aws.amazon.com/elasticloadbalancing/latest/application/introduction.html
    "aws_lb": ("api_request_per_s", "network_bps"),
}
"""Limits a provider says do not exist, so their absence is not a gap."""
_QUERY_DIMENSIONS: Final = (
    "db_read_per_s",
    "db_write_per_s",
    "cache_read_per_s",
    "cache_write_per_s",
)
_COSMOS: Final = (*COSMOS_PARENTS, *COSMOS_PARENTS.values(), "azurerm_cosmosdb_table")
"""Resources whose reads and writes draw on one budget of request units."""

_NETWORK_OF: Final = {"network_in": Operation.BYTES_IN, "network_out": Operation.BYTES_OUT}
"""What a scaling metric of the network counts."""


_LARGE_STREAMS: Final = ("us-east-1", "us-west-2", "eu-west-1")
"""Regions where a Kinesis stream on demand grows to 10 GB/s instead of 200 MB/s."""
_BY_THE_KILOBYTE: Final = ("aws_kinesis_stream", "azurerm_eventhub_namespace")
"""What takes a thousand messages a second or 1 MB, whichever comes first, for each of its units."""
_TABLES: Final = ("aws_dynamodb_table", "aws_keyspaces_table")
"""Tables with provisioned or on-demand throughput in units of 1 KB written or 4 KB read."""


class Limits(Grouping):
    """Adds a station for every limit whose capacity is known, and a gap for the others."""

    def make_stations(self) -> None:
        """Add the stations of every pool."""
        dimensions: dict[int, set[str]] = {}
        for address, dimension in self.routed.demand:
            if address in self.pool_of:
                dimensions.setdefault(self.pool_of[address], set()).add(dimension)
        for index, pool in enumerate(self.pools):
            if pool.group.scaling is not None:
                for metric, op in _NETWORK_OF.items():
                    pool.network[metric] = self.calls(pool, (op,))
            found = dimensions.get(index, set())
            machine = MACHINES.match(pool.group.type) is not None
            for dimension in sorted(found):
                if dimension == Dimension.STORAGE_BYTES:
                    continue
                if not machine and pool.group.units is not None:
                    self._unit_station(index, pool, pool.group.units, dimension)
                elif machine:
                    self._machine_station(index, pool, dimension)
                else:
                    self._service_station(index, pool, dimension)
            if machine or pool.group.units is not None:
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
        """Record a limit that cannot be assessed, and why."""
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
            if group.sliced and station.order == "shared":
                station.order, station.fact = "sliced", "container.cpu_period_ms"
                self.facts |= {"container.cpu_period_ms", "container.machine_vcpus"}
            elif group.sliced and station.order == "in_order" and capacity < 1000:
                # One loop on part of a CPU. With whole CPUs it never uses up their time.
                station.order, station.fact = "looped", "container.cpu_period_ms"
                self.facts.add("container.cpu_period_ms")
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

    def _unit_station(self, index: int, pool: Pool, units: Units, dimension: str) -> None:
        """Add a limit of a service bought in units, of which each brings its share."""
        if dimension in _QUERY_DIMENSIONS:
            return  # they share the work of a unit: see _query_station
        work = self.per_event(pool, dimension)
        if not work:
            return
        known = units.each.get(dimension)
        if known is None:
            figure = self.figure(self.graph.resources[pool.members[0]], dimension)
            if isinstance(figure, str):
                if dimension != Dimension.LOG_BYTES_PER_S:
                    self.gap(pool, dimension, figure)
                return
            known = figure.value / max(pool.instances / len(pool.members), 1.0), figure.entry_id
        station = Station(index, dimension, "rate", known[0], source=known[1])
        if dimension in units.each:
            station.fact = known[1]
        if dimension == "connections":
            station.kind = "held"
        elif dimension == "network_bps":
            station.kind, station.order = "queue", "shared"
        size = self._size(pool, dimension)
        for action, amount in work.items():
            station.add(action, amount * size, 1.0 if station.kind != "rate" else amount)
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
        if resource.type in _TABLES and dimension in (
            "db_read_per_s",
            "db_write_per_s",
        ):
            self._table(index, pool, dimension)
            return
        if resource.type in _COSMOS and dimension in ("db_read_per_s", "db_write_per_s"):
            self._request_units(index, pool, dimension)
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
        if resource.type == "aws_kinesis_stream" and dimension == "queue_message_per_s":
            mode = at(self.links.attrs(pool.members[0]), "stream_mode_details", "stream_mode")
            if mode == "ON_DEMAND":
                self._stream_on_demand(index, pool)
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
        size = self._size(pool, dimension)
        station = self._rate(index, dimension, figure, {a: n * size for a, n in work.items()})
        if resource.type.startswith("aws_api"):
            saved = value_of("apigateway.burst")
            station.burst = Burst(station.capacity, float("inf"), saved, "apigateway.burst")
            station.fact = "apigateway.burst"

    def _stream_on_demand(self, index: int, pool: Pool) -> None:
        """A stream on demand: up to twice the highest load of the days before.

        A record takes a thousandth of a shard's second, or as much as its bytes do.
        """
        address, op = pool.members[0], Operation.QUEUE_MESSAGE
        region = self.graph.region_of(address)
        most = "kinesis.on_demand_quota" + ("_large" if region in _LARGE_STREAMS else "")
        facts = ("kinesis.on_demand_growth", "kinesis.on_demand_window_s", most)
        station = Station(index, "queue_message_per_s", "rate", value_of("kinesis.on_demand_first"))
        station.grows = Growth(*map(value_of, facts))
        station.source, station.fact = "on_demand", "kinesis.on_demand_first"
        station.per_instance, station.unit = False, "MB/s"
        calls = self.calls(pool, (op,))
        each = max(self._megabytes(pool), 1 / value_of("kinesis.shard_records"))
        for action, amount in calls.items():
            station.add(action, amount * each, amount)
        self.facts.update((*facts, "kinesis.shard_records"))
        self.add_station(station)

    def _megabytes(self, pool: Pool) -> float:
        """Return the size of a message, on average."""
        op = Operation.QUEUE_MESSAGE
        calls = self.calls(pool, (op,))
        total = sum(n * self.rates[self.names[i]] for i, n in calls.items())
        moved = sum(self.routed.call_bytes.get((m, op), 0.0) for m in pool.members)
        return moved / total / 1e6 if total else 0.0

    def _size(self, pool: Pool, dimension: str) -> float:
        """Return how many messages of 1 KB one of them counts for."""
        if pool.group.type not in _BY_THE_KILOBYTE or dimension != "queue_message_per_s":
            return 1.0
        return max(self._megabytes(pool) * 1000, 1.0)

    def _request_units(self, index: int, pool: Pool, dimension: str) -> None:
        """A Cosmos DB container: reads and writes share its provisioned request units.

        So do all containers of a database without units of their own, where the database has them.
        """
        address = pool.group.payer or pool.members[0]
        attrs = self.links.attrs(address)
        most = number(at(attrs.get("autoscale_settings"), "max_throughput"))
        given = most if most is not None else number(attrs.get("throughput"))
        if given is None:
            self.gap(pool, dimension, "it has no throughput of its own")
            return
        op, kind = Operation.DB_READ, "read"
        if dimension == "db_write_per_s":
            op, kind = Operation.DB_WRITE, "write"
        small = value_of(f"cosmos.{kind}_ru_1kb")
        large = value_of(f"cosmos.{kind}_ru_100kb")
        calls = self.calls(pool, (op,))
        total = sum(n * self.rates[self.names[i]] for i, n in calls.items())
        moved = sum(self.routed.call_bytes.get((m, op), 0.0) for m in pool.members)
        kilobytes = moved / total / 1000 if total else 0.0
        # Between and beyond the two sizes the page gives, on a straight line through them.
        units = max(small, small + (large - small) * (kilobytes - 1) / 99)
        name = "request_units_per_s"
        station = next(
            (self.stations[s] for s in pool.stations if self.stations[s].dimension == name), None
        )
        added = station is None
        if station is None:
            station = Station(index, name, "rate", given, unit="RU/s")
            station.per_instance, station.source = False, "provisioned throughput"
            if most is not None:
                station.autoscale = cosmos_scaling(address, most)
                self.facts.update(station.autoscale.facts)
        for action, amount in calls.items():
            station.add(action, amount * units, amount)
        self.facts.update((f"cosmos.{kind}_ru_1kb", f"cosmos.{kind}_ru_100kb"))
        if added:
            self.add_station(station)

    def _table(self, index: int, pool: Pool, dimension: str) -> None:
        """A table: provisioned or on-demand throughput, and its busiest partition."""
        address = pool.members[0]
        attrs = self.links.attrs(address)
        cassandra = pool.group.type == "aws_keyspaces_table"
        reads = dimension == "db_read_per_s"
        op = Operation.DB_READ if reads else Operation.DB_WRITE
        units: dict[int, float] = {}
        calls = self.calls(pool, (op,))
        total = sum(n * self.rates[self.names[i]] for i, n in calls.items())
        for member in pool.members:
            counted = self.routed.request_units.get((member, op), 0.0)
            for i, amount in calls.items():
                units[i] = units.get(i, 0.0) + (amount * counted / total if total else amount)
        own = at(attrs, "capacity_specification") if cassandra else attrs
        mode = at(own, "throughput_mode" if cassandra else "billing_mode")
        if mode == "PAY_PER_REQUEST" or (cassandra and mode is None):
            service = "keyspaces" if cassandra else "dynamodb"
            first = f"{service}.on_demand_{'reads' if reads else 'writes'}"
            station = Station(index, dimension, "rate", value_of(first), fact=first)
            facts = (f"{service}.on_demand_growth", f"{service}.on_demand_window_s",
                     f"{service}.table_quota")  # fmt: skip
            station.source, station.grows = "on_demand", Growth(*map(value_of, facts))
            self.facts.update(facts)
        else:
            key = ("read_capacity" if reads else "write_capacity") + ("_units" * cassandra)
            given = number(at(own, key))
            if given is None:
                self.gap(pool, dimension, "its provisioned capacity is not known")
                return
            kept = value_of("dynamodb.burst_s")
            station = Station(index, dimension, "rate", given, fact="dynamodb.burst_s")
            station.burst = Burst(given, float("inf"), given * kept, "dynamodb.burst_s")
            station.source = "provisioned capacity"
            name = "ReadCapacityUnits" if reads else "WriteCapacityUnits"
            station.autoscale = table_scaling(
                address, self.links, name, "Keyspaces" if cassandra else "DynamoDB"
            )
            if station.autoscale is not None:
                self.facts.update(station.autoscale.facts)
        station.per_instance, station.unit = False, "units/s"
        for action, amount in units.items():
            station.add(action, amount, calls[action])
        self.add_station(station)
        for entry in self.runtime.get(address, ()) if not cassandra else ():
            if entry.hot_key:
                fact_id = "dynamodb.partition_reads" if reads else "dynamodb.partition_writes"
                hot = Station(index, f"hot_{dimension}", "rate", value_of(fact_id), fact=fact_id)
                hot.per_instance, hot.source, hot.unit = False, fact_id, "units/s"
                hot.label = "the busiest partition key"
                for action, amount in units.items():
                    hot.add(action, amount * entry.hot_key, calls[action] * entry.hot_key)
                self.add_station(hot)
