// A Kubernetes platform: private networking with NAT egress, a cluster with a system and two
// user node pools, a registry, a cache, a zone-redundant database, a vault and central logs.
targetScope = 'subscription'

param location string = 'northeurope'

@secure()
param databasePassword string

var name = 'platform-prod'
var tags = { environment: 'prod', team: 'platform' }

resource group 'Microsoft.Resources/resourceGroups@2024-03-01' = {
  name: 'rg-${name}'
  location: location
  tags: tags
}

module network 'modules/network.bicep' = {
  name: 'network'
  scope: group
  params: { name: name, tags: tags }
}

module logs 'modules/logs.bicep' = {
  name: 'logs'
  scope: group
  params: { name: name, tags: tags, retentionInDays: 90 }
}

module cluster 'modules/cluster.bicep' = {
  name: 'cluster'
  scope: group
  params: {
    name: name
    tags: tags
    subnetId: network.outputs.nodeSubnetId
    workspaceId: logs.outputs.workspaceId
    pools: [
      { name: 'apps', vmSize: 'Standard_D4s_v5', count: 3, minCount: 3, maxCount: 9 }
      { name: 'batches', vmSize: 'Standard_E4s_v5', count: 2, minCount: 0, maxCount: 6 }
    ]
  }
}

module data 'modules/data.bicep' = {
  name: 'data'
  scope: group
  params: {
    name: name
    tags: tags
    networkId: network.outputs.networkId
    subnetId: network.outputs.databaseSubnetId
    password: databasePassword
  }
}

output clusterName string = cluster.outputs.clusterName
output databaseHost string = data.outputs.host
