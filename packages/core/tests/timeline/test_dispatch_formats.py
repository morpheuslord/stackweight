"""The settings of a balancer mean the same in every format they can be written in."""

from __future__ import annotations

from pathlib import Path

import pytest
from support.platform_prices import catalog

from stackweight.graph.build import build_graph
from stackweight.parsers.base import ParseOptions
from stackweight.parsers.registry import parse_stack
from stackweight.timeline.dispatch import Dispatch
from stackweight.timeline.dispatch_rules import dispatch_of
from stackweight.timeline.links import Links

TERRAFORM = """
resource "aws_subnet" "a" {
  vpc_id            = "vpc-1"
  cidr_block        = "10.0.0.0/24"
  availability_zone = "eu-west-1a"
}
resource "aws_subnet" "b" {
  vpc_id            = "vpc-1"
  cidr_block        = "10.0.1.0/24"
  availability_zone = "eu-west-1b"
}
resource "aws_lb" "front" {
  name    = "front"
  subnets = [aws_subnet.a.id, aws_subnet.b.id]
}
resource "aws_lb_target_group" "web" {
  port                          = 80
  protocol                      = "HTTP"
  vpc_id                        = "vpc-1"
  load_balancing_algorithm_type = "least_outstanding_requests"
  deregistration_delay          = 20
  health_check {
    interval            = 10
    unhealthy_threshold = 3
  }
}
resource "aws_lb_listener" "http" {
  load_balancer_arn = aws_lb.front.arn
  port              = 80
  default_action {
    type             = "forward"
    target_group_arn = aws_lb_target_group.web.arn
  }
}
resource "aws_autoscaling_group" "web" {
  min_size            = 2
  max_size            = 6
  desired_capacity    = 4
  vpc_zone_identifier = [aws_subnet.a.id, aws_subnet.b.id]
  target_group_arns   = [aws_lb_target_group.web.arn]
}
"""
CLOUDFORMATION = """
AWSTemplateFormatVersion: "2010-09-09"
Resources:
  A:
    Type: AWS::EC2::Subnet
    Properties: {VpcId: vpc-1, CidrBlock: 10.0.0.0/24, AvailabilityZone: eu-west-1a}
  B:
    Type: AWS::EC2::Subnet
    Properties: {VpcId: vpc-1, CidrBlock: 10.0.1.0/24, AvailabilityZone: eu-west-1b}
  Front:
    Type: AWS::ElasticLoadBalancingV2::LoadBalancer
    Properties: {Type: application, Subnets: [!Ref A, !Ref B]}
  Group:
    Type: AWS::ElasticLoadBalancingV2::TargetGroup
    Properties:
      Port: 80
      Protocol: HTTP
      VpcId: vpc-1
      HealthCheckIntervalSeconds: 10
      UnhealthyThresholdCount: 3
      TargetGroupAttributes:
        - {Key: load_balancing.algorithm.type, Value: least_outstanding_requests}
        - {Key: deregistration_delay.timeout_seconds, Value: "20"}
  Http:
    Type: AWS::ElasticLoadBalancingV2::Listener
    Properties:
      LoadBalancerArn: !Ref Front
      Port: 80
      Protocol: HTTP
      DefaultActions: [{Type: forward, TargetGroupArn: !Ref Group}]
  Web:
    Type: AWS::AutoScaling::AutoScalingGroup
    Properties:
      MinSize: "2"
      MaxSize: "6"
      DesiredCapacity: "4"
      VPCZoneIdentifier: [!Ref A, !Ref B]
      TargetGroupARNs: [!Ref Group]
"""
ANSIBLE = """
- hosts: localhost
  tasks:
    - name: Group of targets
      community.aws.elb_target_group:
        name: web
        protocol: http
        port: 80
        vpc_id: vpc-1
        state: present
        health_check_interval: 10
        unhealthy_threshold_count: 3
        deregistration_delay_timeout: 20
        load_balancing_algorithm_type: least_outstanding_requests
    - name: Server
      amazon.aws.ec2_instance:
        name: web
        instance_type: m6i.large
        availability_zone: eu-west-1a
        state: running
      register: web
    - name: Register the server
      community.aws.elb_target:
        target_group_name: web
        target_id: "{{ web.instance_ids[0] }}"
        state: present
"""


