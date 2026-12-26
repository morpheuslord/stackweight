"""What scales by itself, written in every format that has it.

``CASES`` has a stack for each followed entry of the lists of what scales: in Terraform and in each
other format whose resources have that service. :data:`NOT_THERE` says where a format has no such
thing, or none with this scaling. Templates of Azure are written once and printed as ARM and Bicep.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Final

__all__ = ["CASES", "NOT_THERE", "Case", "arm", "bicep"]

type Json = Mapping[str, Any]


@dataclass(frozen=True, slots=True)
class Case:
    """One service that scales, in several formats.

    Attributes:
        follows: The entries of the list it stands for.
        type: The resource whose scaling is compared.
        terraform: The stack in Terraform.
        cloudformation: The resources of a template of AWS, by their logical id.
        azure: The resources of a template of Azure, by their symbolic name.
        ansible: The tasks of a playbook.
        template_type: What a template's resource is read as, where that is another type.
    """

    follows: tuple[str, ...]
    type: str
    terraform: str
    cloudformation: Json = field(default_factory=dict)
    azure: Json = field(default_factory=dict)
    ansible: Sequence[Json] = ()
    template_type: str = ""


# Terraform ----------------------------------------------------------------------------------------


def tf(kind: str, label: str = "it", /, **settings: Any) -> str:
    """Return a resource; a dictionary is a block, a list of them several, ``=x`` an expression."""
    return f'resource "{kind}" "{label}" {{\n{_body(settings)}}}\n'


def _body(settings: Json) -> str:
    out = []
    for key, value in settings.items():
        if isinstance(value, dict):
            out.append(f"{key} {{\n{_body(value)}}}\n")
        elif isinstance(value, list) and value and isinstance(value[0], dict):
            out += [f"{key} {{\n{_body(v)}}}\n" for v in value]
        elif isinstance(value, str) and value.startswith("="):
            out.append(f"{key} = {value[1:]}\n")
        else:
            out.append(f"{key} = {json.dumps(value)}\n")
    return "".join(out)


# AWS ----------------------------------------------------------------------------------------------


def _scaled(
    resource_id: str, dimension: str, low: int, high: int, metric: str, target: float
) -> str:
    """Return a scalable target with a target tracking policy."""
    space = dimension.split(":")[0]
    same = {k: f"=aws_appautoscaling_target.{_id(dimension)}.{k}"
            for k in ("resource_id", "scalable_dimension", "service_namespace")}  # fmt: skip
    tracking = {"target_value": target,
                "predefined_metric_specification": {"predefined_metric_type": metric}}  # fmt: skip
    return tf(
        "aws_appautoscaling_target", _id(dimension), min_capacity=low, max_capacity=high,
        resource_id=resource_id, scalable_dimension=dimension, service_namespace=space,
    ) + tf(
        "aws_appautoscaling_policy", _id(dimension), name="it", policy_type="TargetTrackingScaling",
        **same, target_tracking_scaling_policy_configuration=tracking,
    )  # fmt: skip


def _id(dimension: str) -> str:
    return dimension.rsplit(":", 1)[-1]


def _scaled_cf(
    resource_id: object, dimension: str, low: int, high: int, metric: str, target: float
) -> dict[str, Any]:
    name = _id(dimension)
    tracking = {"TargetValue": target,
                "PredefinedMetricSpecification": {"PredefinedMetricType": metric}}  # fmt: skip
    return {
        f"{name}Target": cf(
            "ApplicationAutoScaling::ScalableTarget", MinCapacity=low, MaxCapacity=high,
            ResourceId=resource_id, ScalableDimension=dimension,
            ServiceNamespace=dimension.split(":")[0],
        ),
        f"{name}Policy": cf(
            "ApplicationAutoScaling::ScalingPolicy", PolicyName="it",
            PolicyType="TargetTrackingScaling", ScalingTargetId=ref(f"{name}Target"),
            TargetTrackingScalingPolicyConfiguration=tracking,
        ),
    }  # fmt: skip


def cf(kind: str, /, **properties: Any) -> dict[str, Any]:
    return {"Type": f"AWS::{kind}", "Properties": properties}


def ref(name: str) -> dict[str, str]:
    return {"Ref": name}


def sub(text: str) -> dict[str, str]:
    return {"Fn::Sub": text}


_CLASS: Final = "db.r6g.large"


def _cluster(kind: str, engine: str, size: str = _CLASS, **settings: Any) -> str:
    """Return a cluster with a writer and a reader."""
    member = {"cluster_identifier": f"={kind}.main.id", "instance_class": size, "engine": engine}
    return (
        tf(kind, "main", cluster_identifier="main", engine=engine, **settings)
        + tf(f"{kind}_instance", "writer", **member)
        + tf(f"{kind}_instance", "reader", **member)
    )


def _cluster_cf(space: str, engine: str, size: str = _CLASS, **settings: Any) -> dict[str, Any]:
    named = {} if space in ("DocDB", "Neptune") else {"Engine": engine}
    member = {"DBClusterIdentifier": ref("Main"), "DBInstanceClass": size, **named}
    return {
        "Main": cf(f"{space}::DBCluster", DBClusterIdentifier="main", **named, **settings),
        "Writer": cf(f"{space}::DBInstance", **member),
        "Reader": cf(f"{space}::DBInstance", **member),
    }


_SERVERLESS: Final = {"min_capacity": 1, "max_capacity": 32}
_SERVERLESS_CF: Final = {"MinCapacity": 1, "MaxCapacity": 32}
_CLUSTER_ID: Final = sub("cluster:${Main}")
_FUNCTION: Final = tf(
    "aws_lambda_function", function_name="it", handler="app.main", runtime="python3.13",
    role="arn:aws:iam::123456789012:role/it", filename="it.zip", memory_size=1024,
    publish=True, reserved_concurrent_executions=400,
)  # fmt: skip
_FUNCTION_CF: Final = {
    "It": cf("Lambda::Function", FunctionName="it", Handler="app.main", Runtime="python3.13",
             Role="arn:aws:iam::123456789012:role/it", Code={"S3Bucket": "b", "S3Key": "k"},
             MemorySize=1024, ReservedConcurrentExecutions=400),
}  # fmt: skip
_TEMPLATE: Final = tf("aws_launch_template", "it", name="it", instance_type="m6i.large")
_TEMPLATE_CF: Final = {
    "Template": cf(
        "EC2::LaunchTemplate",
        LaunchTemplateName="it",
        LaunchTemplateData={"InstanceType": "m6i.large"},
    )
}
_GROUP: Final = _TEMPLATE + tf(
    "aws_autoscaling_group", name="it", min_size=2, max_size=10, desired_capacity=2,
    launch_template={"id": "=aws_launch_template.it.id"},
)  # fmt: skip
_GROUP_CF: Final = {
    **_TEMPLATE_CF,
    "It": cf(
        "AutoScaling::AutoScalingGroup", AutoScalingGroupName="it", MinSize="2", MaxSize="10",
        DesiredCapacity="2", LaunchTemplate={"LaunchTemplateId": ref("Template"), "Version": "1"},
    ),
}  # fmt: skip
_TASK: Final = tf("aws_ecs_task_definition", family="it", cpu=1024, memory=2048,
                  container_definitions="[]")  # fmt: skip
_TASK_CF: Final = {
    "Task": cf("ECS::TaskDefinition", Family="it", Cpu="1024", Memory="2048",
               ContainerDefinitions=[{"Name": "it", "Image": "it:1"}]),
}  # fmt: skip
_SERVICE_SCALES: Final = ("ecs:service:DesiredCount", 2, 20, "ECSServiceAverageCPUUtilization", 55)
_TABLE_SCALES: Final = ("dynamodb:table:ReadCapacityUnits", 5, 500,
                        "DynamoDBReadCapacityUtilization", 70)  # fmt: skip
_KEYSPACE_SCALES: Final = ("cassandra:table:ReadCapacityUnits", 5, 500,
                           "CassandraReadCapacityUtilization", 70)  # fmt: skip


def _scaled_task(
    resource_id: str, dimension: str, least: int, most: int, metric: str, target: float
) -> Json:
    """Return the task that makes a scalable target with target tracking."""
    return {
        "community.aws.application_autoscaling_policy": {
            "policy_name": "it", "resource_id": resource_id, "region": "us-east-1",
            "service_namespace": dimension.split(":")[0], "scalable_dimension": dimension,
            "policy_type": "TargetTrackingScaling",
            "minimum_tasks": least, "maximum_tasks": most,
            "target_tracking_scaling_policy_configuration": {
                "TargetValue": target,
                "PredefinedMetricSpecification": {"PredefinedMetricType": metric}},
        }
    }  # fmt: skip


_TASK_TASK: Final = (
    {"community.aws.ecs_taskdefinition": {
        "family": "it", "cpu": 1024, "memory": 2048, "launch_type": "FARGATE",
        "network_mode": "awsvpc", "containers": [{"name": "it", "image": "it:1"}],
        "region": "us-east-1"}},
)  # fmt: skip
_BEANSTALK: Final = (
    ("aws:ec2:instances", "InstanceTypes", "m6i.large"),
    ("aws:autoscaling:asg", "MinSize", "2"),
    ("aws:autoscaling:asg", "MaxSize", "6"),
    ("aws:autoscaling:trigger", "MeasureName", "CPUUtilization"),
    ("aws:autoscaling:trigger", "Unit", "Percent"),
    ("aws:autoscaling:trigger", "UpperThreshold", "70"),
    ("aws:autoscaling:trigger", "LowerThreshold", "30"),
)
_ASG_TASK: Final = {
    "amazon.aws.autoscaling_group": {
        "name": "it", "min_size": 2, "max_size": 10, "desired_capacity": 2, "region": "us-east-1",
        "launch_template": {"launch_template_name": "it"},
    }
}  # fmt: skip

AWS: Final = {
    "aurora-readers": Case(
        ("aws_rds_cluster_instance: readers",),
        "aws_rds_cluster_instance",
        _cluster("aws_rds_cluster", "aurora-postgresql")
        + _scaled("cluster:main", "rds:cluster:ReadReplicaCount", 1, 5,
                  "RDSReaderAverageCPUUtilization", 60),
        {**_cluster_cf("RDS", "aurora-postgresql"),
         **_scaled_cf(_CLUSTER_ID, "rds:cluster:ReadReplicaCount", 1, 5,
                      "RDSReaderAverageCPUUtilization", 60)},
    ),
    "neptune-readers": Case(
        ("aws_neptune_cluster_instance: readers",),
        "aws_neptune_cluster_instance",
        _cluster("aws_neptune_cluster", "neptune")
        + _scaled("cluster:main", "neptune:cluster:ReadReplicaCount", 1, 8,
                  "NeptuneReaderAverageCPUUtilization", 60),
        {**_cluster_cf("Neptune", "neptune"),
         **_scaled_cf(_CLUSTER_ID, "neptune:cluster:ReadReplicaCount", 1, 8,
                      "NeptuneReaderAverageCPUUtilization", 60)},
    ),
    "aurora-serverless": Case(
        ("aws_rds_cluster_instance: serverless capacity",),
        "aws_rds_cluster_instance",
        _cluster("aws_rds_cluster", "aurora-postgresql", "db.serverless",
                 serverlessv2_scaling_configuration=_SERVERLESS),
        _cluster_cf("RDS", "aurora-postgresql", "db.serverless",
                    ServerlessV2ScalingConfiguration=_SERVERLESS_CF),
    ),
    "docdb-serverless": Case(
        ("aws_docdb_cluster_instance: serverless capacity",),
        "aws_docdb_cluster_instance",
        _cluster("aws_docdb_cluster", "docdb", "db.serverless",
                 serverless_v2_scaling_configuration=_SERVERLESS),
        _cluster_cf("DocDB", "docdb", "db.serverless",
                    ServerlessV2ScalingConfiguration=_SERVERLESS_CF),
    ),
    "neptune-serverless": Case(
        ("aws_neptune_cluster_instance: serverless capacity",),
        "aws_neptune_cluster_instance",
        _cluster("aws_neptune_cluster", "neptune", "db.serverless",
                 serverless_v2_scaling_configuration=_SERVERLESS),
        _cluster_cf("Neptune", "neptune", "db.serverless",
                    ServerlessScalingConfiguration=_SERVERLESS_CF),
    ),
    "lambda-ready": Case(
        ("aws_lambda_function: provisioned concurrency",),
        "aws_lambda_function",
        _FUNCTION
        + tf("aws_lambda_alias", name="live", function_name="=aws_lambda_function.it.function_name",
             function_version="=aws_lambda_function.it.version")
        + tf("aws_lambda_provisioned_concurrency_config", provisioned_concurrent_executions=10,
             function_name="=aws_lambda_alias.it.function_name",
             qualifier="=aws_lambda_alias.it.name")
        + _scaled("function:it:live", "lambda:function:ProvisionedConcurrency", 10, 200,
                  "LambdaProvisionedConcurrencyUtilization", 0.7),
        {**_FUNCTION_CF,
         "Version": cf("Lambda::Version", FunctionName=ref("It")),
         "Live": cf("Lambda::Alias", Name="live", FunctionName=ref("It"),
                    FunctionVersion={"Fn::GetAtt": ["Version", "Version"]},
                    ProvisionedConcurrencyConfig={"ProvisionedConcurrentExecutions": 10}),
         **_scaled_cf(sub("function:${It}:live"), "lambda:function:ProvisionedConcurrency", 10, 200,
                      "LambdaProvisionedConcurrencyUtilization", 0.7)},
    ),
    "lambda-queue": Case(
        ("aws_lambda_function: runs that read a queue",
         "aws_lambda_function: environments on demand"),
        "aws_lambda_function",
        _FUNCTION
        + tf("aws_sqs_queue", name="jobs")
        + tf("aws_lambda_event_source_mapping", event_source_arn="=aws_sqs_queue.it.arn",
             function_name="=aws_lambda_function.it.arn", batch_size=5,
             scaling_config={"maximum_concurrency": 40}),
        {**_FUNCTION_CF,
         "Jobs": cf("SQS::Queue", QueueName="jobs"),
         "Reads": cf("Lambda::EventSourceMapping", BatchSize=5, FunctionName=ref("It"),
                     EventSourceArn={"Fn::GetAtt": ["Jobs", "Arn"]},
                     ScalingConfig={"MaximumConcurrency": 40})},
    ),
    "lambda-queue-plain": Case(
        ("aws_lambda_function: runs that read a queue",
         "aws_lambda_function: environments on demand"),
        "aws_lambda_function",
        tf("aws_lambda_function", function_name="it", handler="app.main", runtime="python3.13",
           role="arn:aws:iam::123456789012:role/it", filename="it.zip", memory_size=1024)
        + tf("aws_sqs_queue", name="jobs")
        + tf("aws_lambda_event_source_mapping", event_source_arn="=aws_sqs_queue.it.arn",
             function_name="=aws_lambda_function.it.arn", batch_size=5),
        ansible=(
            {"amazon.aws.lambda": {
                "name": "it", "handler": "app.main", "runtime": "python3.13", "memory_size": 1024,
                "role": "arn:aws:iam::123456789012:role/it", "zip_file": "it.zip",
                "region": "us-east-1"}},
            {"community.aws.sqs_queue": {"name": "jobs", "region": "us-east-1"},
             "register": "jobs"},
            {"amazon.aws.lambda_event": {
                "function_name": "it", "event_source": "sqs", "region": "us-east-1",
                "source_params": {"source_arn": "{{ jobs.queue_arn }}", "batch_size": 5}}},
        ),
    ),
    "lambda-pollers": Case(
        ("aws_lambda_function: runs that read a queue",),
        "aws_lambda_function",
        _FUNCTION
        + tf("aws_sqs_queue", name="jobs")
        + tf("aws_lambda_event_source_mapping", event_source_arn="=aws_sqs_queue.it.arn",
             function_name="=aws_lambda_function.it.arn",
             provisioned_poller_config={"minimum_pollers": 5, "maximum_pollers": 30}),
        {**_FUNCTION_CF,
         "Jobs": cf("SQS::Queue", QueueName="jobs"),
         "Reads": cf("Lambda::EventSourceMapping", FunctionName=ref("It"),
                     EventSourceArn={"Fn::GetAtt": ["Jobs", "Arn"]},
                     ProvisionedPollerConfig={"MinimumPollers": 5, "MaximumPollers": 30})},
    ),
    "cache-shards": Case(
        ("aws_elasticache_replication_group: shards",),
        "aws_elasticache_replication_group",
        tf("aws_elasticache_replication_group", replication_group_id="it", description="it",
           node_type="cache.r7g.large", num_node_groups=10, replicas_per_node_group=1,
           automatic_failover_enabled=True)
        + _scaled("replication-group/it", "elasticache:replication-group:NodeGroups", 5, 40,
                  "ElastiCachePrimaryEngineCPUUtilization", 60),
        {"It": cf("ElastiCache::ReplicationGroup", ReplicationGroupId="it",
                  ReplicationGroupDescription="it", CacheNodeType="cache.r7g.large",
                  NumNodeGroups=10, ReplicasPerNodeGroup=1, AutomaticFailoverEnabled=True),
         **_scaled_cf(sub("replication-group/${It}"), "elasticache:replication-group:NodeGroups",
                      5, 40, "ElastiCachePrimaryEngineCPUUtilization", 60)},
    ),
    "sagemaker": Case(
        ("aws_sagemaker_endpoint: instances of a variant",),
        "aws_sagemaker_endpoint",
        tf("aws_sagemaker_endpoint_configuration", name="it", production_variants={
            "variant_name": "main", "model_name": "it", "instance_type": "ml.m5.xlarge",
            "initial_instance_count": 2})
        + tf("aws_sagemaker_endpoint", name="it",
             endpoint_config_name="=aws_sagemaker_endpoint_configuration.it.name")
        + _scaled("endpoint/it/variant/main", "sagemaker:variant:DesiredInstanceCount", 2, 9,
                  "SageMakerVariantInvocationsPerInstance", 6000),
        {"Config": cf("SageMaker::EndpointConfig", EndpointConfigName="it", ProductionVariants=[
            {"VariantName": "main", "ModelName": "it", "InstanceType": "ml.m5.xlarge",
             "InitialInstanceCount": 2}]),
         "It": cf("SageMaker::Endpoint", EndpointName="it",
                  EndpointConfigName={"Fn::GetAtt": ["Config", "EndpointConfigName"]}),
         **_scaled_cf(sub("endpoint/${It.EndpointName}/variant/main"),
                      "sagemaker:variant:DesiredInstanceCount", 2, 9,
                      "SageMakerVariantInvocationsPerInstance", 6000)},
    ),
    "spot-fleet": Case(
        ("aws_spot_fleet_request: instances",),
        "aws_spot_fleet_request",
        tf("aws_spot_fleet_request", iam_fleet_role="arn:aws:iam::123456789012:role/it",
           target_capacity=2,
           launch_specification={"ami": "ami-0123456789abcdef0", "instance_type": "m6i.large"})
        + _scaled("spot-fleet-request/${aws_spot_fleet_request.it.id}",
                  "ec2:spot-fleet-request:TargetCapacity", 2, 10,
                  "EC2SpotFleetRequestAverageCPUUtilization", 55),
        {"It": cf("EC2::SpotFleet", SpotFleetRequestConfigData={
            "IamFleetRole": "arn:aws:iam::123456789012:role/it", "TargetCapacity": 2,
            "LaunchSpecifications": [
                {"ImageId": "ami-0123456789abcdef0", "InstanceType": "m6i.large"}]}),
         **_scaled_cf(sub("spot-fleet-request/${It}"), "ec2:spot-fleet-request:TargetCapacity",
                      2, 10, "EC2SpotFleetRequestAverageCPUUtilization", 55)},
    ),
    "beanstalk": Case(
        ("aws_elastic_beanstalk_environment: instances",),
        "aws_elastic_beanstalk_environment",
        tf("aws_elastic_beanstalk_environment", name="it", application="it",
           setting=[{"namespace": a, "name": b, "value": c} for a, b, c in _BEANSTALK]),
        {"It": cf("ElasticBeanstalk::Environment", EnvironmentName="it", ApplicationName="it",
                  OptionSettings=[{"Namespace": a, "OptionName": b, "Value": c}
                                  for a, b, c in _BEANSTALK])},
    ),
    "msk-storage": Case(
        ("aws_msk_cluster: broker storage",),
        "aws_msk_cluster",
        tf("aws_msk_cluster", cluster_name="it", kafka_version="3.8.x", number_of_broker_nodes=3,
           broker_node_group_info={
               "instance_type": "kafka.m7g.large", "client_subnets": ["a", "b", "c"],
               "security_groups": ["sg"],
               "storage_info": {"ebs_storage_info": {"volume_size": 1000}}})
        + _scaled("=aws_msk_cluster.it.arn", "kafka:broker-storage:VolumeSize", 1, 4000,
                  "KafkaBrokerStorageUtilization", 60),
        {"It": cf("MSK::Cluster", ClusterName="it", KafkaVersion="3.8.x", NumberOfBrokerNodes=3,
                  BrokerNodeGroupInfo={
                      "InstanceType": "kafka.m7g.large", "ClientSubnets": ["a", "b", "c"],
                      "SecurityGroups": ["sg"],
                      "StorageInfo": {"EBSStorageInfo": {"VolumeSize": 1000}}}),
         **_scaled_cf(ref("It"), "kafka:broker-storage:VolumeSize", 1, 4000,
                      "KafkaBrokerStorageUtilization", 60)},
    ),
    "auto-scaling-group": Case(
        ("aws_autoscaling_group: instances",),
        "aws_autoscaling_group",
        _GROUP
        + tf("aws_autoscaling_policy", name="it", policy_type="TargetTrackingScaling",
             autoscaling_group_name="=aws_autoscaling_group.it.name",
             target_tracking_configuration={
                 "target_value": 55, "predefined_metric_specification": {
                     "predefined_metric_type": "ASGAverageCPUUtilization"}}),
        {**_GROUP_CF,
         "Policy": cf("AutoScaling::ScalingPolicy", PolicyType="TargetTrackingScaling",
                      AutoScalingGroupName=ref("It"), TargetTrackingConfiguration={
                          "TargetValue": 55, "PredefinedMetricSpecification": {
                              "PredefinedMetricType": "ASGAverageCPUUtilization"}})},
        ansible=(
            {"amazon.aws.ec2_launch_template": {
                "template_name": "it", "instance_type": "m6i.large", "region": "us-east-1"}},
            _ASG_TASK,
            {"community.aws.autoscaling_policy": {
                "name": "it", "asg_name": "it", "policy_type": "TargetTrackingScaling",
                "region": "us-east-1", "target_tracking_config": {
                    "target_value": 55.0, "predefined_metric_spec": {
                        "predefined_metric_type": "ASGAverageCPUUtilization"}}}},
        ),
    ),
    "ecs-service": Case(
        ("aws_ecs_service: tasks",),
        "aws_ecs_service",
        tf("aws_ecs_cluster", name="main")
        + _TASK
        + tf("aws_ecs_service", name="it", cluster="=aws_ecs_cluster.it.id", desired_count=2,
             launch_type="FARGATE", task_definition="=aws_ecs_task_definition.it.arn")
        + _scaled("service/main/it", *_SERVICE_SCALES),
        {"Main": cf("ECS::Cluster", ClusterName="main"),
         **_TASK_CF,
         "It": cf("ECS::Service", ServiceName="it", Cluster=ref("Main"), DesiredCount=2,
                  LaunchType="FARGATE", TaskDefinition=ref("Task")),
         **_scaled_cf(sub("service/${Main}/${It.Name}"), *_SERVICE_SCALES)},
        ansible=(
            {"community.aws.ecs_cluster": {"name": "main", "region": "us-east-1"}},
            *_TASK_TASK,
            {"community.aws.ecs_service": {
                "name": "it", "cluster": "main", "desired_count": 2, "launch_type": "FARGATE",
                "task_definition": "it", "region": "us-east-1"}},
            _scaled_task("service/main/it", *_SERVICE_SCALES),
        ),
    ),
    "ecs-machines": Case(
        ("aws_ecs_capacity_provider: machines under tasks",),
        "aws_ecs_service",
        _GROUP
        + _TASK
        + tf("aws_ecs_cluster", name="main")
        + tf("aws_ecs_capacity_provider", name="it", auto_scaling_group_provider={
            "auto_scaling_group_arn": "=aws_autoscaling_group.it.arn",
            "managed_scaling": {"status": "ENABLED", "target_capacity": 90,
                                "maximum_scaling_step_size": 4}})
        + tf("aws_ecs_cluster_capacity_providers", cluster_name="=aws_ecs_cluster.it.name",
             capacity_providers=["=aws_ecs_capacity_provider.it.name"],
             default_capacity_provider_strategy={
                 "capacity_provider": "=aws_ecs_capacity_provider.it.name", "weight": 1})
        + tf("aws_ecs_service", name="it", cluster="=aws_ecs_cluster.it.id", desired_count=2,
             task_definition="=aws_ecs_task_definition.it.arn"),
        {**_GROUP_CF,
         **_TASK_CF,
         "Main": cf("ECS::Cluster", ClusterName="main"),
         "Provider": cf("ECS::CapacityProvider", Name="it", AutoScalingGroupProvider={
             "AutoScalingGroupArn": ref("It"),
             "ManagedScaling": {"Status": "ENABLED", "TargetCapacity": 90,
                                "MaximumScalingStepSize": 4}}),
         "Providers": cf("ECS::ClusterCapacityProviderAssociations", Cluster=ref("Main"),
                         CapacityProviders=[ref("Provider")], DefaultCapacityProviderStrategy=[
                             {"CapacityProvider": ref("Provider"), "Weight": 1}]),
         "Web": cf("ECS::Service", ServiceName="it", Cluster=ref("Main"), DesiredCount=2,
                   TaskDefinition=ref("Task"))},
    ),
    "eks-nodes": Case(
        ("aws_eks_node_group: nodes",),
        "aws_eks_node_group",
        tf("aws_eks_cluster", name="main", role_arn="arn:aws:iam::123456789012:role/it",
           vpc_config={"subnet_ids": ["a", "b"]})
        + tf("aws_eks_node_group", cluster_name="=aws_eks_cluster.it.name", node_group_name="it",
             node_role_arn="arn:aws:iam::123456789012:role/it", subnet_ids=["a", "b"],
             instance_types=["m6i.large"],
             scaling_config={"desired_size": 2, "min_size": 1, "max_size": 9}),
        {"Main": cf("EKS::Cluster", Name="main", RoleArn="arn:aws:iam::123456789012:role/it",
                    ResourcesVpcConfig={"SubnetIds": ["a", "b"]}),
         "It": cf("EKS::Nodegroup", ClusterName=ref("Main"), NodegroupName="it",
                  NodeRole="arn:aws:iam::123456789012:role/it", Subnets=["a", "b"],
                  InstanceTypes=["m6i.large"],
                  ScalingConfig={"DesiredSize": 2, "MinSize": 1, "MaxSize": 9})},
        ansible=(
            {"community.aws.eks_cluster": {
                "name": "main", "role_arn": "arn:aws:iam::123456789012:role/it",
                "subnets": ["a", "b"], "security_groups": [], "region": "us-east-1"}},
            {"community.aws.eks_nodegroup": {
                "name": "it", "cluster_name": "main", "region": "us-east-1",
                "node_role": "arn:aws:iam::123456789012:role/it", "subnets": ["a", "b"],
                "instance_types": ["m6i.large"],
                "scaling_config": {"min_size": 1, "max_size": 9, "desired_size": 2}}},
        ),
    ),
    "rds-storage": Case(
        ("aws_db_instance: storage",),
        "aws_db_instance",
        tf("aws_db_instance", identifier="it", engine="postgres", instance_class="db.m6i.large",
           allocated_storage=100, max_allocated_storage=1000, storage_type="gp3"),
        {"It": cf("RDS::DBInstance", DBInstanceIdentifier="it", Engine="postgres",
                  DBInstanceClass="db.m6i.large", AllocatedStorage="100", MaxAllocatedStorage=1000,
                  StorageType="gp3")},
        ansible=(
            {"amazon.aws.rds_instance": {
                "db_instance_identifier": "it", "engine": "postgres", "region": "us-east-1",
                "db_instance_class": "db.m6i.large", "allocated_storage": 100,
                "max_allocated_storage": 1000, "storage_type": "gp3"}},
        ),
    ),
    "dynamodb": Case(
        ("aws_dynamodb_table: provisioned throughput",),
        "aws_dynamodb_table",
        tf("aws_dynamodb_table", name="it", billing_mode="PROVISIONED", hash_key="id",
           read_capacity=5, write_capacity=7, attribute={"name": "id", "type": "S"})
        + _scaled("table/it", *_TABLE_SCALES),
        {"It": cf("DynamoDB::Table", TableName="it", BillingMode="PROVISIONED",
                  KeySchema=[{"AttributeName": "id", "KeyType": "HASH"}],
                  AttributeDefinitions=[{"AttributeName": "id", "AttributeType": "S"}],
                  ProvisionedThroughput={"ReadCapacityUnits": 5, "WriteCapacityUnits": 7}),
         **_scaled_cf(sub("table/${It}"), *_TABLE_SCALES)},
        ansible=(
            {"community.aws.dynamodb_table": {
                "name": "it", "billing_mode": "PROVISIONED", "read_capacity": 5,
                "write_capacity": 7, "hash_key_name": "id", "region": "us-east-1"}},
            _scaled_task("table/it", *_TABLE_SCALES),
        ),
    ),
    "dynamodb-on-demand": Case(
        ("aws_dynamodb_table: throughput on demand",),
        "aws_dynamodb_table",
        tf("aws_dynamodb_table", name="it", billing_mode="PAY_PER_REQUEST", hash_key="id",
           attribute={"name": "id", "type": "S"}),
        {"It": cf("DynamoDB::Table", TableName="it", BillingMode="PAY_PER_REQUEST",
                  KeySchema=[{"AttributeName": "id", "KeyType": "HASH"}],
                  AttributeDefinitions=[{"AttributeName": "id", "AttributeType": "S"}])},
        ansible=(
            {"community.aws.dynamodb_table": {
                "name": "it", "billing_mode": "PAY_PER_REQUEST", "hash_key_name": "id",
                "region": "us-east-1"}},
        ),
    ),
    "keyspaces": Case(
        ("aws_keyspaces_table: throughput",),
        "aws_keyspaces_table",
        tf("aws_keyspaces_table", keyspace_name="shop", table_name="it",
           capacity_specification={"throughput_mode": "PROVISIONED", "read_capacity_units": 5,
                                   "write_capacity_units": 7},
           schema_definition={"column": {"name": "id", "type": "text"},
                              "partition_key": {"name": "id"}})
        + _scaled("keyspace/shop/table/it", *_KEYSPACE_SCALES),
        {"It": cf("Cassandra::Table", KeyspaceName="shop", TableName="it",
                  BillingMode={"Mode": "PROVISIONED", "ProvisionedThroughput": {
                      "ReadCapacityUnits": 5, "WriteCapacityUnits": 7}},
                  PartitionKeyColumns=[{"ColumnName": "id", "ColumnType": "text"}]),
         **_scaled_cf("keyspace/shop/table/it", *_KEYSPACE_SCALES)},
    ),
    "kinesis": Case(
        ("aws_kinesis_stream: capacity on demand",),
        "aws_kinesis_stream",
        tf("aws_kinesis_stream", name="it", stream_mode_details={"stream_mode": "ON_DEMAND"}),
        {"It": cf("Kinesis::Stream", Name="it", StreamModeDetails={"StreamMode": "ON_DEMAND"})},
    ),
    "app-runner": Case(
        ("aws_apprunner_service: instances",),
        "aws_apprunner_service",
        tf("aws_apprunner_auto_scaling_configuration_version", max_concurrency=50, min_size=2,
           max_size=8, auto_scaling_configuration_name="it")
        + tf("aws_apprunner_service", service_name="it", auto_scaling_configuration_arn=(
            "=aws_apprunner_auto_scaling_configuration_version.it.arn"),
            instance_configuration={"cpu": "2 vCPU", "memory": "4 GB"},
            source_configuration={"image_repository": {
                "image_identifier": "public.ecr.aws/it:1", "image_repository_type": "ECR_PUBLIC"}}),
        {"Config": cf("AppRunner::AutoScalingConfiguration", MaxConcurrency=50, MinSize=2,
                      MaxSize=8, AutoScalingConfigurationName="it"),
         "It": cf("AppRunner::Service", ServiceName="it",
                  AutoScalingConfigurationArn=ref("Config"),
                  InstanceConfiguration={"Cpu": "2 vCPU", "Memory": "4 GB"},
                  SourceConfiguration={"ImageRepository": {
                      "ImageIdentifier": "public.ecr.aws/it:1",
                      "ImageRepositoryType": "ECR_PUBLIC"}})},
    ),
    "balancer": Case(
        ("aws_lb: capacity of the balancer",),
        "aws_lb",
        tf("aws_lb", name="it", load_balancer_type="application", subnets=["a", "b"]),
        {"It": cf("ElasticLoadBalancingV2::LoadBalancer", Name="it", Type="application",
                  Subnets=["a", "b"])},
        ansible=(
            {"amazon.aws.elb_application_lb": {
                "name": "it", "subnets": ["a", "b"], "region": "us-east-1"}},
        ),
    ),
}  # fmt: skip


# Azure --------------------------------------------------------------------------------------------


def az(kind: str, version: str, parent: str | None = None, /, **body: Any) -> dict[str, Any]:
    """Return a resource of a template of Azure, named ``it`` unless it says otherwise."""
    return {"type": f"Microsoft.{kind}", "apiVersion": version, "parent": parent, "name": "it",
            **({} if parent else {"location": "westeurope"}), **body}  # fmt: skip


def az_id(name: str) -> dict[str, str]:
    """Return the id of another resource of the template, by its symbolic name."""
    return {"$id": name}


def _path(resources: Json, name: str) -> list[str]:
    own = resources[name]
    return [*(_path(resources, own["parent"]) if own["parent"] else ()), own["name"]]


def arm(resources: Json) -> str:
    """Print the resources as a template in JSON."""

    def value(given: Any) -> Any:
        if isinstance(given, Mapping):
            if "$id" in given:
                name = given["$id"]
                names = "', '".join(_path(resources, name))
                return f"[resourceId('{resources[name]['type']}', '{names}')]"
            return {k: value(v) for k, v in given.items()}
        return [value(v) for v in given] if isinstance(given, list) else given

    found = [
        {**{k: value(v) for k, v in own.items() if k != "parent"},
         "name": "/".join(_path(resources, name))}
        for name, own in resources.items()
    ]  # fmt: skip
    return json.dumps(
        {"$schema": "https://schema.management.azure.com/schemas/2019-04-01/deploymentTemplate.json#",
         "contentVersion": "1.0.0.0", "resources": found}
    )  # fmt: skip


def bicep(resources: Json) -> str:
    """Print the same resources in Bicep."""

    def value(given: Any) -> str:
        if isinstance(given, Mapping):
            if "$id" in given:
                return f"{given['$id']}.id"
            return "{\n" + "".join(f"{key(k)}: {value(v)}\n" for k, v in given.items()) + "}"
        if isinstance(given, list):
            return "[\n" + "".join(f"{value(v)}\n" for v in given) + "]"
        if isinstance(given, bool):
            return str(given).lower()
        if isinstance(given, float):
            return f"json('{given}')"
        return str(given) if isinstance(given, int) else f"'{given}'"

    def key(name: str) -> str:
        return name if re.fullmatch(r"[A-Za-z_]\w*", name) else f"'{name}'"

    out = []
    for name, own in resources.items():
        body = {k: v for k, v in own.items() if k not in ("type", "apiVersion", "parent")}
        above = f"parent: {own['parent']}\n" if own["parent"] else ""
        inside = value(body).removeprefix("{\n")
        out.append(f"resource {name} '{own['type']}@{own['apiVersion']}' = {{\n{above}{inside}\n")
    return "".join(out)


def _setting(target: str, metric: str, most: int = 9) -> str:
    """Return an autoscale setting between 1 and ``most``, on one metric."""

    def rule(limit: int, way: str, compares: str) -> dict[str, Any]:
        return {
            "metric_trigger": {
                "metric_name": metric, "metric_resource_id": f"={target}.it.id",
                "time_grain": "PT1M", "statistic": "Average", "time_window": "PT5M",
                "time_aggregation": "Average", "operator": compares, "threshold": limit},
            "scale_action": {"direction": way, "type": "ChangeCount", "value": "1",
                             "cooldown": "PT5M"},
        }  # fmt: skip

    return tf(
        "azurerm_monitor_autoscale_setting", name="it", location="westeurope",
        resource_group_name="it", target_resource_id=f"={target}.it.id",
        profile={"name": "usual", "capacity": {"default": 1, "minimum": 1, "maximum": most},
                 "rule": [rule(70, "Increase", "GreaterThan"), rule(25, "Decrease", "LessThan")]},
    )  # fmt: skip


def _setting_az(target: str, metric: str, most: int = 9) -> dict[str, Any]:
    def rule(limit: int, way: str, compares: str) -> dict[str, Any]:
        return {
            "metricTrigger": {
                "metricName": metric, "metricResourceUri": az_id(target), "timeGrain": "PT1M",
                "statistic": "Average", "timeWindow": "PT5M", "timeAggregation": "Average",
                "operator": compares, "threshold": limit},
            "scaleAction": {"direction": way, "type": "ChangeCount", "value": "1",
                            "cooldown": "PT5M"},
        }  # fmt: skip

    return {"setting": az("Insights/autoscaleSettings", "2022-10-01", properties={
        "enabled": True, "targetResourceUri": az_id(target), "profiles": [{
            "name": "usual", "capacity": {"minimum": "1", "maximum": str(most), "default": "1"},
            "rules": [rule(70, "Increase", "GreaterThan"), rule(25, "Decrease", "LessThan")],
        }]})}  # fmt: skip


def _machines(system: str) -> Case:
    kind = f"azurerm_{system}_virtual_machine_scale_set"
    windows = system == "windows"
    profile = {"computerNamePrefix": "it", "adminUsername": "it",
               ("windowsConfiguration" if windows else "linuxConfiguration"): {}}  # fmt: skip
    return Case(
        (f"{kind}: instances",),
        kind,
        tf(kind, name="it", location="westeurope", sku="Standard_D2s_v5", instances=2)
        + _setting(kind, "Percentage CPU"),
        azure={
            "it": az(
                "Compute/virtualMachineScaleSets", "2024-07-01",
                sku={"name": "Standard_D2s_v5", "capacity": 2},
                properties={"orchestrationMode": "Uniform",
                            "virtualMachineProfile": {"osProfile": profile}},
            ),
            **_setting_az("it", "Percentage CPU"),
        },
        ansible=(
            {"azure.azcollection.azure_rm_virtualmachinescaleset": {
                "resource_group": "it", "name": "it", "location": "westeurope", "capacity": 2,
                "vm_size": "Standard_D2s_v5", "os_type": system.capitalize()}},
            {"azure.azcollection.azure_rm_autoscale": {
                "resource_group": "it", "name": "it", "target": "it", "enabled": True,
                "profiles": [{"name": "usual", "count": "1", "min_count": "1", "max_count": "9",
                              "rules": [_task_rule(70, "Increase", "GreaterThan"),
                                        _task_rule(25, "Decrease", "LessThan")]}]}},
        ),
    )  # fmt: skip


def _task_rule(limit: int, way: str, compares: str) -> dict[str, Any]:
    return {"metric_name": "Percentage CPU", "operator": compares, "threshold": float(limit),
            "time_aggregation": "Average", "time_grain": 1.0, "time_window": 5.0,
            "statistic": "Average", "direction": way, "type": "ChangeCount", "value": "1",
            "cooldown": 5.0}  # fmt: skip


_PLAN: Final = "azurerm_service_plan"
_PLAN_ID: Final = f"={_PLAN}.it.id"


def _app(role: str) -> tuple[str, dict[str, Any]]:
    """Return an app on the plan: what Terraform calls it, and the template's resource."""
    site = {"serverFarmId": az_id("plan")}
    return (
        tf(role, name="it", location="westeurope", service_plan_id=_PLAN_ID,
           site_config={"app_scale_limit": 8} if "function" in role else {}),
        az("Web/sites", "2024-04-01",
           kind="functionapp,linux" if "linux_function" in role
           else "functionapp" if "function" in role else "app,linux",
           properties={**site, "siteConfig": {"functionAppScaleLimit": 8}}
           if "function" in role else site),
    )  # fmt: skip


