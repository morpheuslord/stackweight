"""The stacks of matrix 6 in every format: groups that scale, their balancers and their values.

Every group has the same size, so that one hand calculation serves all: an instance of two CPUs
does eight requests a second of 250 ms, and starts with two of them.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from typing import Any, Final

from support.azure import arm

__all__ = [
    "ansible_group",
    "ansible_mig",
    "bicep_scale_set",
    "cdk",
    "deployment",
    "eks",
    "fargate",
    "group",
    "group_template",
    "helm",
    "hpa",
    "kustomize",
    "mig",
    "scale_set",
    "scale_set_arm",
    "tracking",
]

type Files = dict[str, str | dict[str, Any]]

_ZONES: Final = ("ap-south-1a", "ap-south-1b")

# -- AWS -----------------------------------------------------------------------------------------


def group(
    policies: str = "",
    *,
    name: str = "web",
    least: int = 2,
    most: int = 10,
    inside: str = "",
    provider: bool = True,
    launch: str = "",
) -> str:
    """Return an Auto Scaling group of m6i.large with one-minute metrics."""
    head = 'provider "aws" { region = "ap-south-1" }\n' if provider else ""
    template = (
        launch
        or f"""
  launch_template {{
    id = aws_launch_template.{name}.id
  }}"""
    )
    return f"""{head}
resource "aws_launch_template" "{name}" {{
  name          = "{name}"
  image_id      = "ami-0abc"
  instance_type = "m6i.large"
  monitoring {{ enabled = true }}
}}
resource "aws_autoscaling_group" "{name}" {{
  name                      = "{name}"
  min_size                  = {least}
  desired_capacity          = {least}
  max_size                  = {most}
  availability_zones        = ["{_ZONES[0]}", "{_ZONES[1]}"]
  default_instance_warmup   = 300
  health_check_grace_period = 60
  {inside}{template}
}}
{policies}
"""


def tracking(metric: str, target: object, name: str = "track", group_: str = "web") -> str:
    """Return a target tracking policy on one of AWS's own metrics."""
    label = (
        '\n      resource_label         = "app/shop/1/targetgroup/web/2"'
        if metric.startswith("ALB")
        else ""
    )
    return f"""
resource "aws_autoscaling_policy" "{name}" {{
  name                   = "{name}"
  autoscaling_group_name = aws_autoscaling_group.{group_}.name
  policy_type            = "TargetTrackingScaling"
  target_tracking_configuration {{
    target_value = {target}
    predefined_metric_specification {{
      predefined_metric_type = "{metric}"{label}
    }}
  }}
}}
"""


def alarm(name: str, over: bool, threshold: float, points: int, policy: str) -> str:
    """Return a CloudWatch alarm on the group's CPU that runs a policy."""
    compare = "GreaterThanOrEqualToThreshold" if over else "LessThanOrEqualToThreshold"
    return f"""
resource "aws_cloudwatch_metric_alarm" "{name}" {{
  alarm_name          = "{name}"
  namespace           = "AWS/EC2"
  metric_name         = "CPUUtilization"
  statistic           = "Average"
  period              = 60
  evaluation_periods  = {points}
  comparison_operator = "{compare}"
  threshold           = {threshold}
  dimensions          = {{ AutoScalingGroupName = aws_autoscaling_group.web.name }}
  alarm_actions       = [aws_autoscaling_policy.{policy}.arn]
}}
"""


