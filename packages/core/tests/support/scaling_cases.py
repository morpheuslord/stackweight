"""One autoscaling rule written in every format that can say it, for the tests of the readers."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import Final

from stackweight.catalog import Catalog
from stackweight.graph.build import build_graph
from stackweight.parsers.base import ParseOptions
from stackweight.parsers.registry import parse_stack
from stackweight.timeline.links import Links
from stackweight.timeline.rules import scaling_of
from stackweight.timeline.scaling import Scaling

__all__ = ["ALL_FORMATS", "links_of", "read_scaling"]

_CATALOG: Final = Catalog.load_builtin()
_FILES: Final = {
    "terraform": "main.tf",
    "cloudformation": "template.yaml",
    "ansible": "site.yml",
    "arm": "azuredeploy.json",
    "bicep": "main.bicep",
    "yaml": "app.yaml",
}


def links_of(folder: Path, files: dict[str, str]) -> Links:
    """Parse files, each under the name of its format or its own, and return the references."""
    for name, text in files.items():
        path = folder / _FILES.get(name, name)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return Links(build_graph(parse_stack(folder, ParseOptions()), _CATALOG))


def read_scaling(folder: Path, files: dict[str, str], kind: str) -> Scaling:
    """Return how the only resource of ``kind`` scales, without the addresses it came from."""
    links = links_of(folder, files)
    found = links.typed(kind)
    assert len(found) == 1, f"{kind}: {sorted(links.graph.resources)}"
    scaling = scaling_of(found[0], links)
    assert scaling is not None
    return _plain(scaling)


def _plain(rule: Scaling) -> Scaling:
    return replace(
        rule,
        source=None,
        also=tuple(_plain(r) for r in rule.also),
        plans=tuple(
            replace(p, source=None, label="", rules=_plain(p.rules) if p.rules else None)
            for p in rule.plans
        ),
        unread=tuple(replace(u, source=None) for u in rule.unread),
    )


# AWS ----------------------------------------------------------------------------------------------

_ASG_TF: Final = """
resource "aws_launch_template" "web" {
  name          = "web"
  instance_type = "m6i.large"
  monitoring { enabled = true }
}
resource "aws_autoscaling_group" "web" {
  name             = "web"
  min_size         = 2
  max_size         = 10
  desired_capacity = 2
  default_cooldown = 120
  launch_template { id = aws_launch_template.web.id }
}
"""
_ASG_CF: Final = """
AWSTemplateFormatVersion: "2010-09-09"
Resources:
  Template:
    Type: AWS::EC2::LaunchTemplate
    Properties:
      LaunchTemplateName: web
      LaunchTemplateData: {InstanceType: m6i.large, Monitoring: {Enabled: true}}
  Web:
    Type: AWS::AutoScaling::AutoScalingGroup
    Properties:
      AutoScalingGroupName: web
      MinSize: "2"
      MaxSize: "10"
      DesiredCapacity: "2"
      Cooldown: "120"
      LaunchTemplate: {LaunchTemplateId: !Ref Template, Version: "1"}
"""
_ASG_AN: Final = """
- hosts: localhost
  connection: local
  tasks:
    - amazon.aws.ec2_launch_template:
        template_name: web
        instance_type: m6i.large
        monitoring: {enabled: true}
    - amazon.aws.autoscaling_group:
        name: web
        min_size: 2
        max_size: 10
        desired_capacity: 2
        default_cooldown: 120
        launch_template: {launch_template_name: web}
"""

TRACKING: Final = {
    "terraform": _ASG_TF
    + """
resource "aws_autoscaling_policy" "cpu" {
  name                      = "cpu"
  autoscaling_group_name    = aws_autoscaling_group.web.name
  policy_type               = "TargetTrackingScaling"
  estimated_instance_warmup = 90
  target_tracking_configuration {
    target_value     = 55
    disable_scale_in = true
    predefined_metric_specification { predefined_metric_type = "ASGAverageCPUUtilization" }
  }
}
""",
    "cloudformation": _ASG_CF
    + """
  Cpu:
    Type: AWS::AutoScaling::ScalingPolicy
    Properties:
      AutoScalingGroupName: !Ref Web
      PolicyType: TargetTrackingScaling
      EstimatedInstanceWarmup: 90
      TargetTrackingConfiguration:
        TargetValue: 55
        DisableScaleIn: true
        PredefinedMetricSpecification: {PredefinedMetricType: ASGAverageCPUUtilization}
