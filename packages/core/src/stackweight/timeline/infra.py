"""What the stack's code says about the machines behind each address.

:func:`read_group` answers, for one resource: how many instances it stands for, how large each
is, whether its CPU is burstable, how it scales, how long a new instance takes to serve, and
what its volumes and network sustain. Settings in the definition's ``runtime`` replace what is
read. A size that is not known stays None, and the result then says that the resource's CPU
cannot be assessed.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import Final, Literal

from stackweight.estimate.machine import machine_type_name
from stackweight.kubernetes.describe import WORKLOAD_TYPES
from stackweight.kubernetes.quantities import parse_quantity
from stackweight.pricing.source import InstanceSpec, PriceSource
from stackweight.timeline.capacity_provider import ManagedScaling
from stackweight.timeline.dispatch import Dispatch
from stackweight.timeline.facts import (
    BURSTABLE_AWS,
    BURSTABLE_AZURE,
    EBS_BASELINE,
    NETWORK_BASELINE_GBPS,
    BurstableSize,
    value_of,
)
from stackweight.timeline.links import Links, at, number, text
from stackweight.timeline.readers.aws import group_weight
from stackweight.timeline.readers.aws_functions import Kept, QueuePace, kept_ready, queue_pace
from stackweight.timeline.readers.aws_groups import service_group
from stackweight.timeline.readers.aws_tasks import Machine, managed_group, managed_scaling
from stackweight.timeline.readers.azure_apps import (
    automatic_web,
    functions,
    plan_of,
    plan_size,
    serverless_database,
)
from stackweight.timeline.readers.azure_units import AZURE_UNITS
from stackweight.timeline.readers.google_serverless import serverless_of_google
from stackweight.timeline.readers.google_units import GOOGLE_UNITS
from stackweight.timeline.readers.units import Reader, Serverless, Units
from stackweight.timeline.rules import Scaling, scaling_of
from stackweight.timeline.schema import HostsDef, RuntimeDef
from stackweight.timeline.settings import with_settings

__all__ = ["NODE_POOL", "Burst", "Elastic", "Group", "read_group"]

NODE_POOL: Final = "node_pool"
"""The type of a group that is the nodes of a Kubernetes cluster."""

_MIB: Final = 1024 * 1024
_GIB: Final = 1024 * _MIB
_TIB: Final = 1024 * _GIB


@dataclass(frozen=True, slots=True)
class Burst:
    """A rate that holds for a while on saved credits.

    Attributes:
        baseline: The rate that lasts for ever, per instance.
        ceiling: The rate with credits, per instance.
        credits: Most units saved beyond the baseline, per instance.
        fact: The fact it rests on.
    """

    baseline: float
    ceiling: float
    credits: float
    fact: str


@dataclass(frozen=True, slots=True)
class Elastic:
    """A service that adds capacity by itself as requests arrive.

    Attributes:
        kind: ``function`` (one request per environment), ``container`` (several requests per
            instance), ``acu`` (a database that grows), ``on_demand`` (a table).
        low: Least units.
        high: Most units.
        share: The share of each instance's room it aims to use.
        grow: Most units added per second; None when it is not limited.
        doubling_s: Or the time its capacity takes to double.
        hard_limit: What the ceiling is, shown when it is hit.
        facts: Ids of the facts it rests on.
        kept: Environments of a function that are prepared before requests come.
        queue: How fast the runs that read a queue grow.
        cpu_share: The share of an instance's CPU it aims to use, where that is not ``share``. 0
            for either means that it doesn't count.
        spare: Instances kept ready beside those in use, and paid for, while there is load.
        keeps: Seconds an instance that nothing needs stays, where that is not Cloud Run's time.
        pauses_after: Seconds without work until it stops and costs nothing.
    """

    kind: Literal["function", "container", "acu", "on_demand"]
    low: float
    high: float
    share: float = 1.0
    grow: float | None = None
    doubling_s: float | None = None
    hard_limit: str = "maximum"
    facts: tuple[str, ...] = ()
    kept: Kept | None = None
    queue: QueuePace | None = None
    cpu_share: float | None = None
    spare: float = 0.0
    keeps: float | None = None
    pauses_after: float | None = None


@dataclass(slots=True)
class Group:
    """The machines behind one address.

    Attributes:
        address: The resource.
        type: Its type.
        provider: Its provider.
        machine: Its machine type, when it names one.
        instances: Instances it stands for at the start.
        vcpus: CPUs of one instance.
        vcpus_requested: CPUs a pod asks for, which autoscalers compare its use with.
        memory: Bytes of memory of one instance.
        cpu_credits: The credits of a burstable size.
        unlimited: Whether it keeps bursting for a charge without credits.
        bandwidth: Its published bandwidth in bytes per second.
        network: Its baseline bandwidth and how long the published figure lasts, when lower.
        disk_io: Its volume's I/O per second.
        disk_bytes: Its volume's bytes per second.
        scaling: How the number of instances changes.
        dispatch: How requests are handed out to its instances.
        elastic: How a serverless platform adds capacity.
        sliced: Whether its CPUs are a limit that the kernel enforces in slices of time.
        concurrency: Requests one instance takes at once.
        batch: Messages one of its workers takes at once, to do them one after the other.
        batch_together: Whether these are finished only when all of them are.
        ready_after: Seconds from launch to the first request.
        cold_start_ms: Wait of the first request of a new environment.
        hosts: The machines its containers run on.
        managed: The same, where the code says how a capacity provider scales them.
        units: What it is bought in, for a service that isn't made of machines.
        payer: The resource whose price follows its instances, when that is another one.
        facts: Ids of the facts used.
        notes: What a reader should know about how it was read.
        left_out: What a definition says about its scaling that its platform has no place for.
        heals: Seconds until the platform itself notices that instances are gone and starts others
            in the zones that are left; 0 when it goes by the checks of the balancer, None when it
            starts none.
        paid_by: The resources whose price its instances are, when they are other ones.
    """

    address: str
    type: str
    provider: str
    machine: str | None = None
    instances: float = 1.0
    vcpus: float | None = None
    vcpus_requested: float | None = None
    memory: float | None = None
    memory_requested: float | None = None
    cpu_credits: BurstableSize | None = None
    unlimited: bool = False
    bandwidth: float | None = None
    network: Burst | None = None
    disk_io: Burst | None = None
    disk_bytes: Burst | None = None
    scaling: Scaling | None = None
    dispatch: Dispatch | None = None
    elastic: Elastic | None = None
    sliced: bool = False
    concurrency: float | None = None
    batch: int = 1
    batch_together: bool = False
    ready_after: float = 0.0
    cold_start_ms: float = 0.0
    hosts: HostsDef | None = None
    managed: ManagedScaling | None = None
    units: Units | None = None
    payer: str | None = None
    facts: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    left_out: list[str] = field(default_factory=list)
    heals: float | None = None
    paid_by: tuple[str, ...] = ()


_TEMPLATES: Final[Mapping[str, tuple[str, ...]]] = {
    "aws_autoscaling_group": ("aws_launch_template", "aws_launch_configuration"),
    "google_compute_instance_group_manager": ("google_compute_instance_template",),
    "google_compute_region_instance_group_manager": (
        "google_compute_instance_template",
        "google_compute_region_instance_template",
    ),
}
_INSTANCE_COUNTS: Final[Mapping[str, tuple[tuple[str, ...], ...]]] = {
    "aws_autoscaling_group": (("desired_capacity",), ("min_size",)),
    "aws_ecs_service": (("desired_count",),),
    "aws_eks_node_group": (("scaling_config", "desired_size"),),
    "google_compute_instance_group_manager": (("target_size",),),
    "google_compute_region_instance_group_manager": (("target_size",),),
    "google_container_node_pool": (("node_count",), ("initial_node_count",)),
    "azurerm_linux_virtual_machine_scale_set": (("instances",),),
    "azurerm_windows_virtual_machine_scale_set": (("instances",),),
    "azurerm_orchestrated_virtual_machine_scale_set": (("instances",),),
    "azurerm_service_plan": (("worker_count",),),
    "azurerm_app_service_plan": (("sku", "capacity"),),
    "azurerm_virtual_machine_scale_set": (("sku", "capacity"),),
    "azurerm_kubernetes_cluster_node_pool": (("node_count",),),
    "azurerm_container_app": (("template", "min_replicas"),),
}
_MACHINE_PATHS: Final[Mapping[str, tuple[tuple[str, ...], ...]]] = {
    "aws_eks_node_group": (("instance_types",),),
    "azurerm_orchestrated_virtual_machine_scale_set": (("sku_name",),),
    "google_container_node_pool": (("node_config", "machine_type"),),
    "google_vertex_ai_index_endpoint_deployed_index": (
        ("dedicated_resources", "machine_spec", "machine_type"),
    ),
}


def _machine(address: str, links: Links) -> str | None:
    """Return the machine type a resource, or the template it launches from, names."""
    resource = links.graph.resources[address]
    attrs = links.attrs(address)
    for path in _MACHINE_PATHS.get(resource.type, ()):
        found = at(attrs, *path)
        if isinstance(found, list):
            found = found[0] if found else None
        if text(found):
            return text(found)
    name = machine_type_name(resource.provider, attrs)
    if isinstance(name, str):
        return name
    if resource.type == "aws_autoscaling_group":
        override = at(
            attrs, "mixed_instances_policy", "launch_template", "override", "instance_type"
        )
        if text(override):
            return text(override)
    for template in links.used_by(address, *_TEMPLATES.get(resource.type, ("-",))):
        name = machine_type_name(resource.provider, links.attrs(template))
        if isinstance(name, str):
            return name
    return None


def _count(address: str, links: Links) -> float:
    attrs = links.attrs(address)
    # A mixed group with weights counts units, of which one machine makes up several.
    weight = group_weight(attrs) if "mixed_instances_policy" in attrs else 1.0
    type_ = links.graph.resources[address].type
    paths = (("replicas",),) if type_ in WORKLOAD_TYPES else _INSTANCE_COUNTS.get(type_, ())
    for path in paths:
        found = number(at(attrs, *path))
        if found is not None:
            return found / weight
    return 1.0


def _bare_name(machine: str) -> str:
    """Return an EC2 size from the class of an RDS, ElastiCache or SageMaker one."""
    return re.sub(r"^(db|cache|ml)\.", "", machine)


def _aws_size(group: Group, links: Links) -> None:
    machine = _bare_name(group.machine or "")
    size = BURSTABLE_AWS.get(machine)
    if size is not None:
        group.cpu_credits = size
        asked = text(at(links.attrs(group.address), "credit_specification", "cpu_credits"))
        for template in links.used_by(group.address, "aws_launch_template"):
            own = at(links.attrs(template), "credit_specification", "cpu_credits")
            asked = asked or text(own)
        # All start in unlimited mode but T2, unless told otherwise.
        group.unlimited = asked == "unlimited" or (asked is None and not machine.startswith("t2."))
    baseline = NETWORK_BASELINE_GBPS.get(machine)
    if baseline is not None:
        seconds = value_of("ec2.network_burst_s")
        rate = baseline * 1e9 / 8
        group.network = Burst(rate, 0.0, seconds, "ec2.network_burst_s")
    disk = EBS_BASELINE.get(machine)
    if disk is not None and not group.type.startswith("aws_elasticache"):
        seconds = value_of("ebs.instance_burst_s")
        fact = "ebs.instance_burst_s"
        group.disk_io = Burst(
            disk.baseline_iops,
            disk.maximum_iops,
            (disk.maximum_iops - disk.baseline_iops) * seconds,
            fact,
        )
        group.disk_bytes = Burst(
            disk.baseline_bps,
            disk.maximum_bps,
            (disk.maximum_bps - disk.baseline_bps) * seconds,
            fact,
        )


def _tighter(mine: Burst | None, other: Burst | None) -> Burst | None:
    """Return the limit that is reached first when the load lasts."""
    if mine is None or other is None:
        return mine or other
    return mine if mine.baseline <= other.baseline else other


def _volume(
    kind: str, size_gib: float, iops: float | None, mib_s: float | None, striped: bool
) -> tuple[Burst | None, Burst | None]:
    """Return a volume's I/O and byte limits."""
    if kind == "gp2":
        base = min(16000.0, max(100.0, size_gib * value_of("gp2.iops_per_gib")))
        ceiling = max(base, value_of("gp2.burst_iops"))
        most = value_of("gp2.credits") if ceiling > base else 0.0
        # 128 MiB/s up to 170 GiB, 250 MiB/s from there.
        rate = (128.0 if size_gib <= 170 else 250.0) * _MIB
        return Burst(base, ceiling, most, "gp2.credits"), Burst(rate, rate, 0.0, "gp2.credits")
    if kind == "gp3":
        stripes = 4 if striped else 1
        io = iops or value_of("gp3.iops") * stripes
        rate = (mib_s or value_of("gp3.throughput_mib") * stripes) * _MIB
        return Burst(io, io, 0.0, "gp3.iops"), Burst(rate, rate, 0.0, "gp3.throughput_mib")
    if kind in ("io1", "io2") and iops:
        return Burst(iops, iops, 0.0, "gp3.iops"), None
    if kind in ("st1", "sc1"):
        tib = size_gib / 1024
        cap = 500.0 if kind == "st1" else 250.0
        base = min(cap, value_of(f"{kind}.baseline_mib_per_tib") * tib) * _MIB
        top = min(cap, value_of(f"{kind}.burst_mib_per_tib") * tib) * _MIB
        return None, Burst(base, max(base, top), tib * _TIB, f"{kind}.burst_mib_per_tib")
    return None, None


