targetScope = 'subscription'

@description('Region of every resource.')
param location string = 'westeurope'

param environment string = 'prod'

param vmSize string = 'Standard_B2s'

@description('Public key for the azureuser account.')
param sshPublicKey string

@secure()
param dbAdminPassword string

var name = 'web-${environment}'

resource group 'Microsoft.Resources/resourceGroups@2024-03-01' = {
  name: 'rg-${name}'
  location: location
}

module web 'web.bicep' = {
  name: 'web'
  scope: group
  params: {
    name: name
    environment: environment
    vmSize: vmSize
    sshPublicKey: sshPublicKey
    dbAdminPassword: dbAdminPassword
  }
}

output databaseHost string = web.outputs.databaseHost
