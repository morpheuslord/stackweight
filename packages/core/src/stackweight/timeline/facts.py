"""Every number the load model takes from a provider's documentation, with its source.

A :class:`Fact` is ``documented`` (the page states it), ``derived`` (worked out from figures the
page states, as ``note`` explains) or ``assumed`` (nobody publishes it, or it depends on the
application, so the model picks a value and says so). Results list the facts they used, and the
load model reference page prints this table, so a reader can check or replace each one.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Final, Literal

__all__ = [
    "BURSTABLE_AWS",
    "BURSTABLE_AZURE",
    "EBS_BASELINE",
    "FACTS",
    "NETWORK_BASELINE_GBPS",
    "UNLIMITED_AWS",
    "Basis",
    "BurstableSize",
    "Fact",
    "fact",
    "facts_table",
    "value_of",
]

type Basis = Literal["documented", "derived", "assumed"]

_AWS: Final = "https://docs.aws.amazon.com"
_AZURE: Final = "https://learn.microsoft.com/en-us/azure"
_GCP: Final = "https://docs.cloud.google.com"


@dataclass(frozen=True, slots=True)
class Fact:
    """One figure of the load model.

    Attributes:
        id: The name results and documentation use.
        value: The figure, in ``unit``.
        unit: Its unit.
        what: What it is, in plain words.
        basis: Whether a page states it, it follows from what a page states, or it is assumed.
        url: The page it was read on; None for an assumption with no page behind it.
        read: The day the page was read.
        note: How it was derived, or why this value was assumed.
    """

    id: str
    value: float
    unit: str
    what: str
    basis: Basis
    url: str | None = None
    read: date | None = None
    note: str | None = None


_READ: Final = date(2026, 12, 25)


_SCALING: Final = date(2026, 12, 26)
"""The day the pages on schedules, warm pools and container apps were read."""


def _doc(
    id_: str,
    value: float,
    unit: str,
    what: str,
    url: str,
    note: str | None = None,
    read: date = _READ,
) -> Fact:
    return Fact(id_, value, unit, what, "documented", url, read, note)


def _derived(id_: str, value: float, unit: str, what: str, url: str, note: str) -> Fact:
    return Fact(id_, value, unit, what, "derived", url, _READ, note)


def _balancer(id_: str, value: float, unit: str, what: str, url: str, note: str = "") -> Fact:
    return Fact(id_, value, unit, what, "documented", url, date(2026, 12, 26), note or None)


def _assumed(
    id_: str,
    value: float,
    unit: str,
    what: str,
    note: str,
    url: str | None = None,
    read: date = _READ,
) -> Fact:
    return Fact(id_, value, unit, what, "assumed", url, read if url else None, note)


_MS_DOCS: Final = "https://github.com/MicrosoftDocs/azure-docs/blob/main/articles"
"""Where Microsoft keeps the text of its pages; read there on 26 December."""
_AZ_AUTOMATIC: Final = f"{_MS_DOCS}/app-service/manage-automatic-scaling.md"
_AZ_FUNC_LIMITS: Final = f"{_MS_DOCS}/azure-functions/functions-scale.md"
_GOOGLE_TF: Final = (
    "https://github.com/hashicorp/terraform-provider-google/blob/main/website/docs/r"
)
_EH_INFLATE: Final = f"{_MS_DOCS}/event-hubs/event-hubs-auto-inflate.md"
_AGW_SCALE: Final = (
    f"{_MS_DOCS}/application-gateway/application-gateway-autoscaling-zone-redundant.md"
)
_AGW_PRICE: Final = f"{_MS_DOCS}/application-gateway/understanding-pricing.md"
_APIM_SCALE: Final = f"{_MS_DOCS}/api-management/api-management-howto-autoscale.md"
_SB_SCALE: Final = f"{_MS_DOCS}/service-bus-messaging/automate-update-messaging-units.md"
_SIGNALR_LIMITS: Final = (
    "https://github.com/MicrosoftDocs/azure-docs/blob/main/includes/signalr-service-limits.md"
)
_VERTEX: Final = "https://github.com/googleapis/googleapis/blob/master/google/cloud/aiplatform/v1/machine_resources.proto"
_LAMBDA: Final = f"{_AWS}/lambda/latest/dg/lambda-concurrency.html"
_LAMBDA_ENV: Final = f"{_AWS}/lambda/latest/dg/lambda-runtime-environment.html"
_LAMBDA_SQS: Final = f"{_AWS}/lambda/latest/dg/services-sqs-scaling.html"
_LAMBDA_POLLERS: Final = f"{_AWS}/lambda/latest/api/API_ProvisionedPollerConfig.html"
_DDB_BURST: Final = f"{_AWS}/amazondynamodb/latest/developerguide/burst-adaptive-capacity.html"
_DDB_OD: Final = f"{_AWS}/amazondynamodb/latest/developerguide/on-demand-capacity-mode.html"
_DDB_AS: Final = f"{_AWS}/amazondynamodb/latest/developerguide/AutoScaling.html"
_DDB_WHEN: Final = "https://aws.amazon.com/premiumsupport/knowledge-center/dynamodb-auto-scaling/"
_DDB_QUOTA: Final = f"{_AWS}/amazondynamodb/latest/developerguide/ServiceQuotas.html"
_GP2: Final = f"{_AWS}/ebs/latest/userguide/general-purpose.html"
_HDD: Final = f"{_AWS}/ebs/latest/userguide/hdd-vols.html"
_EBS_OPT: Final = f"{_AWS}/AWSEC2/latest/UserGuide/ebs-optimized.html"
_NETWORK: Final = f"{_AWS}/AWSEC2/latest/UserGuide/ec2-instance-network-bandwidth.html"
_CREDITS: Final = f"{_AWS}/AWSEC2/latest/UserGuide/burstable-credits-baseline-concepts.html"
_ASG_COOL: Final = f"{_AWS}/autoscaling/ec2/userguide/ec2-auto-scaling-scaling-cooldowns.html"
_ASG_TT: Final = f"{_AWS}/autoscaling/ec2/userguide/as-scaling-target-tracking.html"
_AAS_TT: Final = (
    f"{_AWS}/autoscaling/application/userguide/target-tracking-scaling-policy-overview.html"
)
_KINESIS_QUOTA: Final = f"{_AWS}/streams/latest/dev/service-sizes-and-limits.html"
_KINESIS_MODE: Final = f"{_AWS}/streams/latest/dev/how-do-i-size-a-stream.html"
_KEYSPACES_OD: Final = f"{_AWS}/keyspaces/latest/devguide/ReadWriteCapacityMode.OnDemand.html"
_KEYSPACES_QUOTA: Final = f"{_AWS}/keyspaces/latest/devguide/quotas.html"
_APPRUNNER: Final = f"{_AWS}/apprunner/latest/api/API_CreateAutoScalingConfiguration.html"
_ECS_CAS: Final = (
    "https://aws.amazon.com/blogs/containers/deep-dive-on-amazon-ecs-cluster-auto-scaling/"
)
_ECS_MANAGED: Final = f"{_AWS}/AmazonECS/latest/developerguide/managed-scaling-behavior.html"
_ECS_MEMORY: Final = f"{_AWS}/AmazonECS/latest/developerguide/memory-management.html"
_DOCDB_SERVERLESS: Final = f"{_AWS}/documentdb/latest/devguide/docdb-serverless-how-it-works.html"
_CACHE_AS: Final = f"{_AWS}/AmazonElastiCache/latest/dg/AutoScaling.html"
_CACHE_TT: Final = f"{_AWS}/AmazonElastiCache/latest/dg/AutoScaling-Scaling-Policies-Target.html"
_AURORA_REPLICAS: Final = (
    f"{_AWS}/AmazonRDS/latest/AuroraUserGuide/Aurora.Integrating.AutoScaling.html"
)
_SAGEMAKER_AS: Final = f"{_AWS}/sagemaker/latest/dg/endpoint-auto-scaling-policy.html"
_BEANSTALK: Final = f"{_AWS}/elasticbeanstalk/latest/dg/command-options-general.html"
_ASG_WARM: Final = f"{_AWS}/autoscaling/ec2/userguide/ec2-auto-scaling-warm-pools.html"
_ASG_FORECAST: Final = (
    f"{_AWS}/autoscaling/ec2/APIReference/API_PredictiveScalingConfiguration.html"
)
_ECS_FAST: Final = (
    "https://aws.amazon.com/about-aws/whats-new/2026/06/amazon-ecs-faster-autoscaling/"
)
_AURORA_FAST: Final = (
    "https://aws.amazon.com/blogs/database/"
    "aurora-serverless-faster-performance-enhanced-scaling-and-still-scales-down-to-zero/"
)
_AURORA: Final = f"{_AWS}/AmazonRDS/latest/AuroraUserGuide/aurora-serverless-v2.how-it-works.html"
_ALB_SCALE: Final = (
    "https://aws.amazon.com/blogs/networking-and-content-delivery/"
    "using-load-balancer-capacity-unit-reservation-to-prepare-for-sharp-increases-in-traffic/"
)
_ALB: Final = f"{_AWS}/elasticloadbalancing/latest/application/application-load-balancers.html"
_ELB_PRICE: Final = "https://aws.amazon.com/elasticloadbalancing/pricing/"
_APIGW: Final = f"{_AWS}/apigateway/latest/developerguide/limits.html"
_NAT: Final = f"{_AWS}/vpc/latest/userguide/nat-gateway-basics.html"
_EFS: Final = f"{_AWS}/efs/latest/ug/performance.html"
_EKS_CAS: Final = f"{_AWS}/eks/latest/best-practices/cas.html"
_HPA: Final = "https://kubernetes.io/docs/concepts/workloads/autoscaling/horizontal-pod-autoscale/"
_METRICS_SERVER: Final = (
    "https://github.com/kubernetes-sigs/metrics-server/blob/master/FAQ.md"
    "#how-often-metrics-are-scraped"
)
_AKS_CAS: Final = f"{_AZURE}/aks/cluster-autoscaler"
_AZ_SCALE: Final = f"{_AZURE}/azure-monitor/autoscale/autoscale-understanding-settings"
_AZ_SCALE_REF: Final = f"{_AZURE}/templates/microsoft.insights/autoscalesettings"
_AZ_SNAT: Final = f"{_AZURE}/app-service/troubleshoot-intermittent-outbound-connection-errors"
_COSMOS_COST: Final = f"{_AZURE}/cosmos-db/key-value-store-cost"
_AZ_FUNC: Final = f"{_AZURE}/azure-functions/event-driven-scaling"
_CA_FAQ: Final = "https://github.com/kubernetes/autoscaler/blob/master/cluster-autoscaler/FAQ.md"
_KEDA_SPEC: Final = "https://github.com/kedacore/keda-docs/blob/main/content/docs/2.18/reference/scaledobject-spec.md"
_ACA_SCALE: Final = f"{_AZURE}/container-apps/scale-app"
_MIG_CPU: Final = f"{_GCP}/compute/docs/autoscaler/scaling-cpu"
_RUN: Final = f"{_GCP}/run/docs/about-instance-autoscaling"
_RUN_QUOTA: Final = f"{_GCP}/run/quotas"

_ELB_WORKS: Final = (
    f"{_AWS}/elasticloadbalancing/latest/userguide/how-elastic-load-balancing-works.html"
)
_ALB_TG: Final = f"{_AWS}/elasticloadbalancing/latest/application/edit-target-group-attributes.html"
_ALB_CHECK: Final = (
    f"{_AWS}/elasticloadbalancing/latest/application/target-group-health-checks.html"
)
_CLB_CHECK: Final = f"{_AWS}/elasticloadbalancing/latest/classic/elb-healthchecks.html"
_GCP_CHECK: Final = f"{_GCP}/load-balancing/docs/health-check-concepts"
_GCP_BACKEND: Final = f"{_GCP}/compute/docs/reference/v1/backendServices"
_AZ_LB: Final = "https://learn.microsoft.com/azure/load-balancer/distribution-mode-concepts"
_AZ_LB_PROBE: Final = (
    "https://learn.microsoft.com/azure/load-balancer/load-balancer-custom-probe-overview"
)
_AZ_GW: Final = (
    "https://learn.microsoft.com/training/modules/intro-to-azure-application-gateway/"
    "3-how-azure-application-gateway-works"
)
_AZ_GW_PROBE: Final = (
    "https://learn.microsoft.com/azure/application-gateway/application-gateway-probe-overview"
)
_AZ_GW_SET: Final = (
    "https://learn.microsoft.com/azure/application-gateway/configuration-http-settings"
)
_K8S_VIP: Final = "https://kubernetes.io/docs/reference/networking/virtual-ips/"
_K8S_PROBES: Final = "https://kubernetes.io/docs/concepts/workloads/pods/probes/"
_K8S_END: Final = "https://kubernetes.io/docs/concepts/workloads/pods/pod-termination/"
_NGINX: Final = (
    "https://github.com/kubernetes/ingress-nginx/blob/main/docs/user-guide/"
    "nginx-configuration/configmap.md"
)

_ALL: Final[tuple[Fact, ...]] = (
    # AWS Lambda
    _doc(
        "lambda.account_concurrency",
        1000,
        "requests at once",
        "Function runs at once in an account and region, by default",
        _LAMBDA,
    ),
    _doc(
        "lambda.scale_per_10s",
        1000,
        "environments per 10 s",
        "How fast one function can add environments",
        _LAMBDA,
    ),
    _doc(
        "lambda.rps_per_concurrency",
        10,
        "requests/s per unit",
        "Requests a second allowed per unit of concurrency",
        _LAMBDA,
    ),
    _doc(
        "lambda.sqs_start",
        5,
        "runs at once",
        "Runs at once when a queue starts to be read",
        _LAMBDA_SQS,
    ),
    _doc(
        "lambda.sqs_add_per_min",
        300,
        "runs per minute",
        "How fast a queue's readers grow",
        _LAMBDA_SQS,
    ),
    _doc("lambda.sqs_max", 1250, "runs at once", "Most runs at once for one queue", _LAMBDA_SQS),
    _assumed(
        "lambda.cold_start_ms",
        500,
        "ms",
        "Time a new environment takes to start",
        "the page gives a range, under 100 ms to over 1 second; set cold_start for your "
        "runtime and package size",
        _LAMBDA_ENV,
    ),
    _assumed(
        "lambda.cold_share",
        0.005,
        "share",
        "Requests that start a new environment while the load is steady",
        "the page says cold starts are typically under 1% of invocations; half of that is assumed",
        _LAMBDA_ENV,
    ),
    _derived(
        "lambda.provisioned_ready_s",
        90,
        "s",
        "Time before Lambda starts to prepare provisioned concurrency",
        _LAMBDA,
        "the page says a minute or two; the middle of it",
    ),
    _doc(
        "lambda.provisioned_per_min",
        6000,
        "environments per minute",
        "How fast provisioned concurrency is prepared; none of it serves before all of it is there",
        _LAMBDA,
        read=_SCALING,
    ),
    _doc(
        "lambda.runs_per_poller",
        10,
        "runs at once",
        "Runs at once that one event poller of provisioned mode handles",
        _LAMBDA_SQS,
        read=_SCALING,
    ),
    _doc(
        "lambda.pollers_add_per_min",
        1000,
        "runs per minute",
        "How fast provisioned mode adds runs at once",
        _LAMBDA_SQS,
        read=_SCALING,
    ),
    _doc(
        "lambda.pollers_min",
        2,
        "pollers",
        "Event pollers of provisioned mode at the least, by default",
        _LAMBDA_POLLERS,
        read=_SCALING,
    ),
    _doc(
        "lambda.pollers_max",
        200,
        "pollers",
        "Event pollers of provisioned mode at the most, by default",
        _LAMBDA_POLLERS,
        read=_SCALING,
    ),
    # Kinesis streams and Keyspaces tables on demand
    _doc(
        "keyspaces.on_demand_writes",
        4000,
        "writes/s",
        "First throughput of an on-demand Keyspaces table",
        _KEYSPACES_OD,
        read=_SCALING,
    ),
    _doc(
        "keyspaces.on_demand_reads",
        12000,
        "reads/s",
        "First throughput of an on-demand Keyspaces table",
        _KEYSPACES_OD,
        read=_SCALING,
    ),
    _doc(
        "keyspaces.on_demand_growth",
        2,
        "x previous peak",
        "How far over its last peak an on-demand Keyspaces table can go at once",
        _KEYSPACES_OD,
        read=_SCALING,
    ),
    _doc(
        "keyspaces.on_demand_window_s",
        1800,
        "s",
        "Time before a new peak of a Keyspaces table counts as the previous one",
        _KEYSPACES_OD,
        read=_SCALING,
    ),
    _doc(
        "keyspaces.table_quota",
        40000,
        "units/s",
        "Default quota per Keyspaces table, reads or writes",
        _KEYSPACES_QUOTA,
        read=_SCALING,
    ),
    _doc(
        "kinesis.on_demand_first",
        4,
        "MB/s",
        "Writes a new stream on demand takes",
        _KINESIS_QUOTA,
        read=_SCALING,
    ),
    _doc(
        "kinesis.on_demand_growth",
        2,
        "x peak",
        "A stream on demand takes this many times its highest load of 30 days",
        _KINESIS_MODE,
        read=_SCALING,
    ),
    _doc(
        "kinesis.on_demand_window_s",
        900,
        "s",
        "Time until a new highest load counts: the load may double within it",
        _KINESIS_MODE,
        read=_SCALING,
    ),
    _doc(
        "kinesis.on_demand_quota",
        200,
        "MB/s",
        "Most writes to a stream on demand in most regions",
        _KINESIS_QUOTA,
        read=_SCALING,
    ),
    _doc(
        "kinesis.on_demand_quota_large",
        10_000,
        "MB/s",
        "The same in N. Virginia, Oregon and Ireland",
        _KINESIS_QUOTA,
        read=_SCALING,
    ),
    _doc(
        "kinesis.shard_records",
        1000,
        "records/s per MB/s",
        "Records a shard takes beside its 1 MB/s; small records reach this first",
        _KINESIS_QUOTA,
        "given for one shard; a stream on demand is made of the same shards",
        read=_SCALING,
    ),
    _doc(
        "apprunner.max_concurrency",
        100,
        "requests at once",
        "Requests one App Runner instance takes at once, by default",
        _APPRUNNER,
        read=_SCALING,
    ),
    _doc(
        "apprunner.min_size",
        1,
        "instances",
        "Instances App Runner keeps, by default",
        _APPRUNNER,
        read=_SCALING,
    ),
    _doc(
        "apprunner.max_size",
        25,
        "instances",
        "Most instances of an App Runner service, by default",
        _APPRUNNER,
        read=_SCALING,
    ),
    # EC2 Auto Scaling, ECS and Application Auto Scaling
    _doc(
        "asg.default_cooldown_s",
        300,
        "s",
        "Warm-up of a new instance when the group sets none (its default cooldown)",
        _ASG_COOL,
    ),
    _doc(
        "asg.metric_period_s",
        300,
        "s",
        "How often EC2 publishes CPU use without detailed monitoring",
        _ASG_TT,
    ),
    _doc(
        "asg.detailed_metric_period_s",
        60,
        "s",
        "How often EC2 publishes CPU use with detailed monitoring",
        _ASG_TT,
    ),
    _doc(
        "asg.schedule_buffer_s",
        300,
        "s",
        "How long before its forecast predictive scaling starts instances",
        _ASG_FORECAST,
        read=_SCALING,
    ),
    _assumed(
        "asg.warm_stopped_ready_s",
        45,
        "s",
        "Time a stopped instance of a warm pool takes to serve",
        "AWS gives no figure; it starts again without its first setup; set ready_after",
        _ASG_WARM,
        _SCALING,
    ),
    _assumed(
        "asg.warm_running_ready_s",
        15,
        "s",
        "Time a running instance of a warm pool takes to serve",
        "AWS gives no figure; it only has to pass the checks of the load balancer",
        _ASG_WARM,
        _SCALING,
    ),
    _doc(
        "elasticache.cooldown_s",
        600,
        "s",
        "Default cooldown of an ElastiCache cluster's policies",
        _AAS_TT,
        read=_SCALING,
    ),
    _doc(
        "elasticache.scale_in_ratio",
        0.75,
        "x target",
        "How far under the target the metric must be before shards are removed",
        _CACHE_TT,
        read=_SCALING,
    ),
    _doc(
        "elasticache.least_out",
        0.2,
        "share",
        "Shards added at the least, as a share of those there",
        _CACHE_TT,
        read=_SCALING,
    ),
    _assumed(
        "elasticache.shard_ready_s",
        900,
        "s",
        "Time until a new shard has its share of the keys",
        "AWS gives no figure, only that it may take noticeable time; it depends on what the "
        "cluster stores; set ready_after",
        _CACHE_AS,
        _SCALING,
    ),
    _assumed(
        "aurora.replica_ready_s",
        600,
        "s",
        "Time a new database reader takes to serve",
        "AWS gives no figure; the storage is shared, so nothing is copied; set ready_after",
        _AURORA_REPLICAS,
        _SCALING,
    ),
    _assumed(
        "sagemaker.instance_ready_s",
        300,
        "s",
        "Time a new instance of a model endpoint takes to serve",
        "AWS gives no figure; a large model or container takes longer; set ready_after",
        _SAGEMAKER_AS,
        _SCALING,
    ),
    _doc(
        "beanstalk.cooldown_s",
        360,
        "s",
        "Default cooldown of an Elastic Beanstalk environment",
        _BEANSTALK,
        read=_SCALING,
    ),
    _doc(
        "ecs.managed_period_s",
        60,
        "s",
        "Time between two looks of a capacity provider at the machines its tasks need",
        _ECS_CAS,
        "the page gives one figure a minute; one of them over the target is taken to be enough",
        read=_SCALING,
    ),
    _doc(
        "ecs.managed_in_s",
        900,
        "s",
        "Time with fewer machines needed before a capacity provider removes some",
        _ECS_MANAGED,
        read=_SCALING,
    ),
    _doc(
        "ecs.managed_warm_up_s",
        300,
        "s",
        "Time after a new machine before a capacity provider adds more, by default",
        _ECS_MANAGED,
        read=_SCALING,
    ),
    _derived(
        "ecs.registered_memory",
        0.975,
        "share",
        "Memory of a Linux instance that tasks may have",
        _ECS_MEMORY,
        "the page's own example: 7,985 MiB of the 8,192 of an m4.large",
    ),
    _doc("ecs.cooldown_s", 300, "s", "Default cooldown of an ECS service's policies", _AAS_TT),
    _derived(
        "aws.alarm_points_out",
        3,
        "periods",
        "Periods above the target before target tracking adds capacity",
        _ECS_FAST,
        "AWS measured 363 s from a load step to the scale-out at one-minute metrics and "
        "86 s at 20-second metrics; three periods plus the time to publish them fits both",
    ),
    _derived(
        "aws.metric_delay_s",
        120,
        "s",
        "Time before a one-minute metric can be read",
        _ECS_FAST,
        "363 s less three one-minute periods and the minute in progress",
    ),
    _doc(
        "aws.alarm_points_in",
        15,
        "periods",
        "Periods under the target before capacity is removed",
        _DDB_AS,
        "stated for DynamoDB; EC2 and ECS document only that they scale in more gradually",
    ),
    _assumed(
        "aws.scale_in_ratio",
        0.9,
        "x target",
        "How far under the target the metric must be before capacity is removed",
        "AWS says it waits until removing capacity would not cause swings, without a figure",
        _ASG_TT,
    ),
    _derived(
        "ecs.task_ready_s",
        23,
        "s",
        "Time a new ECS task takes to run",
        _ECS_FAST,
        "386 s in all less 363 s to trigger, in the test AWS published; a large image or a "
        "slow health check takes longer",
    ),
    _assumed(
        "asg.notice_s",
        60,
        "s",
        "Time until a group finds an instance gone without the checks of a balancer",
        "AWS looks from time to time and gives no figure; EC2 checks its machines every minute",
        f"{_AWS}/autoscaling/ec2/userguide/health-checks-overview.html",
        _SCALING,
    ),
    _derived(
        "ec2.instance_ready_s",
        120,
        "s",
        "Time a new instance takes to serve requests",
        _EKS_CAS,
        "the page's own example of a node launch; set ready_after for your image",
    ),
    # DynamoDB
    _doc("dynamodb.burst_s", 300, "s", "Unused provisioned capacity kept for bursts", _DDB_BURST),
    _doc(
        "dynamodb.on_demand_writes",
        4000,
        "writes/s",
        "First throughput of an on-demand table",
        _DDB_OD,
    ),
    _doc(
        "dynamodb.on_demand_reads",
        12000,
        "reads/s",
        "First throughput of an on-demand table",
        _DDB_OD,
    ),
    _doc(
        "dynamodb.on_demand_growth",
        2,
        "x previous peak",
        "How far over its last peak an on-demand table can go at once",
        _DDB_OD,
    ),
    _doc(
        "dynamodb.on_demand_window_s",
        1800,
        "s",
        "Time before a new peak counts as the previous one",
        _DDB_OD,
    ),
    _doc(
        "dynamodb.table_quota",
        40000,
        "units/s",
        "Default quota per table, reads or writes",
        _DDB_QUOTA,
    ),
    _doc(
        "dynamodb.partition_reads", 3000, "units/s", "Most reads one partition serves", _DDB_BURST
    ),
    _doc(
        "dynamodb.partition_writes", 1000, "units/s", "Most writes one partition serves", _DDB_BURST
    ),
    _doc(
        "dynamodb.scale_out_periods",
        2,
        "minutes",
        "Minutes above the target before provisioned capacity is raised",
        _DDB_AS,
    ),
    _derived(
        "dynamodb.scale_apply_s",
        180,
        "s",
        "Time a capacity change takes to apply",
        _DDB_AS,
        "the page says several minutes",
    ),
    _doc(
        "dynamodb.scale_in_points",
        20,
        "points",
        "How far the use must be under the target before provisioned capacity is lowered",
        _DDB_WHEN,
        "a target of 70% removes units under 50%",
        read=_SCALING,
    ),
    _doc(
        "dynamodb.decreases",
        4,
        "changes",
        "Times a table can be made smaller at once; one more comes each hour",
        _DDB_QUOTA,
        read=_SCALING,
    ),
    # Storage
    _doc("gp2.iops_per_gib", 3, "IOPS/GiB", "Baseline of a gp2 volume (at least 100)", _GP2),
    _doc("gp2.burst_iops", 3000, "IOPS", "What a gp2 volume under 1 TiB bursts to", _GP2),
    _doc("gp2.credits", 5_400_000, "I/O credits", "Most credits a gp2 volume holds", _GP2),
    _doc("gp3.iops", 3000, "IOPS", "Included with a gp3 volume; it never bursts", _GP2),
    _doc("gp3.throughput_mib", 125, "MiB/s", "Included with a gp3 volume", _GP2),
    _doc("st1.baseline_mib_per_tib", 40, "MiB/s per TiB", "Baseline of an st1 volume", _HDD),
    _doc(
        "st1.burst_mib_per_tib", 250, "MiB/s per TiB", "Burst of an st1 volume (500 at most)", _HDD
    ),
    _doc("sc1.baseline_mib_per_tib", 12, "MiB/s per TiB", "Baseline of an sc1 volume", _HDD),
    _doc(
        "sc1.burst_mib_per_tib", 80, "MiB/s per TiB", "Burst of an sc1 volume (250 at most)", _HDD
    ),
    _doc(
        "efs.baseline_mib_per_tib",
        50,
        "MiB/s per TiB",
        "Bursting mode's baseline (at least 1 MiB/s)",
        _EFS,
    ),
    _doc(
        "efs.burst_mib_per_tib",
        100,
        "MiB/s per TiB",
        "Bursting mode's burst (at least 100 MiB/s)",
        _EFS,
    ),
    _doc("efs.credits_tib", 2.1, "TiB", "Most burst credits of a file system under 1 TiB", _EFS),
    _doc(
        "ebs.instance_burst_s",
        1800,
        "s",
        "How long a smaller instance sustains its maximum disk bandwidth, once a day",
        _EBS_OPT,
    ),
    # Network
    _derived(
        "ec2.network_burst_s",
        300,
        "s",
        "How long an instance keeps its burst bandwidth",
        _NETWORK,
        "the page says 5 to 60 minutes depending on the size; the shortest is used",
    ),
    _doc(
        "nat.connections_per_destination",
        55000,
        "connections",
        "Connections at once to one destination, per address of a NAT gateway",
        _NAT,
    ),
    _doc(
        "alb.growth_s",
        300,
        "s",
        "Time an application load balancer takes to double what it carries",
        _ALB_SCALE,
    ),
    _doc("alb.lcu_connections", 25, "new connections/s", "New connections in one LCU", _ELB_PRICE),
    # Quotas
    _doc("apigateway.burst", 5000, "requests", "Size of the throttle's token bucket", _APIGW),
    # Aurora Serverless
    _doc("aurora.step_acu", 0.5, "ACU", "Smallest change of capacity", _AURORA),
    _derived(
        "aurora.doubling_s",
        147,
        "s",
        "Time capacity takes to double under load",
        _AURORA_FAST,
        "AWS measured 22 minutes from 0.5 to 256 ACUs, which is nine doublings",
    ),
    _assumed(
        "aurora.vcpu_per_acu",
        0.25,
        "vCPU",
        "CPU that comes with one ACU (about 2 GiB of memory)",
        "AWS says only 'corresponding CPU'; memory-optimised classes have 8 GiB per vCPU",
        _AURORA,
    ),
    _assumed(
        "serverless_database.doubling_s",
        147,
        "s",
        "Time capacity of DocumentDB and Neptune Serverless takes to double under load",
        "AWS gives no figure, only that larger instances grow in larger steps, as Aurora's do; "
        "Aurora's measured figure is used",
        _DOCDB_SERVERLESS,
        _SCALING,
    ),
    # Kubernetes
    _assumed(
        "profile.timezone",
        0,
        "hours from UTC",
        "The time zone of a load profile that names none",
        "Some of the scaling goes by the clock of a time zone. Set timezone in load_profile when "
        "the load follows people elsewhere.",
    ),
    _doc("hpa.period_s", 15, "s", "How often a HorizontalPodAutoscaler looks at its metric", _HPA),
    _doc("hpa.tolerance", 0.1, "share", "Difference from the target it ignores", _HPA),
    _doc(
        "hpa.scale_down_window_s",
        300,
        "s",
        "It scales down to the highest count of this window",
        _HPA,
    ),
    _doc("hpa.scale_up_pods", 4, "pods", "Pods it may add every 15 seconds", _HPA),
    _doc(
        "hpa.scale_up_percent",
        100,
        "%",
        "Or the share of the running pods, whichever is more",
        _HPA,
    ),
    _derived(
        "hpa.metric_delay_s",
        15,
        "s",
        "Age of the CPU figure it reads",
        _METRICS_SERVER,
        "metrics-server asks every 15 seconds for what the kubelet works out every 10 to 20 "
        "(defaultHousekeepingInterval, and as much again by chance); on average half of each has "
        "passed",
    ),
    _assumed(
        "hpa.pod_metric_delay_s",
        7.5,
        "s",
        "Age of a figure that the pods count themselves, such as requests a second",
        "an adapter that asks the pods every 15 seconds is assumed; on average half has passed, "
        "and the kubelet has no part in it",
        _HPA,
    ),
    _doc(
        "hpa.metric_window_s",
        15,
        "s",
        "Time a new pod has to be ready before its CPU counts: one window of the metric",
        _METRICS_SERVER,
        "the controller leaves out figures from before one window after the pod became ready",
        _SCALING,
    ),
    _doc(
        "keda.poll_s",
        30,
        "s",
        "How often KEDA looks at a trigger while there are no pods",
        _KEDA_SPEC,
        read=_SCALING,
    ),
    _doc(
        "keda.http_stream_s",
        0.2,
        "s",
        "How often KEDA's HTTP add-on tells KEDA whether requests wait",
        "https://github.com/kedacore/http-add-on/blob/main/scaler/config.go",
        read=_SCALING,
    ),
    _doc(
        "keda.cooldown_s",
        300,
        "s",
        "Time without work before the last pod goes",
        _KEDA_SPEC,
        read=_SCALING,
    ),
    _doc(
        "knative.tick_s",
        2,
        "s",
        "How often Knative's autoscaler decides",
        "https://github.com/knative/serving/blob/main/config/core/configmaps/autoscaler.yaml",
        read=_SCALING,
    ),
    _doc(
        "knative.window_s",
        60,
        "s",
        "The time whose average it goes by",
        "https://github.com/knative/serving/blob/main/config/core/configmaps/autoscaler.yaml",
        read=_SCALING,
    ),
    _doc(
        "knative.panic_window_s",
        6,
        "s",
        "The same in a burst: when these ask for twice the pods there are",
        "https://github.com/knative/serving/blob/main/config/core/configmaps/autoscaler.yaml",
        read=_SCALING,
    ),
    _doc(
        "knative.target",
        70,
        "%",
        "Share of its target or of containerConcurrency that a pod gets on average",
        "https://github.com/knative/serving/blob/main/config/core/configmaps/autoscaler.yaml",
        read=_SCALING,
    ),
    _assumed(
        "pod.ready_s",
        30,
        "s",
        "Time a new pod takes to be ready on a node with room",
        "depends on the image and the readiness probe; set ready_after",
    ),
    _doc(
        "container.cpu_period_ms",
        100,
        "ms",
        "Time in which a container may use its CPU limit before it is paused",
        "https://docs.kernel.org/6.16/scheduler/sched-bwc.html",
        "the Linux kernel's default period",
    ),
    _assumed(
        "container.machine_vcpus",
        4,
        "vCPUs",
        "CPUs of the machine under a container with a CPU limit",
        "small machines for containers have 2 to 8; twice the limit when that is more",
    ),
    _doc(
        "cluster_autoscaler.scan_s", 10, "s", "How often it looks for pods without a node", _EKS_CAS
    ),
    _doc(
        "cluster_autoscaler.unneeded_s",
        600,
        "s",
        "How long a node must be unneeded before it is removed",
        _AKS_CAS,
    ),
    _doc(
        "cluster_autoscaler.after_add_s",
        600,
        "s",
        "How long after nodes were added none is removed",
        _CA_FAQ,
        read=_SCALING,
    ),
    _doc(
        "cluster_autoscaler.threshold",
        50,
        "%",
        "Only nodes whose pods ask for less than this are removed",
        _CA_FAQ,
        "of the CPU or the memory, whichever is more",
        _SCALING,
    ),
    _doc(
        "karpenter.batch_s",
        1,
        "s",
        "How long Karpenter waits for more pods before it starts nodes",
        "https://github.com/kubernetes-sigs/karpenter/blob/main/pkg/operator/options/options.go",
        read=_SCALING,
    ),
    _doc(
        "karpenter.check_s",
        15,
        "s",
        "How long it checks that a node isn't needed, after consolidateAfter",
        "https://github.com/kubernetes-sigs/karpenter/blob/main/pkg/controllers/disruption/"
        "consolidation.go",
        read=_SCALING,
    ),
    # Azure
    _doc(
        "azure.autoscale_run_s",
        60,
        "s",
        "How often autoscale rules run (30 to 60 seconds, by resource type)",
        _AZ_SCALE,
    ),
    _doc(
        "azure.autoscale_window_s",
        300,
        "s",
        "Shortest window a rule can average over",
        _AZ_SCALE_REF,
    ),
    _assumed(
        "azure.cooldown_s",
        300,
        "s",
        "Wait after a scale action when a rule gives none",
        "the page's example uses five minutes",
        _AZ_SCALE,
    ),
    _assumed(
        "azure.metric_delay_s",
        60,
        "s",
        "Time before autoscale sees a one-minute metric",
        "Microsoft gives no figure; the minute has to be over and written down",
    ),
    _assumed(
        "azure.vm_ready_s",
        180,
        "s",
        "Time a new scale set instance takes to serve",
        "not published; set ready_after for your image",
    ),
    _doc(
        "containerapps.max_replicas",
        10,
        "replicas",
        "Most replicas of a container app that sets none",
        _ACA_SCALE,
        read=_SCALING,
    ),
    _doc(
        "containerapps.requests",
        10,
        "requests/s",
        "What one replica takes when an app has no scale rule",
        _ACA_SCALE,
        "called concurrent requests; the page counts them as those of 15 seconds over 15",
        _SCALING,
    ),
    _doc(
        "appservice.snat_ports",
        128,
        "ports",
        "Outbound ports an App Service instance starts with, per destination",
        _AZ_SNAT,
    ),
    _doc(
        "appservice.snat_reclaim_s",
        240,
        "s",
        "Time before the port of a closed connection can be used again",
        _AZ_SNAT,
    ),
    _doc(
        "cosmos.read_ru_1kb",
        1,
        "RU",
        "Request units to read an item of 1 KB",
        _COSMOS_COST,
        "without indexing, at session consistency or weaker",
    ),
    _doc(
        "cosmos.read_ru_100kb",
        10,
        "RU",
        "Request units to read an item of 100 KB",
        _COSMOS_COST,
        "without indexing, at session consistency or weaker",
    ),
    _doc(
        "cosmos.write_ru_1kb",
        5,
        "RU",
        "Request units to write an item of 1 KB",
        _COSMOS_COST,
        "without indexing, at session consistency or weaker",
    ),
    _doc(
        "cosmos.write_ru_100kb",
        50,
        "RU",
        "Request units to write an item of 100 KB",
        _COSMOS_COST,
        "without indexing, at session consistency or weaker",
    ),
    _doc(
        "cosmos.autoscale_least",
        0.1,
        "share",
        "What an autoscale container of Cosmos DB keeps of its maximum when it is idle",
        f"{_MS_DOCS}/healthcare-apis/azure-api-for-fhir/autoscale-azure-api-fhir.md",
        read=_SCALING,
    ),
    _doc(
        "functions.http_instances_per_s",
        1,
        "instances/s",
        "How fast Azure Functions adds instances for HTTP triggers",
        _AZ_FUNC,
    ),
    _doc(
        "appservice.prewarmed",
        1,
        "instances",
        "Instances App Service keeps ready, and charges for, while a web app has load",
        _AZ_AUTOMATIC,
        read=_SCALING,
    ),
    _doc(
        "appservice.keeps_s",
        600,
        "s",
        "Time until automatic scaling removes instances (five to ten minutes)",
        _AZ_AUTOMATIC,
        read=_SCALING,
    ),
    _assumed(
        "appservice.instances_per_s",
        1 / 60,
        "instances/s",
        "How fast automatic scaling of App Service adds instances",
        "the page says one every few seconds to a minute; the slowest is taken",
        _AZ_AUTOMATIC,
        _SCALING,
    ),
    _assumed(
        "appservice.cpu_target",
        0.7,
        "share",
        "CPU use at which automatic scaling of App Service adds instances",
        "the page says it adds some when requests slow down, and gives no figure",
        _AZ_AUTOMATIC,
        _SCALING,
    ),
    _doc(
        "functions.windows_instances",
        200,
        "instances",
        "Most instances of a function app on a Consumption plan with Windows",
        _AZ_FUNC_LIMITS,
        read=_SCALING,
    ),
    _doc(
        "functions.linux_instances",
        100,
        "instances",
        "Most instances of a function app on a Consumption plan with Linux",
        _AZ_FUNC_LIMITS,
        read=_SCALING,
    ),
    _doc(
        "functions.premium_windows",
        100,
        "instances",
        "Most instances of an Elastic Premium plan with Windows that sets no limit",
        _AZ_FUNC_LIMITS,
        read=_SCALING,
    ),
    _doc(
        "functions.premium_linux",
        20,
        "instances",
        "Most instances of an Elastic Premium plan with Linux that sets no limit",
        _AZ_FUNC_LIMITS,
        "20 to 100, by region",
        _SCALING,
    ),
    _doc(
        "functions.flex_instances",
        100,
        "instances",
        "Most instances of a Flex Consumption app that sets no limit",
        f"{_MS_DOCS}/azure-functions/event-driven-scaling.md",
        read=_SCALING,
    ),
    _doc(
        "functions.prewarmed",
        1,
        "instances",
        "Instances an Elastic Premium plan keeps ready, and charges for, while there is load",
        f"{_MS_DOCS}/azure-functions/functions-premium-plan.md",
        read=_SCALING,
    ),
    _assumed(
        "functions.cpu_target",
        0.7,
        "share",
        "CPU use at which Azure Functions runs more instances",
        "it goes by requests in progress, and a busy CPU makes these pile up; no figure is given",
        f"{_MS_DOCS}/azure-functions/event-driven-scaling.md",
        _SCALING,
    ),
    _assumed(
        "azuresql.doubling_s",
        1,
        "s",
        "Time a serverless Azure SQL database takes to double its vCores",
        "it may use up to its most vCores at any moment; not checked on Microsoft's page",
    ),
    _assumed(
        "azuresql.pause_s",
        3600,
        "s",
        "Time without work until a serverless database pauses, when the code sets none",
        "not checked on Microsoft's page; set auto_pause_delay_in_minutes",
    ),
    _assumed(
        "azuresql.min_vcores",
        0.5,
        "vCores",
        "Fewest vCores of a serverless database that sets none",
        "not checked on Microsoft's page; set min_capacity",
    ),
    _assumed(
        "eventhubs.inflate_at",
        90,
        "%",
        "Use of the throughput units at which auto-inflate adds some",
        "the page says it adds units before requests are refused, and not at what use",
        _EH_INFLATE,
        _SCALING,
    ),
    _assumed(
        "eventhubs.inflate_s",
        60,
        "s",
        "Time until throughput units that auto-inflate adds count",
        "not published",
        _EH_INFLATE,
        _SCALING,
    ),
    _doc(
        "appgateway.instance_bytes",
        62_500_000,
        "B/s",
        "Traffic one instance of Application Gateway v2 carries (500 Mbps)",
        _AGW_PRICE,
        read=_SCALING,
    ),
    _doc(
        "appgateway.unit_bytes",
        277_500,
        "B/s",
        "Traffic of one capacity unit of Application Gateway v2 (2.22 Mbps)",
        _AGW_PRICE,
        read=_SCALING,
    ),
    _doc(
        "appgateway.reserved_units",
        10,
        "capacity units",
        "Capacity units that each instance set as the minimum reserves and costs",
        _AGW_PRICE,
        read=_SCALING,
    ),
    _doc(
        "appgateway.max_instances",
        10,
        "instances",
        "Most instances of an Application Gateway v2 that sets none",
        _AGW_SCALE,
        read=_SCALING,
    ),
    _doc(
        "appgateway.scale_s",
        240,
        "s",
        "Time a new instance of Application Gateway takes (three to five minutes)",
        _AGW_SCALE,
        read=_SCALING,
    ),
    _doc(
        "appgateway.drain_s",
        300,
        "s",
        "Time an instance that leaves keeps its connections",
        _AGW_SCALE,
        read=_SCALING,
    ),
    _assumed(
        "appgateway.scale_at",
        80,
        "%",
        "Use of its instances at which Application Gateway adds some",
        "the page says it adds them ahead of the load and gives no figure",
        _AGW_SCALE,
        _SCALING,
    ),
    _doc(
        "apim.scale_s",
        900,
        "s",
        "Time a new unit of API Management takes (15 minutes or longer)",
        _APIM_SCALE,
        read=_SCALING,
    ),
    _assumed(
        "servicebus.scale_s",
        60,
        "s",
        "Time a new messaging unit of Service Bus takes",
        "not published",
        _SB_SCALE,
        _SCALING,
    ),
    _doc(
        "signalr.connections",
        1000,
        "connections",
        "Clients connected to a unit of SignalR or Web PubSub, Standard or Premium",
        _SIGNALR_LIMITS,
        read=_SCALING,
    ),
    _doc(
        "signalr.connections_free",
        20,
        "connections",
        "Clients connected to SignalR or Web PubSub of the Free tier",
        _SIGNALR_LIMITS,
        read=_SCALING,
    ),
    _doc(
        "signalr.scale_s",
        240,
        "s",
        "Time until autoscale of SignalR or Web PubSub takes effect (3 to 5 minutes)",
        f"{_MS_DOCS}/azure-signalr/signalr-howto-scale-autoscale.md",
        read=_SCALING,
    ),
    # Google Cloud
    _assumed(
        "mig.delay_s",
        30,
        "s",
        "Age of the figures it reads, of one minute each",
        "Google gives no time; half way between none and another minute",
        _MIG_CPU,
    ),
    _doc(
        "mig.initialization_s",
        60,
        "s",
        "Time a new instance is left out of the autoscaler's sums",
        _MIG_CPU,
    ),
    _doc(
        "mig.stabilization_s",
        600,
        "s",
        "It keeps enough instances for the peak of this window",
        _MIG_CPU,
    ),
    _doc(
        "mig.crowded_growth",
        50,
        "%",
        "Instances it adds at most, of those whose CPU it knows, when they are close to full",
        _MIG_CPU,
    ),
    _assumed(
        "mig.crowded_percent",
        95,
        "%",
        "CPU use that it takes to be close to full",
        "Google says close to 100% and gives no figure",
        _MIG_CPU,
    ),
    _assumed(
        "mig.max_utilization",
        0.8,
        "share",
        "CPU use a backend service calls full when it sets no max_utilization",
        "the default of the Terraform provider",
    ),
    _assumed(
        "mig.instance_ready_s",
        60,
        "s",
        "Time a new instance takes to serve requests",
        "the default initialization period is used; set ready_after for your image",
        _MIG_CPU,
    ),
    _doc(
        "appengine.standard_most",
        20,
        "instances",
        "Most instances of App Engine standard that sets none",
        f"{_GOOGLE_TF}/app_engine_standard_app_version.html.markdown",
        read=_SCALING,
    ),
    _assumed(
        "appengine.at_once",
        10,
        "requests",
        "Requests an App Engine standard instance takes at once when the code sets none",
        "the provider's page says that it depends on the runtime; set max_concurrent_requests",
        f"{_GOOGLE_TF}/app_engine_standard_app_version.html.markdown",
        _SCALING,
    ),
    _assumed(
        "appengine.aim",
        0.6,
        "share",
        "CPU and concurrency App Engine standard aims for when the code sets none",
        "that of Cloud Run; not checked on Google's page",
    ),
    _doc(
        "appengine.flex_least",
        2,
        "instances",
        "Fewest instances of App Engine flexible that sets none",
        f"{_GOOGLE_TF}/app_engine_flexible_app_version.html.markdown",
        read=_SCALING,
    ),
    _doc(
        "appengine.flex_most",
        20,
        "instances",
        "Most instances of App Engine flexible that sets none",
        f"{_GOOGLE_TF}/app_engine_flexible_app_version.html.markdown",
        read=_SCALING,
    ),
    _doc(
        "appengine.flex_cooldown_s",
        120,
        "s",
        "Time a new App Engine flexible instance is left out of the sums",
        f"{_GOOGLE_TF}/app_engine_flexible_app_version.html.markdown",
        read=_SCALING,
    ),
    _assumed(
        "gcf1.max_instances",
        3000,
        "instances",
        "Most instances of a 1st gen function that sets none",
        "not checked on Google's page; set max_instances",
    ),
    _assumed(
        "google.nodes_ready_s",
        60,
        "s",
        "Time a new node of Spanner, Bigtable, a read pool or a deployed index takes to serve",
        "not checked on Google's pages; set ready_after",
    ),
    _doc(
        "vertex.cpu_target",
        60,
        "percent",
        "CPU use at which Vertex AI adds replicas, unless the code has a target",
        _VERTEX,
        read=_SCALING,
    ),
    _assumed(
        "google.nodes_window_s",
        600,
        "s",
        "Spanner, Bigtable and Vertex AI keep enough nodes for the peak of this window",
        "that of managed instance groups; not checked on Google's pages",
    ),
    _assumed(
        "google.read_pool_cooldown_s",
        600,
        "s",
        "Wait after a change of a Cloud SQL read pool when the code sets none",
        "not checked on Google's page; set the two cooldowns",
    ),
    _assumed(
        "alloydb.memory_gib_per_vcpu",
        8,
        "GiB",
        "Memory of AlloyDB for each vCPU",
        "as its price list counts it",
        "https://cloud.google.com/alloydb/pricing",
    ),
    _doc("run.target", 0.6, "share", "CPU and concurrency Cloud Run aims for per instance", _RUN),
    _doc(
        "run.max_instances",
        100,
        "instances",
        "Default most instances per project and region",
        _RUN_QUOTA,
    ),
    _doc("run.idle_s", 900, "s", "How long an idle instance may be kept", _RUN),
    _assumed(
        "run.cold_start_ms",
        2000,
        "ms",
        "Time a new Cloud Run instance takes to start",
        "not published; it depends on the image; set cold_start",
    ),
    # The application
    _assumed(
        "cache.popularity",
        0.8,
        "exponent",
        "How unevenly the keys of a cache are asked for (Zipf's law)",
        "Breslau and others (1999) found 0.64 to 0.83 in the requests of six web proxies; set "
        "cold_cache.popularity for yours",
    ),
    _assumed(
        "app.wait_cv",
        0.5,
        "",
        "Spread of the waits a definition gives (standard deviation over mean)",
        "answers from a network service vary; 0 would make every percentile the average",
    ),
    _assumed(
        "app.service_cv",
        1.0,
        "",
        "Spread of CPU time and query time around their average",
        "exponential times are the usual starting point; measure yours and set variability",
    ),
    _assumed(
        "app.arrival_cv",
        1.0,
        "",
        "Spread of the gaps between requests",
        "many independent clients give random (Poisson) arrivals",
    ),
    _assumed(
        "client.timeout_s",
        60,
        "s",
        "How long a client waits when clients.timeout is unset",
        "the idle timeout of an application load balancer",
        _ALB,
    ),
    # How balancers hand out requests
    _balancer(
        "alb.round_robin",
        1,
        "node per zone",
        "Application load balancer: requests go round, by each of its nodes, one per zone at least",
        _ELB_WORKS,
    ),
    _balancer(
        "nlb.zone_only",
        1,
        "zone",
        "Network load balancer: a node hands connections only to its own zone, by a hash",
        _ELB_WORKS,
    ),
    _balancer(
        "clb.least_requests",
        1,
        "instance",
        "Classic load balancer: HTTP requests go to the instance with fewest, connections go round",
        _ELB_WORKS,
    ),
    _balancer("alb.drain_s", 300, "s", "Time a target that leaves keeps its requests", _ALB_TG),
    _balancer("alb.check_s", 30, "s", "Time between two health checks of a target", _ALB_CHECK),
    _balancer("alb.check_fails", 2, "checks", "Failed ones until a target is out", _ALB_CHECK),
    _balancer("alb.check_joins", 5, "checks", "Good ones until a target is back in", _ALB_CHECK),
    _balancer("alb.check_new", 1, "check", "Good ones a new target needs", _ALB_CHECK),
    _balancer("alb.check_timeout_s", 5, "s", "Time a check waits for its answer", _ALB_CHECK),
    _balancer("clb.check_joins", 10, "checks", "Good ones until an instance is back", _CLB_CHECK),
    _balancer("gcp.check_s", 5, "s", "Time between two health checks, and for each", _GCP_CHECK),
    _balancer(
        "gcp.check_count", 2, "checks", "Checks in a row until a backend is out, or in", _GCP_CHECK
    ),
    _balancer(
        "gcp.round_robin",
        1,
        "turn each",
        "Backend service: round robin unless another policy is set",
        _GCP_BACKEND,
    ),
    _assumed(
        "gcp.front_ends",
        8,
        "nodes",
        "Google front ends that hand out the requests of one backend service",
        "Google doesn't say how many serve one load balancer; with several, turns are less even",
    ),
    _balancer(
        "azure.lb_hash", 5, "fields", "Azure Load Balancer: a hash of the connection picks", _AZ_LB
    ),
    _balancer(
        "azure.lb_check_s", 15, "s", "Time between two probes, when code sets none", _AZ_LB_PROBE
    ),
    _assumed(
        "azure.lb_check_fails",
        2,
        "probes",
        "Failed ones until an instance is out",
        "the default of the azurerm provider",
        _AZ_LB_PROBE,
    ),
    _balancer(
        "azure.gateway_round_robin",
        1,
        "turn each",
        "Application Gateway: servers get their turn",
        _AZ_GW,
    ),
    _balancer(
        "azure.gateway_check_s", 30, "s", "Time between two probes, and for each", _AZ_GW_PROBE
    ),
    _balancer(
        "azure.gateway_check_fails", 3, "probes", "Failed ones until a server is out", _AZ_GW_PROBE
    ),
    _balancer(
        "azure.gateway_drain_s",
        30,
        "s",
        "Time a server that leaves keeps its connections",
        _AZ_GW_SET,
    ),
    _balancer(
        "kube_proxy.random",
        1,
        "pod",
        "A Service picks a pod at random for each connection",
        _K8S_VIP,
    ),
    _assumed(
        "kube_proxy.affinity_s",
        10800,
        "s",
        "Time a client stays with ClientIP affinity",
        "the default of the Service API",
        _K8S_VIP,
    ),
    _balancer("pod.probe_s", 10, "s", "Time between two readiness probes", _K8S_PROBES),
    _balancer("pod.grace_s", 30, "s", "Time a pod gets to end its requests", _K8S_END),
    _balancer(
        "ingress_nginx.round_robin",
        1,
        "turn each",
        "ingress-nginx: round robin unless set to ewma",
        _NGINX,
    ),
    _assumed(
        "ingress.replicas",
        2,
        "pods",
        "Pods of the ingress controller",
        "the stack's code doesn't show them; set balancers under balancing",
    ),
    _assumed(
        "mesh.two_choices",
        2,
        "pods",
        "A mesh's proxy looks at two pods and takes the better one",
        "Envoy's least request policy, Istio's default, picks the best of two; Linkerd's EWMA too",
    ),
    _assumed(
        "client.session_s",
        600,
        "s",
        "Time a client keeps coming, when it stays with one instance",
        "depends on the application; set sticky under balancing",
    ),
)

FACTS: Final[dict[str, Fact]] = {f.id: f for f in _ALL}
"""Every fact by id."""


def fact(id_: str) -> Fact:
    """Return the fact ``id_``.

    Raises:
        KeyError: When there is none.
    """
    return FACTS[id_]


def value_of(id_: str) -> float:
    """Return the value of the fact ``id_``."""
    return FACTS[id_].value


@dataclass(frozen=True, slots=True)
class BurstableSize:
    """CPU credits of one burstable machine size.

    One credit is one vCPU at 100% for one minute.

    Attributes:
        baseline: Share of its vCPUs a size sustains for ever.
        earned_per_hour: Credits it earns each hour.
        max_credits: Most earned credits it keeps.
        initial: Credits it starts with.
    """

    baseline: float
    earned_per_hour: float
    max_credits: float
    initial: float


def _t(baseline: float, earned: float, launch: float = 0) -> BurstableSize:
    return BurstableSize(baseline, earned, earned * 24, launch)


_T3: Final = {
    "nano": _t(0.05, 6),
    "micro": _t(0.10, 12),
    "small": _t(0.20, 24),
    "medium": _t(0.20, 24),
    "large": _t(0.30, 36),
    "xlarge": _t(0.40, 96),
    "2xlarge": _t(0.40, 192),
}

BURSTABLE_AWS: Final[dict[str, BurstableSize]] = {
    "t2.nano": _t(0.05, 3, 30),
    "t2.micro": _t(0.10, 6, 30),
    "t2.small": _t(0.20, 12, 30),
    "t2.medium": _t(0.20, 24, 60),
    "t2.large": _t(0.30, 36, 60),
    "t2.xlarge": _t(0.225, 54, 120),
    "t2.2xlarge": _t(0.17, 81.6, 240),
    **{f"{family}.{size}": v for family in ("t3", "t3a", "t4g") for size, v in _T3.items()},
    **{f"{f}.{s}": _T3[s] for f in ("t8i", "t9g") for s in ("nano", "micro", "small", "medium")},
}
"""CPU credits per T size: baseline, earned per hour, most kept, launch credits (T2 only).