""",
    "ansible": _ASG_AN
    + """
    - community.aws.autoscaling_policy:
        name: cpu
        asg_name: web
        policy_type: TargetTrackingScaling
        estimated_instance_warmup: 90
        target_tracking_config:
          target_value: 55
          disable_scale_in: true
          predefined_metric_spec: {predefined_metric_type: ASGAverageCPUUtilization}
""",
}

STEPS: Final = {
    "terraform": _ASG_TF
    + """
resource "aws_autoscaling_policy" "out" {
  name                      = "out"
  autoscaling_group_name    = aws_autoscaling_group.web.name
  policy_type               = "StepScaling"
  adjustment_type           = "ChangeInCapacity"
  estimated_instance_warmup = 60
  step_adjustment {
    metric_interval_lower_bound = 0
    metric_interval_upper_bound = 20
    scaling_adjustment          = 1
  }
  step_adjustment {
    metric_interval_lower_bound = 20
    scaling_adjustment          = 3
  }
}
resource "aws_autoscaling_policy" "in" {
  name                   = "in"
  autoscaling_group_name = aws_autoscaling_group.web.name
  adjustment_type        = "ChangeInCapacity"
  scaling_adjustment     = -1
  cooldown               = 180
}
resource "aws_cloudwatch_metric_alarm" "high" {
  alarm_name          = "high"
  metric_name         = "CPUUtilization"
  namespace           = "AWS/EC2"
  statistic           = "Average"
  comparison_operator = "GreaterThanOrEqualToThreshold"
  threshold           = 60
  period              = 60
  evaluation_periods  = 3
  datapoints_to_alarm = 2
  alarm_actions       = [aws_autoscaling_policy.out.arn]
}
resource "aws_cloudwatch_metric_alarm" "low" {
  alarm_name          = "low"
  metric_name         = "CPUUtilization"
  namespace           = "AWS/EC2"
  statistic           = "Average"
  comparison_operator = "LessThanThreshold"
  threshold           = 25
  period              = 60
  evaluation_periods  = 10
  alarm_actions       = [aws_autoscaling_policy.in.arn]
}
""",
    "cloudformation": _ASG_CF
    + """
  Out:
    Type: AWS::AutoScaling::ScalingPolicy
    Properties:
      AutoScalingGroupName: !Ref Web
      PolicyType: StepScaling
      AdjustmentType: ChangeInCapacity
      EstimatedInstanceWarmup: 60
      StepAdjustments:
        - {MetricIntervalLowerBound: 0, MetricIntervalUpperBound: 20, ScalingAdjustment: 1}
        - {MetricIntervalLowerBound: 20, ScalingAdjustment: 3}
  In:
    Type: AWS::AutoScaling::ScalingPolicy
    Properties:
      AutoScalingGroupName: !Ref Web
      AdjustmentType: ChangeInCapacity
      ScalingAdjustment: -1
      Cooldown: "180"
  High:
    Type: AWS::CloudWatch::Alarm
    Properties:
      MetricName: CPUUtilization
      Namespace: AWS/EC2
      Statistic: Average
      ComparisonOperator: GreaterThanOrEqualToThreshold
      Threshold: 60
      Period: 60
      EvaluationPeriods: 3
      DatapointsToAlarm: 2
      AlarmActions: [!Ref Out]
  Low:
    Type: AWS::CloudWatch::Alarm
    Properties:
      MetricName: CPUUtilization
      Namespace: AWS/EC2
      Statistic: Average
      ComparisonOperator: LessThanThreshold
      Threshold: 25
      Period: 60
      EvaluationPeriods: 10
      AlarmActions: [!Ref In]
""",
}

SIMPLE: Final = {
    "terraform": _ASG_TF
    + """