def _plan(
    what: str,
    app: str,
    sku: str,
    *,
    more: str = "",
    also: Json | None = None,
    system: str = "Linux",
    properties: Json | None = None,
    **settings: Any,
) -> Case:
    own, site = _app(app)
    return Case(
        (what,),
        app,
        tf(_PLAN, name="it", location="westeurope", os_type=system, sku_name=sku, **settings)
        + own
        + more,
        azure={
            "plan": az("Web/serverfarms", "2024-04-01",
                       kind="linux" if system == "Linux" else "app",
                       sku={"name": sku, **({"capacity": settings["worker_count"]}
                                            if "worker_count" in settings else {})},
                       properties={"reserved": system == "Linux", **(properties or {})}),
            "site": site,
            **(also or {}),
        },
    )  # fmt: skip


_AUTOSCALE: Final = {"max_throughput": 10_000}
_AUTOSCALE_AZ: Final = {"options": {"autoscaleSettings": {"maxThroughput": 10_000}}}
_ACCOUNT: Final = tf("azurerm_cosmosdb_account", name="it", location="westeurope",
                     offer_type="Standard", consistency_policy={"consistency_level": "Session"},
                     geo_location={"location": "westeurope", "failover_priority": 0})  # fmt: skip


def _cosmos(kind: str, within: str | None, name_in: str, path: str, *, shared: bool) -> Case:
    """Return a container, with units of its own or with those of its database."""
    of = {"account_name": "=azurerm_cosmosdb_account.it.name"}
    account = {
        "account": az("DocumentDB/databaseAccounts", "2024-11-15", kind="GlobalDocumentDB",
                      properties={"databaseAccountOfferType": "Standard", "locations": [
                          {"locationName": "westeurope", "failoverPriority": 0}]})
    }  # fmt: skip
    code, resources = _ACCOUNT, dict(account)
    database, _, container = path.rpartition("/")
    parent = "account"
    if within is not None:
        code += tf(
            within, name="it", **of, **({"autoscale_settings": _AUTOSCALE} if shared else {})
        )
        resources["database"] = az(
            f"DocumentDB/databaseAccounts/{database}", "2024-11-15", "account",
            properties={"resource": {"id": "it"}, **(_AUTOSCALE_AZ if shared else {})},
        )  # fmt: skip
        of[name_in] = f"={within}.it.{'id' if name_in.endswith('id') else 'name'}"
        parent = "database"
    if name_in.endswith("id"):
        del of["account_name"]
    code += tf(kind, name="it", **of, **({} if shared else {"autoscale_settings": _AUTOSCALE}))
    resources["it"] = az(
        "DocumentDB/databaseAccounts/" + (f"{database}/{container}" if database else container),
        "2024-11-15", parent,
        properties={"resource": {"id": "it"}, **({} if shared else _AUTOSCALE_AZ)},
    )  # fmt: skip
    entry = (
        f"{within}: request units shared by its containers" if shared else f"{kind}: request units"
    )
    return Case((entry,), kind, code, azure=resources)