def step_policies(steps: tuple[tuple[float, float], ...], under: float, remove: int = 1) -> str:
    """Return step scaling: ``steps`` are ``(from this CPU, add)``."""
    base = steps[0][0]
    blocks = ""
    for n, (above, add) in enumerate(steps):
        upper = f"\n    metric_interval_upper_bound = {steps[n + 1][0] - base}" if n + 1 < len(
            steps) else ""  # fmt: skip
        blocks += f"""
  step_adjustment {{
    scaling_adjustment          = {add}
    metric_interval_lower_bound = {above - base}{upper}
  }}"""
    return (
        f"""
resource "aws_autoscaling_policy" "out" {{
  name                      = "out"
  autoscaling_group_name    = aws_autoscaling_group.web.name
  policy_type               = "StepScaling"
  adjustment_type           = "ChangeInCapacity"
  estimated_instance_warmup = 300{blocks}
}}
resource "aws_autoscaling_policy" "in" {{
  name                   = "in"
  autoscaling_group_name = aws_autoscaling_group.web.name
  policy_type            = "StepScaling"
  adjustment_type        = "ChangeInCapacity"
  step_adjustment {{
    scaling_adjustment          = {-remove}
    metric_interval_upper_bound = 0
  }}
}}
"""
        + alarm("busy", True, base, 2, "out")
        + alarm("idle", False, under, 5, "in")
    )


def simple_policies(above: float, add: int, under: float, cooldown: int) -> str:
    """Return simple scaling policies with a cooldown."""
    return "".join(
        f"""
resource "aws_autoscaling_policy" "{name}" {{
  name                   = "{name}"
  autoscaling_group_name = aws_autoscaling_group.web.name
  policy_type            = "SimpleScaling"
  adjustment_type        = "ChangeInCapacity"
  scaling_adjustment     = {change}
  cooldown               = {cooldown}
}}
"""
        for name, change in (("out", add), ("in", -1))
    ) + alarm("busy", True, above, 2, "out") + alarm("idle", False, under, 5, "in")  # fmt: skip


def scheduled(name: str, cron: str, least: int, most: int, count: int | None) -> str:
    """Return a scheduled action."""
    desired = -1 if count is None else count
    return f"""
resource "aws_autoscaling_schedule" "{name}" {{
  scheduled_action_name  = "{name}"
  autoscaling_group_name = aws_autoscaling_group.web.name
  recurrence             = "{cron}"
  time_zone              = "Etc/UTC"
  min_size               = {least}
  max_size               = {most}
  desired_capacity       = {desired}
}}
"""


def balancer(
    *,
    kind: str = "application",
    targets: str = "",
    listener: str = "",
    names: tuple[str, ...] = ("web",),
) -> str:
    """Return a load balancer in two zones, a target group per name and a listener."""
    alb = kind == "application"
    protocol, port = ("HTTP", 80) if alb else ("TCP", 80)
    default = f"""
  default_action {{
    type             = "forward"
    target_group_arn = aws_lb_target_group.{names[0]}.arn
  }}"""
    text = f"""
resource "aws_vpc" "main" {{ cidr_block = "10.0.0.0/16" }}
resource "aws_subnet" "a" {{
  vpc_id            = aws_vpc.main.id
  cidr_block        = "10.0.1.0/24"
  availability_zone = "{_ZONES[0]}"
}}
resource "aws_subnet" "b" {{
  vpc_id            = aws_vpc.main.id
  cidr_block        = "10.0.2.0/24"
  availability_zone = "{_ZONES[1]}"
}}
resource "aws_lb" "shop" {{
  name               = "shop"
  load_balancer_type = "{kind}"
  subnets            = [aws_subnet.a.id, aws_subnet.b.id]
}}
resource "aws_lb_listener" "shop" {{
  load_balancer_arn = aws_lb.shop.arn
  port              = {port}
  protocol          = "{protocol}"{listener or default}
}}
"""
    for name in names:
        text += f"""
resource "aws_lb_target_group" "{name}" {{
  name     = "{name}"
  port     = 8080
  protocol = "{protocol}"
  vpc_id   = aws_vpc.main.id
  {targets}
}}
"""
    return text


def behind(name: str = "web") -> str:
    """Return the line that puts a group behind its target group."""
    return f"target_group_arns = [aws_lb_target_group.{name}.arn]\n  "


