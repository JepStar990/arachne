# Runbook: Bootstrap (az CLI, ADR-006)

One authenticated session breaks the chicken-and-egg (identities need a
tenant; terraform needs an identity). This runbook reflects the DEPLOYED
flow: az CLI (device-code) instead of portal clicks, North Europe instead of
West Europe (region eligibility, ADR-001).

## 0. Prerequisites

- An Azure subscription and an Entra tenant (a personal Microsoft account
  needs a free tenant created first — this blocks everything if missing).
- az CLI (user-level `~/bin/az` wrapper on this box) and terraform
  (`~/.local/bin/terraform`).
- A short unique suffix, e.g. `a6k2`, for both storage account names.

## 1. Authenticate

```bash
~/bin/az login --use-device-code   # operator approves at login.microsoft.com/device
~/bin/az account show -o tsv --query "[name,id,tenantId]"
```

## 2. Generate the uploader certificate (local)

```bash
mkdir -p ~/certs && chmod 700 ~/certs
openssl req -x509 -newkey rsa:2048 -keyout ~/certs/arachne-uploader-key.pem \
  -out ~/certs/arachne-uploader.cer -days 730 -nodes \
  -subj "/CN=arachne-uploader-local"
# azure-identity wants cert+key in ONE pem; azurerm wants a pfx:
cat ~/certs/arachne-uploader.cer ~/certs/arachne-uploader-key.pem > ~/certs/arachne-uploader.pem
openssl pkcs12 -export -out ~/certs/arachne-uploader.pfx \
  -inkey ~/certs/arachne-uploader-key.pem -in ~/certs/arachne-uploader.cer \
  -passout pass:arachne-local -name arachne-uploader-local
chmod 600 ~/certs/*
```

## 3. Resource groups (operator session — keeps SPs RG-scoped)

```bash
az group create -n rg-arachne-control -l northeurope
az group create -n rg-arachne-data    -l northeurope
az provider register -n Microsoft.Storage --wait
az provider register -n Microsoft.Authorization --wait
```

## 4. App registrations + credentials (az CLI)

```bash
UP_APP=$(az ad app create --display-name arachne-uploader-local \
  --sign-in-audience AzureADMyOrg -o tsv --query appId)
az ad sp create --id $UP_APP -o tsv --query id   # note the object id

# Register the certificate (az's --cert wants base64 DER, not a pem path —
# the known "Incorrect padding" bug):
python3 - <<'EOF'
import base64
from cryptography import x509
from cryptography.hazmat.primitives.serialization import Encoding
cert = x509.load_pem_x509_certificate(open("/home/ryomen/certs/arachne-uploader.cer","rb").read())
open("/tmp/arachne-uploader.b64","w").write(base64.standard_b64encode(cert.public_bytes(Encoding.DER)).decode())
EOF
az ad app credential reset --id $UP_APP --cert @/tmp/arachne-uploader.b64

GH_APP=$(az ad app create --display-name arachne-github-actions \
  --sign-in-audience AzureADMyOrg -o tsv --query appId)
az ad sp create --id $GH_APP -o tsv --query id   # note the object id

# Federated credentials — private repos present NUMERIC subject claims:
az ad app federated-credential create --id $GH_APP --parameters '{
  "name":"github-main-branch",
  "issuer":"https://token.actions.githubusercontent.com",
  "subject":"repo:JepStar990@142395130/arachne@1505683506:ref:refs/heads/main",
  "audiences":["api://AzureADTokenExchange"]}'
az ad app federated-credential create --id $GH_APP --parameters '{
  "name":"github-pull-request",
  "issuer":"https://token.actions.githubusercontent.com",
  "subject":"repo:JepStar990@142395130/arachne@1505683506:pull_request",
  "audiences":["api://AzureADTokenExchange"]}'
```

## 5. Role assignments (RG-scoped only — never subscription-wide)

```bash
# GitHub principal: management on both RGs + terraform state on control
az role assignment create --assignee $GH_SP --role Contributor \
  --scope /subscriptions/SUBSCRIPTION_ID/resourceGroups/rg-arachne-control
az role assignment create --assignee $GH_SP --role Contributor \
  --scope /subscriptions/SUBSCRIPTION_ID/resourceGroups/rg-arachne-data
az role assignment create --assignee $GH_SP --role "Storage Blob Data Contributor" \
  --scope .../resourceGroups/rg-arachne-control/providers/Microsoft.Storage/storageAccounts/arachnectl<SFX>

# Operator: data-plane read on the data account (portal browsing), state
# access on control
az role assignment create --assignee $(az ad signed-in-user show -o tsv --query id) \
  --role "Storage Blob Data Contributor" --scope .../arachnectl<SFX>
az role assignment create --assignee $(az ad signed-in-user show -o tsv --query id) \
  --role "Storage Blob Data Reader" --scope .../arachnedata<SFX>

# Temporary, for the local bootstrap apply only — REMOVE after:
az role assignment create --assignee $UP_SP --role Contributor \
  --scope /subscriptions/SUBSCRIPTION_ID/resourceGroups/rg-arachne-control
```

## 6. Bootstrap apply + state migration

```bash
cd infrastructure/terraform/bootstrap
cp terraform.tfvars.example terraform.tfvars   # real values; pfx path + password
terraform init && terraform plan && terraform apply
terraform init -migrate-state \
  -backend-config="resource_group_name=rg-arachne-control" \
  -backend-config="storage_account_name=arachnectl<SFX>" \
  -backend-config="container_name=tfstate" \
  -backend-config="key=bootstrap.tfstate"
# REMOVE the uploader SP's temporary Contributor now (ADR-006).
```

## 7. Prod environment

```bash
cd ../environments/prod
cp terraform.tfvars.example terraform.tfvars
terraform init -backend-config=... -backend-config=... -backend-config="container_name=tfstate" \
  -backend-config="key=prod.tfstate"
terraform plan && terraform apply    # or dispatch terraform-apply in CI
```

CI needs repo secrets (`AZURE_CLIENT_ID/TENANT_ID/SUBSCRIPTION_ID`,
`DATA_ACCOUNT_NAME`) and variables (`TF_CONTROL_RG`, `TF_CONTROL_ACCOUNT`,
`TF_DATA_ACCOUNT`, `TF_LOCATION`, `TF_UPLOADER_PRINCIPAL`,
`TF_GITHUB_PRINCIPAL`). ~5-minute RBAC propagation delay — expect it.