_COSMOS: Final = {
    "sql": ("sql_container", "sql_database", "database_name", "sqlDatabases/containers"),
    "mongo": ("mongo_collection", "mongo_database", "database_name",
              "mongodbDatabases/collections"),
    "cassandra": ("cassandra_table", "cassandra_keyspace", "cassandra_keyspace_id",
                  "cassandraKeyspaces/tables"),
    "gremlin": ("gremlin_graph", "gremlin_database", "database_name", "gremlinDatabases/graphs"),
    "table": ("table", None, "", "tables"),
}  # fmt: skip


def _real_time(kind: str, path: str, sku: Json) -> Case:
    return Case(
        (f"{kind}: units",),
        kind,
        tf(kind, name="it", location="westeurope", **sku)
        + _setting(kind, "ConnectionQuotaUtilization"),
        azure={"it": az(f"SignalRService/{path}", "2024-03-01",
                        sku={"name": "Premium_P1", "capacity": 2}),
               **_setting_az("it", "ConnectionQuotaUtilization")},
    )  # fmt: skip


_POOL: Final = {"name": "it", "vm_size": "Standard_D4s_v5", "node_count": 2,
                "auto_scaling_enabled": True, "min_count": 1, "max_count": 9}  # fmt: skip
_POOL_AZ: Final = {"vmSize": "Standard_D4s_v5", "count": 2, "enableAutoScaling": True,
                   "minCount": 1, "maxCount": 9, "mode": "System"}  # fmt: skip
