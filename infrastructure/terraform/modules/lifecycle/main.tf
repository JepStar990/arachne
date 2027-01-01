# Storage lifecycle policy (ADR-005): never delete raw data.
#
# Tier-down (hot → cool → cold → archive) was REMOVED 2027-01-01 — ADR-005
# amendment: transaction costs dominate at this corpus size. The chain billed
# as write operations at each destination tier's (higher) rate, several times
# the upload cost, to save cents of capacity per month. Everything stays Hot
# until a cost review says otherwise.
#
# One documented deletion exception:
#   - control/backups/      delete after 35 days (regenerated nightly;
#                           superseded, not lost — ADR-005/009)

variable "storage_account_id" {
  type = string
}

resource "azurerm_storage_management_policy" "never_delete" {
  storage_account_id = var.storage_account_id

  # Nightly backups are superseded, not lost (ADR-005/009).
  rule {
    name    = "backups-rotate-35d"
    enabled = true
    filters {
      blob_types   = ["blockBlob"]
      prefix_match = ["control/backups/"]
    }
    actions {
      base_blob {
        delete_after_days_since_modification_greater_than = 35
      }
    }
  }
}
