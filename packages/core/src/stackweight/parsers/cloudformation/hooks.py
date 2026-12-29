"""Mapping hooks for properties whose shape differs too much for a mapping file."""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any, Final

from stackweight.models.values import Unknown
from stackweight.parsers.cloudformation.values import (
    document_text,
    joined,
    plain,
    text_of,
    unknown,
)
from stackweight.parsers.mapped.build import (
    Documented,
    HookFunction,
    cast_value,
    is_absent,
    read_path,
)

__all__ = ["HOOKS"]

type Properties = Mapping[str, Any]

_ROOT_DEVICES: Final = frozenset({"/dev/xvda", "/dev/sda1", "/dev/sda", "xvda", "sda1"})
"""Root device names of Amazon Linux, Ubuntu, Debian, RHEL and Windows images, from
https://docs.aws.amazon.com/AWSEC2/latest/UserGuide/device_naming.html."""
_VERBATIM: Final = frozenset({"Options", "DockerLabels", "DriverOpts", "Labels", "Parameters"})
"""Container settings whose keys the user chose, so their case is kept."""
_ALWAYS_ON: Final = "DAEMON"
_SIZE: Final = re.compile(r"(\d*\.?\d+) ?(vcpu|gb)")


def _get(properties: Properties, path: str) -> Any:  # noqa: ANN401
    found = read_path(properties, path)
    return None if is_absent(found) else found


def _items(value: Any) -> list[Properties]:  # noqa: ANN401
    """Return the objects of a list; anything else has none."""
    return [v for v in value if isinstance(v, Mapping)] if isinstance(value, list) else []


# Compute


def operating_system(properties: Properties) -> str | None:
    """Windows, when the image is one of AWS's public Windows parameters."""
    return _system(properties.get("ImageId"))


def template_operating_system(properties: Properties) -> str | None:
    """The same for a launch template."""
    return _system(_get(properties, "LaunchTemplateData.ImageId"))


def _system(image: Any) -> str | None:  # noqa: ANN401
    return "Windows" if "ami-windows" in str(plain(image)) else None


def _volume(mapping: Properties) -> dict[str, Any]:
    ebs = mapping.get("Ebs")
    ebs = ebs if isinstance(ebs, Mapping) else {}
    found = {
        "volume_type": ebs.get("VolumeType"),
        "volume_size": cast_value(ebs.get("VolumeSize"), "number"),
        "iops": cast_value(ebs.get("Iops"), "number"),
        "throughput": cast_value(ebs.get("Throughput"), "number"),
        "encrypted": cast_value(ebs.get("Encrypted"), "bool"),
    }
    return {k: v for k, v in found.items() if v is not None}


def _devices(properties: Properties) -> list[Properties] | Unknown:
    found = properties.get("BlockDeviceMappings")
    if isinstance(found, Unknown):
        return found
    return [d for d in _items(found) if "NoDevice" not in d]


def _is_root(device: Properties) -> bool:
    return str(device.get("DeviceName")) in _ROOT_DEVICES


def root_volume(properties: Properties) -> Any:  # noqa: ANN401
    """The volume mapped to an image's root device."""
    devices = _devices(properties)
    if isinstance(devices, Unknown):
        return devices
    return [v for d in devices if _is_root(d) and (v := _volume(d))][:1] or None


def extra_volumes(properties: Properties) -> Any:  # noqa: ANN401
    """The other volumes an instance starts with."""
    devices = _devices(properties)
    if isinstance(devices, Unknown):
        return None  # reported once, for the root volume
    out = []
    for device in devices:
        volume = _volume(device)
        if volume and not _is_root(device):
            out.append({"device_name": device.get("DeviceName"), **volume})
    return out or None


def template_tags(properties: Properties) -> Any:  # noqa: ANN401
    """The tags a launch template gives its instances, or else its own."""
    given = _items(_get(properties, "LaunchTemplateData.TagSpecifications"))
    for item in [*given, *_items(properties.get("TagSpecifications"))]:
        if item.get("ResourceType") in ("instance", "launch-template"):
            tags = _items(item.get("Tags"))
            return {t["Key"]: t.get("Value") for t in tags if isinstance(t.get("Key"), str)}
    return None