resource "aws_autoscaling_policy" "out" {
  name                   = "out"
  autoscaling_group_name = aws_autoscaling_group.web.name
  adjustment_type        = "PercentChangeInCapacity"
  scaling_adjustment     = 50
}
resource "aws_cloudwatch_metric_alarm" "high" {
  alarm_name          = "high"
  metric_name         = "CPUUtilization"
  namespace           = "AWS/EC2"
  statistic           = "Average"
  comparison_operator = "GreaterThanThreshold"
  threshold           = 70
  period              = 300
  evaluation_periods  = 2
  alarm_actions       = [aws_autoscaling_policy.out.arn]
}
""",
    "cloudformation": _ASG_CF
    + """
  Out:
    Type: AWS::AutoScaling::ScalingPolicy
    Properties:
      AutoScalingGroupName: !Ref Web
      AdjustmentType: PercentChangeInCapacity
      ScalingAdjustment: 50
  High:
    Type: AWS::CloudWatch::Alarm
    Properties:
      MetricName: CPUUtilization
      Namespace: AWS/EC2
      Statistic: Average
      ComparisonOperator: GreaterThanThreshold
      Threshold: 70
      Period: 300
      EvaluationPeriods: 2
      AlarmActions: [!Ref Out]
""",
    "ansible": _ASG_AN
    + """
    - community.aws.autoscaling_policy:
        name: out
        asg_name: web
        adjustment_type: PercentChangeInCapacity
        scaling_adjustment: 50
      register: out
    - amazon.aws.cloudwatch_metric_alarm:
        name: high
        metric_name: CPUUtilization
        namespace: AWS/EC2
        statistic: Average
        comparison: GreaterThanThreshold
        threshold: 70
        period: 300
        evaluation_periods: 2
        alarm_actions: ["{{ out.arn }}"]
""",
}

SCHEDULE: Final = {
    "terraform": _ASG_TF
    + """
resource "aws_autoscaling_schedule" "morning" {
  scheduled_action_name  = "morning"
  autoscaling_group_name = aws_autoscaling_group.web.name
  recurrence             = "0 8 * * MON-FRI"
  time_zone              = "Europe/Berlin"
  min_size               = 6
  max_size               = -1
  desired_capacity       = 8
}
""",
    "cloudformation": _ASG_CF
    + """
  Morning:
    Type: AWS::AutoScaling::ScheduledAction
    Properties:
      AutoScalingGroupName: !Ref Web
      Recurrence: "0 8 * * MON-FRI"
      TimeZone: Europe/Berlin
      MinSize: 6
      DesiredCapacity: 8
""",
    "ansible": _ASG_AN
    + """
    - community.aws.autoscaling_scheduled_action:
        scheduled_action_name: morning
        autoscaling_group_name: web
        recurrence: "0 8 * * MON-FRI"
        time_zone: Europe/Berlin
        min_size: 6
        desired_capacity: 8
""",
}

ECS: Final = {
    "terraform": """
resource "aws_ecs_cluster" "main" { name = "main" }
resource "aws_ecs_service" "web" {
  name          = "web"
  cluster       = aws_ecs_cluster.main.id
  desired_count = 2
}
resource "aws_appautoscaling_target" "web" {
  min_capacity       = 2
  max_capacity       = 20
  resource_id        = "service/${aws_ecs_cluster.main.name}/${aws_ecs_service.web.name}"
  scalable_dimension = "ecs:service:DesiredCount"
  service_namespace  = "ecs"
}
resource "aws_appautoscaling_policy" "requests" {
  name               = "requests"
  policy_type        = "TargetTrackingScaling"
  resource_id        = aws_appautoscaling_target.web.resource_id
  scalable_dimension = aws_appautoscaling_target.web.scalable_dimension
  service_namespace  = aws_appautoscaling_target.web.service_namespace
  target_tracking_scaling_policy_configuration {
    target_value       = 1200
    scale_out_cooldown = 30
    predefined_metric_specification {
      predefined_metric_type = "ALBRequestCountPerTarget"
      resource_label         = "app/x/1/targetgroup/y/2"
    }
  }
}
resource "aws_appautoscaling_scheduled_action" "night" {
  name               = "night"
  resource_id        = aws_appautoscaling_target.web.resource_id
  scalable_dimension = aws_appautoscaling_target.web.scalable_dimension
  service_namespace  = aws_appautoscaling_target.web.service_namespace
  schedule           = "cron(0 22 ? * 2-6 *)"
  timezone           = "Asia/Kolkata"
  scalable_target_action {
    min_capacity = 1
    max_capacity = 4
  }
}
""",
    "cloudformation": """