_AKS: Final = tf("azurerm_kubernetes_cluster", name="it", location="westeurope", dns_prefix="it",
                 default_node_pool=_POOL, identity={"type": "SystemAssigned"})  # fmt: skip
_AKS_AZ: Final = {
    "cluster": az("ContainerService/managedClusters", "2024-09-01",
                  identity={"type": "SystemAssigned"}, properties={
                      "dnsPrefix": "it", "agentPoolProfiles": [{"name": "it", **_POOL_AZ}]})
}  # fmt: skip
_POOL_TASK: Final = {"vm_size": "Standard_D4s_v5", "count": 2, "enable_auto_scaling": True,
                     "min_count": 1, "max_count": 9}  # fmt: skip


def _aks_tasks(*pools: Json) -> tuple[Json, ...]:
    """Return a cluster with a system pool, named after the pools of the user."""
    system = {"name": "it", **_POOL_TASK, "mode": "System"}
    return (
        {"azure.azcollection.azure_rm_aks": {
            "name": "it", "resource_group": "it", "location": "westeurope", "dns_prefix": "it",
            "agent_pool_profiles": [*pools, system]}},
    )  # fmt: skip


AZURE: Final = {
    "linux-machines": _machines("linux"),
    "windows-machines": _machines("windows"),
    "flexible-machines": Case(
        ("azurerm_orchestrated_virtual_machine_scale_set: instances",),
        "azurerm_orchestrated_virtual_machine_scale_set",
        tf("azurerm_orchestrated_virtual_machine_scale_set", name="it", location="westeurope",
           sku_name="Standard_D2s_v5", instances=2, platform_fault_domain_count=1,
           os_profile={"linux_configuration": {"admin_username": "it"}})
        + _setting("azurerm_orchestrated_virtual_machine_scale_set", "Percentage CPU"),
        azure={
            "it": az("Compute/virtualMachineScaleSets", "2024-07-01",
                     sku={"name": "Standard_D2s_v5", "capacity": 2},
                     properties={"orchestrationMode": "Flexible", "virtualMachineProfile": {
                         "osProfile": {"computerNamePrefix": "it", "adminUsername": "it",
                                       "linuxConfiguration": {}}}}),
            **_setting_az("it", "Percentage CPU"),
        },
        # A template has one type for both kinds of scale set, whose settings are the same.
        template_type="azurerm_linux_virtual_machine_scale_set",
    ),
    "plan-by-setting": _plan(
        f"{_PLAN}: instances by an autoscale setting", "azurerm_linux_web_app", "P1v3",
        more=_setting(_PLAN, "CpuPercentage"), also=_setting_az("plan", "CpuPercentage"),
        worker_count=2,
    ),
    "plan-automatic": _plan(
        f"{_PLAN}: automatic scaling", "azurerm_linux_web_app", "P1v3", worker_count=2,
        premium_plan_auto_scale_enabled=True, maximum_elastic_worker_count=8,
        properties={"elasticScaleEnabled": True, "maximumElasticWorkerCount": 8},
    ),
    "plan-elastic": _plan(
        f"{_PLAN}: instances of an Elastic Premium plan", "azurerm_linux_function_app", "EP2",
        worker_count=2, maximum_elastic_worker_count=12,
        properties={"maximumElasticWorkerCount": 12},
    ),
    "linux-functions": _plan(
        "azurerm_linux_function_app: instances", "azurerm_linux_function_app", "Y1"
    ),
    "windows-functions": _plan(
        "azurerm_windows_function_app: instances", "azurerm_windows_function_app", "Y1",
        system="Windows",
    ),
    "flex-functions": Case(
        ("azurerm_function_app_flex_consumption: instances",),
        "azurerm_function_app_flex_consumption",
        tf(_PLAN, name="it", location="westeurope", os_type="Linux", sku_name="FC1")
        + tf("azurerm_function_app_flex_consumption", name="it", location="westeurope",
             service_plan_id=_PLAN_ID, runtime_name="python", runtime_version="3.13",
             maximum_instance_count=60, instance_memory_in_mb=4096, http_concurrency=20,
             always_ready=[{"name": "http", "instance_count": 3}]),
        azure={
            "plan": az("Web/serverfarms", "2024-04-01", kind="functionapp",
                       sku={"name": "FC1", "tier": "FlexConsumption"},
                       properties={"reserved": True}),
            "it": az("Web/sites", "2024-04-01", kind="functionapp,linux", properties={
                "serverFarmId": az_id("plan"), "functionAppConfig": {
                    "runtime": {"name": "python", "version": "3.13"},
                    "scaleAndConcurrency": {
                        "maximumInstanceCount": 60, "instanceMemoryMB": 4096,
                        "alwaysReady": [{"name": "http", "instanceCount": 3}],
                        "triggers": {"http": {"perInstanceConcurrency": 20}}}}}),
        },
    ),
    "container-app": Case(
        ("azurerm_container_app: replicas",),
        "azurerm_container_app",
        tf("azurerm_container_app", name="it", revision_mode="Single", template={
            "min_replicas": 0, "max_replicas": 9, "cooldown_period_in_seconds": 120,
            "polling_interval_in_seconds": 15,
            "container": {"name": "it", "image": "it:1", "cpu": 0.5, "memory": "1Gi"},
            "http_scale_rule": {"name": "http", "concurrent_requests": "40"},
            "tcp_scale_rule": {"name": "tcp", "concurrent_requests": "60"},
            "azure_queue_scale_rule": {"name": "q", "queue_name": "jobs", "queue_length": 20},
            "custom_scale_rule": {"name": "bus", "custom_rule_type": "azure-servicebus",
                                  "metadata": '={queueName = "jobs", messageCount = "7"}'}}),
        azure={"it": az("App/containerApps", "2024-10-02-preview", properties={"template": {
            "containers": [{"name": "it", "image": "it:1",
                            "resources": {"cpu": 0.5, "memory": "1Gi"}}],
            "scale": {"minReplicas": 0, "maxReplicas": 9, "cooldownPeriod": 120,
                      "pollingInterval": 15, "rules": [
                {"name": "http", "http": {"metadata": {"concurrentRequests": "40"}}},
                {"name": "tcp", "tcp": {"metadata": {"concurrentConnections": "60"}}},
                {"name": "q", "azureQueue": {"queueName": "jobs", "queueLength": 20}},
                {"name": "bus", "custom": {"type": "azure-servicebus", "metadata": {
                    "queueName": "jobs", "messageCount": "7"}}}]}}})},
        ansible=(
            {"azure.azcollection.azure_rm_containerapp": {
                "name": "it", "resource_group": "it", "location": "westeurope",
                "containers": [{"name": "it", "image": "it:1",
                                "resources": {"cpu": 0.5, "memory": "1Gi"}}],
                "scale": {"min_replicas": 0, "max_replicas": 9, "cooldown_period": 120,
                          "polling_interval": 15, "rules": [
                    {"name": "http", "http": {"metadata": {"concurrentRequests": "40"}}},
                    {"name": "tcp", "tcp": {"metadata": {"concurrentConnections": "60"}}},
                    {"name": "q", "azure_queue": {"queue_name": "jobs", "queue_length": 20}},
                    {"name": "bus", "custom": {"type": "azure-servicebus", "metadata": {
                        "queueName": "jobs", "messageCount": "7"}}}]}}},
        ),
    ),
    "sql-serverless": Case(
        ("azurerm_mssql_database: vCores",),
        "azurerm_mssql_database",
        tf("azurerm_mssql_server", name="it", location="westeurope", version="12.0")
        + tf("azurerm_mssql_database", name="it", server_id="=azurerm_mssql_server.it.id",
             sku_name="GP_S_Gen5_4", min_capacity=0.75, auto_pause_delay_in_minutes=90),
        azure={"sql": az("Sql/servers", "2023-08-01"),
               "it": {**az("Sql/servers/databases", "2023-08-01", "sql"), "location": "westeurope",
                      "sku": {"name": "GP_S_Gen5", "tier": "GeneralPurpose", "family": "Gen5",
                              "capacity": 4},
                      "properties": {"minCapacity": 0.75, "autoPauseDelay": 90}}},
    ),
    **{f"cosmos-{api}": _cosmos(
        f"azurerm_cosmosdb_{kind}", f"azurerm_cosmosdb_{within}" if within else None, name, path,
        shared=False)
       for api, (kind, within, name, path) in _COSMOS.items()},
    **{f"cosmos-{api}-shared": _cosmos(
        f"azurerm_cosmosdb_{kind}", f"azurerm_cosmosdb_{within}", name, path, shared=True)
       for api, (kind, within, name, path) in _COSMOS.items() if within},
    "event-hubs": Case(
        ("azurerm_eventhub_namespace: throughput units",),
        "azurerm_eventhub_namespace",
        tf("azurerm_eventhub_namespace", name="it", location="westeurope", sku="Standard",
           capacity=2, auto_inflate_enabled=True, maximum_throughput_units=12),
        azure={"it": az("EventHub/namespaces", "2024-01-01",
                        sku={"name": "Standard", "tier": "Standard", "capacity": 2}, properties={
                            "isAutoInflateEnabled": True, "maximumThroughputUnits": 12})},
    ),
    "service-bus": Case(
        ("azurerm_servicebus_namespace: messaging units",),
        "azurerm_servicebus_namespace",
        tf("azurerm_servicebus_namespace", name="it", location="westeurope", sku="Premium",
           capacity=2, premium_messaging_partitions=1)
        + _setting("azurerm_servicebus_namespace", "NamespaceCpuUsage"),
        azure={"it": az("ServiceBus/namespaces", "2024-01-01",
                        sku={"name": "Premium", "tier": "Premium", "capacity": 2}),
               **_setting_az("it", "NamespaceCpuUsage")},
    ),
    "api-management": Case(
        ("azurerm_api_management: units",),
        "azurerm_api_management",
        tf("azurerm_api_management", name="it", location="westeurope", publisher_name="it",
           publisher_email="it@example.com", sku_name="Standard_2")
        + _setting("azurerm_api_management", "CpuPercent_Gateway"),
        azure={"it": az("ApiManagement/service", "2024-05-01",
                        sku={"name": "Standard", "capacity": 2}, properties={
                            "publisherName": "it", "publisherEmail": "it@example.com"}),
               **_setting_az("it", "CpuPercent_Gateway")},
    ),
    "gateway": Case(
        ("azurerm_application_gateway: instances and capacity units",),
        "azurerm_application_gateway",
        tf("azurerm_application_gateway", name="it", location="westeurope",
           sku={"name": "Standard_v2", "tier": "Standard_v2"},
           autoscale_configuration={"min_capacity": 2, "max_capacity": 9}),
        azure={"it": az("Network/applicationGateways", "2024-05-01", properties={
            "sku": {"name": "Standard_v2", "tier": "Standard_v2"},
            "autoscaleConfiguration": {"minCapacity": 2, "maxCapacity": 9}})},
        ansible=(
            {"azure.azcollection.azure_rm_appgateway": {
                "name": "it", "resource_group": "it", "location": "westeurope",
                "sku": {"name": "standard_v2", "tier": "standard_v2"},
                "autoscale_configuration": {"min_capacity": 2, "max_capacity": 9}}},
        ),
    ),
    "signalr": _real_time(
        "azurerm_signalr_service", "signalR", {"sku": {"name": "Premium_P1", "capacity": 2}}
    ),
    "web-pubsub": _real_time(
        "azurerm_web_pubsub", "webPubSub", {"sku": "Premium_P1", "capacity": 2}
    ),
    "postgresql": Case(
        ("azurerm_postgresql_flexible_server: storage that grows",),
        "azurerm_postgresql_flexible_server",
        tf("azurerm_postgresql_flexible_server", name="it", location="westeurope",
           sku_name="GP_Standard_D2ds_v4", storage_mb=131072, auto_grow_enabled=True),
        azure={"it": az("DBforPostgreSQL/flexibleServers", "2024-08-01",
                        sku={"name": "Standard_D2ds_v4", "tier": "GeneralPurpose"}, properties={
                            "storage": {"storageSizeGB": 128, "autoGrow": "Enabled"}})},
    ),
    "mysql": Case(
        ("azurerm_mysql_flexible_server: storage that grows",),
        "azurerm_mysql_flexible_server",
        tf("azurerm_mysql_flexible_server", name="it", location="westeurope",
           sku_name="MO_Standard_E2ds_v4", storage={"size_gb": 90}),
        azure={"it": az("DBforMySQL/flexibleServers", "2023-12-30",
                        sku={"name": "Standard_E2ds_v4", "tier": "MemoryOptimized"}, properties={
                            "storage": {"storageSizeGB": 90, "autoGrow": "Enabled"}})},
        ansible=(
            {"azure.azcollection.azure_rm_mysqlflexibleserver": {
                "resource_group": "it", "name": "it", "location": "westeurope",
                "sku": {"name": "Standard_E2ds_v4", "tier": "MemoryOptimized"},
                "storage": {"storage_size_gb": 90, "auto_grow": "Enabled"}}},
        ),
    ),
    "aks": Case(
        ("azurerm_kubernetes_cluster: nodes of the default pool",),
        "azurerm_kubernetes_cluster", _AKS, azure=_AKS_AZ, ansible=_aks_tasks(),
    ),
    "aks-pool": Case(
        ("azurerm_kubernetes_cluster_node_pool: nodes",),
        "azurerm_kubernetes_cluster_node_pool",
        _AKS
        + tf("azurerm_kubernetes_cluster_node_pool", **{**_POOL, "name": "more", "max_count": 7},
             kubernetes_cluster_id="=azurerm_kubernetes_cluster.it.id"),
        azure={**_AKS_AZ,
               "more": {**az("ContainerService/managedClusters/agentPools", "2024-09-01",
                             "cluster", properties={**_POOL_AZ, "mode": "User", "maxCount": 7}),
                        "name": "more"}},
        ansible=(
            *_aks_tasks(),
            {"azure.azcollection.azure_rm_aksagentpool": {
                "name": "more", "cluster_name": "it", "resource_group": "it",
                **_POOL_TASK, "mode": "User", "max_count": 7}},
        ),
    ),
    "aks-pools-inside": Case(
        ("azurerm_kubernetes_cluster_node_pool: nodes",),
        "azurerm_kubernetes_cluster_node_pool",
        _AKS
        + tf("azurerm_kubernetes_cluster_node_pool", **{**_POOL, "name": "more", "max_count": 7},
             kubernetes_cluster_id="=azurerm_kubernetes_cluster.it.id"),
        ansible=_aks_tasks({"name": "more", **_POOL_TASK, "mode": "User", "max_count": 7}),
    ),
}  # fmt: skip


