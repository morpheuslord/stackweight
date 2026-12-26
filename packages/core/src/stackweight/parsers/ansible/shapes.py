"""Nested module arguments whose blocks have other names than Terraform's.

A mapping names one of these for an argument that a path can't copy::

    step_adjustment: {shape: scaling_steps, arg: step_adjustments}

Parts that are not known stay so on their own; everything around them is kept.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Mapping
from typing import Any, Final

from stackweight.models.values import Unknown
from stackweight.parsers.ansible.templating import find_unknown

__all__ = ["SHAPES"]

type Block = Mapping[str, Any]


def _blocks(value: object) -> list[Block]:
    if isinstance(value, Mapping):
        return [value]
    return [v for v in value if isinstance(v, Mapping)] if isinstance(value, list) else []


def _renamed(block: Block, names: Mapping[str, str]) -> dict[str, Any]:
    """Return the arguments of ``block`` that are set, by their new names."""
    return {new: block[old] for old, new in names.items() if block.get(old) is not None}


def as_block(value: object) -> object:
    """A mapping as a nested block of the same names."""
    return _blocks(value) or None


_FREE_KEYS: Final = frozenset({"limits", "requests", "labels", "annotations", "tags"})
"""Arguments with keys of the user's own: a map, not a block."""


def nested_blocks(value: object) -> object:
    """Settings with the names of Terraform at every depth, each mapping in them as a block."""

    def inside(given: object) -> object:
        if isinstance(given, Mapping):
            return {
                key: held if key in _FREE_KEYS else [inside(held)]
                if isinstance(held, Mapping)
                else inside(held)
                for key, held in given.items()
                if held is not None
            }  # fmt: skip
        return [inside(v) for v in given] if isinstance(given, list) else given

    return [inside(block) for block in _blocks(value)] or None


_CAPITAL: Final = re.compile(r"(?<=[a-z0-9])(?=[A-Z])")


def application_scaling(value: object) -> object:
    """The configuration of an Application Auto Scaling policy, which has the names of the API."""

    def inside(given: object) -> object:
        if isinstance(given, Mapping):
            return [renamed(given)]
        return (
            [renamed(v) if isinstance(v, Mapping) else v for v in given]
            if isinstance(given, list)
            else given
        )

    def renamed(block: Block) -> dict[str, Any]:
        found = {
            _CAPITAL.sub("_", key).lower(): inside(held)
            for key, held in block.items()
            if held is not None
        }
        if "step_adjustments" in found:
            found["step_adjustment"] = found.pop("step_adjustments")
        return found

    return [renamed(block) for block in _blocks(value)] or None


def containers_text(value: object) -> object:
    """The containers of a task as the JSON text that Terraform keeps."""
    if not isinstance(value, list):
        return value
    return value if find_unknown(value) is not None else json.dumps(value)


_POOL_NAMES: Final[Mapping[str, str]] = {
    "name": "name",
    "vm_size": "vm_size",
    "count": "node_count",
    "enable_auto_scaling": "auto_scaling_enabled",
    "min_count": "min_count",
    "max_count": "max_count",
    "max_pods": "max_pods",
    "mode": "mode",
    "os_type": "os_type",
    "os_disk_size_gb": "os_disk_size_gb",
    "scale_set_priority": "priority",
    "spot_max_price": "spot_max_price",
    "availability_zones": "zones",
    "vnet_subnet_id": "vnet_subnet_id",
}


def _pools(value: object) -> tuple[list[dict[str, Any]], int]:
    """Return the pools of a cluster of Azure, and which of them Terraform calls the default."""
    pools = [_renamed(pool, _POOL_NAMES) for pool in _blocks(value)]
    system = (i for i, p in enumerate(pools) if str(p.get("mode", "")).lower() == "system")
    return pools, next(system, 0)


def default_node_pool(value: object) -> object:
    """The first system pool of a cluster of Azure."""
    pools, first = _pools(value)
    return pools[first : first + 1] or None


def more_node_pools(value: object) -> object:
    """The other pools of a cluster of Azure."""
    pools, first = _pools(value)
    return pools[:first] + pools[first + 1 :]


