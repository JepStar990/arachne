# ADR-006: Identity — certificate credential + GitHub OIDC, no shared keys, no Key Vault

- Status: Accepted
- Date: 2026-12-21

## Context

The uploader runs outside Azure and must authenticate to the storage account. Shared keys are the obvious wrong answer: they are permanent, unscoped, and can delete the archive. The box has no az CLI and the operator wants no heavyweight local tooling.

## Decision

Two Entra identities, no shared keys, no Key Vault (there are no secrets to vault):

- **`arachne-uploader-local`** — app registration with a **certificate credential** (openssl-generated keypair; private key held locally at 0600; public `.cer` uploaded in the portal). `azure.identity.aio.CertificateCredential` performs a plain client-assertion token exchange over HTTPS — no metadata endpoint, no az CLI.
- **`arachne-github-actions`** — app registration with **workload identity federation** for GitHub OIDC, used only by Terraform in Actions. The local box never touches this identity.

Permissions are deliberately asymmetric:

- The uploader gets a **custom data-plane role: blob read + create/write, delete excluded** — a management-plane `CanNotDelete` lock does not stop data-plane deletion, so least privilege itself must be non-deletable for raw objects.
- The GitHub principal gets Contributor scoped to the resource group (for Terraform) plus Blob Data Contributor on the control account (for tfstate). Containers are created by Terraform before the uploader ever runs (~5-minute RBAC propagation delay is called out in the bootstrap runbook).

Cert expiry cannot fail silently: `check-auth` (token acquire + storage ping) runs hourly via systemd timer, and the rotation runbook uses the fact that app registrations support multiple simultaneous certificate credentials (provision new, verify, remove old).

## Consequences

- No secret material ever exists in the repo, CI, or environment beyond the 0600 PEM on the box.
- Expiry is an operational task with an alarm, not a doc that rots.
- If a secret-bearing component appears later (e.g., queue SAS), Key Vault is revisited then.
