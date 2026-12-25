param location string

var subnets = {
  AzureFirewallSubnet: '10.0.0.0/26'
  AzureBastionSubnet: '10.0.1.0/26'
  GatewaySubnet: '10.0.2.0/27'
}

resource vnet 'Microsoft.Network/virtualNetworks@2024-05-01' = {
  name: 'vnet-hub'
  location: location
  properties: {
    addressSpace: { addressPrefixes: ['10.0.0.0/16'] }
    subnets: [for subnet in items(subnets): {
      name: subnet.key
      properties: { addressPrefix: subnet.value }
    }]
  }
}

resource addresses 'Microsoft.Network/publicIPAddresses@2024-05-01' = [
  for use in ['firewall', 'bastion', 'vpn']: {
    name: 'pip-${use}'
    location: location
    sku: { name: 'Standard' }
    properties: { publicIPAllocationMethod: 'Static' }
  }
]

resource firewall 'Microsoft.Network/azureFirewalls@2024-05-01' = {
  name: 'afw-hub'
  location: location
  properties: {
    sku: { name: 'AZFW_VNet', tier: 'Standard' }
    ipConfigurations: [
      {
        name: 'primary'
        properties: {
          subnet: { id: '${vnet.id}/subnets/AzureFirewallSubnet' }
          publicIPAddress: { id: addresses[0].id }
        }
      }
    ]
  }
}

resource bastion 'Microsoft.Network/bastionHosts@2024-05-01' = {
  name: 'bas-hub'
  location: location
  sku: { name: 'Standard' }
  properties: {
    scaleUnits: 2
    ipConfigurations: [
      {
        name: 'primary'
        properties: {
          subnet: {
            id: resourceId('Microsoft.Network/virtualNetworks/subnets', vnet.name, 'AzureBastionSubnet')
          }
          publicIPAddress: { id: addresses[1].id }
        }
      }
    ]
  }
}

resource vpn 'Microsoft.Network/virtualNetworkGateways@2024-05-01' = {
  name: 'vgw-hub'
  location: location
  properties: {
    gatewayType: 'Vpn'
    vpnType: 'RouteBased'
    sku: { name: 'VpnGw1AZ', tier: 'VpnGw1AZ' }
    ipConfigurations: [
      {
        name: 'primary'
        properties: {
          subnet: { id: '${vnet.id}/subnets/GatewaySubnet' }
          publicIPAddress: { id: addresses[2].id }
        }
      }
    ]
  }
}

output networkId string = vnet.id
output networkName string = vnet.name