def _storage(group: Group, links: Links, stored: float) -> None:
    """Fill the disk limits from the volume the resource has."""
    attrs = links.attrs(group.address)
    io: Burst | None = None
    rate: Burst | None = None
    if group.type == "aws_db_instance":
        size = number(attrs.get("allocated_storage"))
        kind = text(attrs.get("storage_type")) or "gp2"
        engine = text(attrs.get("engine")) or ""
        if size is not None:
            threshold = 200 if engine.startswith("oracle") else 400
            striped = size >= threshold and not engine.startswith("sqlserver")
            io, rate = _volume(
                kind,
                size,
                number(attrs.get("iops")),
                number(attrs.get("storage_throughput")),
                striped,
            )
    elif group.type == "aws_ebs_volume":
        size = number(attrs.get("size"))
        if size is not None:
            io, rate = _volume(
                text(attrs.get("type")) or "gp2",
                size,
                number(attrs.get("iops")),
                number(attrs.get("throughput")),
                False,
            )
    elif group.type == "aws_instance":
        size = number(at(attrs, "root_block_device", "volume_size"))
        if size is not None:
            kind = text(at(attrs, "root_block_device", "volume_type")) or "gp3"
            io, rate = _volume(
                kind,
                size,
                number(at(attrs, "root_block_device", "iops")),
                number(at(attrs, "root_block_device", "throughput")),
                False,
            )
    elif group.type == "aws_efs_file_system" and attrs.get("throughput_mode") == "bursting":
        tib = stored / _TIB
        base = max(1.0, value_of("efs.baseline_mib_per_tib") * tib)
        top = max(100.0, value_of("efs.burst_mib_per_tib") * tib)
        saved = value_of("efs.credits_tib") * max(1.0, tib) * _TIB
        rate = Burst(base * _MIB, top * _MIB, saved, "efs.baseline_mib_per_tib")
        if not stored:
            group.notes.append(
                "its throughput depends on what it stores; give stored_bytes under usage"
            )
    group.disk_io = _tighter(group.disk_io, io)
    group.disk_bytes = _tighter(group.disk_bytes, rate)


