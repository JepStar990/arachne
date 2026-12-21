# Storage lifecycle policy (ADR-005): tier down, never delete — with two
# documented exceptions:
#   - control/backups/      delete after 35 days (regenerated nightly)
#   - manifests/active/     excluded from tiering (append blobs cannot tier
#                           to cold/archive; they stay hot, small, disposable)

variable "storage_account_id" {
  type = string
}

resource "azurerm_storage_management_policy" "never_delete" {
  storage_account_id = var.storage_account_id

  rule {
    name    = "raw-tier-down"
    enabled = true
    filters {
      blob_types   = ["blockBlob"]
      prefix_match = ["raw/"]
    }
    actions {
      base_blob {
        tier_to_cool_after_days_since_modification_greater_than    = 30
        tier_to_cold_after_days_since_modification_greater_than    = 90
        tier_to_archive_after_days_since_modification_greater_than = 180
      }
    }
  }

  rule {
    name    = "quarantine-tier-down"
    enabled = true
    filters {
      blob_types   = ["blockBlob"]
      prefix_match = ["quarantine/"]
    }
    actions {
      base_blob {
        tier_to_cool_after_days_since_modification_greater_than    = 30
        tier_to_cold_after_days_since_modification_greater_than    = 90
        tier_to_archive_after_days_since_modification_greater_than = 180
      }
    }
  }

  rule {
    name    = "compacted-manifests-tier-down"
    enabled = true
    filters {
      blob_types   = ["blockBlob"]
      prefix_match = ["manifests/compacted/"]
    }
    actions {
      base_blob {
        tier_to_cool_after_days_since_modification_greater_than    = 30
        tier_to_cold_after_days_since_modification_greater_than    = 90
        tier_to_archive_after_days_since_modification_greater_than = 180
      }
    }
  }

  # Exception 1: nightly backups are superseded, not lost (ADR-005/009).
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