def mixed_instances(properties: Properties) -> Any:  # noqa: ANN401
    """A group's mix of instance types and of on-demand and spot capacity."""
    policy = properties.get("MixedInstancesPolicy")
    if not isinstance(policy, Mapping):
        return policy
    template = policy.get("LaunchTemplate")
    template = template if isinstance(template, Mapping) else {}
    specification = template.get("LaunchTemplateSpecification")
    specification = specification if isinstance(specification, Mapping) else {}
    share = policy.get("InstancesDistribution")
    share = share if isinstance(share, Mapping) else {}
    overrides = template.get("Overrides")
    distribution = {
        "on_demand_base_capacity": cast_value(share.get("OnDemandBaseCapacity"), "number"),
        "on_demand_percentage_above_base_capacity": cast_value(
            share.get("OnDemandPercentageAboveBaseCapacity"), "number"
        ),
        "spot_allocation_strategy": share.get("SpotAllocationStrategy"),
    }
    named = {
        "launch_template_id": specification.get("LaunchTemplateId"),
        "launch_template_name": specification.get("LaunchTemplateName"),
    }
    types = [
        {
            "instance_type": o["InstanceType"],
            **({"weighted_capacity": o["WeightedCapacity"]} if "WeightedCapacity" in o else {}),
        }
        for o in _items(overrides)
        if "InstanceType" in o
    ]
    return [
        {
            "instances_distribution": [{k: v for k, v in distribution.items() if v is not None}],
            "launch_template": [
                {
                    "launch_template_specification": [
                        {k: v for k, v in named.items() if v is not None}
                    ],
                    "override": types,
                }
            ],
        }
    ]


# Containers


def desired_count(properties: Properties) -> Any:  # noqa: ANN401
    """A service's task count; AWS starts one task when the template does not say."""
    count = cast_value(properties.get("DesiredCount"), "number")
    if count is not None:
        return count
    if properties.get("SchedulingStrategy") == _ALWAYS_ON:
        return unknown("a daemon service runs one task on every instance of its cluster")
    return Documented(1)


def _camel(value: Any) -> Any:  # noqa: ANN401
    """Write container settings as the ECS API does, with small first letters."""
    if isinstance(value, Mapping):
        return {k[:1].lower() + k[1:]: v if k in _VERBATIM else _camel(v) for k, v in value.items()}
    return [_camel(v) for v in value] if isinstance(value, list) else value


def container_definitions(properties: Properties) -> Any:  # noqa: ANN401
    """A task's containers as the JSON text Terraform keeps."""
    found = properties.get("ContainerDefinitions")
    return document_text(_camel(found)) if isinstance(found, list) else found


def batch_container(properties: Properties) -> Any:  # noqa: ANN401
    """A batch job's container as JSON text."""
    found = properties.get("ContainerProperties")
    return document_text(_camel(found)) if isinstance(found, Mapping) else found


def apprunner_source(properties: Properties) -> Any:  # noqa: ANN401
    """An App Runner service's image with its settings by name, and whether it deploys itself."""
    found: dict[str, Any] = {}
    deploys = cast_value(_get(properties, "SourceConfiguration.AutoDeploymentsEnabled"), "bool")
    if deploys is not None:
        found["auto_deployments_enabled"] = deploys
    image = _get(properties, "SourceConfiguration.ImageRepository")
    if isinstance(image, Mapping):
        settings = _get(image, "ImageConfiguration.RuntimeEnvironmentVariables")
        variables = {str(s.get("Name")): s.get("Value") for s in _items(settings)}
        found["image_repository"] = [
            {
                "image_identifier": image.get("ImageIdentifier"),
                "image_configuration": [{"runtime_environment_variables": variables}],
            }
        ]
    return [found] if found else None


# Databases


def rds_engine(properties: Properties) -> Any:  # noqa: ANN401
    """The engine in small letters, as AWS keeps it; ``aurora`` alone is the old Aurora MySQL."""
    found = properties.get("Engine")
    if isinstance(found, str):
        found = found.lower()
    return "aurora-mysql" if found == "aurora" else found


def rds_storage_type(properties: Properties) -> Any:  # noqa: ANN401
    """The storage type; CloudFormation's own default is gp3, or io1 when IOPS are set."""
    if properties.get("StorageType") is not None:
        return properties["StorageType"]
    copied = (
        *("SourceDBInstanceIdentifier", "DBSnapshotIdentifier", "DBClusterIdentifier"),
        *("RestoreTime", "UseLatestRestorableTime"),
    )
    if any(properties.get(name) is not None for name in copied):
        return None
    return Documented("io1" if properties.get("Iops") is not None else "gp3")