def _ecs(group: Group, links: Links) -> None:
    for task in links.used_by(group.address, "aws_ecs_task_definition"):
        own = links.attrs(task)
        cpu, memory = number(own.get("cpu")), number(own.get("memory"))
        group.vcpus = cpu / 1024 if cpu else None
        group.sliced = bool(cpu)
        group.memory = memory * _MIB if memory else None
    group.ready_after = value_of("ecs.task_ready_s")
    group.facts.append("ecs.task_ready_s")


def _machines(group: Group, links: Links, prices: PriceSource) -> None:
    """Read the machines under a service's tasks, when a capacity provider scales them."""
    under = managed_group(group.address, links)
    if under is None:
        return
    host = _read(under[1], links, prices, 0.0)
    each = Machine(host.vcpus, host.memory, host.instances, host.ready_after)
    found = managed_scaling(group.address, links, each, group.vcpus, group.memory)
    if isinstance(found, str):
        group.left_out.append(f"the machines that {under[0]} adds for tasks are left out: {found}")
    elif found is not None:
        group.managed = found
        group.facts += ["ecs.managed_period_s", "ecs.managed_in_s", "ecs.managed_warm_up_s",
                        "ecs.registered_memory", "ec2.instance_ready_s"]  # fmt: skip


def _pods(group: Group, links: Links) -> None:
    """Read what one pod may use: its limits, and what it asks for where it has none."""
    attrs = links.attrs(group.address)
    cores, memory = number(attrs.get("pod_cpu_limit")), number(attrs.get("pod_memory_limit_gib"))
    group.vcpus_requested = number(attrs.get("pod_cpu_request")) or None
    # A pod without a limit may use what its node has free, but can only count on its request.
    group.vcpus = cores or group.vcpus_requested
    group.sliced = bool(cores)
    asked = number(attrs.get("pod_memory_request_gib"))
    group.memory_requested = asked * _GIB if asked else None
    group.memory = memory * _GIB if memory else group.memory_requested
    group.ready_after = value_of("pod.ready_s")
    group.facts.append("pod.ready_s")
    soonest = number(attrs.get("ready_no_sooner_s")) or 0.0
    if soonest > group.ready_after:
        group.ready_after = soonest
        group.facts.remove("pod.ready_s")
    # Knative's proxy in the pod lets no more requests in at once.
    group.concurrency = number(attrs.get("container_concurrency"))