_SCALE_RULES: Final[Mapping[str, tuple[str, Mapping[str, str]]]] = {
    "http": ("http_scale_rule", {"metadata.concurrentRequests": "concurrent_requests"}),
    "tcp": ("tcp_scale_rule", {"metadata.concurrentConnections": "concurrent_requests"}),
    "azure_queue": (
        "azure_queue_scale_rule",
        {"queue_name": "queue_name", "queue_length": "queue_length"},
    ),
    "custom": ("custom_scale_rule", {"type": "custom_rule_type", "metadata": "metadata"}),
}
"""The block of Terraform for each kind of rule of a container app, and its arguments."""


def container_app(value: object) -> object:
    """The template of a container app: its containers, replicas and scale rules."""
    app = next(iter(_blocks(value)), {})
    scale = next(iter(_blocks(app.get("scale"))), {})
    names = {
        "min_replicas": "min_replicas",
        "max_replicas": "max_replicas",
        "cooldown_period": "cooldown_period_in_seconds",
        "polling_interval": "polling_interval_in_seconds",
    }
    found = _renamed(scale, names)
    found["container"] = [
        {
            **_renamed(c, {k: k for k in ("name", "image", "env")}),
            **_renamed(
                next(iter(_blocks(c.get("resources"))), {}), {"cpu": "cpu", "memory": "memory"}
            ),
        }
        for c in _blocks(app.get("containers"))
    ]
    for rule in _blocks(scale.get("rules")):
        for kind, (block, arguments) in _SCALE_RULES.items():
            for own in _blocks(rule.get(kind)):
                metadata = own.get("metadata")
                inside = metadata if isinstance(metadata, Mapping) else {}
                flat = {**own, **{f"metadata.{k}": v for k, v in inside.items()}}
                found.setdefault(block, []).append(
                    {**_renamed(rule, {"name": "name"}), **_renamed(flat, arguments)}
                )
    return [found]


_ROOT_DEVICES: Final = frozenset({"/dev/sda1", "/dev/sda", "/dev/xvda"})
_DATA_DEVICE: Final = re.compile(r"/dev/(sd|xvd)[b-z][a-z]?[0-9]*")
"""What AWS keeps for the root volume, and what it recommends for others."""


def _volumes(value: object) -> tuple[Block | None, list[Block]]:
    """The root volume of an instance and its other ones, by the names of their devices."""
    kept = [v for v in _blocks(value) if isinstance(v.get("ebs"), Mapping)]
    names = [str(v.get("device_name", "")) for v in kept]
    at = next((n for n, name in enumerate(names) if name in _ROOT_DEVICES), None)
    if at is None and names and not _DATA_DEVICE.fullmatch(names[0]):
        at = 0
    return (None if at is None else kept[at]["ebs"]), [v for n, v in enumerate(kept) if n != at]


def root_volume(value: object) -> object:
    """The root volume of an instance."""
    root, _ = _volumes(value)
    return None if root is None else [root]


def data_volumes(value: object) -> object:
    """The volumes of an instance next to its root volume."""
    _, others = _volumes(value)
    return [{**_renamed(v, {"device_name": "device_name"}), **v["ebs"]} for v in others] or None


def block_devices(value: object) -> object:
    """The volumes of a launch template, whose ``ebs`` is a block in Terraform."""
    return [
        {**v, "ebs": _blocks(v["ebs"])} if isinstance(v.get("ebs"), Mapping) else dict(v)
        for v in _blocks(value)
    ] or None


def as_list(value: object) -> object:
    """A value as a list of one; a list stays."""
    return value if isinstance(value, list | Unknown) else [value]


def frontends(value: object) -> object:
    """The addresses of an Azure load balancer."""
    names = {k: k for k in ("name", "private_ip_address", "zones")}
    names |= {"public_ip_address": "public_ip_address_id", "subnet": "subnet_id"}
    return [_renamed(block, names) for block in _blocks(value)] or None


def network_interfaces(value: object) -> object:
    """The interfaces of a Google Cloud instance, with the public addresses they ask for."""
    out: list[dict[str, Any]] = []
    for block in _blocks(value):
        found = {k: v for k, v in block.items() if k != "access_configs"}
        if block.get("access_configs") is not None:
            found["access_config"] = _blocks(block["access_configs"])
        out.append(found)
    return out or None


