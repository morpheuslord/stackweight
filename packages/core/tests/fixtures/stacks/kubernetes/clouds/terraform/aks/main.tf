provider "azurerm" {
  features {}
}

resource "azurerm_resource_group" "store" {
  name     = "store"
  location = "eastus"
}

resource "azurerm_kubernetes_cluster" "store" {
  name                = "store"
  location            = azurerm_resource_group.store.location
  resource_group_name = azurerm_resource_group.store.name
  dns_prefix          = "store"
  kubernetes_version  = "1.34"

  default_node_pool {
    name                 = "system"
    vm_size              = "Standard_D2s_v5"
    auto_scaling_enabled = true
    min_count            = 1
    max_count            = 20
  }

  network_profile {
    network_plugin      = "azure"
    network_plugin_mode = "overlay"
  }
}