def _container_app(group: Group, links: Links) -> None:
    """Read what one replica of an Azure container app may use: the sum of its containers."""
    containers = at(links.attrs(group.address), "template", "container")
    listed = [c for c in containers if isinstance(c, dict)] if isinstance(containers, list) else []
    cores = sum(number(c.get("cpu")) or 0.0 for c in listed)
    group.vcpus = cores or None
    group.sliced = bool(cores)
    group.memory = sum(parse_quantity(c.get("memory")) or 0.0 for c in listed) or None
    group.ready_after = value_of("pod.ready_s")
    group.facts.append("pod.ready_s")


def _messages_at_once(function: str, links: Links) -> int:
    """Return the most messages a run of a function gets from its queue.

    With a window the runs wait until they are full, so a run is described as a full one already.
    """
    sizes = [1.0]
    for mapping in links.users_of(function, "aws_lambda_event_source_mapping"):
        own = links.attrs(mapping)
        if not number(own.get("maximum_batching_window_in_seconds")):
            sizes.append(number(own.get("batch_size")) or 1.0)
    return int(max(sizes))


def _serverless(group: Group, links: Links) -> None:
    attrs = links.attrs(group.address)
    kind = group.type
    if kind == "aws_lambda_function":
        reserved = number(attrs.get("reserved_concurrent_executions"))
        limited = reserved is not None and reserved >= 0
        high = (
            reserved if limited and reserved is not None else value_of("lambda.account_concurrency")
        )
        kept, pace = kept_ready(group.address, links), queue_pace(group.address, links)
        group.elastic = Elastic(
            "function",
            0.0,
            high,
            grow=value_of("lambda.scale_per_10s") / 10,
            hard_limit="reserved concurrency" if limited else "account concurrency quota",
            facts=(
                "lambda.account_concurrency",
                "lambda.scale_per_10s",
                "lambda.rps_per_concurrency",
                "lambda.cold_share",
                *(kept.facts if kept is not None else ()),
                *pace.facts,
            ),
            kept=kept,
            queue=pace,
        )
        group.concurrency = 1.0
        group.batch, group.batch_together = _messages_at_once(group.address, links), True
        group.cold_start_ms = value_of("lambda.cold_start_ms")
        group.facts.append("lambda.cold_start_ms")
    elif kind == "aws_apprunner_service":
        _app_runner(group, links)
    elif kind in _GROWING:
        _serverless_database(group, links)


