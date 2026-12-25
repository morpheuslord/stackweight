type poolType = {
  name: string
  vmSize: string
  count: int
  minCount: int
  maxCount: int
}

param name string
param tags object
param location string = resourceGroup().location
param subnetId string
param workspaceId string
param pools poolType[]

var acrPull = subscriptionResourceId(
  'Microsoft.Authorization/roleDefinitions',
  '7f951dda-4ed3-4680-a7ca-43fe172d538d'
)

resource identity 'Microsoft.ManagedIdentity/userAssignedIdentities@2023-01-31' = {
  name: 'id-${name}'
  location: location
  tags: tags
}

resource registry 'Microsoft.ContainerRegistry/registries@2023-07-01' = {
  name: 'acr${replace(name, '-', '')}'
  location: location
  tags: tags
  sku: { name: 'Premium' }
  properties: { adminUserEnabled: false }
}

resource cluster 'Microsoft.ContainerService/managedClusters@2024-09-01' = {
  name: 'aks-${name}'
  location: location
  tags: tags
  sku: { name: 'Base', tier: 'Standard' }
  identity: {
    type: 'UserAssigned'
    userAssignedIdentities: { '${identity.id}': {} }
  }
  properties: {
    dnsPrefix: name
    kubernetesVersion: '1.31'
    agentPoolProfiles: [
      {
        name: 'system'
        mode: 'System'
        vmSize: 'Standard_D2s_v5'
        count: 3
        minCount: 3
        maxCount: 5
        enableAutoScaling: true
        osDiskSizeGB: 128
        availabilityZones: ['1', '2', '3']
        vnetSubnetID: subnetId
      }
    ]
    networkProfile: {
      networkPlugin: 'azure'
      networkPolicy: 'cilium'
      outboundType: 'userAssignedNATGateway'
      loadBalancerSku: 'standard'
    }
    addonProfiles: {
      omsagent: {
        enabled: true
        config: { logAnalyticsWorkspaceResourceID: workspaceId }
      }
    }
  }

  @batchSize(1)
  resource pool 'agentPools' = [for pool in pools: {
    name: pool.name
    properties: {
      mode: 'User'
      osType: 'Linux'
      vmSize: pool.vmSize
      count: pool.count
      minCount: pool.minCount
      maxCount: pool.maxCount
      enableAutoScaling: true
      availabilityZones: ['1', '2', '3']
      vnetSubnetID: subnetId
    }
  }]
}

resource pull 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(registry.id, identity.id, acrPull)
  scope: registry
  properties: {
    roleDefinitionId: acrPull
    principalId: identity.properties.principalId
    principalType: 'ServicePrincipal'
  }
}

resource clusterLogs 'Microsoft.Insights/diagnosticSettings@2021-05-01-preview' = {
  name: 'to-logs'
  scope: cluster
  properties: {
    workspaceId: workspaceId
    logs: [{ category: 'kube-audit-admin', enabled: true }]
  }
}

output clusterName string = cluster.name