Source: "Key concepts for burstable performance instances" and "Standard mode concepts" in the
Amazon EC2 User Guide, read 2026-12-26.
"""
UNLIMITED_AWS: Final = ("t3.", "t3a.", "t4g.", "t8i.", "t9g.")
"""Families that run in unlimited mode unless told otherwise. T2 has to be told to."""


def _b(percent: float, initial: float, banked: float, most: float) -> BurstableSize:
    return BurstableSize(percent / 100, banked, most, initial)


def _bv2(prefix: str) -> dict[str, BurstableSize]:
    out: dict[str, BurstableSize] = {}
    for vcpus in (2, 4, 8, 16, 32):
        start, unit = vcpus * 30, vcpus * 0.6
        if vcpus == 2:
            out[f"Standard_B2t{prefix}_v2"] = _b(20, start, 24, 576)
        out[f"Standard_B{vcpus}l{prefix}_v2"] = _b(30, start, unit * 30, unit * 720)
        out[f"Standard_B{vcpus}{prefix}_v2"] = _b(40, start, unit * 40, unit * 960)
    return out


BURSTABLE_AZURE: Final[dict[str, BurstableSize]] = {
    "Standard_B1ls": _b(5, 30, 3, 72),
    "Standard_B1s": _b(10, 30, 6, 144),
    "Standard_B1ms": _b(20, 30, 12, 288),
    "Standard_B2s": _b(20, 60, 24, 576),
    "Standard_B2ms": _b(30, 60, 36, 864),
    "Standard_B4ms": _b(22.5, 120, 54, 1296),
    "Standard_B8ms": _b(17, 240, 81, 1994),
    "Standard_B12ms": _b(17, 360, 121, 2908),
    "Standard_B16ms": _b(17, 480, 162, 3888),
    "Standard_B20ms": _b(17, 600, 202, 4867),
    **_bv2("s"),
    "Standard_B2ats_v2": _b(20, 60, 24, 576),
    **{k.replace("ls_v2", "als_v2"): v for k, v in _bv2("s").items() if k.endswith("ls_v2")},
    **{f"Standard_B{n}as_v2": _b(40, n * 30, n * 24, n * 576) for n in (2, 4, 8, 16, 32)},
}
"""CPU credits per Azure B size, from the CPU Burst tables of the Bv1, Bsv2 and Basv2 pages.