# Google Cloud -------------------------------------------------------------------------------------


def _group(region: bool) -> Case:
    word = "region_" if region else ""
    kind = f"google_compute_{word}instance_group_manager"
    place = {"region": "europe-west1"} if region else {"zone": "europe-west1-b"}
    return Case(
        (f"{kind}: instances",),
        kind,
        tf("google_compute_instance_template", name="it", machine_type="e2-standard-2",
           disk={"source_image": "debian-cloud/debian-12"})
        + tf(kind, name="it", base_instance_name="it", target_size=2, **place,
             version={"instance_template": "=google_compute_instance_template.it.id"})
        + tf(f"google_compute_{word}autoscaler", name="it", target=f"={kind}.it.id", **place,
             autoscaling_policy={"min_replicas": 2, "max_replicas": 12, "cooldown_period": 90,
                                 "cpu_utilization": {"target": 0.55}}),
        ansible=(
            {"google.cloud.gcp_compute_instance_template": {
                "name": "it", "project": "it", "properties": {
                    "machine_type": "e2-standard-2",
                    "disks": [{"initialize_params": {"source_image": "debian-cloud/debian-12"}}]},
             }, "register": "template"},
            {f"google.cloud.gcp_compute_{word}instance_group_manager": {
                "name": "it", "project": "it", "base_instance_name": "it", "target_size": 2,
                "instance_template": "{{ template }}", **place}, "register": "group"},
            {f"google.cloud.gcp_compute_{word}autoscaler": {
                "name": "it", "project": "it", "target": "{{ group }}", **place,
                "autoscaling_policy": {
                    "min_num_replicas": 2, "max_num_replicas": 12, "cool_down_period_sec": 90,
                    "cpu_utilization": {"utilization_target": 0.55}}}},
        ),
    )  # fmt: skip


