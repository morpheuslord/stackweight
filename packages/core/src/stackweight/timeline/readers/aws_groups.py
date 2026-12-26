"""AWS services that are groups of machines of their own: how large they are and how they scale.

Database readers, the shards of a cache, the instances of a model endpoint, a Spot Fleet and an
Elastic Beanstalk environment each say it in their own way. All become the same
:class:`~stackweight.timeline.scaling.Scaling` as an Auto Scaling group.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, replace
from typing import Any, Final

from stackweight.timeline.facts import value_of
from stackweight.timeline.links import Links, number, text
from stackweight.timeline.names import base_of
from stackweight.timeline.readers.aws import Triggered, application, triggered
from stackweight.timeline.readers.parts import blocks, unknown_why
from stackweight.timeline.scaling import Scaling, Unread

__all__ = ["SERVICES", "ServiceGroup", "service_group", "service_scaling"]

SERVICES: Final = frozenset(
    {
        "aws_elastic_beanstalk_environment",
        "aws_elasticache_replication_group",
        "aws_neptune_cluster_instance",
        "aws_rds_cluster_instance",
        "aws_sagemaker_endpoint",
        "aws_spot_fleet_request",
    }
)
"""The types this module reads."""

_READERS: Final[Mapping[str, tuple[str, str, str]]] = {
    "aws_rds_cluster_instance": ("aws_rds_cluster", "Aurora", "rds:cluster:ReadReplicaCount"),
    "aws_neptune_cluster_instance": (
        "aws_neptune_cluster",
        "Neptune",
        "neptune:cluster:ReadReplicaCount",
    ),
}
_WRITES: Final = re.compile(r"(^|[^a-z])(writer|primary|master)([^a-z]|$)", re.I)


@dataclass(frozen=True, slots=True)
class ServiceGroup:
    """The machines of a service.

    Attributes:
        machine: Their type, by its EC2 name.
        instances: How many there are at the start.
        paid_by: The resource whose price follows them, when it is another one.
        ready: The fact with the seconds until a new one serves.
    """

    machine: str | None = None
    instances: float | None = None
    paid_by: tuple[str, ...] = ()
    ready: str = ""


def service_group(address: str, links: Links) -> ServiceGroup | None:
    """Return the size of a service that is a group of machines, or None for any other type."""
    kind = links.graph.resources[address].type
    attrs = links.attrs(address)
    if kind == "aws_sagemaker_endpoint":
        return _endpoint(address, links)
    if kind == "aws_spot_fleet_request":
        machine = next((m for spec in blocks(attrs, "launch_specification")
                        if (m := text(spec.get("instance_type")))), None)  # fmt: skip
        return ServiceGroup(machine, number(attrs.get("target_capacity")))
    if kind == "aws_elastic_beanstalk_environment":
        options = _Options(attrs)
        given = options.of("aws:ec2:instances", "InstanceTypes") or options.of(
            "aws:autoscaling:launchconfiguration", "InstanceType"
        )
        machine = given.split(",")[0].strip() if given is not None else None
        return ServiceGroup(machine, options.size("MinSize", 1.0))
    if kind == "aws_elasticache_replication_group":
        # Requests are spread over the shards; the replicas of each only take what is sent to them.
        shards = number(attrs.get("num_node_groups"))
        return ServiceGroup(None, shards, ready="elasticache.shard_ready_s")
    if kind in _READERS:
        return ServiceGroup(ready="aurora.replica_ready_s")
    return None


def service_scaling(address: str, links: Links) -> Scaling | None:
    """Return how a service of :data:`SERVICES` changes its number of machines."""
    kind = links.graph.resources[address].type
    if kind in _READERS:
        return _readers(address, links)
    if kind == "aws_sagemaker_endpoint":
        dimension = "sagemaker:variant:DesiredInstanceCount"
        found = application(address, links, "SageMaker endpoint auto scaling", dimension)
        return _one_variant(found, address, links)
    if kind == "aws_spot_fleet_request":
        dimension = "ec2:spot-fleet-request:TargetCapacity"
        found = application(address, links, "Spot Fleet auto scaling", dimension)
        return replace(found, spot=_spot_share(links.attrs(address))) if found else None
    if kind == "aws_elastic_beanstalk_environment":
        return _environment(address, links)
    return _shards(address, links)


# Database readers ---------------------------------------------------------------------------------


def _tier(address: str, links: Links) -> float:
    found = number(links.attrs(address).get("promotion_tier"))
    return found if found is not None else 0.0


def _writer(instances: list[str], links: Links) -> str:
    """Return the instance that is taken to be the cluster's writer.

    The code doesn't say it: the one made first is. It is the one called so, else the one that is
    first in line to become it.
    """
    called = [a for a in instances if _WRITES.search(a)]
    return min(called or instances, key=lambda a: (_tier(a, links), a))


def _readers(address: str, links: Links) -> Scaling | None:
    """Return the scaling of a cluster's readers, for the group that ``address`` is in."""
    kind = links.graph.resources[address].type
    owner, name, dimension = _READERS[kind]
    clusters = links.used_by(address, owner, attribute="cluster_identifier")
    clusters = clusters or links.used_by(address, owner)
    if not clusters:
        return None
    found = application(
        clusters[0], links, f"{name} replica auto scaling", dimension, name_in="cluster_identifier"
    )
    if found is None:
        return None
    everyone = links.users_of(clusters[0], kind)
    writer = _writer(everyone, links)
    here = [a for a in everyone if base_of(a) == base_of(address)]
    if writer not in here:
        # Instances written under several names each hold some of the readers.
        others = len(everyone) - 1 - len(here)
        return _shifted(found, -float(others)) if others > 0 else found
    if len(here) == 1:
        return None  # the writer alone never changes its number
    why = (
        "its writer and its readers are one group here, so its writes are shared among all of "
        "them; write the readers as a resource of their own to have only reads spread"
    )
    mixed = Unread("the difference between a writer and its readers", why, clusters[0])
    shifted = _shifted(found, 1.0 - (len(everyone) - len(here)))
    return replace(shifted, unread=(*shifted.unread, mixed))