def accelerators(value: object) -> object:
    """The GPUs of a Google Cloud instance."""
    names = {"accelerator_type": "type", "accelerator_count": "count"}
    return [_renamed(block, names) for block in _blocks(value)] or None


def scratch_disks(value: object) -> object:
    """The local SSDs of a Google Cloud instance."""
    local = [d for d in _blocks(value) if str(d.get("type", "")).upper() == "SCRATCH"]
    return [_renamed(d, {"interface": "interface"}) for d in local] or None


def mixed_instances(value: object) -> object:
    """The mix of machine types, on-demand and spot capacity of an Auto Scaling group."""
    policy = next(iter(_blocks(value)), {})
    kinds = policy.get("instance_types")
    listed = kinds if isinstance(kinds, list) else []
    return [
        {
            "instances_distribution": _blocks(policy.get("instances_distribution")),
            "launch_template": [{"override": [{"instance_type": k} for k in listed]}],
        }
    ]


def scaling_steps(value: object) -> object:
    """The steps of a scaling policy."""
    names = {
        "lower_bound": "metric_interval_lower_bound",
        "upper_bound": "metric_interval_upper_bound",
        "scaling_adjustment": "scaling_adjustment",
    }
    return [_renamed(step, names) for step in _blocks(value)] or None


def target_tracking(value: object) -> object:
    """The configuration of target tracking."""
    names = {
        "target_value": "target_value",
        "disable_scalein": "disable_scale_in",
        "predefined_metric_spec": "predefined_metric_specification",
        "customized_metric_spec": "customized_metric_specification",
    }
    found = [_renamed(config, names) for config in _blocks(value)]
    for config in found:
        for name in ("predefined_metric_specification", "customized_metric_specification"):
            if name in config:
                config[name] = _blocks(config[name])
    return found or None


def _minutes(value: object) -> object:
    """Return minutes as an ISO 8601 duration; text that is one already stays."""
    text = str(value)
    known = not isinstance(value, Unknown) and text.replace(".", "", 1).isdigit()
    return f"PT{text}M" if known else value


def autoscale_profiles(value: object) -> object:
    """The profiles of an autoscale setting: a flat schedule, and windows in minutes."""
    out: list[dict[str, Any]] = []
    for profile in _blocks(value):
        found: dict[str, Any] = {
            **_renamed(profile, {"name": "name"}),
            "capacity": [
                _renamed(
                    profile, {"count": "default", "min_count": "minimum", "max_count": "maximum"}
                )
            ],
            "rule": [_autoscale_rule(rule) for rule in _blocks(profile.get("rules"))],
        }
        if profile.get("recurrence_frequency") not in (None, "None"):
            names = {f"recurrence_{k}": k for k in ("timezone", "days", "hours")}
            found["recurrence"] = [_renamed(profile, {**names, "recurrence_mins": "minutes"})]
        if profile.get("fixed_date_start") is not None:
            names = {f"fixed_date_{k}": k for k in ("timezone", "start", "end")}
            found["fixed_date"] = [_renamed(profile, names)]
        out.append(found)
    return out or None


_RULE_DEFAULTS: Final[Mapping[str, object]] = {
    "operator": "GreaterThan",
    "threshold": 70,
    "statistic": "Average",
    "time_aggregation": "Average",
}
"""What the module sends for a rule that doesn't say it."""


def _autoscale_rule(rule: Block) -> dict[str, Any]:
    trigger = _renamed(
        rule,
        {
            "metric_name": "metric_name",
            "metric_resource_uri": "metric_resource_id",
            "operator": "operator",
            "threshold": "threshold",
            "statistic": "statistic",
            "time_aggregation": "time_aggregation",
            "time_grain": "time_grain",
            "time_window": "time_window",
            "metric_namespace": "metric_namespace",
            "divide_per_instance": "divide_by_instance_count",
        },
    )
    picks = {"dimension_name": "name", "operator": "operator", "values": "values"}
    chosen = [_renamed(d, picks) for d in _blocks(rule.get("dimensions"))]
    if chosen:
        trigger["dimensions"] = chosen
    for name, usual in _RULE_DEFAULTS.items():
        trigger.setdefault(name, usual)
    action = _renamed(rule, {k: k for k in ("direction", "type", "value", "cooldown")})
    for part, names in ((trigger, ("time_grain", "time_window")), (action, ("cooldown",))):
        part.update({n: _minutes(part[n]) for n in names if n in part})
    return {"metric_trigger": [trigger], "scale_action": [action]}


