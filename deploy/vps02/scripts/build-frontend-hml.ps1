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
Invoke-Checked "docker build $ref (VITE_API_URL=$ApiUrl)" {
    docker build --target production --build-arg "VITE_API_URL=$ApiUrl" --build-arg "APP_COMMIT=$CpTag-hml" -t $ref $frontend
}
if ($Push) { Invoke-Checked "docker push $ref" { docker push $ref } } else { Write-Host "built locally, NOT pushed: $ref" }