def _shifted(rule: Scaling, by: float) -> Scaling:
    """Return a rule whose bounds count ``by`` more instances, those of its plans too."""

    def moved(value: float | None) -> float | None:
        return None if value is None else max(value + by, 0.0)

    return replace(
        rule,
        min=max(rule.min + by, 0.0),
        max=max(rule.max + by, 0.0),
        also=tuple(_shifted(r, by) for r in rule.also),
        plans=tuple(
            replace(p, min=moved(p.min), max=moved(p.max), count=moved(p.count),
                    rules=_shifted(p.rules, by) if p.rules is not None else None)
            for p in rule.plans
        ),
    )  # fmt: skip


# Caches -------------------------------------------------------------------------------------------


def _shards(address: str, links: Links) -> Scaling | None:
    dimension = "elasticache:replication-group:NodeGroups"
    found = application(
        address, links, "ElastiCache auto scaling", dimension, name_in="replication_group_id"
    )
    if found is None:
        return None
    ratio, least = value_of("elasticache.scale_in_ratio"), value_of("elasticache.least_out")
    facts = ("elasticache.scale_in_ratio", "elasticache.least_out")

    def by_shards(rule: Scaling) -> Scaling:
        return replace(
            rule,
            scale_in_ratio=ratio,
            least_out=least,
            one_at_a_time=True,
            facts=(*rule.facts, *facts),
        )

    return replace(by_shards(found), also=tuple(by_shards(r) for r in found.also))


# Model endpoints and fleets -----------------------------------------------------------------------


def _variants(address: str, links: Links) -> tuple[str | None, list[Mapping[str, Any]]]:
    for config in links.used_by(address, "aws_sagemaker_endpoint_configuration"):
        return config, blocks(links.attrs(config), "production_variants")
    return None, []


def _endpoint(address: str, links: Links) -> ServiceGroup:
    config, variants = _variants(address, links)
    if config is None or not variants:
        return ServiceGroup(ready="sagemaker.instance_ready_s")
    first = variants[0]
    return ServiceGroup(
        text(first.get("instance_type")),
        number(first.get("initial_instance_count")),
        (config,),
        "sagemaker.instance_ready_s",
    )