AWSTemplateFormatVersion: "2010-09-09"
Resources:
  Main: {Type: AWS::ECS::Cluster, Properties: {ClusterName: main}}
  Web:
    Type: AWS::ECS::Service
    Properties: {ServiceName: web, Cluster: !Ref Main, DesiredCount: 2}
  Target:
    Type: AWS::ApplicationAutoScaling::ScalableTarget
    Properties:
      MinCapacity: 2
      MaxCapacity: 20
      ResourceId: !Join ["/", [service, !Ref Main, !GetAtt Web.Name]]
      ScalableDimension: ecs:service:DesiredCount
      ServiceNamespace: ecs
      ScheduledActions:
        - ScheduledActionName: night
          Schedule: cron(0 22 ? * 2-6 *)
          Timezone: Asia/Kolkata
          ScalableTargetAction: {MinCapacity: 1, MaxCapacity: 4}
  Requests:
    Type: AWS::ApplicationAutoScaling::ScalingPolicy
    Properties:
      PolicyName: requests
      PolicyType: TargetTrackingScaling
      ScalingTargetId: !Ref Target
      TargetTrackingScalingPolicyConfiguration:
        TargetValue: 1200
        ScaleOutCooldown: 30
        PredefinedMetricSpecification:
          PredefinedMetricType: ALBRequestCountPerTarget
          ResourceLabel: app/x/1/targetgroup/y/2
""",
}

# Google Cloud -------------------------------------------------------------------------------------

MIG: Final = {
    "terraform": """
resource "google_compute_instance_template" "web" {
  name         = "web"
  machine_type = "e2-standard-2"
}
resource "google_compute_instance_group_manager" "web" {
  name               = "web"
  base_instance_name = "web"
  zone               = "europe-west1-b"
  target_size        = 2
  version { instance_template = google_compute_instance_template.web.id }
}
resource "google_compute_autoscaler" "web" {
  name   = "web"
  zone   = "europe-west1-b"
  target = google_compute_instance_group_manager.web.id
  autoscaling_policy {
    min_replicas    = 2
    max_replicas    = 12
    cooldown_period = 90
    cpu_utilization { target = 0.55 }
    metric {
      name   = "compute.googleapis.com/instance/network/received_bytes_count"
      type   = "DELTA_PER_SECOND"
      target = 1000000
    }
  }
}
""",
    "ansible": """
- hosts: localhost
  connection: local
  tasks:
    - google.cloud.gcp_compute_instance_template:
        name: web
        properties: {machine_type: e2-standard-2}
      register: template
    - google.cloud.gcp_compute_instance_group_manager:
        name: web
        base_instance_name: web
        instance_template: "{{ template }}"
        target_size: 2
        zone: europe-west1-b
      register: group
    - google.cloud.gcp_compute_autoscaler:
        name: web
        zone: europe-west1-b
        target: "{{ group }}"
        autoscaling_policy:
          min_num_replicas: 2
          max_num_replicas: 12
          cool_down_period_sec: 90
          cpu_utilization: {utilization_target: 0.55}
          custom_metric_utilizations:
            - metric: compute.googleapis.com/instance/network/received_bytes_count
              utilization_target_type: DELTA_PER_SECOND
              utilization_target: 1000000
