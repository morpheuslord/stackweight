terraform {
  required_providers {
    azurerm = {
      source  = "hashicorp/azurerm"
      version = "~> 4.0"
    }
  }
}

provider "azurerm" {
  features {}
}

variable "location" {
  type    = string
  default = "westeurope"
}

variable "environment" {
  type    = string
  default = "prod"
}

variable "vm_size" {
  type    = string
  default = "Standard_B2s"
}

variable "ssh_public_key" {
  type        = string
  description = "Public key for the azureuser account."
}

variable "db_admin_password" {
  type      = string
  sensitive = true
}

locals {
  name      = "web-${var.environment}"
  web_ports = [80, 443]
}

resource "azurerm_resource_group" "main" {
  name     = "rg-${local.name}"
  location = var.location
}