def autoscaling_policy(value: object) -> object:
    """The policy of a Google Cloud autoscaler, which has the names of the API."""
    out: list[dict[str, Any]] = []
    aim = {"target": "target", "utilization_target": "target"}
    for policy in _blocks(value):
        names = {  # the later of two names of one argument wins
            "minReplicas": "min_replicas",
            "maxReplicas": "max_replicas",
            "cooldownPeriod": "cooldown_period",
            "min_num_replicas": "min_replicas",
            "max_num_replicas": "max_replicas",
            "cool_down_period_sec": "cooldown_period",
            "mode": "mode",
        }
        found = _renamed(policy, names)
        for name in ("cpu_utilization", "load_balancing_utilization"):
            if policy.get(name) is not None:
                found[name] = [_renamed(b, aim) for b in _blocks(policy[name])]
                if name == "cpu_utilization":
                    ahead = {"predictive_method": "predictive_method"}
                    for part, block in zip(found[name], _blocks(policy[name]), strict=True):
                        part.update(_renamed(block, ahead))
        metrics = _blocks(policy.get("custom_metric_utilizations") or policy.get("metric"))
        if metrics:
            named = {"name": "name", "type": "type", "metric": "name"}
            named |= {"utilization_target_type": "type", **aim}
            found["metric"] = [_renamed(m, named) for m in metrics]
        control = [
            {
                **_renamed(c, {"time_window_sec": "time_window_sec"}),
                "max_scaled_in_replicas": _blocks(c.get("max_scaled_in_replicas")),
            }
            for c in _blocks(policy.get("scale_in_control"))
        ]
        if control:
            found["scale_in_control"] = control
        out.append(found)
    return out or None


def alarm_metrics(value: object) -> object:
    """The metrics and expressions of an alarm that has several."""
    out: list[dict[str, Any]] = []
    for query in _blocks(value):
        found = _renamed(query, {k: k for k in ("id", "expression", "label", "period")})
        found["return_data"] = query.get("return_data")
        held = next(iter(_blocks(query.get("metric_stat"))), None)
        if held is not None:
            of = next(iter(_blocks(held.get("metric"))), {})
            metric = {
                **_renamed(of, {"namespace": "namespace", "metric_name": "metric_name"}),
                **_renamed(held, {"period": "period", "stat": "stat", "unit": "unit"}),
                "dimensions": {
                    str(d.get("name")): d.get("value") for d in _blocks(of.get("dimensions"))
                },
            }
            found["metric"] = [metric]
        out.append(found)
    return out or None


def template_disks(value: object) -> object:
    """The disks of a Google Cloud instance template."""
    out: list[dict[str, Any]] = []
    for disk in _blocks(value):
        sizes = next(iter(_blocks(disk.get("initialize_params"))), {})
        names = {"disk_size_gb": "disk_size_gb", "disk_type": "disk_type"}
        out.append({**_renamed(disk, {"boot": "boot"}), **_renamed(sizes, names)})
    return out or None


SHAPES: Final[Mapping[str, Callable[[object], object]]] = {
    "alarm_metrics": alarm_metrics,
    "application_scaling": application_scaling,
    "autoscale_profiles": autoscale_profiles,
    "accelerators": accelerators,
    "autoscaling_policy": autoscaling_policy,
    "block": as_block,
    "container_app": container_app,
    "containers_text": containers_text,
    "default_node_pool": default_node_pool,
    "more_node_pools": more_node_pools,
    "nested_blocks": nested_blocks,
    "block_devices": block_devices,
    "data_volumes": data_volumes,
    "frontends": frontends,
    "list": as_list,
    "mixed_instances": mixed_instances,
    "network_interfaces": network_interfaces,
    "root_volume": root_volume,
    "scratch_disks": scratch_disks,
    "scaling_steps": scaling_steps,
    "target_tracking": target_tracking,
    "template_disks": template_disks,
}
"""Every shape a mapping file names."""