""",
}

# Azure --------------------------------------------------------------------------------------------

_ARM_SETTING: Final = """
{
  "$schema": "https://schema.management.azure.com/schemas/2019-04-01/deploymentTemplate.json#",
  "contentVersion": "1.0.0.0",
  "resources": [
    {"type": "Microsoft.Compute/virtualMachineScaleSets", "apiVersion": "2024-07-01",
     "name": "web", "location": "westeurope", "sku": {"name": "Standard_D2s_v5", "capacity": 2},
     "properties": {"virtualMachineProfile": {"osProfile": {"linuxConfiguration": {}}}}},
    {"type": "Microsoft.Insights/autoscaleSettings", "apiVersion": "2022-10-01",
     "name": "web", "location": "westeurope",
     "properties": {
       "enabled": true,
       "targetResourceUri": "[resourceId('Microsoft.Compute/virtualMachineScaleSets', 'web')]",
       "profiles": [
         {"name": "default", "capacity": {"minimum": "2", "maximum": "8", "default": "2"},
          "rules": [
            {"metricTrigger": {"metricName": "Percentage CPU", "timeGrain": "PT1M",
               "statistic": "Average", "timeWindow": "PT10M", "timeAggregation": "Average",
               "operator": "GreaterThan", "threshold": 75},
             "scaleAction": {"direction": "Increase", "type": "ChangeCount", "value": "2",
               "cooldown": "PT3M"}},
            {"metricTrigger": {"metricName": "Percentage CPU", "timeGrain": "PT1M",
               "statistic": "Average", "timeWindow": "PT15M", "timeAggregation": "Average",
               "operator": "LessThan", "threshold": 25},
             "scaleAction": {"direction": "Decrease", "type": "ChangeCount", "value": "1",
               "cooldown": "PT6M"}}]},
         {"name": "weekend", "capacity": {"minimum": "1", "maximum": "3", "default": "1"},
          "rules": [],
          "recurrence": {"frequency": "Week", "schedule": {
            "timeZone": "W. Europe Standard Time", "days": ["Saturday", "Sunday"],
            "hours": [6], "minutes": [30]}}}]}}
  ]
}
"""

SETTING: Final = {
    "terraform": """
resource "azurerm_resource_group" "main" {
  name     = "main"
  location = "westeurope"
}
resource "azurerm_linux_virtual_machine_scale_set" "web" {
  name                = "web"
  resource_group_name = azurerm_resource_group.main.name
  location            = "westeurope"
  sku                 = "Standard_D2s_v5"
  instances           = 2
}
resource "azurerm_monitor_autoscale_setting" "web" {
  name                = "web"
  resource_group_name = azurerm_resource_group.main.name
  location            = "westeurope"
  target_resource_id  = azurerm_linux_virtual_machine_scale_set.web.id
  profile {
    name = "default"
    capacity {
      default = 2
      minimum = 2
      maximum = 8
    }
    rule {
      metric_trigger {
        metric_name        = "Percentage CPU"
        metric_resource_id = azurerm_linux_virtual_machine_scale_set.web.id
        time_grain         = "PT1M"
        statistic          = "Average"
        time_window        = "PT10M"
        time_aggregation   = "Average"
        operator           = "GreaterThan"
        threshold          = 75
      }
      scale_action {
        direction = "Increase"
        type      = "ChangeCount"
        value     = "2"
        cooldown  = "PT3M"
      }
    }
    rule {
      metric_trigger {
        metric_name        = "Percentage CPU"
        metric_resource_id = azurerm_linux_virtual_machine_scale_set.web.id
        time_grain         = "PT1M"
        statistic          = "Average"
        time_window        = "PT15M"
        time_aggregation   = "Average"
        operator           = "LessThan"
        threshold          = 25
      }
      scale_action {
        direction = "Decrease"
        type      = "ChangeCount"
        value     = "1"
        cooldown  = "PT6M"
      }
    }
  }
  profile {
    name = "weekend"
    capacity {
      default = 1
      minimum = 1
      maximum = 3
    }
    recurrence {
      timezone = "W. Europe Standard Time"
      days     = ["Saturday", "Sunday"]
      hours    = [6]
      minutes  = [30]
    }
  }
}
""",
    "arm": _ARM_SETTING,
    "bicep": """