def group_template(
    policies: Mapping[str, Any], *, parameters: bool = True, more: Mapping[str, Any] | None = None
) -> dict[str, Any]:
    """Return the group as a CloudFormation template; its bounds are parameters."""
    least: Any = {"Ref": "MinSize"} if parameters else 2
    most: Any = {"Ref": "MaxSize"} if parameters else 10
    template: dict[str, Any] = {
        "AWSTemplateFormatVersion": "2010-09-09",
        "Resources": {
            "Launch": {
                "Type": "AWS::EC2::LaunchTemplate",
                "Properties": {
                    "LaunchTemplateData": {
                        "ImageId": "ami-0abc",
                        "InstanceType": "m6i.large",
                        "Monitoring": {"Enabled": True},
                    }
                },
            },
            "Web": {
                "Type": "AWS::AutoScaling::AutoScalingGroup",
                "Properties": {
                    "MinSize": least,
                    "MaxSize": most,
                    "DesiredCapacity": least,
                    "DefaultInstanceWarmup": 300,
                    "AvailabilityZones": list(_ZONES),
                    "LaunchTemplate": {
                        "LaunchTemplateId": {"Ref": "Launch"},
                        "Version": {"Fn::GetAtt": ["Launch", "LatestVersionNumber"]},
                    },
                    **(more or {}),
                },
            },
            **policies,
        },
    }
    if parameters:
        template["Parameters"] = {
            "MinSize": {"Type": "Number", "Default": 1},
            "MaxSize": {"Type": "Number", "Default": 1},
        }
    return template


def tracking_resource(metric: str, target: float) -> dict[str, Any]:
    """Return a target tracking policy for a template."""
    spec: dict[str, Any] = {"PredefinedMetricType": metric}
    if metric.startswith("ALB"):
        spec["ResourceLabel"] = "app/shop/1/targetgroup/web/2"
    return {
        "Type": "AWS::AutoScaling::ScalingPolicy",
        "Properties": {
            "AutoScalingGroupName": {"Ref": "Web"},
            "PolicyType": "TargetTrackingScaling",
            "TargetTrackingConfiguration": {
                "TargetValue": target,
                "PredefinedMetricSpecification": spec,
            },
        },
    }


def step_resources() -> dict[str, Any]:
    """Return step scaling that adds at 55% and removes at 45%, so it flaps."""

    def policy(change: int, bound: str) -> dict[str, Any]:
        step = {"ScalingAdjustment": change, bound: 0}
        return {
            "Type": "AWS::AutoScaling::ScalingPolicy",
            "Properties": {
                "AutoScalingGroupName": {"Ref": "Web"},
                "PolicyType": "StepScaling",
                "AdjustmentType": "ChangeInCapacity",
                "EstimatedInstanceWarmup": 300,
                "StepAdjustments": [step],
            },
        }

    def alarm_(compare: str, threshold: float, points: int, action: str) -> dict[str, Any]:
        return {
            "Type": "AWS::CloudWatch::Alarm",
            "Properties": {
                "Namespace": "AWS/EC2",
                "MetricName": "CPUUtilization",
                "Statistic": "Average",
                "Period": 60,
                "EvaluationPeriods": points,
                "ComparisonOperator": compare,
                "Threshold": threshold,
                "Dimensions": [{"Name": "AutoScalingGroupName", "Value": {"Ref": "Web"}}],
                "AlarmActions": [{"Ref": action}],
            },
        }

    return {
        "Out": policy(1, "MetricIntervalLowerBound"),
        "In": policy(-1, "MetricIntervalUpperBound"),
        "Busy": alarm_("GreaterThanOrEqualToThreshold", 55, 2, "Out"),
        "Idle": alarm_("LessThanOrEqualToThreshold", 45, 5, "In"),
    }


def with_parameters(template: dict[str, Any], env: str, values: Mapping[str, Any]) -> Files:
    """Return a template and the parameter file of an environment."""
    listed = [{"ParameterKey": k, "ParameterValue": str(v)} for k, v in values.items()]
    return {
        "infra/web.json": template,
        f"infra/parameters/{env}.json": json.dumps(listed, indent=2),
    }


