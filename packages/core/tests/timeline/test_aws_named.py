"""AWS services whose load nobody describes: a template and Terraform name them alike."""

from __future__ import annotations

from pathlib import Path

import pytest
from support.scaling_cases import links_of

from stackweight.timeline.listed import note_listed

TEMPLATES = {
    "AWS::Batch::ComputeEnvironment": (
        "{Type: MANAGED, ComputeResources: {Type: EC2, MinvCpus: 0, MaxvCpus: 64, Subnets: [s]}}",
        "between 0 and 64 vCPUs.",
    ),
    "AWS::DMS::ReplicationConfig": (
        "{ReplicationConfigIdentifier: a, ReplicationType: cdc, SourceEndpointArn: a, "
        "TargetEndpointArn: b, TableMappings: {}, "
        "ComputeConfig: {MinCapacityUnits: 2, MaxCapacityUnits: 16}}",
        "between 2 and 16 units.",
    ),
    "AWS::EMR::Cluster": (
        "{Name: a, JobFlowRole: a, ServiceRole: b, Instances: {MasterInstanceGroup: "
        "{InstanceCount: 1, InstanceType: m5.xlarge}}, ManagedScalingPolicy: {ComputeLimits: "
        "{MinimumCapacityUnits: 2, MaximumCapacityUnits: 9, UnitType: Instances}}}",
        "between 2 and 9 units.",
    ),
    "AWS::Glue::Job": (
        "{Name: j, Role: r, Command: {Name: glueetl}, NumberOfWorkers: 20, WorkerType: G.1X, "
        'DefaultArguments: {"--enable-auto-scaling": "true"}}',
        "up to 20 workers.",
    ),
    "AWS::KafkaConnect::Connector": (
        "{ConnectorName: c, Capacity: {AutoScaling: "
        "{MinWorkerCount: 1, MaxWorkerCount: 5, McuCount: 1}}}",
        "between 1 and 5 workers.",
    ),
    "AWS::KinesisAnalyticsV2::Application": (
        "{RuntimeEnvironment: FLINK-1_20, ServiceExecutionRole: r, ApplicationConfiguration: "
        "{FlinkApplicationConfiguration: {ParallelismConfiguration: "
        "{ConfigurationType: CUSTOM, AutoScalingEnabled: true, Parallelism: 2}}}}",
        "the load has no use of its CPU",
    ),
    "AWS::Lambda::CapacityProvider": (
        "{CapacityProviderName: p, CapacityProviderScalingConfig: "
        "{MaxVCpuCount: 40, ScalingMode: Auto}}",
        "up to 40 vCPUs.",
    ),
    "AWS::MWAA::Environment": (
        "{Name: a, MinWorkers: 1, MaxWorkers: 10}",
        "between 1 and 10 workers.",
    ),
    "AWS::OSIS::Pipeline": (
        "{PipelineName: a, MinUnits: 1, MaxUnits: 4, PipelineConfigurationBody: x}",
        "between 1 and 4 units.",
    ),
    "AWS::RedshiftServerless::Workgroup": (
        "{WorkgroupName: w, BaseCapacity: 32, MaxCapacity: 128}",
        "between 32 and 128 RPUs.",
    ),
}
EMR = """
resource "aws_emr_cluster" "jobs" {
  name          = "jobs"
  release_label = "emr-7.5.0"
  service_role  = "emr"
}
resource "aws_emr_managed_scaling_policy" "jobs" {
  cluster_id = aws_emr_cluster.jobs.id
  compute_limits {
    unit_type              = "Instances"
    minimum_capacity_units = 2
    maximum_capacity_units = 9
  }
}
"""


@pytest.mark.parametrize("kind", TEMPLATES)
def test_a_template_names_what_the_load_does_not_reach(tmp_path: Path, kind: str) -> None:
    properties, ends = TEMPLATES[kind]
    text = (
        'AWSTemplateFormatVersion: "2010-09-09"\nResources:\n'
        f"  It: {{Type: {kind}, Properties: {properties}}}\n"
    )
    (gap,) = note_listed(links_of(tmp_path, {"cloudformation": text}), [], {})
    assert gap[1] == "scaling"
    assert gap[2].endswith(ends)


def test_a_policy_of_its_own_names_the_cluster(tmp_path: Path) -> None:
    (gap,) = note_listed(links_of(tmp_path, {"terraform": EMR}), [], {})
    assert gap[0] == "aws_emr_cluster.jobs"
    assert "aws_emr_managed_scaling_policy.jobs" in gap[2]
    assert gap[2].endswith("between 2 and 9 units.")