def stream_enabled(properties: Properties) -> bool | None:
    """Whether a table has a stream."""
    return True if properties.get("StreamSpecification") is not None else None


def global_table_indexes(properties: Properties) -> Any:  # noqa: ANN401
    """A global table's indexes: they write at the table's settings, and read at a replica's."""
    indexes = properties.get("GlobalSecondaryIndexes")
    if not isinstance(indexes, list):
        return indexes
    replicas = _items(properties.get("Replicas"))
    reads = {
        str(i.get("IndexName")): i
        for i in _items(replicas[0].get("GlobalSecondaryIndexes") if replicas else None)
    }
    out = []
    for index in _items(indexes):
        read = _get(reads.get(str(index.get("IndexName")), {}), "ReadProvisionedThroughputSettings")
        found = {
            "name": index.get("IndexName"),
            "projection_type": _get(index, "Projection.ProjectionType"),
            "read_capacity": _least(read, "Read"),
            "write_capacity": _least(index.get("WriteProvisionedThroughputSettings"), "Write"),
        }
        out.append({k: v for k, v in found.items() if v is not None})
    return out or None


def _least(settings: Any, side: str) -> Any:  # noqa: ANN401
    """Return the capacity that is always on: the fixed one, or the least a rule scales to."""
    if not isinstance(settings, Mapping):
        return settings
    fixed = settings.get(f"{side}CapacityUnits")
    scaled = _get(settings, f"{side}CapacityAutoScalingSettings.MinCapacity")
    return cast_value(fixed if fixed is not None else scaled, "number")


def _node_groups(properties: Properties) -> list[Any]:
    found = properties.get("NodeGroupConfiguration")
    return found if isinstance(found, list) else []


def node_groups(properties: Properties) -> Any:  # noqa: ANN401
    """The shards of a replication group, counted or listed one by one."""
    count = cast_value(properties.get("NumNodeGroups"), "number")
    return count if count is not None else len(_node_groups(properties)) or None


def node_group_replicas(properties: Properties) -> Any:  # noqa: ANN401
    """The replicas of each shard; their mean when the shards have different numbers."""
    count = cast_value(properties.get("ReplicasPerNodeGroup"), "number")
    if count is not None:
        return count
    groups = _items(_node_groups(properties))
    counts = [cast_value(g.get("ReplicaCount"), "number") for g in groups]
    missing = next((c for c in counts if isinstance(c, Unknown)), None)
    if missing is not None or not any(isinstance(c, int) for c in counts):
        return missing
    if not all(isinstance(c, int) for c in counts):
        return unknown("NodeGroupConfiguration gives the replicas of some shards only")
    total = sum(counts)
    return total // len(counts) if total % len(counts) == 0 else total / len(counts)


# Storage and messaging


def versioning(properties: Properties) -> Any:  # noqa: ANN401
    """Whether a bucket keeps old versions."""
    status = _get(properties, "VersioningConfiguration.Status")
    if status is None:
        return None
    return [{"enabled": status if isinstance(status, Unknown) else status == "Enabled"}]


_DESTINATIONS: Final = {
    "ExtendedS3DestinationConfiguration": "extended_s3",
    "S3DestinationConfiguration": "extended_s3",
    "RedshiftDestinationConfiguration": "redshift",
    "AmazonopensearchserviceDestinationConfiguration": "opensearch",
    "SplunkDestinationConfiguration": "splunk",
    "HttpEndpointDestinationConfiguration": "http_endpoint",
    "SnowflakeDestinationConfiguration": "snowflake",
    "IcebergDestinationConfiguration": "iceberg",
}


def firehose_destination(properties: Properties) -> str | None:
    """Where a delivery stream writes."""
    return next((v for k, v in _DESTINATIONS.items() if k in properties), None)


def format_conversion(properties: Properties) -> Any:  # noqa: ANN401
    """The record format conversion block, unless it is switched off."""
    return _switched(properties, "DataFormatConversionConfiguration")


