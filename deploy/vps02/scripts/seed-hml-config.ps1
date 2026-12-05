<#
.SYNOPSIS
  Seed the HML cost configuration CloudPilot's screens need: budgets and cost-dimension rules. PHASE C.

.DESCRIPTION
  Pipes bin/seed_hml_config.py into `python -` inside hml-backend over ssh, the same way
  seed-hml-accounts.ps1 does, so the admin login comes from the container's own ADMIN_BOOTSTRAP_*
  env and no secret is printed. Every object is created through the API (no SQL, no direct row).

  Idempotent: an object whose name already exists is skipped, never rewritten. Budget limits are
  sized from the provider's measured monthly cost (POST /costs/analyze, last 30 complete days),
  rounded up to the next 500 USD; a provider without data is skipped and reported.

  -DryRun prints every call (method, path, body keys) and writes nothing.
#>
[CmdletBinding()]
param([switch]$DryRun)
. "$PSScriptRoot\_common.ps1"
Assert-HostKey
$args_ = @()
if ($DryRun) { $args_ += '--dry-run' }
Invoke-Vps02 ("podman exec -i hml-backend /app/.venv/bin/python - $($args_ -join ' ')") -StdinFile (Join-Path $script:Vps02Dir 'bin\seed_hml_config.py')
