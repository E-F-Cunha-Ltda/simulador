<#
.SYNOPSIS
  Build the HML-only CloudPilot frontend (VITE_API_URL baked at build time) from the
  cloudpilot-deploy checkout, READ-ONLY. Tag: <CpTag>-hml. -Push is Phase C.
.DESCRIPTION
  The production frontend bakes https://api.cloudpilot.app.br, so it cannot serve HML. HML is
  reached through an SSH tunnel (decision 1b): the browser calls http://localhost:8020.
  The CloudPilot working tree is not modified (docker build only reads it).
#>
[CmdletBinding()]
param(
    [string]$CloudPilotRepo = 'D:\Projetos\cloudpilot-deploy',
    [string]$CpTag = 'a3ea27b0',
    [string]$ApiUrl = 'http://localhost:8020',
    [switch]$Push
)
. "$PSScriptRoot\_common.ps1"

$ref = "$($script:Registry)/cloudpilot-frontend:$CpTag-hml"
$frontend = Join-Path $CloudPilotRepo 'frontend'
if (-not (Test-Path (Join-Path $frontend 'Dockerfile'))) { throw "no frontend/Dockerfile under $CloudPilotRepo" }
# The tag names $CpTag, so the sources built must be the ones at $CpTag: refuse any difference
# (committed or not) in frontend/ and packages/ between $CpTag and the checkout.
$drift = @(git -C $CloudPilotRepo diff --name-only $CpTag -- frontend packages) + @(git -C $CloudPilotRepo status --porcelain -- frontend packages)
if ($LASTEXITCODE -ne 0) { throw "cannot compare $CloudPilotRepo with $CpTag" }
if ($drift | Where-Object { $_ }) { throw "frontend/ or packages/ differ from $CpTag; check out $CpTag first:`n$($drift -join "`n")" }
# Same invocation as cloudpilot-deploy/scripts/deploy-vps.ps1: context is the repo root (the
# Dockerfile copies frontend/ and the prebuilt packages/ui), default target is production.
Invoke-Checked "docker build $ref (VITE_API_URL=$ApiUrl)" {
    docker build -f (Join-Path $frontend 'Dockerfile') --build-arg "VITE_API_URL=$ApiUrl" --build-arg 'VITE_APP_NAME=CloudPilot' `
        --build-arg 'VITE_CIP_ONLY=false' --build-arg "APP_COMMIT=$CpTag-hml" -t $ref $CloudPilotRepo
}
if ($Push) { Invoke-Checked "docker push $ref" { docker push $ref } } else { Write-Host "built locally, NOT pushed: $ref" }