Sources: learn.microsoft.com/azure/virtual-machines/sizes/general-purpose/ ``bv1-series``,
``bsv2-series`` and ``basv2-series``, read 2026-12-25.
"""

NETWORK_BASELINE_GBPS: Final[dict[str, float]] = {
    "m5.large": 0.75,
    "m5.xlarge": 1.25,
    "m5.2xlarge": 2.5,
    "m5.4xlarge": 5.0,
    "m6g.large": 0.75,
    "m6g.xlarge": 1.25,
    "m6g.2xlarge": 2.5,
    "m6g.4xlarge": 5.0,
    "m6i.large": 0.781,
    "m6i.xlarge": 1.562,
    "m6i.2xlarge": 3.125,
    "m6i.4xlarge": 6.25,
    "m7a.medium": 0.39,
    "m7a.large": 0.781,
    "m7a.xlarge": 1.562,
}
"""Baseline bandwidth of sizes whose published figure is a burst ("up to").

Source: "Specifications for Amazon EC2 general purpose instances", network table, read
2026-12-25. A size that is not here keeps its published figure, and the result says that the
figure may be a burst.
"""


@dataclass(frozen=True, slots=True)
class DiskPath:
    """What an instance can move to its volumes: baseline and maximum, bytes/s and IOPS."""

    baseline_bps: float
    maximum_bps: float
    baseline_iops: float
    maximum_iops: float


def _ebs(mbps: float, max_mbps: float, iops: float, max_iops: float) -> DiskPath:
    return DiskPath(mbps * 125_000, max_mbps * 125_000, iops, max_iops)


def _ebs_family(
    names: tuple[str, ...], rows: dict[str, tuple[float, float, float, float]]
) -> dict[str, DiskPath]:
    return {f"{n}.{size}": _ebs(*row) for n in names for size, row in rows.items()}


EBS_BASELINE: Final[dict[str, DiskPath]] = {
    **_ebs_family(
        ("t3", "t4g"),
        {
            "nano": (43, 2085, 250, 11800),
            "micro": (87, 2085, 500, 11800),
            "small": (174, 2085, 1000, 11800),
            "medium": (347, 2085, 2000, 11800),
            "large": (695, 2780, 4000, 15700),
            "xlarge": (695, 2780, 4000, 15700),
            "2xlarge": (695, 2780, 4000, 15700),
        },
    ),
    **_ebs_family(
        ("m5",),
        {
            "large": (650, 4750, 3600, 18750),
            "xlarge": (1150, 4750, 6000, 18750),
            "2xlarge": (2300, 4750, 12000, 18750),
            "4xlarge": (4750, 4750, 18750, 18750),
        },
    ),
    **_ebs_family(
        ("m6g", "c6g"),
        {
            "medium": (315, 4750, 2500, 20000),
            "large": (630, 4750, 3600, 20000),
            "xlarge": (1188, 4750, 6000, 20000),
            "2xlarge": (2375, 4750, 12000, 20000),
            "4xlarge": (4750, 4750, 20000, 20000),
        },
    ),
    **_ebs_family(
        ("m6i", "c6i"),
        {
            "large": (650, 10000, 3600, 40000),
            "xlarge": (1250, 10000, 6000, 40000),
            "2xlarge": (2500, 10000, 12000, 40000),
            "4xlarge": (5000, 10000, 20000, 40000),
        },
    ),
    **_ebs_family(
        ("m7g", "c7g"),
        {
            "medium": (315, 10000, 2500, 40000),
            "large": (630, 10000, 3600, 40000),
            "xlarge": (1250, 10000, 6000, 40000),
            "2xlarge": (2500, 10000, 12000, 40000),
            "4xlarge": (5000, 10000, 20000, 40000),
        },
    ),
    **_ebs_family(
        ("c5",),
        {
            "large": (650, 4750, 4000, 20000),
            "xlarge": (1150, 4750, 6000, 20000),
            "2xlarge": (2300, 4750, 10000, 20000),
            "4xlarge": (4750, 4750, 20000, 20000),
        },
    ),
}
"""Disk bandwidth and IOPS an instance size sustains, and its 30-minute maximum.

Source: "Amazon EBS-optimized instance types" in the Amazon EC2 User Guide, read 2026-12-25.
"""


def facts_table() -> str:
    """Return every fact as a Markdown table, for the load model reference."""
    lines = ["| Fact | What it is | Value | Basis |", "|---|---|---|---|"]
    for found in sorted(FACTS.values(), key=lambda f: f.id):
        basis: str = found.basis
        if found.url is not None:
            basis = f"[{found.basis}]({found.url}), read {found.read}"
        if found.note:
            basis += f". {found.note}"
        lines.append(f"| `{found.id}` | {found.what} | {found.value:g} {found.unit} | {basis} |")
    return "\n".join(lines) + "\n"