def cdk(template: dict[str, Any]) -> Files:
    """Return what ``cdk synth`` leaves for a template."""
    return {
        "infra/cdk.json": {"app": "node app.js"},
        "infra/cdk.out/manifest.json": {
            "version": "48.0.0",
            "artifacts": {
                "Shop": {
                    "type": "aws:cloudformation:stack",
                    "environment": "aws://123456789012/ap-south-1",
                    "properties": {"templateFile": "Shop.template.json"},
                }
            },
        },
        "infra/cdk.out/Shop.template.json": template,
    }


def ansible_group() -> str:
    """Return the group and its policy as a playbook."""
    return """
- hosts: localhost
  gather_facts: false
  module_defaults:
    group/aws: {region: ap-south-1}
  tasks:
    - name: Launch
      amazon.aws.ec2_launch_template:
        name: web
        image_id: ami-0abc
        instance_type: m6i.large
        monitoring: {enabled: true}
    - name: Web
      amazon.aws.autoscaling_group:
        name: web
        launch_template: {launch_template_name: web}
        min_size: "{{ web_min }}"
        max_size: "{{ web_max }}"
        desired_capacity: "{{ web_min }}"
        default_instance_warmup: 300
        availability_zones: [ap-south-1a, ap-south-1b]
    - name: Track
      community.aws.autoscaling_policy:
        name: track
        asg_name: web
        policy_type: TargetTrackingScaling
        estimated_instance_warmup: 300
        target_tracking_config:
          predefined_metric_spec: {predefined_metric_type: ASGAverageCPUUtilization}
          target_value: 50
"""


def fargate(policy: str, *, inside: str = "", most: int = 10, provider: bool = True) -> str:
    """Return an ECS service of one-CPU Fargate tasks in us-east-1 that may scale."""
    head = 'provider "aws" { region = "us-east-1" }' if provider else ""
    return f"""{head}
resource "aws_ecs_cluster" "shop" {{ name = "shop" }}
resource "aws_ecs_task_definition" "web" {{
  family                   = "web"
  requires_compatibilities = ["FARGATE"]
  network_mode             = "awsvpc"
  cpu                      = 1024
  memory                   = 2048
  container_definitions    = jsonencode([{{ name = "web", image = "web:1", essential = true }}])
}}
resource "aws_ecs_service" "web" {{
  name            = "web"
  cluster         = aws_ecs_cluster.shop.id
  task_definition = aws_ecs_task_definition.web.arn
  launch_type     = "FARGATE"
  desired_count   = 2
  {inside}
}}
resource "aws_appautoscaling_target" "web" {{
  service_namespace  = "ecs"
  scalable_dimension = "ecs:service:DesiredCount"
  resource_id        = "service/${{aws_ecs_cluster.shop.name}}/${{aws_ecs_service.web.name}}"
  min_capacity       = 2
  max_capacity       = {most}
}}
{policy}
"""


def ecs_policy(metric: str, target: float, cooldown_in: int = 300, cooldown_out: int = 240) -> str:
    """Return target tracking for the service."""
    return f"""
resource "aws_appautoscaling_policy" "web" {{
  name               = "web"
  policy_type        = "TargetTrackingScaling"
  service_namespace  = aws_appautoscaling_target.web.service_namespace
  scalable_dimension = aws_appautoscaling_target.web.scalable_dimension
  resource_id        = aws_appautoscaling_target.web.resource_id
  target_tracking_scaling_policy_configuration {{
    target_value       = {target}
    scale_in_cooldown  = {cooldown_in}
    scale_out_cooldown = {cooldown_out}
    predefined_metric_specification {{ predefined_metric_type = "{metric}" }}
  }}
}}
"""


