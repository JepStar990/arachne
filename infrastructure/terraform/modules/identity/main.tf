# Identities and least-privilege data-plane roles (ADR-006).
#
# The app registrations themselves are created in the portal (bootstrap
# runbook) — Terraform only wires the RBAC:
#   - uploader: custom role WITHOUT delete, scoped to the data account
#   - GitHub Actions: Blob Data Reader on the data account (heartbeat check)
#     and Blob Data Contributor on the CONTROL account (terraform state);
#     Contributor on the control resource group is assigned manually in the
#     portal during bootstrap.

variable "data_account_id" {
  type = string
}

variable "control_account_id" {
  type = string
}

variable "uploader_principal_id" {
  description = "Object id of the arachne-uploader-local app registration"
  type        = string
}

variable "github_principal_id" {
  description = "Object id of the arachne-github-actions app registration"
  type        = string
}

# The uploader may create and read blobs, and NOTHING else on the data plane.
# A management-plane lock does not stop data-plane deletion — this role does
# (ADR-006 / review amendment F).
resource "azurerm_role_definition" "blob_create_read_no_delete" {
  name        = "Arachne Blob Create+Read (no delete)"
  scope       = var.data_account_id
  description = "Create, read and append blobs; deletion excluded by construction"

  permissions {
    actions = []

    data_actions = [
      "Microsoft.Storage/storageAccounts/blobServices/containers/blobs/read",
      "Microsoft.Storage/storageAccounts/blobServices/containers/blobs/write",
      "Microsoft.Storage/storageAccounts/blobServices/containers/blobs/add/action",
      "Microsoft.Storage/storageAccounts/blobServices/containers/blobs/move/action",
      "Microsoft.Storage/storageAccounts/blobServices/containers/blobs/tags/read",
      "Microsoft.Storage/storageAccounts/blobServices/containers/blobs/tags/write",
      "Microsoft.Storage/storageAccounts/blobServices/containers/read",
    ]

    not_data_actions = [
      "Microsoft.Storage/storageAccounts/blobServices/containers/blobs/delete",
      "Microsoft.Storage/storageAccounts/blobServices/containers/blobs/deleteBlobVersion/action",
      "Microsoft.Storage/storageAccounts/blobServices/containers/blobs/permanentDelete/action",
    ]
  }
}

resource "azurerm_role_assignment" "uploader_data" {
  scope                = var.data_account_id
  role_definition_name = azurerm_role_definition.blob_create_read_no_delete.name
  principal_id         = var.uploader_principal_id
}

# GitHub Actions: read-only on the data account (heartbeat freshness check).
resource "azurerm_role_assignment" "github_data_reader" {
  scope                = var.data_account_id
  role_definition_name = "Storage Blob Data Reader"
  principal_id         = var.github_principal_id
}

# GitHub Actions: terraform state on the control account.
resource "azurerm_role_assignment" "github_control_state" {
  scope                = var.control_account_id
  role_definition_name = "Storage Blob Data Contributor"
  principal_id         = var.github_principal_id
}
