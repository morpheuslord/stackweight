import { spokeType } from 'types.bicep'

param location string
param spoke spokeType
param hubId string
param sshPublicKey string

resource routes 'Microsoft.Network/routeTables@2024-05-01' = {
  name: 'rt-${spoke.name}'
  location: location
  properties: {
    routes: [
      {
        name: 'internet-through-firewall'
        properties: {
          addressPrefix: '0.0.0.0/0'
          nextHopType: 'VirtualAppliance'
          nextHopIpAddress: '10.0.0.4'
        }
      }
    ]
  }
}

resource vnet 'Microsoft.Network/virtualNetworks@2024-05-01' = {
  name: 'vnet-${spoke.name}'
  location: location
  properties: {
    addressSpace: { addressPrefixes: [spoke.prefix] }
    subnets: [
      {
        name: 'snet-workload'
        properties: {
          addressPrefix: cidrSubnet(spoke.prefix, 24, 1)
          routeTable: { id: routes.id }
        }
      }
    ]
  }
}

resource toHub 'Microsoft.Network/virtualNetworks/virtualNetworkPeerings@2024-05-01' = {
  parent: vnet
  name: 'to-hub'
  properties: { remoteVirtualNetwork: { id: hubId } }
}

resource nics 'Microsoft.Network/networkInterfaces@2024-05-01' = [
  for i in range(0, spoke.machines): {
    name: 'nic-${spoke.name}-${i}'
    location: location
    properties: {
      ipConfigurations: [
        {
          name: 'internal'
          properties: {
            subnet: { id: vnet.properties.subnets[0].id }
            privateIPAllocationMethod: 'Dynamic'
          }
        }
      ]
    }
  }
]

resource machines 'Microsoft.Compute/virtualMachines@2024-07-01' = [
  for i in range(0, spoke.machines): {
    name: 'vm-${spoke.name}-${i}'
    location: location
    zones: [string(i + 1)]
    properties: {
      hardwareProfile: { vmSize: spoke.vmSize }
      osProfile: {
        computerName: '${spoke.name}${i}'
        adminUsername: 'azureuser'
        linuxConfiguration: {
          disablePasswordAuthentication: true
          ssh: {
            publicKeys: [{ path: '/home/azureuser/.ssh/authorized_keys', keyData: sshPublicKey }]
          }
        }
      }
      storageProfile: {
        imageReference: {
          publisher: 'Canonical'
          offer: 'ubuntu-24_04-lts'
          sku: 'server'
          version: 'latest'
        }
        osDisk: {
          createOption: 'FromImage'
          caching: 'ReadWrite'
          diskSizeGB: 64
          managedDisk: { storageAccountType: 'StandardSSD_LRS' }
        }
        dataDisks: [
          {
            name: 'disk-${spoke.name}-${i}'
            lun: 0
            createOption: 'Empty'
            caching: 'ReadOnly'
            diskSizeGB: spoke.diskGb
            managedDisk: { storageAccountType: 'Premium_LRS' }
          }
        ]
      }
      networkProfile: { networkInterfaces: [{ id: nics[i].id }] }
    }
  }
]

output networkId string = vnet.id
output subnetId string = vnet.properties.subnets[0].id
