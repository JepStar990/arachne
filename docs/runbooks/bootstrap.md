# Runbook: Bootstrap (portal + local terraform, ADR-006)

One manual session breaks the chicken-and-egg (identities need a tenant;
terraform needs an identity). Everything after this is CI.

## 0. Prerequisites

- An Azure subscription and an Entra tenant (a personal Microsoft account
  needs a free tenant created first — this blocks everything if missing).
- `terraform` binary on the operator machine (`~/.local/bin/terraform`).
- A short unique suffix, e.g. `z3x9`, used in both storage account names.

## 1. Generate the uploader certificate (local)

```bash
mkdir -p ~/certs && chmod 700 ~/certs
openssl req -x509 -newkey rsa:2048 -keyout ~/certs/arachne-uploader.pem \
  -out ~/certs/arachne-uploader.cer -days 730 -nodes \
  -subj "/CN=arachne-uploader-local"
chmod 600 ~/certs/arachne-uploader.pem
```

## 2. Portal: app registrations

**arachne-uploader-local** — Entra → App registrations → New registration:
- Name: `arachne-uploader-local`
- Supported account types: Accounts in this organizational directory only
- Certificates & secrets → Certificates → Upload certificate →
  `~/certs/arachne-uploader.cer`
- Note the Application (client) ID and the Object ID (under Managed
  application in local directory).

**arachne-github-actions** — New registration, same tenant:
- Name: `arachne-github-actions`
- Certificates & secrets → Federated credentials → Add credential:
  - Scenario: GitHub Actions deploying Azure resources
  - Organization: `JepStar990`, Repository: `arachne`, Entity type: Branch,
    Branch: `main`
  - Issuer is pre-filled: `https://token.actions.githubusercontent.com`
- Note the Application (client) ID and the Object ID.

The federated subject string is `repo:JepStar990/arachne:ref:refs/heads/main` —
it must match EXACTLY; renames break auth silently.

## 3. Portal: resource group + role assignments

- Resource groups → Create: `rg-arachne-control`, West Europe.
- On `rg-arachne-control` → Access control (IAM) → Add role assignment:
  - `arachne-uploader-local`: **Contributor** (temporary — needed only for
    the local bootstrap apply; remove after state migration).
  - `arachne-github-actions`: **Contributor** (terraform plan/apply).
- ~5 minutes of RBAC propagation delay — expect and wait for it.

## 4. Local bootstrap apply

```bash
cd infrastructure/terraform/bootstrap
cp terraform.tfvars.example terraform.tfvars   # fill in real values
terraform init
terraform plan     # review: 1 RG + 1 storage account + 1 container
terraform apply
```

## 5. Migrate the bootstrap state into the control account

```bash
cd infrastructure/terraform/bootstrap
terraform init -migrate-state \
  -backend-config="resource_group_name=rg-arachne-control" \
  -backend-config="storage_account_name=arachnectl<SUFFIX>" \
  -backend-config="container_name=tfstate" \
  -backend-config="key=bootstrap.tfstate"
```

## 6. Configure GitHub

Repo → Settings → Secrets and variables → Actions:
- **Secrets:** `AZURE_CLIENT_ID` (github app client id), `AZURE_TENANT_ID`,
  `AZURE_SUBSCRIPTION_ID`.
- **Variables:** `TF_CONTROL_RG`, `TF_CONTROL_ACCOUNT`, `TF_DATA_ACCOUNT`,
  `TF_UPLOADER_PRINCIPAL` (uploader object id), `TF_GITHUB_PRINCIPAL`
  (github app object id).

## 7. Remove the temporary Contributor role

The uploader identity must never hold management-plane Contributor beyond the
bootstrap — its standing permission is the custom no-delete data role only
(applied by the prod environment).

The prod environment itself is applied via `terraform-apply` (workflow
dispatch) — the Phase 5 cost gate must be passed first.
