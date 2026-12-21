# Bootstrap — applied LOCALLY, never on a CI runner (runner disks are
# ephemeral; losing this state would strand the control plane).
#
# Creates the control resource group, the control storage account and the
# tfstate container. After this apply, `terraform init -migrate-state` moves
# the state into the blob backend, and CI takes over from there.
#
# Auth: the same certificate credential as the uploader (ADR-006) — no az CLI.

terraform {
  required_version = ">= 1.10"
  required_providers {
    azurerm = {
      source  = "hashicorp/azurerm"
      version = "~> 4.0"
    }
  }
}

variable "subscription_id" {
  description = "Azure subscription hosting the landing zone"
  type        = string
}

variable "tenant_id" {
  description = "Entra tenant of the arachne-uploader-local app registration"
  type        = string
}

variable "client_id" {
  description = "Client id of the arachne-uploader-local app registration"
  type        = string
}

variable "cert_path" {
  description = "Local path to the uploader identity's PKCS#12 bundle (0600; azurerm requires pfx, not pem)"
  type        = string
}

variable "cert_password" {
  description = "Password of the PKCS#12 bundle"
  type        = string
}

variable "location" {
  description = "Azure region (ADR-001: West Europe)"
  type        = string
  default     = "westeurope"
}

variable "name_suffix" {
  description = "Short unique suffix for globally-unique storage account names"
  type        = string
}

provider "azurerm" {
  features {}
  storage_use_azuread         = true # shared keys are disabled on our accounts
  skip_provider_registration  = true # providers pre-registered by the operator
  subscription_id             = var.subscription_id
  tenant_id                   = var.tenant_id
  client_id                   = var.client_id
  client_certificate_path     = var.cert_path
  client_certificate_password = var.cert_password
}

# The control RG is pre-created by the operator (az group create) so the
# bootstrap identity never needs subscription-wide rights.
data "azurerm_resource_group" "control" {
  name = "rg-arachne-control"
}

resource "azurerm_storage_account" "control" {
  name                            = "arachnectl${var.name_suffix}"
  resource_group_name             = data.azurerm_resource_group.control.name
  location                        = var.location
  account_tier                    = "Standard"
  account_replication_type        = "LRS"
  account_kind                    = "StorageV2"
  min_tls_version                 = "TLS1_2"
  shared_access_key_enabled       = false
  allow_nested_items_to_be_public = false
}

resource "azurerm_storage_container" "tfstate" {
  name                  = "tfstate"
  storage_account_name  = azurerm_storage_account.control.name
  container_access_type = "private"
}

output "control_resource_group" {
  value = data.azurerm_resource_group.control.name
}

output "control_account_name" {
  value = azurerm_storage_account.control.name
}
