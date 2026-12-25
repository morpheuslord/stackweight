// A shop's web application: Front Door in front of a zone-spread App Service plan, two SQL
// databases, a cache, a storage account, a vault and application monitoring.
@allowed(['dev', 'prod'])
param environment string = 'prod'

param location string = resourceGroup().location

@secure()
param sqlPassword string

@description('Workers of the plan; production is spread over three zones.')
param workers int = environment == 'prod' ? 3 : 1

var name = 'shop-${environment}'

var databases = [
  { name: 'catalog', sku: { name: 'GP_Gen5', tier: 'GeneralPurpose', family: 'Gen5', capacity: 4 }, gb: 250 }
  { name: 'sessions', sku: { name: 'S1', tier: 'Standard' }, gb: 50 }
]

resource logs 'Microsoft.OperationalInsights/workspaces@2023-09-01' = {
  name: 'log-${name}'
  location: location
  properties: { sku: { name: 'PerGB2018' }, retentionInDays: 30 }
}

resource insights 'Microsoft.Insights/components@2020-02-02' = {
  name: 'appi-${name}'
  location: location
  kind: 'web'
  properties: { Application_Type: 'web', WorkspaceResourceId: logs.id }
}

resource plan 'Microsoft.Web/serverfarms@2024-04-01' = {
  name: 'asp-${name}'
  location: location
  kind: 'linux'
  sku: { name: 'P1v3', capacity: workers }
  properties: { reserved: true, zoneRedundant: environment == 'prod' }
}

resource app 'Microsoft.Web/sites@2024-04-01' = {
  name: 'app-${name}'
  location: location
  kind: 'app,linux'
  identity: { type: 'SystemAssigned' }
  properties: {
    serverFarmId: plan.id
    httpsOnly: true
    siteConfig: {
      linuxFxVersion: 'NODE|20-lts'
      alwaysOn: true
      minTlsVersion: '1.2'
      appSettings: [
        { name: 'APPLICATIONINSIGHTS_CONNECTION_STRING', value: insights.properties.ConnectionString }
        { name: 'REDIS_HOST', value: cache.properties.hostName }
        { name: 'UPLOADS_ENDPOINT', value: uploads.properties.primaryEndpoints.blob }
      ]
    }
  }

  resource staging 'slots' = if (environment == 'prod') {
    name: 'staging'
    location: location
    kind: 'app,linux'
    properties: { serverFarmId: plan.id }
  }
}

resource sql 'Microsoft.Sql/servers@2023-08-01-preview' = {
  name: 'sql-${name}'
  location: location
  properties: {
    version: '12.0'
    administratorLogin: 'sqladmin'
    administratorLoginPassword: sqlPassword
    minimalTlsVersion: '1.2'
  }

  resource database 'databases' = [for database in databases: {
    name: database.name
    location: location
    sku: database.sku
    properties: { maxSizeBytes: database.gb * 1024 * 1024 * 1024 }
  }]

  resource azure 'firewallRules' = {
    name: 'AllowAzureServices'
    properties: { startIpAddress: '0.0.0.0', endIpAddress: '0.0.0.0' }
  }
}

resource cache 'Microsoft.Cache/redis@2024-11-01' = {
  name: 'redis-${name}'
  location: location
  properties: {
    sku: { name: 'Premium', family: 'P', capacity: 1 }
    shardCount: 2
  }
}

resource uploads 'Microsoft.Storage/storageAccounts@2023-05-01' = {
  name: toLower('st${replace(name, '-', '')}')
  location: location
  kind: 'StorageV2'
  sku: { name: 'Standard_GZRS' }
  properties: { accessTier: 'Cool' }

  resource blobs 'blobServices' = {
    name: 'default'
    resource container 'containers' = { name: 'uploads' }
  }
}

resource vault 'Microsoft.KeyVault/vaults@2023-07-01' = {
  name: 'kv-${name}'
  location: location
  properties: {
    tenantId: '00000000-0000-0000-0000-000000000000'
    sku: { family: 'A', name: 'premium' }
  }

  resource secret 'secrets' = {
    name: 'sql-password'
    properties: { value: sqlPassword }
  }
}

resource frontDoor 'Microsoft.Cdn/profiles@2024-09-01' = {
  name: 'afd-${name}'
  location: 'global'
  sku: { name: 'Premium_AzureFrontDoor' }
}

resource endpoint 'Microsoft.Cdn/profiles/afdEndpoints@2024-09-01' = {
  parent: frontDoor
  name: 'shop'
  location: 'global'
  properties: { enabledState: 'Enabled' }
}

resource originGroup 'Microsoft.Cdn/profiles/originGroups@2024-09-01' = {
  parent: frontDoor
  name: 'web'
  properties: { loadBalancingSettings: { sampleSize: 4, successfulSamplesRequired: 3 } }
}

resource origin 'Microsoft.Cdn/profiles/originGroups/origins@2024-09-01' = {
  parent: originGroup
  name: 'app'
  properties: {
    hostName: app.properties.defaultHostName
    originHostHeader: app.properties.defaultHostName
    enforceCertificateNameCheck: true
  }
}

resource route 'Microsoft.Cdn/profiles/afdEndpoints/routes@2024-09-01' = {
  parent: endpoint
  name: 'all'
  properties: {
    originGroup: { id: originGroup.id }
    patternsToMatch: ['/*']
    supportedProtocols: ['Http', 'Https']
  }
  dependsOn: [origin]
}

resource scaling 'Microsoft.Insights/autoscaleSettings@2022-10-01' = if (workers > 1) {
  name: 'scale-${name}'
  location: location
  properties: {
    targetResourceUri: plan.id
    enabled: true
    profiles: [
      {
        name: 'default'
        capacity: { default: string(workers), minimum: string(workers), maximum: '9' }
        rules: []
      }
    ]
  }
}

output url string = 'https://${endpoint.properties.hostName}'