def ecs_scheduled(name: str, hour: int, minute: int, least: int, most: int) -> str:
    """Return a scheduled action of Application Auto Scaling."""
    return f"""
resource "aws_appautoscaling_scheduled_action" "{name}" {{
  name               = "{name}"
  service_namespace  = aws_appautoscaling_target.web.service_namespace
  scalable_dimension = aws_appautoscaling_target.web.scalable_dimension
  resource_id        = aws_appautoscaling_target.web.resource_id
  schedule           = "cron({minute} {hour} * * ? *)"
  timezone           = "Etc/UTC"
  scalable_target_action {{
    min_capacity = {least}
    max_capacity = {most}
  }}
}}
"""


# -- Google --------------------------------------------------------------------------------------


def mig(signals: str, *, least: int = 2, most: int = 10, more: str = "") -> str:
    """Return a managed instance group of e2-standard-2 and its autoscaler."""
    return f"""
provider "google" {{
  project = "shop"
  region  = "us-central1"
}}
resource "google_compute_instance_template" "web" {{
  name         = "web"
  machine_type = "e2-standard-2"
  disk {{
    source_image = "debian-cloud/debian-12"
    disk_size_gb = 10
    disk_type    = "pd-balanced"
  }}
  network_interface {{ network = "default" }}
}}
resource "google_compute_instance_group_manager" "web" {{
  name               = "web"
  base_instance_name = "web"
  zone               = "us-central1-a"
  version {{ instance_template = google_compute_instance_template.web.id }}
}}
resource "google_compute_autoscaler" "web" {{
  name   = "web"
  zone   = "us-central1-a"
  target = google_compute_instance_group_manager.web.id
  autoscaling_policy {{
    min_replicas    = {least}
    max_replicas    = {most}
    cooldown_period = 90
    {signals}
  }}
}}
{more}
"""


def ansible_mig() -> str:
    """Return the same group as a playbook."""
    return """
- hosts: localhost
  gather_facts: false
  tasks:
    - name: Template
      google.cloud.gcp_compute_instance_template:
        name: web
        project: shop
        properties:
          machine_type: e2-standard-2
          disks:
            - auto_delete: true
              boot: true
              initialize_params:
                source_image: projects/debian-cloud/global/images/family/debian-12
                disk_size_gb: 10
                disk_type: pd-balanced
          network_interfaces: [{network: {selfLink: global/networks/default}}]
      register: template
    - name: Web
      google.cloud.gcp_compute_instance_group_manager:
        name: web
        project: shop
        base_instance_name: web
        instance_template: "{{ template }}"
        target_size: 2
        zone: us-central1-a
      register: web
    - name: Scale
      google.cloud.gcp_compute_autoscaler:
        name: web
        project: shop
        zone: us-central1-a
        target: "{{ web }}"
        autoscaling_policy:
          min_num_replicas: 2
          max_num_replicas: 10
          cool_down_period_sec: 90
          cpu_utilization: {utilization_target: 0.5}
"""


# -- Azure ---------------------------------------------------------------------------------------


def _azure_rule(metric: str, over: bool, threshold: float, change: int) -> str:
    return f"""
    rule {{
      metric_trigger {{
        metric_name        = "{metric}"
        metric_resource_id = azurerm_linux_virtual_machine_scale_set.web.id
        time_grain         = "PT1M"
        statistic          = "Average"
        time_window        = "PT5M"
        time_aggregation   = "Average"
        operator           = "{"GreaterThan" if over else "LessThan"}"
        threshold          = {threshold}
      }}
      scale_action {{
        direction = "{"Increase" if over else "Decrease"}"
        type      = "ChangeCount"
        value     = "{change}"
        cooldown  = "PT5M"
      }}
    }}"""


