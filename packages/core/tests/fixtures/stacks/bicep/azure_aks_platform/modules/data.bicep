param name string
param tags object
param location string = resourceGroup().location
param networkId string
param subnetId string

@secure()
param password string

resource cache 'Microsoft.Cache/redis@2024-11-01' = {
  name: 'redis-${name}'
  location: location
  tags: tags
  properties: {
    sku: { name: 'Standard', family: 'C', capacity: 2 }
    enableNonSslPort: false
    minimumTlsVersion: '1.2'
  }
}

resource zone 'Microsoft.Network/privateDnsZones@2024-06-01' = {
  name: 'platform.private.postgres.database.azure.com'
  location: 'global'

  resource link 'virtualNetworkLinks' = {
    name: 'platform'
    location: 'global'
    properties: {
      registrationEnabled: false
      virtualNetwork: { id: networkId }
    }
  }
}

resource database 'Microsoft.DBforPostgreSQL/flexibleServers@2024-08-01' = {
  name: 'psql-${name}'
  location: location
  tags: tags
  sku: { name: 'Standard_D4ds_v5', tier: 'GeneralPurpose' }
  properties: {
    version: '16'
    administratorLogin: 'pgadmin'
    administratorLoginPassword: password
    availabilityZone: '1'
    storage: { storageSizeGB: 256 }
    backup: { backupRetentionDays: 14 }
    highAvailability: { mode: 'ZoneRedundant', standbyAvailabilityZone: '2' }
    network: {
      delegatedSubnetResourceId: subnetId
      privateDnsZoneArmResourceId: zone.id
    }
  }
  dependsOn: [zone::link]
}

resource vault 'Microsoft.KeyVault/vaults@2023-07-01' = {
  name: 'kv-${name}'
  location: location
  tags: tags
  properties: {
    tenantId: '00000000-0000-0000-0000-000000000000'
    sku: { family: 'A', name: 'standard' }
    enableRbacAuthorization: true
  }
}

output host string = database.properties.fullyQualifiedDomainName
