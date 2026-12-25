param name string
param tags object
param location string = resourceGroup().location

resource natAddress 'Microsoft.Network/publicIPAddresses@2024-05-01' = {
  name: 'pip-nat-${name}'
  location: location
  tags: tags
  sku: { name: 'Standard' }
  properties: { publicIPAllocationMethod: 'Static' }
}

resource nat 'Microsoft.Network/natGateways@2024-05-01' = {
  name: 'ng-${name}'
  location: location
  tags: tags
  sku: { name: 'Standard' }
  properties: {
    idleTimeoutInMinutes: 10
    publicIpAddresses: [{ id: natAddress.id }]
  }
}

resource vnet 'Microsoft.Network/virtualNetworks@2024-05-01' = {
  name: 'vnet-${name}'
  location: location
  tags: tags
  properties: {
    addressSpace: { addressPrefixes: ['10.40.0.0/16'] }
    subnets: [
      {
        name: 'snet-nodes'
        properties: {
          addressPrefix: cidrSubnet('10.40.0.0/16', 20, 0)
          natGateway: { id: nat.id }
        }
      }
      {
        name: 'snet-database'
        properties: {
          addressPrefix: cidrSubnet('10.40.0.0/16', 24, 16)
          delegations: [
            {
              name: 'postgres'
              properties: { serviceName: 'Microsoft.DBforPostgreSQL/flexibleServers' }
            }
          ]
        }
      }
    ]
  }

  resource nodes 'subnets' existing = { name: 'snet-nodes' }
  resource database 'subnets' existing = { name: 'snet-database' }
}

output networkId string = vnet.id
output nodeSubnetId string = vnet::nodes.id
output databaseSubnetId string = vnet::database.id
