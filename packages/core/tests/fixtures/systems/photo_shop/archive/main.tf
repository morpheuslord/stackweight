# A third deployment, on another cloud: a second copy of every photo.
provider "azurerm" {
  features {}
}

resource "azurerm_resource_group" "archive" {
  name     = "shop-archive"
  location = "centralindia"
}

resource "azurerm_storage_account" "photos" {
  name                     = "shopphotoarchive"
  resource_group_name      = azurerm_resource_group.archive.name
  location                 = azurerm_resource_group.archive.location
  account_tier             = "Standard"
  account_replication_type = "LRS"
}
