# The data storage account — the durable, never-delete archive (ADR-001/004/005).
#
# - ADLS Gen2 (hierarchical namespace) — irreversible, chosen deliberately
# - LRS (ADR-008: single-region durability, documented trade-off)
# - No shared keys, no public blob access, TLS 1.2 minimum
# - Soft delete 14 d as the safety net behind the no-delete role
# - Never-delete enforcement: CanNotDelete lock + prevent_destroy

variable "name" {
  description = "Globally-unique storage account name"
  type        = string
}

variable "resource_group_name" {
  type = string
}

variable "location" {
  type = string
}

resource "azurerm_storage_account" "data" {
  name                            = var.name
  resource_group_name             = var.resource_group_name
  location                        = var.location
  account_tier                    = "Standard"
  account_replication_type        = "LRS"
  account_kind                    = "StorageV2"
  is_hns_enabled                  = true
  min_tls_version                 = "TLS1_2"
  shared_access_key_enabled       = false
  allow_nested_items_to_be_public = false

  blob_properties {
    delete_retention_policy {
      days = 14
    }
  }

  # Never-delete is the whole point of this account (ADR-005). Destroying it
  # must be a deliberate, two-step decision — never a stray plan/apply.
  lifecycle {
    prevent_destroy = true
  }
}

resource "azurerm_storage_container" "containers" {
  for_each = toset(["raw", "quarantine", "manifests", "control"])

  name                  = each.key
  storage_account_name  = azurerm_storage_account.data.name
  container_access_type = "private"
}

resource "azurerm_management_lock" "can_not_delete" {
  name       = "arachne-never-delete"
  scope      = azurerm_storage_account.data.id
  lock_level = "CanNotDelete"
  notes      = "Raw archive is never deleted (ADR-005); removal requires deliberate lock deletion first"
}

output "account_id" {
  value = azurerm_storage_account.data.id
}

output "account_name" {
  value = azurerm_storage_account.data.name
}