def _cloud_run(role: str, scaling: Json) -> Case:
    kind = f"google_cloud_run_v2_{role}"
    container = {"image": "it:1", "resources": {"limits": {"cpu": "2", "memory": "1Gi"}}}
    template: dict[str, Any] = {"containers": container}
    whole: dict[str, Any] = {"min_instance_count": 2, "max_instance_count": 12}
    if scaling:
        template |= {"scaling": scaling, "max_instance_request_concurrency": 40}
        whole = {}
    listed = {**template, "containers": [container]}
    limits = {"resources": {"limits": '={cpu = "2", memory = "1Gi"}'}}
    return Case(
        (f"{kind}: instances",),
        kind,
        tf(kind, name="it", location="europe-west1", **({"scaling": whole} if whole else {}),
           template={**template, "containers": {**container, **limits}}),
        ansible=(
            {f"google.cloud.gcp_cloudrunv2_{role}": {
                "name": "it", "location": "europe-west1", "project": "it", "template": listed,
                **({"scaling": whole} if whole else {})}},
        ),
    )  # fmt: skip


GOOGLE: Final = {
    "machines": _group(region=False),
    "regional-machines": _group(region=True),
    "gke-nodes": Case(
        ("google_container_node_pool: nodes",),
        "google_container_node_pool",
        tf("google_container_cluster", name="main", location="europe-west1", initial_node_count=1)
        + tf("google_container_node_pool", name="it", cluster="=google_container_cluster.it.id",
             location="europe-west1", initial_node_count=2,
             node_config={"machine_type": "e2-standard-4"},
             autoscaling={"min_node_count": 1, "max_node_count": 9}),
        ansible=(
            {"google.cloud.gcp_container_cluster": {
                "name": "main", "location": "europe-west1", "initial_node_count": 1,
                "project": "it"}, "register": "cluster"},
            {"google.cloud.gcp_container_node_pool": {
                "name": "it", "cluster": "{{ cluster }}", "location": "europe-west1",
                "project": "it", "initial_node_count": 2,
                "config": {"machine_type": "e2-standard-4"},
                "autoscaling": {"enabled": True, "min_node_count": 1, "max_node_count": 9}}},
        ),
    ),
    "cloud-sql": Case(
        ("google_sql_database_instance: storage that grows",),
        "google_sql_database_instance",
        tf("google_sql_database_instance", name="it", region="europe-west1",
           database_version="POSTGRES_17",
           settings={"tier": "db-custom-2-7680", "edition": "ENTERPRISE"}),
        ansible=(
            {"google.cloud.gcp_sql_instance": {
                "name": "it", "region": "europe-west1", "database_version": "POSTGRES_17",
                "project": "it", "settings": {"tier": "db-custom-2-7680"}}},
        ),
    ),
    "cloud-run": _cloud_run("service", {"min_instance_count": 1, "max_instance_count": 30}),
    "worker-pool": _cloud_run("worker_pool", {}),
    "vector-index": Case(
        ("google_vertex_ai_index_endpoint_deployed_index: replicas",),
        "google_vertex_ai_index_endpoint_deployed_index",
        tf("google_vertex_ai_index_endpoint_deployed_index", deployed_index_id="it", index="i",
           index_endpoint="e", region="europe-west1", dedicated_resources={
               "machine_spec": {"machine_type": "e2-standard-16"},
               "min_replica_count": 2, "max_replica_count": 9}),
        ansible=(
            {"google.cloud.gcp_vertexai_index_endpoint_deployed_index": {
                "deployed_index_id": "it", "index": "i", "index_endpoint": {"name": "e"},
                "region": "europe-west1", "project": "it", "dedicated_resources": {
                    "machine_spec": {"machine_type": "e2-standard-16"},
                    "min_replica_count": 2, "max_replica_count": 9}}},
        ),
    ),
}  # fmt: skip