def scale_set(rules: tuple[tuple[str, bool, float, int], ...]) -> str:
    """Return a scale set of Standard_D2s_v5 and one profile of rules, in Terraform."""
    return f"""
provider "azurerm" {{
  features {{}}
}}
resource "azurerm_linux_virtual_machine_scale_set" "web" {{
  name                = "web"
  resource_group_name = "shop"
  location            = "eastus"
  sku                 = "Standard_D2s_v5"
  instances           = 2
  admin_username      = "shop"
  os_disk {{
    caching              = "ReadWrite"
    storage_account_type = "Premium_LRS"
    disk_size_gb         = 128
  }}
  network_interface {{
    name    = "web"
    primary = true
    ip_configuration {{
      name    = "web"
      primary = true
    }}
  }}
}}
resource "azurerm_monitor_autoscale_setting" "web" {{
  name                = "web"
  resource_group_name = "shop"
  location            = "eastus"
  target_resource_id  = azurerm_linux_virtual_machine_scale_set.web.id
  profile {{
    name = "always"
    capacity {{
      default = 2
      minimum = 2
      maximum = 10
    }}{"".join(_azure_rule(*r) for r in rules)}
  }}
}}
"""


_SET_BICEP: Final = """
param least int = 1
param most int = 1
resource web 'Microsoft.Compute/virtualMachineScaleSets@2024-07-01' = {
  name: 'web'
  location: 'eastus'
  sku: { name: 'Standard_D2s_v5', tier: 'Standard', capacity: least }
  properties: {
    orchestrationMode: 'Uniform'
    upgradePolicy: { mode: 'Automatic' }
    virtualMachineProfile: {
      osProfile: { computerNamePrefix: 'web', adminUsername: 'shop' }
      storageProfile: {
        osDisk: {
          createOption: 'FromImage'
          osType: 'Linux'
          diskSizeGB: 128
          managedDisk: { storageAccountType: 'Premium_LRS' }
        }
      }
      networkProfile: {
        networkInterfaceConfigurations: [
          {
            name: 'web'
            properties: { primary: true, ipConfigurations: [{ name: 'web', properties: {} }] }
          }
        ]
      }
    }
  }
}
"""


def _bicep_rule(metric: str, over: bool, threshold: float, change: int) -> str:
    return f"""
      {{
        metricTrigger: {{
          metricName: '{metric}'
          metricResourceUri: web.id
          timeGrain: 'PT1M'
          statistic: 'Average'
          timeWindow: 'PT5M'
          timeAggregation: 'Average'
          operator: '{"GreaterThan" if over else "LessThan"}'
          threshold: {threshold:.0f}
        }}
        scaleAction: {{
          direction: '{"Increase" if over else "Decrease"}'
          type: 'ChangeCount'
          value: '{change}'
          cooldown: 'PT5M'
        }}
      }}"""


def bicep_scale_set(
    rules: tuple[tuple[str, bool, float, int], ...], *, morning: tuple[int, int] | None = None
) -> Files:
    """Return the scale set in Bicep with the values of prod beside it.

    With ``morning`` a profile with at least six instances holds from 7:30 to 9:30 every day.
    """
    listed = "".join(_bicep_rule(*r) for r in rules)
    profiles = f"""
      {{
        name: 'usual'
        capacity: {{ minimum: string(least), maximum: string(most), default: string(least) }}
        rules: [{listed}
        ]
      }}"""
    if morning:
        days = "'Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday', 'Sunday'"
        for name, hour, least in (("morning", morning[0], "'6'"),
                                  ('{"name":"usual","for":"morning"}', morning[1],
                                   "string(least)")):  # fmt: skip
            profiles += f"""
      {{
        name: '{name}'
        capacity: {{ minimum: {least}, maximum: string(most), default: {least} }}
        recurrence: {{
          frequency: 'Week'
          schedule: {{ timeZone: 'UTC', days: [{days}], hours: [{hour}], minutes: [30] }}
        }}
        rules: [{listed}
        ]
      }}"""
    return {
        "infra/main.bicep": _SET_BICEP
        + f"""
resource scale 'Microsoft.Insights/autoscaleSettings@2022-10-01' = {{
  name: 'web'
  location: 'eastus'
  properties: {{
    enabled: true
    targetResourceUri: web.id
    profiles: [{profiles}
    ]
  }}
}}
""",
        "infra/prod.bicepparam": "using './main.bicep'\nparam least = 2\nparam most = 10\n",
    }


