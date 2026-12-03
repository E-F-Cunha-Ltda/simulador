<#
.SYNOPSIS
  Seed the HML CloudPilot with the synthetic AWS/GCP/Azure accounts (idempotent). PHASE C.
.DESCRIPTION
  Pipes bin/seed_hml_accounts.py into `python -` inside hml-backend over ssh. Credentials are
  generated inside the container at run time; the admin login comes from the container's own
  ADMIN_BOOTSTRAP_* env. Output carries HTTP codes and statuses only.
  Prerequisite: the Infisical KMS values in hml-app.env are filled (README, "Infisical bootstrap"),
  otherwise account creation cannot encrypt credentials.
#>
[CmdletBinding()]
param()
. "$PSScriptRoot\_common.ps1"
Assert-HostKey
Invoke-Vps02 'podman exec -i hml-backend /app/.venv/bin/python -' -StdinFile (Join-Path $script:Vps02Dir 'bin\seed_hml_accounts.py')