def _on_demand(group: Group, found: Serverless) -> None:
    """Take in how a platform runs instances as requests come."""
    group.concurrency = found.concurrency
    group.vcpus, group.memory = found.vcpus, found.memory
    group.payer = found.payer
    group.elastic = Elastic(
        "container",
        found.low,
        found.high,
        found.share,
        grow=found.grow,
        hard_limit="most instances",
        facts=found.facts,
        cpu_share=found.cpu_share,
        spare=found.spare,
        keeps=found.keeps,
    )
    group.cold_start_ms = value_of("run.cold_start_ms")
    group.facts.append("run.cold_start_ms")


def _app_runner(group: Group, links: Links) -> None:
    """Read an App Runner service: instances that each take so many requests at once."""
    size = at(links.attrs(group.address), "instance_configuration") or {}
    group.vcpus = _app_runner_size(at(size, "cpu"), 1024.0) / 1024
    group.memory = _app_runner_size(at(size, "memory"), 2048.0) * _MIB
    given: Mapping[str, object] = {}
    for used in links.used_by(group.address, "aws_apprunner_auto_scaling_configuration_version"):
        given = links.attrs(used)
    ids = ("apprunner.max_concurrency", "apprunner.min_size", "apprunner.max_size")
    at_once, low, high = (
        number(given.get(key)) or value_of(id_)
        for key, id_ in zip(("max_concurrency", "min_size", "max_size"), ids, strict=True)
    )
    group.concurrency = at_once
    group.elastic = Elastic(
        "container", low, max(low, high), hard_limit="maximum size", facts=(*ids, "run.idle_s")
    )
    group.cold_start_ms = value_of("run.cold_start_ms")
    group.facts.append("run.cold_start_ms")