def scale_set_arm(rules: tuple[tuple[str, bool, float, int], ...]) -> Files:
    """Return the scale set as an ARM template with the parameter file of prod."""
    web = "[resourceId('Microsoft.Compute/virtualMachineScaleSets', 'web')]"
    template = arm(
        [
            {
                "type": "Microsoft.Compute/virtualMachineScaleSets",
                "apiVersion": "2024-07-01",
                "name": "web",
                "location": "eastus",
                "sku": {
                    "name": "Standard_D2s_v5",
                    "tier": "Standard",
                    "capacity": "[parameters('least')]",
                },
                "properties": {
                    "orchestrationMode": "Uniform",
                    "virtualMachineProfile": {
                        "osProfile": {"computerNamePrefix": "web", "adminUsername": "shop"},
                        "storageProfile": {
                            "osDisk": {
                                "createOption": "FromImage",
                                "osType": "Linux",
                                "diskSizeGB": 128,
                                "managedDisk": {"storageAccountType": "Premium_LRS"},
                            }
                        },
                    },
                },
            },
            {
                "type": "Microsoft.Insights/autoscaleSettings",
                "apiVersion": "2022-10-01",
                "name": "web",
                "location": "eastus",
                "dependsOn": [web],
                "properties": {
                    "enabled": True,
                    "targetResourceUri": web,
                    "profiles": [
                        {
                            "name": "always",
                            "capacity": {
                                "minimum": "[string(parameters('least'))]",
                                "maximum": "[string(parameters('most'))]",
                                "default": "[string(parameters('least'))]",
                            },
                            "rules": [
                                {
                                    "metricTrigger": {
                                        "metricName": metric,
                                        "metricResourceUri": web,
                                        "timeGrain": "PT1M",
                                        "statistic": "Average",
                                        "timeWindow": "PT5M",
                                        "timeAggregation": "Average",
                                        "operator": "GreaterThan" if over else "LessThan",
                                        "threshold": threshold,
                                    },
                                    "scaleAction": {
                                        "direction": "Increase" if over else "Decrease",
                                        "type": "ChangeCount",
                                        "value": str(change),
                                        "cooldown": "PT5M",
                                    },
                                }
                                for metric, over, threshold, change in rules
                            ],
                        }
                    ],
                },
            },
        ]
    )
    template["parameters"] = {
        "least": {"type": "int", "defaultValue": 1},
        "most": {"type": "int", "defaultValue": 1},
    }
    schema = "https://schema.management.azure.com/schemas/2019-04-01/deploymentParameters.json#"
    values = {
        "$schema": schema,
        "contentVersion": "1.0.0.0",
        "parameters": {"least": {"value": 2}, "most": {"value": 10}},
    }
    return {"infra/azuredeploy.json": template, "infra/azuredeploy.parameters.prod.json": values}


# -- Kubernetes ----------------------------------------------------------------------------------


def deployment(
    name: str = "web",
    replicas: object = 2,
    *,
    cpu: str = "500m",
    limit: str = '"1"',
    memory: str = "512Mi",
    more: str = "",
) -> str:
    """Return a Deployment in the namespace shop."""
    return f"""
apiVersion: apps/v1
kind: Deployment
metadata: {{name: {name}, namespace: shop}}
spec:
  replicas: {replicas}
  selector: {{matchLabels: {{app: {name}}}}}
  template:
    metadata: {{labels: {{app: {name}}}}}
    spec:
      {more}
      containers:
        - name: {name}
          image: registry.example.com/{name}:1
          resources:
            requests: {{cpu: {cpu}, memory: {memory}}}
            limits: {{cpu: {limit}, memory: 2Gi}}
"""


def service(name: str = "web", more: str = "") -> str:
    """Return a Service for a Deployment."""
    return f"""
apiVersion: v1
kind: Service
metadata: {{name: {name}, namespace: shop}}
spec: {{selector: {{app: {name}}}, ports: [{{port: 80, targetPort: 8080}}]{more}}}
"""