resource web 'Microsoft.Compute/virtualMachineScaleSets@2024-07-01' = {
  name: 'web'
  location: 'westeurope'
  sku: { name: 'Standard_D2s_v5', capacity: 2 }
  properties: { virtualMachineProfile: { osProfile: { linuxConfiguration: {} } } }
}
resource setting 'Microsoft.Insights/autoscaleSettings@2022-10-01' = {
  name: 'web'
  location: 'westeurope'
  properties: {
    enabled: true
    targetResourceUri: web.id
    profiles: [
      {
        name: 'default'
        capacity: { minimum: '2', maximum: '8', default: '2' }
        rules: [
          {
            metricTrigger: {
              metricName: 'Percentage CPU'
              metricResourceUri: web.id
              timeGrain: 'PT1M'
              statistic: 'Average'
              timeWindow: 'PT10M'
              timeAggregation: 'Average'
              operator: 'GreaterThan'
              threshold: 75
            }
            scaleAction: {
              direction: 'Increase'
              type: 'ChangeCount'
              value: '2'
              cooldown: 'PT3M'
            }
          }
          {
            metricTrigger: {
              metricName: 'Percentage CPU'
              metricResourceUri: web.id
              timeGrain: 'PT1M'
              statistic: 'Average'
              timeWindow: 'PT15M'
              timeAggregation: 'Average'
              operator: 'LessThan'
              threshold: 25
            }
            scaleAction: {
              direction: 'Decrease'
              type: 'ChangeCount'
              value: '1'
              cooldown: 'PT6M'
            }
          }
        ]
      }
      {
        name: 'weekend'
        capacity: { minimum: '1', maximum: '3', default: '1' }
        rules: []
        recurrence: {
          frequency: 'Week'
          schedule: {
            timeZone: 'W. Europe Standard Time'
            days: ['Saturday', 'Sunday']
            hours: [6]
            minutes: [30]
          }
        }
      }
    ]
  }
}
""",
    "ansible": """
- hosts: localhost
  connection: local
  tasks:
    - azure.azcollection.azure_rm_virtualmachinescaleset:
        resource_group: main
        name: web
        location: westeurope
        vm_size: Standard_D2s_v5
        capacity: 2
    - azure.azcollection.azure_rm_autoscale:
        resource_group: main
        name: web
        location: westeurope
        target: {name: web, types: virtualMachineScaleSets, namespace: Microsoft.Compute}
        enabled: true
        profiles:
          - name: default
            count: 2
            min_count: 2
            max_count: 8
            rules:
              - {metric_name: Percentage CPU, time_grain: 1, statistic: Average, time_window: 10,
                 time_aggregation: Average, operator: GreaterThan, threshold: 75,
                 direction: Increase, type: ChangeCount, value: 2, cooldown: 3}
              - {metric_name: Percentage CPU, time_grain: 1, statistic: Average, time_window: 15,
                 time_aggregation: Average, operator: LessThan, threshold: 25,
                 direction: Decrease, type: ChangeCount, value: 1, cooldown: 6}
          - name: weekend
            count: 1
            min_count: 1
            max_count: 3
            recurrence_frequency: Week
            recurrence_timezone: W. Europe Standard Time
            recurrence_days: [Saturday, Sunday]
            recurrence_hours: [6]
            recurrence_mins: [30]
""",
}

APP: Final = {
    "terraform": """
resource "azurerm_container_app" "web" {
  name          = "web"
  revision_mode = "Single"
  template {
    min_replicas = 0
    max_replicas = 9
    container {
      name   = "web"
      image  = "web:1"
      cpu    = 0.5
      memory = "1Gi"
    }
    http_scale_rule {
      name                = "http"
      concurrent_requests = "40"
    }
    custom_scale_rule {
      name             = "cpu"
      custom_rule_type = "cpu"
      metadata         = { type = "Utilization", value = "70" }
    }
  }
}
""",
    "bicep": """
resource web 'Microsoft.App/containerApps@2024-03-01' = {
  name: 'web'
  location: 'westeurope'
  properties: {
    template: {
      containers: [
        { name: 'web', image: 'web:1', resources: { cpu: json('0.5'), memory: '1Gi' } }
      ]
      scale: {
        minReplicas: 0
        maxReplicas: 9
        rules: [
          { name: 'http', http: { metadata: { concurrentRequests: '40' } } }
          { name: 'cpu', custom: { type: 'cpu', metadata: { type: 'Utilization', value: '70' } } }
        ]
      }
    }
  }
}
""",
}

# Kubernetes ---------------------------------------------------------------------------------------

DEPLOYMENT: Final = """
apiVersion: apps/v1
kind: Deployment
metadata: {name: web, namespace: shop}
spec:
  replicas: 2
  selector: {matchLabels: {app: web}}
  template:
    metadata: {labels: {app: web}}
    spec:
      containers:
        - name: web
          image: web:1
          resources: {requests: {cpu: 250m, memory: 256Mi}, limits: {cpu: 500m}}