def dynamic_partitioning(properties: Properties) -> Any:  # noqa: ANN401
    """The dynamic partitioning block, unless it is switched off."""
    return _switched(properties, "DynamicPartitioningConfiguration")


def _switched(properties: Properties, name: str) -> Any:  # noqa: ANN401
    block = _get(properties, f"ExtendedS3DestinationConfiguration.{name}")
    if not isinstance(block, Mapping):
        return None
    enabled = cast_value(block.get("Enabled", True), "bool")
    return None if enabled is False else [{"enabled": enabled}]


# Serverless


def state_machine_definition(properties: Properties) -> Any:  # noqa: ANN401
    """A state machine's definition as JSON text with its substitutions filled in."""
    found = properties.get("DefinitionString")
    if found is None:
        found = properties.get("Definition")
    if isinstance(found, Mapping):
        found = document_text(found)
    given = properties.get("DefinitionSubstitutions")
    if not isinstance(found, str) or not isinstance(given, Mapping):
        return found
    pieces: list[str | Unknown] = []
    rest = found
    while "${" in rest and "}" in rest:
        before, _, after = rest.partition("${")
        name, _, rest = after.partition("}")
        value = text_of(given[name]) if name in given else f"${{{name}}}"
        pieces += [before, value]
    return joined([*pieces, rest])


def task_cpu(properties: Properties) -> Any:  # noqa: ANN401
    """A task's CPU in units, for ``.5 vCPU`` as well as ``512``."""
    return _in_units(properties.get("Cpu"), "vcpu")


def task_memory(properties: Properties) -> Any:  # noqa: ANN401
    """A task's memory in MiB, for ``1 GB`` as well as ``1024``."""
    return _in_units(properties.get("Memory"), "gb")


def _in_units(value: Any, unit: str) -> Any:  # noqa: ANN401
    """Read a task size, which may be written with its unit; both units hold 1,024 parts.

    See https://docs.aws.amazon.com/AmazonECS/latest/developerguide/task_definition_parameters.html.
    """
    if value is None or isinstance(value, Unknown):
        return value
    text = str(value).strip()
    found = _SIZE.fullmatch(text.lower())
    if found is None or found[2] != unit:
        return text
    return str(round(float(found[1]) * 1024))


def keyspaces_recovery(properties: Properties) -> Any:  # noqa: ANN401
    """Point-in-time recovery of a Keyspaces table as the ``ENABLED`` Terraform writes."""
    enabled = cast_value(properties.get("PointInTimeRecoveryEnabled"), "bool")
    if enabled is None or isinstance(enabled, Unknown):
        return enabled
    return "ENABLED" if enabled else "DISABLED"


def memory_strategy_type(properties: Properties) -> Any:  # noqa: ANN401
    """The kind of an AgentCore memory strategy, which a template says by the property it sets."""
    kinds = {
        "CustomMemoryStrategy": "CUSTOM",
        "SummaryMemoryStrategy": "SUMMARIZATION",
        "UserPreferenceMemoryStrategy": "USER_PREFERENCE",
        "EpisodicMemoryStrategy": "EPISODIC",
        "SemanticMemoryStrategy": "SEMANTIC",
    }
    return next((kind for name, kind in kinds.items() if properties.get(name) is not None), None)


HOOKS: Final[dict[str, HookFunction]] = {
    "operating_system": operating_system,
    "template_operating_system": template_operating_system,
    "root_volume": root_volume,
    "extra_volumes": extra_volumes,
    "template_tags": template_tags,
    "mixed_instances": mixed_instances,
    "desired_count": desired_count,
    "container_definitions": container_definitions,
    "batch_container": batch_container,
    "apprunner_source": apprunner_source,
    "rds_engine": rds_engine,
    "rds_storage_type": rds_storage_type,
    "stream_enabled": stream_enabled,
    "global_table_indexes": global_table_indexes,
    "node_groups": node_groups,
    "node_group_replicas": node_group_replicas,
    "versioning": versioning,
    "firehose_destination": firehose_destination,
    "format_conversion": format_conversion,
    "dynamic_partitioning": dynamic_partitioning,
    "state_machine_definition": state_machine_definition,
    "task_cpu": task_cpu,
    "task_memory": task_memory,
    "keyspaces_recovery": keyspaces_recovery,
    "memory_strategy_type": memory_strategy_type,
}
"""Every hook the CloudFormation mapping files name."""
