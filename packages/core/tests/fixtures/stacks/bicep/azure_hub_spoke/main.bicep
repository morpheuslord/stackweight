// A hub network with a firewall, a VPN gateway and a bastion host, and one spoke network per
// workload, each with its route table, its virtual machines and their data disks.
targetScope = 'subscription'

import { spokeType } from 'types.bicep'

param location string = 'westeurope'

@secure()
param adminPassword string

param sshPublicKey string = 'ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIexample admin'

param spokes spokeType[] = [
  { name: 'orders', prefix: '10.1.0.0/16', vmSize: 'Standard_D2s_v5', machines: 2, diskGb: 128 }
  { name: 'billing', prefix: '10.2.0.0/16', vmSize: 'Standard_E2s_v5', machines: 1, diskGb: 512 }
]

resource hubGroup 'Microsoft.Resources/resourceGroups@2024-03-01' = {
  name: 'rg-hub'
  location: location
}

resource spokeGroups 'Microsoft.Resources/resourceGroups@2024-03-01' = [for spoke in spokes: {
  name: 'rg-${spoke.name}'
  location: location
}]

module hub 'hub.bicep' = {
  name: 'hub'
  scope: hubGroup
  params: { location: location }
}

module spoke 'spoke.bicep' = [for (spoke, i) in spokes: {
  name: 'spoke-${spoke.name}'
  scope: spokeGroups[i]
  params: {
    location: location
    spoke: spoke
    hubId: hub.outputs.networkId
    sshPublicKey: sshPublicKey
  }
}]

module peerings 'peering.bicep' = [for (item, i) in spokes: {
  name: 'peering-${item.name}'
  scope: hubGroup
  params: {
    hubName: hub.outputs.networkName
    name: 'to-${item.name}'
    remoteId: spoke[i].outputs.networkId
  }
}]

module jump 'jump.bicep' = {
  name: 'jump'
  scope: hubGroup
  params: {
    location: location
    subnetId: spoke[0].outputs.subnetId
    adminPassword: adminPassword
  }
}
