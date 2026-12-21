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

  backend "azurerm" {}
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
  storage_use_azuread = true # shared keys are disabled on our accounts
  subscription_id     = var.subscription_id
  # Authentication via environment (ARM_*) set by azure/login OIDC in CI or
  # ARM_CLIENT_CERTIFICATE_PATH locally — never hard-coded in this repo.
}

resource "azurerm_resource_group" "data" {
  name     = "rg-arachne-data"
  location = var.location
}

module "storage" {
  source = "../../modules/storage"

  name                = var.data_account_name
  resource_group_name = azurerm_resource_group.data.name
  location            = azurerm_resource_group.data.location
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
  control_account_id    = data.azurerm_storage_account.control.id
  uploader_principal_id = var.uploader_principal_id
  github_principal_id   = var.github_principal_id
}