"""
_HPA: Final = """
apiVersion: autoscaling/v2
kind: HorizontalPodAutoscaler
metadata: {name: web, namespace: shop}
spec:
  scaleTargetRef: {apiVersion: apps/v1, kind: Deployment, name: web}
  minReplicas: %s
  maxReplicas: 30
  metrics:
    - type: Resource
      resource: {name: cpu, target: {type: Utilization, averageUtilization: 65}}
    - type: Pods
      pods:
        metric: {name: http_requests_per_second}
        target: {type: AverageValue, averageValue: "150"}
  behavior:
    scaleUp:
      stabilizationWindowSeconds: 30
      policies:
        - {type: Pods, value: 2, periodSeconds: 60}
        - {type: Percent, value: 50, periodSeconds: 30}
      selectPolicy: Min
    scaleDown:
      stabilizationWindowSeconds: 600
      policies: [{type: Percent, value: 10, periodSeconds: 60}]
"""
_HPA_BODY: Final = """
  spec {
    min_replicas = 3
    max_replicas = 30
    scale_target_ref {
      api_version = "apps/v1"
      kind        = "Deployment"
      name        = "web"
    }
    metric {
      type = "Resource"
      resource {
        name = "cpu"
        target {
          type                = "Utilization"
          average_utilization = 65
        }
      }
    }
    metric {
      type = "Pods"
      pods {
        metric { name = "http_requests_per_second" }
        target {
          type          = "AverageValue"
          average_value = "150"
        }
      }
    }
    behavior {
      scale_up {
        stabilization_window_seconds = 30
        select_policy                = "Min"
        policy {
          type           = "Pods"
          value          = 2
          period_seconds = 60
        }
        policy {
          type           = "Percent"
          value          = 50
          period_seconds = 30
        }
      }
      scale_down {
        stabilization_window_seconds = 600
        policy {
          type           = "Percent"
          value          = 10
          period_seconds = 60
        }
      }
    }
  }
}
"""

HPA: Final = {
    "yaml": DEPLOYMENT + "---" + _HPA % 3,
    "helm": "",
    "terraform": """
resource "kubernetes_deployment" "web" {
  metadata {
    name      = "web"
    namespace = "shop"
  }
  spec {
    replicas = 2
    selector { match_labels = { app = "web" } }
    template {
      metadata { labels = { app = "web" } }
      spec {
        container {
          name  = "web"
          image = "web:1"
          resources {
            requests = { cpu = "250m", memory = "256Mi" }
            limits   = { cpu = "500m" }
          }
        }
      }
    }
  }
}
resource "kubernetes_horizontal_pod_autoscaler_v2" "web" {
  metadata {
    name      = "web"
    namespace = "shop"
  }"""
    + _HPA_BODY,
}
HELM: Final = {
    "Chart.yaml": "apiVersion: v2\nname: web\nversion: 1.0.0\n",
    "values.yaml": "autoscaling: {min: 3}\n",
    "templates/deployment.yaml": DEPLOYMENT,
    "templates/hpa.yaml": _HPA % "{{ .Values.autoscaling.min }}",
}

ALL_FORMATS: Final = {
    "aws-target-tracking": ("aws_autoscaling_group", TRACKING),
    "aws-steps": ("aws_autoscaling_group", STEPS),
    "aws-simple": ("aws_autoscaling_group", SIMPLE),
    "aws-schedule": ("aws_autoscaling_group", SCHEDULE),
    "aws-ecs": ("aws_ecs_service", ECS),
    "google-mig": ("google_compute_instance_group_manager", MIG),
    "azure-setting": ("azurerm_linux_virtual_machine_scale_set", SETTING),
    "azure-container-app": ("azurerm_container_app", APP),
    "kubernetes-hpa": ("kubernetes_deployment", HPA),
}
"""Name to the scaled type and the same stack in every format."""