def _one_variant(found: Scaling | None, address: str, links: Links) -> Scaling | None:
    count = len(_variants(address, links)[1])
    if found is not None:  # an endpoint that is being updated refuses the next change
        found = replace(
            found,
            one_at_a_time=True,
            also=tuple(replace(r, one_at_a_time=True) for r in found.also),
        )
    if found is None or count < 2:
        return found
    why = f"it has {count}, and the first one is taken to answer every request"
    return replace(found, unread=(*found.unread, Unread("the other variants", why, address)))


def _spot_share(attrs: Mapping[str, Any]) -> float:
    whole = number(attrs.get("target_capacity")) or 0.0
    kept = number(attrs.get("on_demand_target_capacity")) or 0.0
    return max(whole - kept, 0.0) / whole if whole > 0 else 1.0


# Elastic Beanstalk --------------------------------------------------------------------------------


class _Options:
    """The settings of an environment by their namespace and name."""

    def __init__(self, attrs: Mapping[str, Any]) -> None:
        self.unread: str | None = None
        self.found: dict[tuple[str, str], str] = {}
        for entry in blocks(attrs, "setting"):
            space, name = text(entry.get("namespace")), text(entry.get("name"))
            value = entry.get("value")
            if space is None or name is None:
                continue
            why = unknown_why(value)
            if why is not None and space.startswith("aws:autoscaling:"):
                self.unread = f"{name} is not known: {why}"
            elif isinstance(value, str | int | float):
                self.found[space, name] = str(value)

    def of(self, space: str, name: str) -> str | None:
        return self.found.get((space, name))

    def size(self, name: str, usual: float) -> float:
        found = number(self.of("aws:autoscaling:asg", name))
        return found if found is not None else usual

    def trigger(self, name: str, usual: float) -> float:
        found = number(self.of("aws:autoscaling:trigger", name))
        return found if found is not None else usual


def _environment(address: str, links: Links) -> Scaling | None:
    """Return the scaling of an environment: two alarms on one metric, by default on traffic out."""
    options = _Options(links.attrs(address))
    if options.of("aws:elasticbeanstalk:environment", "EnvironmentType") == "SingleInstance":
        return None
    low, high = options.size("MinSize", 1.0), options.size("MaxSize", 4.0)
    if not 0 <= low <= high or high <= 0:
        return None
    base = Scaling("Elastic Beanstalk environment", low, high)
    if options.unread is not None:
        lost = Unread("its scaling trigger", options.unread, address)
        return replace(base, unread=(lost,))
    fact = "beanstalk.cooldown_s"
    cooldown = options.size("Cooldown", value_of(fact))
    each = options.of("aws:autoscaling:launchconfiguration", "MonitoringInterval") or "5"
    monitored = 60.0 if each.startswith("1") else 300.0
    metric = options.of("aws:autoscaling:trigger", "MeasureName") or "NetworkOut"
    alarm = {
        "metric_name": metric,
        "namespace": "AWS/EC2" if metric in _OF_INSTANCES else "AWS/ApplicationELB",
        "statistic": options.of("aws:autoscaling:trigger", "Statistic") or "Average",
        "period": options.trigger("Period", 5.0) * 60,
        "evaluation_periods": options.trigger("EvaluationPeriods", 1.0),
    }
    upper = {
        **alarm,
        "threshold": options.trigger("UpperThreshold", 6_000_000.0),
        "comparison_operator": "GreaterThanThreshold",
    }
    lower = {
        **alarm,
        "threshold": options.trigger("LowerThreshold", 2_000_000.0),
        "comparison_operator": "LessThanThreshold",
    }
    found = triggered(
        base,
        (
            Triggered(upper, options.trigger("UpperBreachScaleIncrement", 1.0)),
            Triggered(lower, options.trigger("LowerBreachScaleIncrement", -1.0)),
        ),
        monitored=monitored,
        cooldown=cooldown,
        source=address,
    )
    return replace(found, facts=(*found.facts, fact)) if found is not None else None


_OF_INSTANCES: Final = frozenset(
    {
        "CPUUtilization",
        "DiskReadBytes",
        "DiskReadOps",
        "DiskWriteBytes",
        "DiskWriteOps",
        "NetworkIn",
        "NetworkOut",
    }
)