def read(folder: Path, kind: str) -> Dispatch:
    graph = build_graph(parse_stack(folder, ParseOptions()), catalog())
    address = next(a for a, r in graph.resources.items() if r.type == kind)
    found = dispatch_of([address], Links(graph), 4)
    assert found is not None
    return found


@pytest.mark.parametrize(
    ("name", "text", "zones"),
    [
        ("main.tf", TERRAFORM, {"eu-west-1a": 2, "eu-west-1b": 2}),
        ("template.yaml", CLOUDFORMATION, {"eu-west-1a": 2, "eu-west-1b": 2}),
        ("site.yml", ANSIBLE, {"eu-west-1a": 4}),
    ],
)
def test_a_target_group(tmp_path: Path, name: str, text: str, zones: dict[str, float]) -> None:
    (tmp_path / name).write_text(text)
    found = read(tmp_path, "aws_autoscaling_group" if len(zones) > 1 else "aws_instance")
    assert (found.name, found.algorithm) == ("application load balancer", "least_requests")
    assert found.drain == 20
    assert found.health is not None
    assert (found.health.every, found.health.fails_after) == (10, 3)
    assert dict(found.zones) == zones


AZURE_TERRAFORM = """
resource "azurerm_lb" "front" {
  name                = "front"
  location            = "westeurope"
  resource_group_name = "shop"
  sku                 = "Standard"
}
resource "azurerm_lb_backend_address_pool" "web" {
  name            = "web"
  loadbalancer_id = azurerm_lb.front.id
}
resource "azurerm_lb_probe" "http" {
  name                = "http"
  loadbalancer_id     = azurerm_lb.front.id
  port                = 80
  interval_in_seconds = 5
  number_of_probes    = 3
}
resource "azurerm_lb_rule" "http" {
  name                           = "http"
  loadbalancer_id                = azurerm_lb.front.id
  protocol                       = "Tcp"
  frontend_port                  = 80
  backend_port                   = 80
  frontend_ip_configuration_name = "ip"
  backend_address_pool_ids       = [azurerm_lb_backend_address_pool.web.id]
  probe_id                       = azurerm_lb_probe.http.id
  load_distribution              = "SourceIP"
}
resource "azurerm_linux_virtual_machine_scale_set" "web" {
  name                = "web"
  resource_group_name = "shop"
  location            = "westeurope"
  sku                 = "Standard_D2s_v5"
  instances           = 4
  network_interface {
    name    = "nic"
    primary = true
    ip_configuration {
      name                                   = "internal"
      primary                                = true
      load_balancer_backend_address_pool_ids = [azurerm_lb_backend_address_pool.web.id]
    }
  }
}
"""
BICEP = """
resource front 'Microsoft.Network/loadBalancers@2023-04-01' = {
  name: 'front'
  location: 'westeurope'
  sku: { name: 'Standard' }
  properties: {
    frontendIPConfigurations: [{ name: 'ip', properties: {} }]
    backendAddressPools: [{ name: 'web' }]
    probes: [{
      name: 'http'
      properties: { protocol: 'Tcp', port: 80, intervalInSeconds: 5, numberOfProbes: 3 }
    }]
    loadBalancingRules: [{
      name: 'http'
      properties: {
        protocol: 'Tcp'
        frontendPort: 80
        backendPort: 80
        loadDistribution: 'SourceIP'
        frontendIPConfiguration: {
          id: resourceId('Microsoft.Network/loadBalancers/frontendIPConfigurations', 'front', 'ip')
        }
        backendAddressPool: {
          id: resourceId('Microsoft.Network/loadBalancers/backendAddressPools', 'front', 'web')
        }
        probe: { id: resourceId('Microsoft.Network/loadBalancers/probes', 'front', 'http') }
      }
    }]
  }
}
resource web 'Microsoft.Compute/virtualMachineScaleSets@2023-07-01' = {
  name: 'web'
  location: 'westeurope'
  sku: { name: 'Standard_D2s_v5', capacity: 4 }
  dependsOn: [front]
  properties: {
    virtualMachineProfile: {
      osProfile: { computerNamePrefix: 'web', adminUsername: 'a', linuxConfiguration: {} }
      storageProfile: { osDisk: { createOption: 'FromImage', osType: 'Linux' } }
      networkProfile: {
        networkInterfaceConfigurations: [{
          name: 'nic'
          properties: {
            primary: true
            ipConfigurations: [{
              name: 'internal'
              properties: {
                loadBalancerBackendAddressPools: [{
                  id: resourceId(
                    'Microsoft.Network/loadBalancers/backendAddressPools', 'front', 'web')
                }]
              }
            }]
          }
        }]
      }
    }
  }
}
"""