def _app_runner_size(value: object, usual: float) -> float:
    """Return a size in units or MB: ``1024``, ``1 vCPU`` and ``2 GB`` are all allowed."""
    said = re.fullmatch(r"([\d.]+)\s*(vCPU|GB)", text(value) or "", re.IGNORECASE)
    return float(said[1]) * 1024 if said is not None else number(value) or usual


_GROWING: Final[Mapping[str, tuple[str, str]]] = {
    "aws_rds_cluster": ("aws_rds_cluster", "serverlessv2_scaling_configuration"),
    "aws_rds_cluster_instance": ("aws_rds_cluster", "serverlessv2_scaling_configuration"),
    "aws_docdb_cluster_instance": ("aws_docdb_cluster", "serverless_v2_scaling_configuration"),
    "aws_neptune_cluster_instance": ("aws_neptune_cluster", "serverless_v2_scaling_configuration"),
}
"""Databases whose instances grow by themselves: their cluster, and where it has the limits."""


def _app(group: Group, links: Links, plan: str) -> None:
    """Give an app the instances of the plan it runs on."""
    size = plan_size(plan, links)
    if size is not None:
        group.vcpus, group.memory = size
    group.instances = max(_count(plan, links), 1.0)
    group.scaling, group.payer = scaling_of(plan, links), plan


def _serverless_sql(group: Group, links: Links) -> None:
    found = serverless_database(group.address, links)
    if found is None:
        return
    group.vcpus, group.instances = 1.0, found.low
    group.elastic = Elastic(
        "acu",
        found.low,
        found.high,
        doubling_s=value_of("azuresql.doubling_s"),
        hard_limit="most vCores",
        facts=("azuresql.doubling_s", "azuresql.pause_s", "azuresql.min_vcores"),
        pauses_after=found.pauses_after,
    )


