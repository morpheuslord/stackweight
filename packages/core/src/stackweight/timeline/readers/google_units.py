"""What Google Cloud runs as a number of nodes: databases, their read pools, App Engine flexible.

Each follows the use of its CPU between a least and a most number of nodes. The nodes of Spanner
and Bigtable have no size anybody can work with, so what one does comes from the definition
(``services``); a node of a read pool is a machine with a known number of CPUs.
"""

from __future__ import annotations

import math
import re
from collections.abc import Mapping, Sequence
from dataclasses import replace
from typing import Final

from stackweight.timeline.facts import value_of
from stackweight.timeline.links import Links, at, number, text
from stackweight.timeline.readers.google import mig_defaults
from stackweight.timeline.readers.parts import blocks, bounds, joined
from stackweight.timeline.readers.units import Reader, Units
from stackweight.timeline.scaling import NEVER, Plan, Scaling, Unread

__all__ = ["GOOGLE_UNITS"]

_GIB: Final = 1024**3
_FACTS: Final = ("google.nodes_ready_s", "google.nodes_window_s")


def _nodes(name: str, low: float, high: float, source: str) -> Scaling:
    """Return the bounds of the nodes of a database, and what is assumed of its pace."""
    return Scaling(
        name=name,
        min=low,
        max=high,
        metric="use",
        period=60.0,
        window_in=value_of("google.nodes_window_s"),
        facts=_FACTS,
        source=source,
    )


def _spanner(address: str, links: Links) -> Units | None:
    """Nodes; 1000 processing units are one, and the autoscaler moves in whole ones."""
    attrs = links.attrs(address)
    parts = number(attrs.get("processing_units"))
    count = number(attrs.get("num_nodes")) or (parts / 1000 if parts else 1.0)
    config = at(attrs, "autoscaling_config")
    limits = at(config, "autoscaling_limits")
    range_ = bounds(at(limits, "min_nodes"), at(limits, "max_nodes"))
    if range_ is None:
        in_parts = bounds(at(limits, "min_processing_units"), at(limits, "max_processing_units"))
        range_ = (in_parts[0] / 1000, in_parts[1] / 1000) if in_parts else None
    if range_ is None:
        return Units(count)
    base = _nodes("Spanner autoscaler", *range_, address)
    targets = at(config, "autoscaling_targets")
    names = ("high_priority_cpu_utilization_percent", "total_cpu_utilization_percent")
    # Everything a request asks for is of high priority; the lower target asks for more nodes.
    aims = [n for name in names if (n := number(at(targets, name)))]
    unread = []
    if blocks(config, "asymmetric_autoscaling_options"):
        why = "the load doesn't say which replica a request goes to"
        unread.append(Unread("scaling of single replicas", why, address))
    rules = [replace(base, target=min(aims))] if aims else []
    if not aims:
        why = "no target for its CPU is known; storage alone sets its size"
        unread.append(Unread("the Spanner autoscaler", why, address))
    return Units(range_[0], joined(base, rules, (), unread), value_of("google.nodes_ready_s"))


def _bigtable(address: str, links: Links) -> Units | None:
    """Nodes of the only cluster; with several, requests go to the nearest and nobody says which."""
    clusters = blocks(links.attrs(address), "cluster")
    if len(clusters) != 1:
        low = sum(
            number(at(c, "autoscaling_config", "min_nodes")) or number(c.get("num_nodes")) or 1.0
            for c in clusters
        )
        if not any(blocks(c, "autoscaling_config") for c in clusters):
            return Units(max(low, 1.0))
        high = sum(
            number(at(c, "autoscaling_config", "max_nodes")) or number(c.get("num_nodes")) or 1.0
            for c in clusters
        )
        why = "it has several clusters, and the load doesn't say which one a request goes to"
        base = _nodes("Bigtable autoscaling", low, high, address)
        return Units(low, joined(base, (), (), (Unread("autoscaling of nodes", why, address),)))
    config = at(clusters[0], "autoscaling_config")
    range_ = bounds(at(config, "min_nodes"), at(config, "max_nodes"))
    if range_ is None:
        return Units(number(clusters[0].get("num_nodes")) or 1.0)
    base = _nodes("Bigtable autoscaling", *range_, address)
    target = number(at(config, "cpu_target"))
    if target is None:
        why = "its CPU target is not known"
        return Units(range_[0], joined(base, (), (), (Unread(base.name, why, address),)))
    return Units(range_[0], replace(base, target=target), value_of("google.nodes_ready_s"))


