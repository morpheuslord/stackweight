# A hub network with a firewall, a VPN gateway and a bastion host, and one spoke network per
# workload, each with its route table, its virtual machines and their data disks.
terraform {
  required_providers {
    azurerm = { source = "hashicorp/azurerm", version = "~> 4.0" }
  }
}

provider "azurerm" {
  features {}
}

variable "location" {
  type    = string
  default = "westeurope"
}

variable "admin_password" {
  type      = string
  sensitive = true
}

variable "ssh_public_key" {
  type    = string
  default = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIexample admin"
}

variable "spokes" {
  type = map(object({ prefix = string, vm_size = string, machines = number, disk_gb = number }))
  default = {
    orders  = { prefix = "10.1.0.0/16", vm_size = "Standard_D2s_v5", machines = 2, disk_gb = 128 }
    billing = { prefix = "10.2.0.0/16", vm_size = "Standard_E2s_v5", machines = 1, disk_gb = 512 }
  }
}

locals {
  machines = merge([
    for name, spoke in var.spokes : {
      for i in range(spoke.machines) : "${name}-${i}" => merge(spoke, { spoke = name, index = i })
    }
  ]...)
  hub_subnets = {
    AzureFirewallSubnet = "10.0.0.0/26"
    AzureBastionSubnet  = "10.0.1.0/26"
    GatewaySubnet       = "10.0.2.0/27"
  }
}

resource "azurerm_resource_group" "hub" {
  name     = "rg-hub"
  location = var.location
}

resource "azurerm_resource_group" "spoke" {
  for_each = var.spokes
  name     = "rg-${each.key}"
  location = var.location
}

resource "azurerm_virtual_network" "hub" {
  name                = "vnet-hub"
  location            = azurerm_resource_group.hub.location
  resource_group_name = azurerm_resource_group.hub.name
  address_space       = ["10.0.0.0/16"]
}

resource "azurerm_subnet" "hub" {
  for_each             = local.hub_subnets
  name                 = each.key
  resource_group_name  = azurerm_resource_group.hub.name
  virtual_network_name = azurerm_virtual_network.hub.name
  address_prefixes     = [each.value]
}

resource "azurerm_public_ip" "hub" {
  for_each            = toset(["firewall", "bastion", "vpn"])
  name                = "pip-${each.key}"
  location            = azurerm_resource_group.hub.location
  resource_group_name = azurerm_resource_group.hub.name
  allocation_method   = "Static"
  sku                 = "Standard"
}

resource "azurerm_firewall" "hub" {
  name                = "afw-hub"
  location            = azurerm_resource_group.hub.location
  resource_group_name = azurerm_resource_group.hub.name
  sku_name            = "AZFW_VNet"
  sku_tier            = "Standard"

  ip_configuration {
    name                 = "primary"
    subnet_id            = azurerm_subnet.hub["AzureFirewallSubnet"].id
    public_ip_address_id = azurerm_public_ip.hub["firewall"].id
  }
}

resource "azurerm_bastion_host" "hub" {
  name                = "bas-hub"
  location            = azurerm_resource_group.hub.location
  resource_group_name = azurerm_resource_group.hub.name
  sku                 = "Standard"
  scale_units         = 2

  ip_configuration {
    name                 = "primary"
    subnet_id            = azurerm_subnet.hub["AzureBastionSubnet"].id
    public_ip_address_id = azurerm_public_ip.hub["bastion"].id
  }
}

resource "azurerm_virtual_network_gateway" "hub" {
  name                = "vgw-hub"
  location            = azurerm_resource_group.hub.location
  resource_group_name = azurerm_resource_group.hub.name
  type                = "Vpn"
  vpn_type            = "RouteBased"
  sku                 = "VpnGw1AZ"

  ip_configuration {
    name                 = "primary"
    subnet_id            = azurerm_subnet.hub["GatewaySubnet"].id
    public_ip_address_id = azurerm_public_ip.hub["vpn"].id
  }
}

resource "azurerm_virtual_network" "spoke" {
  for_each            = var.spokes
  name                = "vnet-${each.key}"
  location            = var.location
  resource_group_name = azurerm_resource_group.spoke[each.key].name
  address_space       = [each.value.prefix]
}

resource "azurerm_route_table" "spoke" {
  for_each            = var.spokes
  name                = "rt-${each.key}"
  location            = var.location
  resource_group_name = azurerm_resource_group.spoke[each.key].name

  route {
    name                   = "internet-through-firewall"
    address_prefix         = "0.0.0.0/0"
    next_hop_type          = "VirtualAppliance"
    next_hop_in_ip_address = "10.0.0.4"
  }
}

