"""One small system for each cloud, written in every format that can say it.

Every cloud has two web servers of 2 vCPU that share the load, a disk each and a bucket; AWS
also has a database and a queue. The writers below say the same things in each format, so the
bill can be worked out by hand once, from the price list, and must come out of all of them.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from textwrap import dedent
from typing import Any, Final

import yaml

from support.azure import arm

__all__ = ["CLOUDS", "FORMATS", "HOURS", "SYSTEMS", "Bill", "load_text", "system", "write"]

HOURS: Final = Decimal(730)
SERVERS: Final = {"aws": "aws_instance", "azure": "azurerm_linux_virtual_machine"} | {
    "gcp": "google_compute_instance"
}


@dataclass(frozen=True)
class Bill:
    """What a system costs at rest, by hand, and what serves its requests."""

    region: str
    at_rest: Decimal
    server: str
    bucket: str


CLOUDS: Final = {
    # Two m6i.large, two 20 GB gp3 disks, one db.m6i.large with 100 GB of gp3.
    "aws": Bill(
        "ap-south-1",
        2 * HOURS * Decimal("0.101")
        + 2 * 20 * Decimal("0.0912")
        + HOURS * Decimal("0.253")
        + 100 * Decimal("0.131"),
        "aws_instance",
        "aws_s3_bucket",
    ),
    # Two Standard_D2s_v5 with a P10 disk each.
    "azure": Bill(
        "eastus",
        2 * HOURS * Decimal("0.096") + 2 * Decimal("19.71"),
        "azurerm_linux_virtual_machine",
        "azurerm_storage_account",
    ),
    # Two e2-standard-2 (2 vCPU, 8 GiB) with 20 GB of balanced disk each.
    "gcp": Bill(
        "us-central1",
        2 * HOURS * (2 * Decimal("0.02181159") + 8 * Decimal("0.00292353"))
        + 2 * 20 * Decimal("0.1"),
        "google_compute_instance",
        "google_storage_bucket",
    ),
}

type Files = Mapping[str, str | dict[str, Any]]


def _aws_terraform() -> Files:
    return {
        "main.tf": """
        provider "aws" { region = "ap-south-1" }
        resource "aws_instance" "web" {
          count             = 2
          ami               = "ami-0abc"
          instance_type     = "m6i.large"
          availability_zone = "ap-south-1a"
          tags              = { role = "web" }
          root_block_device {
            volume_type = "gp3"
            volume_size = 20
          }
        }
        resource "aws_db_instance" "main" {
          identifier        = "shop"
          engine            = "postgres"
          engine_version    = "17.2"
          instance_class    = "db.m6i.large"
          storage_type      = "gp3"
          allocated_storage = 100
          availability_zone = "ap-south-1a"
        }
        resource "aws_s3_bucket" "media" { bucket = "shop-media" }
        resource "aws_sqs_queue" "jobs" { name = "shop-jobs" }
        """
    }


def _aws_ansible() -> Files:
    return {
        "site.yml": """
        - hosts: localhost
          gather_facts: false
          module_defaults:
            group/aws: {region: ap-south-1}
          tasks:
            - name: Web
              amazon.aws.ec2_instance:
                name: "web-{{ item }}"
                image_id: ami-0abc
                instance_type: m6i.large
                availability_zone: ap-south-1a
                tags: {role: web}
                volumes:
                  - device_name: /dev/xvda
                    ebs: {volume_size: 20, volume_type: gp3}
              loop: [0, 1]
            - name: Main
              amazon.aws.rds_instance:
                id: shop
                engine: postgres
                engine_version: "17.2"
                db_instance_class: db.m6i.large
                storage_type: gp3
                allocated_storage: 100
                availability_zone: ap-south-1a
            - name: Media
              amazon.aws.s3_bucket: {name: shop-media}
            - name: Jobs
              community.aws.sqs_queue: {name: shop-jobs}
        """
    }


def _aws_resources() -> dict[str, Any]:
    server = {
        "Type": "AWS::EC2::Instance",
        "Properties": {
            "ImageId": "ami-0abc",
            "InstanceType": "m6i.large",
            "AvailabilityZone": "ap-south-1a",
            "Tags": [{"Key": "role", "Value": "web"}],
            "BlockDeviceMappings": [
                {"DeviceName": "/dev/xvda", "Ebs": {"VolumeSize": 20, "VolumeType": "gp3"}}
            ],
        },
    }
    return {
        "Web1": server,
        "Web2": server,
        "Main": {
            "Type": "AWS::RDS::DBInstance",
            "Properties": {
                "DBInstanceIdentifier": "shop",
                "Engine": "postgres",
                "EngineVersion": "17.2",
                "DBInstanceClass": "db.m6i.large",
                "StorageType": "gp3",
                "AllocatedStorage": "100",
                "AvailabilityZone": "ap-south-1a",
            },
        },
        "Media": {"Type": "AWS::S3::Bucket", "Properties": {"BucketName": "shop-media"}},
        "Jobs": {"Type": "AWS::SQS::Queue", "Properties": {"QueueName": "shop-jobs"}},
    }


def _aws_cloudformation() -> Files:
    template = {"AWSTemplateFormatVersion": "2010-09-09", "Resources": _aws_resources()}
    return {"shop.yaml": yaml.dump(template, sort_keys=False, Dumper=_NoAliases)}


def _aws_cloudformation_json() -> Files:
    return {"shop.json": {"AWSTemplateFormatVersion": "2010-09-09", "Resources": _aws_resources()}}


def _aws_sam() -> Files:
    template = {
        "AWSTemplateFormatVersion": "2010-09-09",
        "Transform": "AWS::Serverless-2016-10-31",
        "Resources": _aws_resources(),
    }
    return {
        "template.yaml": yaml.dump(template, sort_keys=False, Dumper=_NoAliases),
        "samconfig.toml": '[default.deploy.parameters]\nregion = "ap-south-1"\n',
    }


def _aws_cdk() -> Files:
    return {
        "cdk.json": {"app": "node app.js"},
        "cdk.out/manifest.json": {
            "version": "48.0.0",
            "artifacts": {
                "Shop": {
                    "type": "aws:cloudformation:stack",
                    "environment": "aws://123456789012/ap-south-1",
                    "properties": {"templateFile": "Shop.template.json"},
                }
            },
        },
        "cdk.out/Shop.template.json": {"Resources": _aws_resources()},
    }


class _NoAliases(yaml.SafeDumper):
    def ignore_aliases(self, data: Any) -> bool:
        return True


def _azure_terraform() -> Files:
    return {
        "main.tf": """
        provider "azurerm" {
          features {}
        }
        resource "azurerm_resource_group" "shop" {
          name     = "shop"
          location = "eastus"
        }
        resource "azurerm_linux_virtual_machine" "web" {
          count               = 2
          name                = "web-${count.index}"
          resource_group_name = azurerm_resource_group.shop.name
          location            = azurerm_resource_group.shop.location
          size                = "Standard_D2s_v5"
          admin_username      = "ops"
          tags                = { role = "web" }
          os_disk {
            caching              = "ReadWrite"
            storage_account_type = "Premium_LRS"
            disk_size_gb         = 128
          }
          source_image_reference {
            publisher = "Canonical"
            offer     = "ubuntu-24_04-lts"
            sku       = "server"
            version   = "latest"
          }
        }
        resource "azurerm_storage_account" "media" {
          name                     = "shopmedia"
          resource_group_name      = azurerm_resource_group.shop.name
          location                 = azurerm_resource_group.shop.location
          account_tier             = "Standard"
          account_replication_type = "LRS"
        }
        """
    }


def _azure_ansible() -> Files:
    return {
        "site.yml": """
        - hosts: localhost
          gather_facts: false
          tasks:
            - name: Group
              azure.azcollection.azure_rm_resourcegroup: {name: shop, location: eastus}
            - name: Web
              azure.azcollection.azure_rm_virtualmachine:
                resource_group: shop
                name: "web-{{ item }}"
                vm_size: Standard_D2s_v5
                admin_username: ops
                tags: {role: web}
                managed_disk_type: Premium_LRS
                os_disk_size_gb: 128
                image: {publisher: Canonical, offer: ubuntu-24_04-lts, sku: server, version: latest}
              loop: [0, 1]
            - name: Media
              azure.azcollection.azure_rm_storageaccount:
                {resource_group: shop, name: shopmedia, account_type: Standard_LRS, kind: StorageV2}
        """
    }


def _azure_arm() -> Files:
    servers = {
        "type": "Microsoft.Compute/virtualMachines",
        "apiVersion": "2024-07-01",
        "name": "[format('web-{0}', copyIndex())]",
        "location": "eastus",
        "tags": {"role": "web"},
        "copy": {"name": "web", "count": 2},
        "properties": {
            "hardwareProfile": {"vmSize": "Standard_D2s_v5"},
            "osProfile": {"computerName": "web", "adminUsername": "ops", "linuxConfiguration": {}},
            "storageProfile": {
                "imageReference": {
                    "publisher": "Canonical",
                    "offer": "ubuntu-24_04-lts",
                    "sku": "server",
                    "version": "latest",
                },
                "osDisk": {
                    "createOption": "FromImage",
                    "osType": "Linux",
                    "diskSizeGB": 128,
                    "managedDisk": {"storageAccountType": "Premium_LRS"},
                },
            },
        },
    }
    media = {
        "type": "Microsoft.Storage/storageAccounts",
        "apiVersion": "2023-05-01",
        "name": "shopmedia",
        "location": "eastus",
        "sku": {"name": "Standard_LRS"},
        "kind": "StorageV2",
    }
    return {"azuredeploy.json": arm([servers, media])}


def _azure_bicep() -> Files:
    return {
        "main.bicep": """
        resource web 'Microsoft.Compute/virtualMachines@2024-07-01' = [for i in range(0, 2): {
          name: 'web-${i}'
          location: 'eastus'
          tags: { role: 'web' }
          properties: {
            hardwareProfile: { vmSize: 'Standard_D2s_v5' }
            osProfile: { computerName: 'web', adminUsername: 'ops', linuxConfiguration: {} }
            storageProfile: {
              imageReference: {
                publisher: 'Canonical'
                offer: 'ubuntu-24_04-lts'
                sku: 'server'
                version: 'latest'
              }
              osDisk: {
                createOption: 'FromImage'
                osType: 'Linux'
                diskSizeGB: 128
                managedDisk: { storageAccountType: 'Premium_LRS' }
              }
            }
          }
        }]
        resource media 'Microsoft.Storage/storageAccounts@2023-05-01' = {
          name: 'shopmedia'
          location: 'eastus'
          sku: { name: 'Standard_LRS' }
          kind: 'StorageV2'
        }
        """
    }


def _gcp_terraform() -> Files:
    return {
        "main.tf": """
        provider "google" {
          project = "shop"
          region  = "us-central1"
        }
        resource "google_compute_instance" "web" {
          count        = 2
          name         = "web-${count.index}"
          machine_type = "e2-standard-2"
          zone         = "us-central1-a"
          labels       = { role = "web" }
          boot_disk {
            initialize_params {
              image = "debian-cloud/debian-12"
              size  = 20
              type  = "pd-balanced"
            }
          }
          network_interface { network = "default" }
        }
        resource "google_storage_bucket" "media" {
          name     = "shop-media"
          location = "US-CENTRAL1"
        }
        """
    }


def _gcp_ansible() -> Files:
    return {
        "site.yml": """
        - hosts: localhost
          gather_facts: false
          tasks:
            - name: Web
              google.cloud.gcp_compute_instance:
                name: "web-{{ item }}"
                project: shop
                machine_type: e2-standard-2
                zone: us-central1-a
                labels: {role: web}
                disks:
                  - boot: true
                    initialize_params:
                      disk_size_gb: 20
                      disk_type: pd-balanced
                      source_image: projects/debian-cloud/global/images/family/debian-12
                network_interfaces: [{network: null}]
              loop: [0, 1]
            - name: Media
              google.cloud.gcp_storage_bucket:
                {name: shop-media, project: shop, location: US-CENTRAL1, storage_class: STANDARD}
        """
    }


SYSTEMS: Final[Mapping[tuple[str, str], Callable[[], Files]]] = {
    ("aws", "terraform"): _aws_terraform,
    ("aws", "ansible"): _aws_ansible,
    ("aws", "cloudformation"): _aws_cloudformation,
    ("aws", "cloudformation-json"): _aws_cloudformation_json,
    ("aws", "sam"): _aws_sam,
    ("aws", "cdk"): _aws_cdk,
    ("azure", "terraform"): _azure_terraform,
    ("azure", "ansible"): _azure_ansible,
    ("azure", "arm"): _azure_arm,
    ("azure", "bicep"): _azure_bicep,
    ("gcp", "terraform"): _gcp_terraform,
    ("gcp", "ansible"): _gcp_ansible,
}
FORMATS: Final = tuple(SYSTEMS)


def write(root: Path, files: Files) -> Path:
    """Write files, dictionaries as JSON, below ``root`` and return it."""
    for name, content in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        text = dedent(content) if isinstance(content, str) else json.dumps(content, indent=2)
        path.write_text(text, encoding="utf-8")
    return root


def system(root: Path, cloud: str, kind: str) -> Path:
    """Write the system of ``cloud`` in the format ``kind`` below ``root``."""
    return write(root, SYSTEMS[cloud, kind]())


def load_text(cloud: str, rate: float, ms: float = 10) -> str:
    """Say what a request does: work on a web server, then read 40 KB from the bucket.

    The time of a request varies like chance does (``variability: 1``) and the servers work off
    one queue each, so a server is the textbook queue with two channels.
    """
    bill = CLOUDS[cloud]
    steps: list[dict[str, Any]] = [
        {"do": "compute", "time": f"{ms}ms"},
        {"do": "object_get", "to": {"type": bill.bucket}, "receive": "40KB", "wait": "5ms"},
    ]
    if cloud == "aws":
        steps.append(
            {"do": "db_read", "to": {"type": "aws_db_instance"}, "receive": "1KB", "wait": "3ms"}
        )
        steps.append(
            {"do": "queue_message", "to": {"type": "aws_sqs_queue"}, "send": "1KB", "wait": "2ms"}
        )
    document = {
        "version": 1,
        "drivers": {
            "rate": {"kind": "rate", "value": rate, "every": "second"},
            "peak_factor": {"kind": "count", "value": 1},
        },
        "actions": {
            "view": {
                "rate": "drivers.rate",
                "request": {
                    "at": {"type": bill.server, "tags": {"role": "web"}},
                    "reply": "1KB",
                    "steps": steps,
                },
            }
        },
        "runtime": [
            {
                "target": {"type": bill.server, "tags": {"role": "web"}},
                "variability": 1,
                "order": "shared",
            }
        ],
    }
    return yaml.safe_dump(document, sort_keys=False)