def _sql_pool(address: str, links: Links) -> Units | None:
    """Nodes of a read pool of Cloud SQL, which are machines of its tier."""
    attrs = links.attrs(address)
    if text(attrs.get("instance_type")) != "READ_POOL_INSTANCE":
        return None
    count = number(attrs.get("node_count")) or 1.0
    config = at(attrs, "settings", "read_pool_auto_scale_config")
    range_ = bounds(at(config, "min_node_count"), at(config, "max_node_count"))
    if at(config, "enabled") is not True or range_ is None:
        return Units(count, machine=True)
    wait = value_of("google.read_pool_cooldown_s")
    out, back = (
        number(at(config, f"scale_{way}_cooldown_seconds")) or wait for way in ("out", "in")
    )
    base = replace(
        _nodes("Cloud SQL read pool autoscaling", *range_, address),
        cooldown_out=out,
        cooldown_in=back,
        window_in=0.0,
        points_in=NEVER if at(config, "disable_scale_in") is True else 1,
        in_select="off" if at(config, "disable_scale_in") is True else "most",
        facts=("google.nodes_ready_s", "google.read_pool_cooldown_s"),
    )
    rules, unread = list[Scaling](), list[Unread]()
    for metric in blocks(config, "target_metrics"):
        name, target = text(metric.get("metric")) or "", number(metric.get("target_value"))
        if target and name == "AVERAGE_CPU_UTILIZATION":
            rules.append(replace(base, metric="cpu", target=target * 100, measures=name))
        elif target and name == "AVERAGE_DB_CONNECTIONS":
            rules.append(replace(base, metric="connections", target=target, measures=name))
        else:
            unread.append(
                Unread(f"scaling on {name}".strip(), "the load has no such figure", address)
            )
    low = min(max(count, range_[0]), range_[1])
    return Units(
        low, joined(base, rules, (), unread), value_of("google.nodes_ready_s"), machine=True
    )


def _alloydb(address: str, links: Links) -> Units | None:
    """Nodes of an AlloyDB instance; a read pool has the autoscaler of instance groups."""
    attrs = links.attrs(address)
    cpus = number(at(attrs, "machine_config", "cpu_count"))
    memory = cpus * value_of("alloydb.memory_gib_per_vcpu") * _GIB if cpus else None
    facts = ("alloydb.memory_gib_per_vcpu",) if cpus else ()
    pool = at(attrs, "read_pool_config")
    if text(attrs.get("instance_type")) != "READ_POOL":
        return Units(1.0, machine=True, vcpus=cpus, memory=memory, facts=facts)
    count = number(at(pool, "node_count")) or 1.0
    scaling = _alloydb_rules(at(pool, "auto_scaling_config"), count, address)
    ready = value_of("google.nodes_ready_s")
    return Units(count, scaling, ready, machine=True, vcpus=cpus, memory=memory, facts=facts)