def cpu_metric(target: object = 60, name: str = "cpu") -> str:
    """Return a Resource metric in percent of the request."""
    return (
        f"{{type: Resource, resource: {{name: {name}, "
        f"target: {{type: Utilization, averageUtilization: {target}}}}}}}"
    )


def hpa(
    metrics: str = "",
    *,
    name: str = "web",
    least: object = 2,
    most: object = 12,
    behavior: str = "",
) -> str:
    """Return a HorizontalPodAutoscaler."""
    way = f"\n  behavior: {behavior}" if behavior else ""
    return f"""
apiVersion: autoscaling/v2
kind: HorizontalPodAutoscaler
metadata: {{name: {name}, namespace: shop}}
spec:
  scaleTargetRef: {{apiVersion: apps/v1, kind: Deployment, name: {name}}}
  minReplicas: {least}
  maxReplicas: {most}
  metrics: [{metrics or cpu_metric()}]{way}
"""


def scaled_object(triggers: str, *, name: str = "web", least: int, most: int = 12) -> str:
    """Return a KEDA ScaledObject."""
    return f"""
apiVersion: keda.sh/v1alpha1
kind: ScaledObject
metadata: {{name: {name}, namespace: shop}}
spec:
  scaleTargetRef: {{name: {name}}}
  minReplicaCount: {least}
  maxReplicaCount: {most}
  pollingInterval: 30
  cooldownPeriod: 300
  triggers:
    {triggers}
"""


def helm(templates: Mapping[str, str], values: str, prod: str) -> Files:
    """Return a chart with the values of development and of prod."""
    return {
        "k8s/Chart.yaml": "apiVersion: v2\nname: web\nversion: 1.0.0\n",
        "k8s/values.yaml": values,
        "k8s/values-prod.yaml": prod,
        **{f"k8s/templates/{name}.yaml": text for name, text in templates.items()},
    }


def kustomize(objects: Mapping[str, str], patches: str) -> Files:
    """Return a base and an overlay for prod that patches the autoscaler."""
    names = ", ".join(f"{n}.yaml" for n in objects)
    return {
        **{f"k8s/base/{name}.yaml": text for name, text in objects.items()},
        "k8s/base/kustomization.yaml": f"resources: [{names}]\n",
        "k8s/overlays/dev/kustomization.yaml": "resources: [../../base]\n",
        "k8s/overlays/prod/kustomization.yaml": f"resources: [../../base]\n{patches}",
    }


def hpa_patch(operations: Mapping[str, str], kind: str = "HorizontalPodAutoscaler") -> str:
    """Return a patch that replaces values of the autoscaler."""
    lines = "".join(
        f"      - op: add\n        path: {path}\n        value: {value}\n"
        for path, value in operations.items()
    )
    return f"patches:\n  - target: {{kind: {kind}, name: web}}\n    patch: |-\n{lines}"


def eks(groups: Mapping[str, tuple[int, int, str]]) -> str:
    """Return a cluster with node groups of m7i.large: ``name: (least, most, zone)``."""
    text = """
provider "aws" { region = "ap-south-1" }
resource "aws_vpc" "main" { cidr_block = "10.0.0.0/16" }
resource "aws_eks_cluster" "shop" {
  name    = "shop"
  version = "1.35"
}
"""
    for n, (name, (least, most, zone)) in enumerate(groups.items()):
        text += f"""
resource "aws_subnet" "{name}" {{
  vpc_id            = aws_vpc.main.id
  cidr_block        = "10.0.{n}.0/24"
  availability_zone = "{zone}"
}}
resource "aws_eks_node_group" "{name}" {{
  cluster_name   = aws_eks_cluster.shop.name
  instance_types = ["m7i.large"]
  subnet_ids     = [aws_subnet.{name}.id]
  scaling_config {{
    min_size     = {least}
    desired_size = {least}
    max_size     = {most}
  }}
}}
"""
    return text
