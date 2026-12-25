param hubName string
param name string
param remoteId string

resource hub 'Microsoft.Network/virtualNetworks@2024-05-01' existing = {
  name: hubName

  resource peering 'virtualNetworkPeerings' = {
    name: name
    properties: { remoteVirtualNetwork: { id: remoteId } }
  }
}