CASES: Final[Mapping[str, Case]] = {**AWS, **AZURE, **GOOGLE}
"""Every case by its name."""

_OLD: Final = "an older name in Terraform for what a template calls by the newer one"
_NO_MODULE: Final = "no module of the collection makes it"
_OLD_NAME: Final = "an older name in Terraform for what a playbook's module makes"
_NO_SETTING: Final = "its module has no argument for this scaling"
_NO_POLICY: Final = "the module for its scaling policies doesn't take this service"
_NOT_READ: Final = "its module is not read; a scan says so, and leaves it out of the total"

NOT_THERE: Final[Mapping[str, Mapping[str, str]]] = {
    "cloudformation": {},
    "arm": {
        "azurerm_virtual_machine_scale_set: instances": _OLD,
        "azurerm_app_service_plan: instances by an autoscale setting": _OLD,
        "azurerm_function_app: instances": _OLD,
    },
    "ansible": {
        "aws_rds_cluster_instance: readers": _NO_POLICY,
        "aws_rds_cluster_instance: serverless capacity": _NOT_READ,
        "aws_neptune_cluster_instance: readers": _NO_MODULE,
        "aws_neptune_cluster_instance: serverless capacity": _NO_MODULE,
        "aws_docdb_cluster_instance: serverless capacity": _NO_MODULE,
        "aws_lambda_function: provisioned concurrency": _NO_MODULE,
        "aws_elasticache_replication_group: shards": _NO_MODULE,
        "aws_sagemaker_endpoint: instances of a variant": _NO_MODULE,
        "aws_spot_fleet_request: instances": _NO_MODULE,
        "aws_elastic_beanstalk_environment: instances": _NO_MODULE,
        "aws_msk_cluster: broker storage": _NO_POLICY,
        "aws_ecs_capacity_provider: machines under tasks": _NO_MODULE,
        "aws_keyspaces_table: throughput": _NO_MODULE,
        "aws_kinesis_stream: capacity on demand": _NO_SETTING,
        "aws_apprunner_service: instances": _NO_MODULE,
        "azurerm_orchestrated_virtual_machine_scale_set: instances": _NOT_READ,
        "azurerm_virtual_machine_scale_set: instances": _OLD_NAME,
        "azurerm_service_plan: instances by an autoscale setting": _NOT_READ,
        "azurerm_app_service_plan: instances by an autoscale setting": _OLD_NAME,
        "azurerm_service_plan: automatic scaling": _NO_SETTING,
        "azurerm_service_plan: instances of an Elastic Premium plan": _NO_SETTING,
        "azurerm_linux_function_app: instances": _NOT_READ,
        "azurerm_windows_function_app: instances": _NOT_READ,
        "azurerm_function_app: instances": _OLD_NAME,
        "azurerm_function_app_flex_consumption: instances": _NO_MODULE,
        "azurerm_mssql_database: vCores": _NOT_READ,
        "azurerm_cosmosdb_sql_container: request units": _NOT_READ,
        "azurerm_cosmosdb_mongo_collection: request units": _NOT_READ,
        "azurerm_cosmosdb_cassandra_table: request units": _NO_MODULE,
        "azurerm_cosmosdb_gremlin_graph: request units": _NO_MODULE,
        "azurerm_cosmosdb_table: request units": _NO_MODULE,
        "azurerm_cosmosdb_sql_database: request units shared by its containers": _NO_MODULE,
        "azurerm_cosmosdb_mongo_database: request units shared by its containers": _NO_MODULE,
        "azurerm_cosmosdb_cassandra_keyspace: request units shared by its containers": _NO_MODULE,
        "azurerm_cosmosdb_gremlin_database: request units shared by its containers": _NO_MODULE,
        "azurerm_eventhub_namespace: throughput units": _NO_SETTING,
        "azurerm_servicebus_namespace: messaging units": _NOT_READ,
        "azurerm_api_management: units": _NOT_READ,
        "azurerm_signalr_service: units": _NO_MODULE,
        "azurerm_web_pubsub: units": _NO_MODULE,
        "azurerm_postgresql_flexible_server: storage that grows": _NO_SETTING,
        "google_cloud_run_service: instances": _NO_MODULE,
        "google_cloudfunctions2_function: instances": _NO_MODULE,
        "google_cloudfunctions_function: instances": _NO_SETTING,
        "google_app_engine_standard_app_version: instances": _NO_MODULE,
        "google_app_engine_flexible_app_version: instances": _NO_MODULE,
        "google_spanner_instance: nodes": _NO_SETTING,
        "google_bigtable_instance: nodes": _NO_SETTING,
        "google_sql_database_instance: nodes of a read pool": _NO_SETTING,
        "google_alloydb_instance: nodes of a read pool": _NO_SETTING,
    },
}
"""The entries that a format can't have, and why."""