resource "azurerm_subnet" "spoke" {
  for_each             = var.spokes
  name                 = "snet-workload"
  resource_group_name  = azurerm_resource_group.spoke[each.key].name
  virtual_network_name = azurerm_virtual_network.spoke[each.key].name
  address_prefixes     = [cidrsubnet(each.value.prefix, 8, 1)]
}

resource "azurerm_subnet_route_table_association" "spoke" {
  for_each       = var.spokes
  subnet_id      = azurerm_subnet.spoke[each.key].id
  route_table_id = azurerm_route_table.spoke[each.key].id
}

resource "azurerm_virtual_network_peering" "to_hub" {
  for_each                  = var.spokes
  name                      = "to-hub"
  resource_group_name       = azurerm_resource_group.spoke[each.key].name
  virtual_network_name      = azurerm_virtual_network.spoke[each.key].name
  remote_virtual_network_id = azurerm_virtual_network.hub.id
}

resource "azurerm_virtual_network_peering" "from_hub" {
  for_each                  = var.spokes
  name                      = "to-${each.key}"
  resource_group_name       = azurerm_resource_group.hub.name
  virtual_network_name      = azurerm_virtual_network.hub.name
  remote_virtual_network_id = azurerm_virtual_network.spoke[each.key].id
}

resource "azurerm_network_interface" "machine" {
  for_each            = local.machines
  name                = "nic-${each.key}"
  location            = var.location
  resource_group_name = azurerm_resource_group.spoke[each.value.spoke].name

  ip_configuration {
    name                          = "internal"
    subnet_id                     = azurerm_subnet.spoke[each.value.spoke].id
    private_ip_address_allocation = "Dynamic"
  }
}

resource "azurerm_linux_virtual_machine" "machine" {
  for_each              = local.machines
  name                  = "vm-${each.key}"
  location              = var.location
  resource_group_name   = azurerm_resource_group.spoke[each.value.spoke].name
  size                  = each.value.vm_size
  zone                  = tostring(each.value.index + 1)
  admin_username        = "azureuser"
  network_interface_ids = [azurerm_network_interface.machine[each.key].id]

  admin_ssh_key {
    username   = "azureuser"
    public_key = var.ssh_public_key
  }

  os_disk {
    caching              = "ReadWrite"
    storage_account_type = "StandardSSD_LRS"
    disk_size_gb         = 64
  }

  source_image_reference {
    publisher = "Canonical"
    offer     = "ubuntu-24_04-lts"
    sku       = "server"
    version   = "latest"
  }
}

resource "azurerm_managed_disk" "data" {
  for_each             = local.machines
  name                 = "disk-${each.key}"
  location             = var.location
  resource_group_name  = azurerm_resource_group.spoke[each.value.spoke].name
  storage_account_type = "Premium_LRS"
  create_option        = "Empty"
  disk_size_gb         = each.value.disk_gb
  zone                 = tostring(each.value.index + 1)
}

resource "azurerm_virtual_machine_data_disk_attachment" "data" {
  for_each           = local.machines
  managed_disk_id    = azurerm_managed_disk.data[each.key].id
  virtual_machine_id = azurerm_linux_virtual_machine.machine[each.key].id
  lun                = 0
  caching            = "ReadOnly"
}

resource "azurerm_network_interface" "jump" {
  name                = "nic-jump"
  location            = azurerm_resource_group.hub.location
  resource_group_name = azurerm_resource_group.hub.name

  ip_configuration {
    name                          = "internal"
    subnet_id                     = azurerm_subnet.spoke["orders"].id
    private_ip_address_allocation = "Dynamic"
  }
}

resource "azurerm_windows_virtual_machine" "jump" {
  name                  = "vm-jump"
  location              = azurerm_resource_group.hub.location
  resource_group_name   = azurerm_resource_group.hub.name
  size                  = "Standard_B2ms"
  admin_username        = "azureuser"
  admin_password        = var.admin_password
  network_interface_ids = [azurerm_network_interface.jump.id]

  os_disk {
    caching              = "ReadWrite"
    storage_account_type = "StandardSSD_LRS"
    disk_size_gb         = 127
  }

  source_image_reference {
    publisher = "MicrosoftWindowsServer"
    offer     = "WindowsServer"
    sku       = "2022-datacenter-azure-edition"
    version   = "latest"
  }
}
