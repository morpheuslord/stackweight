// An event-driven order flow: telemetry through Event Hubs and orders through Service Bus into
// functions on a consumption plan, which write to a serverless Cosmos DB account.
param location string = resourceGroup().location
param queues array = ['incoming', 'invoices', 'shipping']

var name = 'orders-prod'
var storageName = 'st${replace(name, '-', '')}'

resource storage 'Microsoft.Storage/storageAccounts@2023-05-01' = {
  name: storageName
  location: location
  kind: 'StorageV2'
  sku: { name: 'Standard_LRS' }
}

resource plan 'Microsoft.Web/serverfarms@2024-04-01' = {
  name: 'asp-${name}'
  location: location
  kind: 'functionapp'
  sku: { name: 'Y1', tier: 'Dynamic' }
  properties: { reserved: true }
}

resource functions 'Microsoft.Web/sites@2024-04-01' = {
  name: 'func-${name}'
  location: location
  kind: 'functionapp,linux'
  properties: {
    serverFarmId: plan.id
    siteConfig: {
      linuxFxVersion: 'Python|3.12'
      appSettings: [
        {
          name: 'AzureWebJobsStorage'
          value: 'DefaultEndpointsProtocol=https;AccountName=${storage.name};AccountKey=${storage.listKeys().keys[0].value};EndpointSuffix=${environment().suffixes.storage}'
        }
        { name: 'FUNCTIONS_EXTENSION_VERSION', value: '~4' }
        { name: 'ServiceBus__fullyQualifiedNamespace', value: '${bus.name}.servicebus.windows.net' }
        { name: 'Cosmos__accountEndpoint', value: cosmos.properties.documentEndpoint }
      ]
    }
  }
}

resource bus 'Microsoft.ServiceBus/namespaces@2022-10-01-preview' = {
  name: 'sb-${name}'
  location: location
  sku: { name: 'Standard', tier: 'Standard' }
}

resource busQueues 'Microsoft.ServiceBus/namespaces/queues@2022-10-01-preview' = [
  for queue in queues: {
    parent: bus
    name: queue
    properties: { maxDeliveryCount: 10 }
  }
]

resource hubs 'Microsoft.EventHub/namespaces@2024-01-01' = {
  name: 'evhns-${name}'
  location: location
  sku: { name: 'Standard', tier: 'Standard', capacity: 2 }
  properties: { isAutoInflateEnabled: true, maximumThroughputUnits: 8 }

  resource telemetry 'eventhubs' = {
    name: 'telemetry'
    properties: { partitionCount: 4, messageRetentionInDays: 3 }

    resource readers 'consumergroups' = { name: 'functions' }
  }
}

resource cosmos 'Microsoft.DocumentDB/databaseAccounts@2024-11-15' = {
  name: 'cosmos-${name}'
  location: location
  kind: 'GlobalDocumentDB'
  properties: {
    databaseAccountOfferType: 'Standard'
    capabilities: [{ name: 'EnableServerless' }]
    consistencyPolicy: { defaultConsistencyLevel: 'Session' }
    locations: [{ locationName: location, failoverPriority: 0 }]
  }

  resource database 'sqlDatabases' = {
    name: 'orders'
    properties: { resource: { id: 'orders' } }

    resource container 'containers' = {
      name: 'orders'
      properties: {
        resource: { id: 'orders', partitionKey: { paths: ['/customerId'], kind: 'Hash' } }
      }
    }
  }
}

resource uploads 'Microsoft.EventGrid/systemTopics@2024-06-01-preview' = {
  name: 'evgt-${name}'
  location: location
  properties: { source: storage.id, topicType: 'Microsoft.Storage.StorageAccounts' }
}
