// A scale set behind a web application firewall, with NAT egress, a data disk on every
// instance and automatic scaling.
param location string = resourceGroup().location
param instances int = 3
param sshPublicKey string = 'ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIexample admin'

var name = 'api-prod'
var zones = ['1', '2', '3']
var gatewayName = 'agw-${name}'

func gatewayPart(gateway string, kind string, part string) object => {
  id: resourceId('Microsoft.Network/applicationGateways/${kind}', gateway, part)
}

resource gatewayAddress 'Microsoft.Network/publicIPAddresses@2024-05-01' = {
  name: 'pip-gateway'
  location: location
  zones: zones
  sku: { name: 'Standard' }
  properties: { publicIPAllocationMethod: 'Static' }
}

resource natAddress 'Microsoft.Network/publicIPAddresses@2024-05-01' = {
  name: 'pip-nat'
  location: location
  sku: { name: 'Standard' }
  properties: { publicIPAllocationMethod: 'Static' }
}

resource nat 'Microsoft.Network/natGateways@2024-05-01' = {
  name: 'ng-${name}'
  location: location
  sku: { name: 'Standard' }
  properties: { publicIpAddresses: [{ id: natAddress.id }] }
}

resource vnet 'Microsoft.Network/virtualNetworks@2024-05-01' = {
  name: 'vnet-${name}'
  location: location
  properties: { addressSpace: { addressPrefixes: ['10.60.0.0/16'] } }
}

resource gatewaySubnet 'Microsoft.Network/virtualNetworks/subnets@2024-05-01' = {
  parent: vnet
  name: 'snet-gateway'
  properties: { addressPrefix: '10.60.0.0/24' }
}

resource apiSubnet 'Microsoft.Network/virtualNetworks/subnets@2024-05-01' = {
  parent: vnet
  name: 'snet-api'
  properties: { addressPrefix: '10.60.1.0/24', natGateway: { id: nat.id } }
  dependsOn: [gatewaySubnet]
}

resource gateway 'Microsoft.Network/applicationGateways@2024-05-01' = {
  name: gatewayName
  location: location
  zones: zones
  properties: {
    sku: { name: 'WAF_v2', tier: 'WAF_v2' }
    autoscaleConfiguration: { minCapacity: 2, maxCapacity: 10 }
    gatewayIPConfigurations: [
      { name: 'gateway', properties: { subnet: { id: gatewaySubnet.id } } }
    ]
    frontendIPConfigurations: [
      { name: 'public', properties: { publicIPAddress: { id: gatewayAddress.id } } }
    ]
    frontendPorts: [{ name: 'https', properties: { port: 443 } }]
    backendAddressPools: [{ name: 'api' }]
    backendHttpSettingsCollection: [
      {
        name: 'http'
        properties: { port: 8080, protocol: 'Http', cookieBasedAffinity: 'Disabled' }
      }
    ]
    httpListeners: [
      {
        name: 'https'
        properties: {
          frontendIPConfiguration: gatewayPart(gatewayName, 'frontendIPConfigurations', 'public')
          frontendPort: gatewayPart(gatewayName, 'frontendPorts', 'https')
          protocol: 'Https'
        }
      }
    ]
    requestRoutingRules: [
      {
        name: 'api'
        properties: {
          priority: 100
          ruleType: 'Basic'
          httpListener: gatewayPart(gatewayName, 'httpListeners', 'https')
          backendAddressPool: gatewayPart(gatewayName, 'backendAddressPools', 'api')
          backendHttpSettings: gatewayPart(gatewayName, 'backendHttpSettingsCollection', 'http')
        }
      }
    ]
  }
}

resource api 'Microsoft.Compute/virtualMachineScaleSets@2024-07-01' = {
  name: 'vmss-${name}'
  location: location
  zones: zones
  sku: { name: 'Standard_D4s_v5', tier: 'Standard', capacity: instances }
  properties: {
    orchestrationMode: 'Uniform'
    virtualMachineProfile: {
      osProfile: {
        computerNamePrefix: 'api'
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
          diskSizeGB: 128
          managedDisk: { storageAccountType: 'Premium_LRS' }
        }
        dataDisks: [
          {
            lun: 0
            createOption: 'Empty'
            caching: 'ReadOnly'
            diskSizeGB: 256
            managedDisk: { storageAccountType: 'Premium_LRS' }
          }
        ]
      }
      networkProfile: {
        networkInterfaceConfigurations: [
          {
            name: 'nic'
            properties: {
              primary: true
              ipConfigurations: [
                {
                  name: 'internal'
                  properties: {
                    primary: true
                    subnet: { id: apiSubnet.id }
                    applicationGatewayBackendAddressPools: [
                      { id: gateway.properties.backendAddressPools[0].id }
                    ]
                  }
                }
              ]
            }
          }
        ]
      }
    }
  }
}

resource scaling 'Microsoft.Insights/autoscaleSettings@2022-10-01' = {
  name: 'scale-api'
  location: location
  properties: {
    targetResourceUri: api.id
    enabled: true
    profiles: [
      {
        name: 'cpu'
        capacity: { default: string(instances), minimum: string(instances), maximum: '12' }
        rules: []
      }
    ]
  }
}
