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
# The CUR promotion requires CloudAccount.external_account_id to be the 12-digit payer id
# ("CUR payer account configuration must be a 12-digit AWS account ID"), and for a static_keys
# account no API path sets it (create stores expected_account_id only for aws_assume_role; the
# connection check does not record the STS account). Measured on vps-02, 2026-12-03: 0 rows
# promoted until this was set. HML database only; idempotent (touches only a NULL value).
$sqlFile = New-TemporaryFile
try {
    Set-Content -Path $sqlFile -NoNewline -Value "update cloud_accounts set external_account_id='911368690069', expected_account_id=coalesce(expected_account_id,'911368690069') where provider='aws' and name='HML AWS (synthetic)' and external_account_id is null;`n"
    Invoke-Vps02 'podman exec -i hml-postgres sh -c ''psql -U "$POSTGRES_USER" -d cloudpilot_hml -At''' -StdinFile $sqlFile
} finally { Remove-Item $sqlFile -Force }