def _flexible(address: str, links: Links) -> Units | None:
    """Instances of App Engine flexible: machines that the autoscaler of Compute Engine counts."""
    attrs = links.attrs(address)
    cpus = number(at(attrs, "resources", "cpu")) or 1.0
    memory = number(at(attrs, "resources", "memory_gb"))
    size = memory * _GIB if memory else None
    policy = at(attrs, "automatic_scaling")
    ready = value_of("mig.instance_ready_s")
    if policy is None:
        count = number(at(attrs, "manual_scaling", "instances")) or 1.0
        return Units(count, None, ready, machine=True, vcpus=cpus, memory=size)
    low = number(at(policy, "min_total_instances")) or value_of("appengine.flex_least")
    high = number(at(policy, "max_total_instances")) or value_of("appengine.flex_most")
    warm = re.fullmatch(r"(\d+(?:\.\d+)?)s", text(at(policy, "cool_down_period")) or "")
    base = replace(
        mig_defaults(low, max(low, high)),
        name="App Engine automatic scaling",
        warm_up=float(warm[1]) if warm else value_of("appengine.flex_cooldown_s"),
        source=address,
    )
    facts = ("appengine.flex_least", "appengine.flex_most", "appengine.flex_cooldown_s")
    rules, unread = list[Scaling](), list[Unread]()
    share = number(at(policy, "cpu_utilization", "target_utilization"))
    if share:
        rules.append(replace(base, target=share * 100))
    asked = number(at(policy, "request_utilization", "target_request_count_per_second"))
    if asked:
        rules.append(replace(base, metric="requests", target=asked))
    for name in ("disk_utilization", "network_utilization"):
        if blocks(policy, name):
            why = "the load has no such figure for it"
            unread.append(Unread(f"scaling on {name.replace('_', ' ')}", why, address))
    scaling = joined(base, rules, (), unread)
    return Units(low, scaling, ready, machine=True, vcpus=cpus, memory=size, facts=facts)


def _deployed_index(address: str, links: Links) -> Units | None:
    """Replicas that answer vector searches: machines, more of them by the use of their CPU.

    Where Vertex AI picks the machines (``automatic_resources``) nobody knows their size.
    """
    own = at(links.attrs(address), "dedicated_resources")
    low = number(at(own, "min_replica_count"))
    if low is None:
        return None
    high = number(at(own, "max_replica_count")) or low
    scaling = None
    if high > low:
        scaling = replace(
            _nodes("Vertex AI autoscaling", low, high, address),
            metric="cpu",
            target=value_of("vertex.cpu_target"),
            facts=(*_FACTS, "vertex.cpu_target"),
        )
    return Units(max(low, 1.0), scaling, value_of("google.nodes_ready_s"), machine=True)


def _alloydb_rules(config: object, count: float, address: str) -> Scaling | None:
    policy = at(config, "policy")
    high = number(at(policy, "max_node_count"))
    if at(policy, "enabled") is not True or high is None:
        return None
    base = replace(mig_defaults(count, max(high, count)), name="AlloyDB read pool autoscaling")
    base = replace(base, source=address)
    warm = number(at(policy, "cool_down_period_sec"))
    if warm is not None:
        base = replace(base, warm_up=warm)
    rules: list[Scaling] = []
    cpu = number(at(policy, "cpu_utilization", "utilization_target"))
    if cpu:
        rules.append(replace(base, target=cpu * 100))
    sessions = number(at(policy, "connections_count", "target_count"))
    if sessions:
        rules.append(replace(base, metric="connections", target=sessions))
    return joined(base, rules, _hours(blocks(config, "schedules"), base), ())


def _hours(listed: Sequence[Mapping[str, object]], base: Scaling) -> list[Plan]:
    out: list[Plan] = []
    for entry in listed:
        cron, least = text(entry.get("cron_expression")), number(entry.get("min_node_count"))
        lasts = number(entry.get("duration_sec"))
        if entry.get("disabled") is True or cron is None or least is None or not lasts:
            continue
        zone = text(entry.get("time_zone")) or "UTC"
        least = min(least, base.max if math.isfinite(base.max) else least)
        label = text(entry.get("name")) or ""
        out.append(
            Plan(cron, timezone=zone, min=least, lasts=lasts, source=base.source, label=label)
        )
    return out


GOOGLE_UNITS: Final[Mapping[str, Reader]] = {
    "google_spanner_instance": _spanner,
    "google_bigtable_instance": _bigtable,
    "google_sql_database_instance": _sql_pool,
    "google_alloydb_instance": _alloydb,
    "google_app_engine_flexible_app_version": _flexible,
    "google_vertex_ai_index_endpoint_deployed_index": _deployed_index,
}
"""The reader of each type of Google Cloud that is made of nodes."""
