# Production environment — the data account, lifecycle and identities.
#
# Applied by GitHub Actions (OIDC) via workflow_dispatch ONLY (Phase 5 gate:
# no apply before explicit cost approval). State lives in the bootstrap
# control account; the data account is protected by prevent_destroy.

terraform {
  required_version = ">= 1.10"

  required_providers {
    azurerm = {
      source  = "hashicorp/azurerm"
      version = "~> 4.0"
    }
  }

  backend "azurerm" {
    use_azuread_auth = true # control account has shared keys disabled
  }
}

variable "subscription_id" {
  type = string
}

variable "control_resource_group" {
  type = string
}

variable "control_account_name" {
  type = string
}

variable "location" {
  type    = string
  default = "westeurope"
}

variable "data_account_name" {
  description = "Globally-unique name for the data storage account"
  type        = string
}

variable "uploader_principal_id" {
  description = "Object id of the arachne-uploader-local app registration"
  type        = string
}

variable "github_principal_id" {
  description = "Object id of the arachne-github-actions app registration"
  type        = string
}

provider "azurerm" {
  features {}
  storage_use_azuread        = true # shared keys are disabled on our accounts
  skip_provider_registration = true # providers pre-registered by the operator
  subscription_id            = var.subscription_id
  # Local applies use the operator's az CLI session; CI uses azure/login's
  # session. Either way: no keys, least-privilege SPs only.
  use_cli = true
}

# The data RG is pre-created by the operator (az group create) so CI never
# needs subscription-wide rights.
data "azurerm_resource_group" "data" {
  name = "rg-arachne-data"
}

module "storage" {
  source = "../../modules/storage"

  name                = var.data_account_name
  resource_group_name = data.azurerm_resource_group.data.name
  location            = var.location
}

module "lifecycle" {
  source = "../../modules/lifecycle"

  storage_account_id = module.storage.account_id
}

data "azurerm_storage_account" "control" {
  name                = var.control_account_name
  resource_group_name = var.control_resource_group
}

module "identity" {
  source = "../../modules/identity"

  data_account_id       = module.storage.account_id
  uploader_principal_id = var.uploader_principal_id
  github_principal_id   = var.github_principal_id
}
