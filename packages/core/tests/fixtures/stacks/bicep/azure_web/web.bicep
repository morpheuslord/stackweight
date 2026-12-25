param name string
param environment string
param vmSize string
param sshPublicKey string

@secure()
param dbAdminPassword string

param location string = resourceGroup().location

var webPorts = [
  80
  443
]

resource vnet 'Microsoft.Network/virtualNetworks@2024-01-01' = {
  name: 'vnet-${name}'
  location: location
  properties: {
    addressSpace: { addressPrefixes: ['10.30.0.0/16'] }
  }

  resource webSubnet 'subnets' = {
    name: 'snet-web'
    properties: {
      addressPrefixes: ['10.30.1.0/24']
      networkSecurityGroup: { id: nsg.id }
    }
  }

  resource dbSubnet 'subnets' = {
    name: 'snet-db'
    properties: {
      addressPrefixes: ['10.30.2.0/24']
      delegations: [
        {
          name: 'postgres'
          properties: { serviceName: 'Microsoft.DBforPostgreSQL/flexibleServers' }
        }
      ]
    }
  }
}

resource nsg 'Microsoft.Network/networkSecurityGroups@2024-01-01' = {
  name: 'nsg-web'
  location: location
  properties: {
    securityRules: [for (port, i) in webPorts: {
      name: 'allow-${port}'
      properties: {
        priority: 100 + i
        direction: 'Inbound'
        access: 'Allow'
        protocol: 'Tcp'
        sourcePortRange: '*'
        destinationPortRange: string(port)
        sourceAddressPrefix: 'Internet'
        destinationAddressPrefix: '*'
      }
    }]
  }
}

resource pip 'Microsoft.Network/publicIPAddresses@2024-01-01' = {
  name: 'pip-${name}'
  location: location
  sku: { name: 'Standard' }
  properties: { publicIPAllocationMethod: 'Static' }
}

resource lb 'Microsoft.Network/loadBalancers@2024-01-01' = {
  name: 'lb-${name}'
  location: location
  sku: { name: 'Standard' }
  properties: {
    frontendIPConfigurations: [
      {
        name: 'public'
        properties: { publicIPAddress: { id: pip.id } }
      }
    ]
    backendAddressPools: [{ name: 'web' }]
  }
}

resource vmss 'Microsoft.Compute/virtualMachineScaleSets@2024-07-01' = {
  name: 'vmss-${name}'
  location: location
  sku: { name: vmSize, tier: 'Standard', capacity: 2 }
  zones: ['1', '2']
  properties: {
    virtualMachineProfile: {
      osProfile: {
        computerNamePrefix: 'web'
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
          managedDisk: { storageAccountType: 'Premium_LRS' }
        }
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
                    subnet: { id: vnet::webSubnet.id }
                    loadBalancerBackendAddressPools: [
                      { id: lb.properties.backendAddressPools[0].id }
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

resource dnsZone 'Microsoft.Network/privateDnsZones@2024-06-01' = {
  name: '${name}.postgres.database.azure.com'
  location: 'global'
}

resource database 'Microsoft.DBforPostgreSQL/flexibleServers@2024-08-01' = {
  name: 'psql-${name}'
  location: location
  sku: { name: 'Standard_D2s_v3', tier: 'GeneralPurpose' }
  properties: {
    version: '16'
    availabilityZone: '1'
    administratorLogin: 'pgadmin'
    administratorLoginPassword: dbAdminPassword
    storage: { storageSizeGB: 64 }
    backup: { backupRetentionDays: 7 }
    network: {
      delegatedSubnetResourceId: vnet::dbSubnet.id
      privateDnsZoneArmResourceId: dnsZone.id
    }
  }
}

resource assets 'Microsoft.Storage/storageAccounts@2023-05-01' = {
  name: 'webassets${environment}'
  location: location
  kind: 'StorageV2'
  sku: { name: 'Standard_LRS' }

  resource blobs 'blobServices' = {
    name: 'default'

    resource container 'containers' = {
      name: 'assets'
    }
  }
}

output databaseHost string = database.properties.fullyQualifiedDomainName