@pytest.mark.parametrize(("name", "text"), [("main.tf", AZURE_TERRAFORM), ("main.bicep", BICEP)])
def test_an_azure_load_balancer(tmp_path: Path, name: str, text: str) -> None:
    (tmp_path / name).write_text(text)
    found = read(tmp_path, "azurerm_linux_virtual_machine_scale_set")
    assert (found.name, found.algorithm, found.sticky) == ("Azure Load Balancer", "hash", 600)
    assert found.health is not None
    assert (found.health.every, found.health.fails_after) == (5, 3)


PODS_IN_TERRAFORM = """
resource "kubernetes_deployment" "api" {
  metadata { name = "api" }
  spec {
    replicas = 4
    selector { match_labels = { app = "api" } }
    template {
      metadata { labels = { app = "api" } }
      spec {
        termination_grace_period_seconds = 45
        container {
          name  = "api"
          image = "api:1"
          readiness_probe {
            http_get { path = "/" }
            period_seconds    = 5
            failure_threshold = 2
          }
        }
      }
    }
  }
}
resource "kubernetes_service" "api" {
  metadata { name = "api" }
  spec {
    selector         = { app = "api" }
    session_affinity = "ClientIP"
    port { port = 80 }
  }
}
resource "kubernetes_ingress_v1" "front" {
  metadata {
    name        = "front"
    annotations = { "nginx.ingress.kubernetes.io/load-balance" = "ewma" }
  }
  spec {
    ingress_class_name = "nginx"
    rule {
      http {
        path {
          path = "/"
          backend {
            service {
              name = "api"
              port { number = 80 }
            }
          }
        }
      }
    }
  }
}
"""


def test_pods_written_in_terraform(tmp_path: Path) -> None:
    text = PODS_IN_TERRAFORM
    (tmp_path / "main.tf").write_text(text)
    found = read(tmp_path, "kubernetes_deployment")
    assert (found.name, found.algorithm, found.drain) == ("ingress-nginx", "two_choices", 45)
    assert found.health is not None
    assert (found.health.every, found.health.fails_after) == (5, 2)
    (tmp_path / "main.tf").write_text(text[: text.index('resource "kubernetes_ingress_v1"')])
    alone = read(tmp_path, "kubernetes_deployment")
    assert (alone.name, alone.algorithm) == ("Kubernetes Service", "hash")


def test_checks_in_a_playbook_without_an_interval(tmp_path: Path) -> None:
    text = ANSIBLE.replace("        health_check_interval: 10\n", "")
    (tmp_path / "site.yml").write_text(text)
    found = read(tmp_path, "aws_instance")
    assert found.health is not None
    assert (found.health.every, found.health.fails_after) == (30, 3)


CLASSIC = """
Resources:
  Old:
    Type: AWS::ElasticLoadBalancing::LoadBalancer
    Properties:
      AvailabilityZones: [eu-west-1a]
      Listeners:
        - {InstancePort: "80", LoadBalancerPort: "80", Protocol: HTTP, PolicyNames: [stay]}
      LBCookieStickinessPolicy: [{PolicyName: stay, CookieExpirationPeriod: "120"}]
  Web:
    Type: AWS::AutoScaling::AutoScalingGroup
    Properties:
      MinSize: "2"
      MaxSize: "6"
      AvailabilityZones: [eu-west-1a]
      LoadBalancerNames: [!Ref Old]
"""


def test_a_classic_load_balancer_whose_clients_stay(tmp_path: Path) -> None:
    (tmp_path / "template.yaml").write_text(CLASSIC)
    found = read(tmp_path, "aws_autoscaling_group")
    assert (found.name, found.sticky) == ("classic load balancer", 120)