def _serverless_database(group: Group, links: Links) -> None:
    attrs = links.attrs(group.address)
    owner, block = _GROWING[group.type]
    if group.type != owner:
        if text(attrs.get("instance_class")) != "db.serverless":
            return
        owners = links.used_by(group.address, owner)
        attrs = links.attrs(owners[0]) if owners else {}
    config = at(attrs, block)
    low, high = number(at(config, "min_capacity")), number(at(config, "max_capacity"))
    if low is None or high is None:
        return
    facts = ["aurora.doubling_s", "aurora.step_acu", "aurora.vcpu_per_acu"]
    if owner != "aws_rds_cluster":  # AWS measured Aurora; the others are built the same way
        facts[0] = "serverless_database.doubling_s"
    group.vcpus = value_of("aurora.vcpu_per_acu")
    group.memory = 2 * _GIB
    group.machine = "db.serverless"
    group.instances = max(low, value_of("aurora.step_acu"))
    group.elastic = Elastic(
        "acu",
        max(low, value_of("aurora.step_acu")),
        high,
        0.8,
        doubling_s=value_of(facts[0]),
        hard_limit="maximum capacity",
        facts=tuple(facts),
    )


def spec_of(
    machine: str, provider: str, region: str | None, prices: PriceSource
) -> InstanceSpec | None:
    """Return the published size of ``machine``, looking an RDS class up as its EC2 size too."""
    if region is None:
        return None
    found = prices.instance_spec(provider, machine, region)
    if found is None and provider == "aws" and _bare_name(machine) != machine:
        found = prices.instance_spec(provider, _bare_name(machine), region)
    return found


_UNITS: Final[Mapping[str, Reader]] = {**AZURE_UNITS, **GOOGLE_UNITS}


def _in_units(group: Group, links: Links) -> bool:
    """Read a service that is bought in units; return whether it is one."""
    reader = _UNITS.get(group.type)
    found = reader(group.address, links) if reader is not None else None
    if found is None:
        return False
    group.units, group.instances = found, found.count
    group.ready_after, group.scaling = found.ready_after, found.scaling
    group.vcpus = found.vcpus or group.vcpus
    group.memory = found.memory or group.memory
    group.facts.extend(found.facts)
    return True


def _one_by_one(group: Group, links: Links) -> bool:
    """Whether a cache works on its commands with one core, as Redis and Valkey do."""
    kinds = ("aws_elasticache_cluster", "aws_elasticache_replication_group")
    return group.type in kinds and links.attrs(group.address).get("engine") != "memcached"


