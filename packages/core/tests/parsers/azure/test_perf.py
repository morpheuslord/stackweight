"""Time to read a template with 5,000 resources."""

from __future__ import annotations

import json
import time
from pathlib import Path

import pytest
from support.azure import arm, write

from stackweight.models.parsed_stack import ParsedStack
from stackweight.parsers.azure.build import mappings
from stackweight.parsers.base import ParseOptions
from stackweight.parsers.registry import parse_stack

SECONDS = 6
"""Processor time, so other work on the machine does not count. It takes about 2 seconds."""
FLEET = """
param prefix string
param machines int
param location string = resourceGroup().location
var tags = { fleet: prefix, size: string(machines) }

resource vnet 'Microsoft.Network/virtualNetworks@2024-05-01' = {
  name: 'vnet-${prefix}'
  location: location
  tags: tags
  properties: {
    addressSpace: { addressPrefixes: ['10.0.0.0/16'] }
    subnets: [for i in range(0, 8): {
      name: 'snet-${i}'
      properties: { addressPrefix: cidrSubnet('10.0.0.0/16', 24, i) }
    }]
  }
}

resource nics 'Microsoft.Network/networkInterfaces@2024-05-01' = [for i in range(0, machines): {
  name: 'nic-${prefix}-${padLeft(i, 4, '0')}'
  location: location
  tags: tags
  properties: {
    ipConfigurations: [
      { name: 'internal', properties: { subnet: { id: vnet.properties.subnets[i % 8].id } } }
    ]
  }
}]

resource vms 'Microsoft.Compute/virtualMachines@2024-07-01' = [for i in range(0, machines): {
  name: 'vm-${prefix}-${padLeft(i, 4, '0')}'
  location: location
  tags: union(tags, { index: string(i) })
  zones: [string(i % 3 + 1)]
  properties: {
    hardwareProfile: { vmSize: i % 2 == 0 ? 'Standard_D2s_v5' : 'Standard_E2s_v5' }
    osProfile: { computerName: 'vm${i}', adminUsername: 'azureuser', linuxConfiguration: {} }
    storageProfile: {
      osDisk: {
        createOption: 'FromImage'
        diskSizeGB: 64
        managedDisk: { storageAccountType: 'Premium_LRS' }
      }
      dataDisks: [{ lun: 0, createOption: 'Empty', diskSizeGB: 128 }]
    }
    networkProfile: { networkInterfaces: [{ id: nics[i].id }] }
  }
}]
"""


def timed(directory: Path) -> ParsedStack:
    mappings()  # read once per process, whatever the stack
    start = time.process_time()
    stack = parse_stack(directory, ParseOptions())
    took = time.process_time() - start
    assert took < SECONDS, f"{len(stack.resources)} resources took {took:.1f}s"
    return stack


@pytest.mark.perf
def test_bicep(tmp_path: Path) -> None:
    """Five fleets of 250 machines, each with an interface, a data disk and its attachment."""
    main = "module fleets 'fleet.bicep' = [for i in range(0, 5): {\n  name: 'fleet${i}'\n"
    main += "  params: { prefix: 'f${i}', machines: 250 }\n}]\n"
    stack = timed(write(tmp_path, {"main.bicep": main, "fleet.bicep": FLEET}))
    assert len(stack.resources) == 5 * (1 + 8 + 4 * 250)


@pytest.mark.perf
def test_arm_without_loops(tmp_path: Path) -> None:
    """An exported template lists every resource, 5,000 of them, and refers to them by id."""
    network = "Microsoft.Network"
    resources = [
        {
            "type": f"{network}/publicIPAddresses",
            "apiVersion": "2024-05-01",
            "name": f"[format('pip-{{0}}-{i}', parameters('name'))]",
            "location": "westeurope",
            "sku": {"name": "Standard"},
        }
        for i in range(2500)
    ]
    resources += [
        {
            "type": f"{network}/networkInterfaces",
            "apiVersion": "2024-05-01",
            "name": f"nic-{i}",
            "location": "westeurope",
            "dependsOn": [
                f"[resourceId('{network}/publicIPAddresses', format('pip-{{0}}-{i}', "
                "parameters('name')))]"
            ],
            "properties": {
                "ipConfigurations": [
                    {
                        "name": "a",
                        "properties": {
                            "publicIPAddress": {
                                "id": f"[resourceId('{network}/publicIPAddresses', "
                                f"concat('pip-', parameters('name'), '-{i}'))]"
                            }
                        },
                    }
                ]
            },
        }
        for i in range(2500)
    ]
    template = arm(resources, parameters={"name": {"type": "string", "defaultValue": "x"}})
    write(tmp_path, {"azuredeploy.json": json.dumps(template)})
    stack = timed(tmp_path)
    assert len(stack.resources) == 5000
    assert len(stack.edges) == 2500