def _read(address: str, links: Links, prices: PriceSource, stored: float) -> Group:
    resource = links.graph.resources[address]
    group = Group(address, resource.type, resource.provider)
    group.machine = _machine(address, links)
    group.instances = max(_count(address, links), 0.0) or 1.0
    service = service_group(address, links) if resource.provider == "aws" else None
    if service is not None:
        group.machine = service.machine or group.machine
        group.instances = service.instances or group.instances
        group.paid_by = service.paid_by
    if group.machine is not None:
        spec = spec_of(group.machine, resource.provider, links.graph.region_of(address), prices)
        if spec is not None:
            group.vcpus = float(spec.vcpu)
            group.memory = spec.memory_gib * _GIB
            group.bandwidth = spec.network_gbps * 1e9 / 8 if spec.network_gbps else None
        if resource.provider == "aws":
            _aws_size(group, links)
            if _one_by_one(group, links):
                group.vcpus = min(group.vcpus or 1.0, 1.0)
        elif resource.provider == "azure":
            group.cpu_credits = BURSTABLE_AZURE.get(group.machine)
    if group.type == "aws_ecs_service":
        _ecs(group, links)
        _machines(group, links, prices)
    elif group.type in WORKLOAD_TYPES:
        _pods(group, links)
    elif group.type == "azurerm_container_app":
        _container_app(group, links)
    elif resource.provider == "aws":
        group.ready_after = value_of("ec2.instance_ready_s")
    elif resource.provider == "azure":
        group.ready_after = value_of("azure.vm_ready_s")
    else:
        group.ready_after = value_of("mig.instance_ready_s")
    if service is not None and service.ready:
        group.ready_after = value_of(service.ready)
    _serverless(group, links)
    _storage(group, links, stored)
    on_demand = (
        functions(address, links)
        or automatic_web(address, links)
        or serverless_of_google(address, links)
    )
    if on_demand is not None:
        _on_demand(group, on_demand)
        return group
    if _in_units(group, links):
        return group
    _serverless_sql(group, links)
    if (plan := plan_of(address, links)) is not None:
        _app(group, links, plan)
        return group
    group.scaling = scaling_of(address, links)
    if group.type == "aws_autoscaling_group":
        by_balancer = text(links.attrs(address).get("health_check_type")) == "ELB"
        group.heals = 0.0 if by_balancer else value_of("asg.notice_s")
    elif group.type == "aws_ecs_service":
        group.heals = 0.0 if links.attrs(address).get("load_balancer") else value_of("asg.notice_s")
    if group.scaling is not None and group.elastic is not None:
        # One figure can't be both the size of an instance and their number.
        group.left_out.append(
            f"{group.scaling.name} is left out: its instances grow by themselves, and their number "
            "stays here"
        )
        group.scaling = None
    if group.scaling is not None:
        if service is not None:
            group.facts.append(service.ready or "ec2.instance_ready_s")
        ready = {
            "aws_autoscaling_group": "ec2.instance_ready_s",
            "azurerm_linux_virtual_machine_scale_set": "azure.vm_ready_s",
            "azurerm_windows_virtual_machine_scale_set": "azure.vm_ready_s",
        }.get(group.type)
        if ready is None and group.type.startswith("google_compute"):
            ready = "mig.instance_ready_s"
        if ready is not None:
            group.facts.append(ready)
    return group


def read_group(
    address: str,
    links: Links,
    prices: PriceSource,
    settings: Sequence[RuntimeDef] = (),
    stored: float = 0.0,
) -> Group:
    """Return the machines behind ``address``.

    Args:
        address: The resource.
        links: The graph's references.
        prices: Where published machine sizes come from.
        settings: The ``runtime`` entries whose target matches it, in file order; a later
            one wins.
        stored: Bytes it stores, for a file system whose speed depends on it.
    """
    group = _read(address, links, prices, stored)
    for given in settings:
        if given.instances is not None:
            group.instances = given.instances
        if given.vcpus is not None:
            group.vcpus = given.vcpus
            group.elastic = None if group.elastic and group.elastic.kind == "acu" else group.elastic
        if given.memory is not None:
            group.memory = given.memory
        if given.concurrency is not None:
            group.concurrency = given.concurrency
        if given.batch is not None:
            group.batch = given.batch.size
            group.batch_together = given.batch.done == "together" or group.elastic is not None
            if group.concurrency is None:
                group.concurrency = 1.0
        if given.ready_after is not None:
            group.ready_after = given.ready_after
            group.facts = [f for f in group.facts if not f.endswith("ready_s")]
        if given.cold_start is not None:
            group.cold_start_ms = given.cold_start
            group.facts = [f for f in group.facts if not f.endswith("cold_start_ms")]
        if given.hosts is not None:
            group.hosts, group.managed = given.hosts, None
        if given.unlimited_credits is not None:
            group.unlimited = given.unlimited_credits
        if given.scaling is None:
            continue
        if group.elastic is not None:
            low = given.scaling.min if given.scaling.min is not None else group.elastic.low
            high = given.scaling.max if given.scaling.max is not None else group.elastic.high
            group.elastic = replace(group.elastic, low=min(low, high), high=high)
            group.left_out += [
                f"{name} is left out: the platform adds capacity by itself, only min and max count"
                for name in sorted(given.scaling.model_fields_set - {"min", "max"})
            ]
        else:
            found = group.scaling
            group.scaling = with_settings(
                found, given.scaling, group.provider, group.type, group.instances
            )
            if (
                found is None
                and group.scaling is not None
                and group.units is not None
                and not group.units.machine
                and given.scaling.metric is None
            ):  # a unit has no CPU to go by, only its limits
                group.scaling = replace(group.scaling, metric="use")
    return group
