#Requires -Version 7
<#
.SYNOPSIS
    One command that brings the whole local environment back after the Docker
    engine was stopped (or Windows rebooted).

.DESCRIPTION
    WHY THIS EXISTS (measured 2026-10-28 on this host, on the Podman machine):

      * Stopping the Podman machine killed every container, and NOTHING restarted
        them when the machine came back -- not even the ones with
        `restart=unless-stopped`. The restart policy is honoured only while
        the service lives; it does not survive the service lifecycle.
      * The emulators must also be re-attached to the CloudPilot bridge
        (`cloudpilot-deploy_cloudpilot_net`) with their DNS aliases, or the
        TLS front crash-loops with `host not found in upstream
        "bigquery-emulator:9050"`. `ensure-cloudpilot.ps1` owns that step.
      * The k8s-sim plane is NOT part of `scripts/synthetic-clouds/up.ps1`
        (that script owns the three cloud planes). It is created and started
        by `ensure-cloudpilot.ps1`, from `compose.k8s.yaml` and without a
        rebuild -- so the last step of this script brings it up too.

    THE RUNTIME IS NOW DOCKER (2026-11-28). The local engine is Kiri, in WSL2,
    reached over the Docker Engine API through the `kiri` context. There is NO
    container "machine" any more: the engine lives in a WSL2 distribution that
    the host starts, so there is nothing for this script to boot, no orphan
    proxy to clean and no "already running" race between controllers -- the
    step below is only a readiness wait on the engine, and it fails with the
    same exit code 2 when the engine never answers.

    ORDER MATTERS: engine -> CloudPilot stack -> simulators -> integration.
    The simulators' compose must not start before the CloudPilot bridge
    exists, and the integration step must come last (it is what attaches the
    emulators to that bridge).

.PARAMETER SkipSimulators
    Only bring back the CloudPilot stack (no azure/gcp/aws simulators). The
    k8s-sim plane is NOT part of this flag: it is created and started by the
    integration step (ensure-cloudpilot.ps1), so it comes up with it.

.PARAMETER SkipIntegration
    Skip the ensure-cloudpilot step (aliases/CA/estate).

.PARAMETER SkipEngine
    Assume the Docker engine is already answering. `-SkipMachine` is accepted
    as an alias of the old Podman-era flag.

.EXAMPLE
    .\cold-start.ps1
    .\cold-start.ps1 -SkipSimulators
#>
[CmdletBinding()]
param(
    [switch]$SkipSimulators,
    [switch]$SkipIntegration,
    [Alias('SkipMachine')]
    [switch]$SkipEngine
)

$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest

$IntegrationDir = $PSScriptRoot
$RepoRoot = (Resolve-Path (Join-Path $IntegrationDir '..\..\..')).Path
$CloudPilotRoot = 'C:\Projetos\cloudpilot-deploy'
$ComposeLocal = Join-Path $CloudPilotRoot 'scripts\compose-local.ps1'
$SimulatorsUp = Join-Path $RepoRoot 'scripts\synthetic-clouds\up.ps1'
$EnsureScript = Join-Path $IntegrationDir 'ensure-cloudpilot.ps1'

$DockerBin = Join-Path $env:LOCALAPPDATA 'Kiri\bin\docker.exe'
if (-not (Test-Path $DockerBin)) { $DockerBin = 'docker' }

$script:Problems = [System.Collections.Generic.List[string]]::new()

function Write-Step([string]$Message) {
    Write-Host "==> $Message" -ForegroundColor Cyan
}

function Write-Problem([string]$Message) {
    $script:Problems.Add($Message) | Out-Null
    Write-Host "    [PROBLEMA] $Message" -ForegroundColor Red
}

function Test-EngineResponding {
    & $DockerBin info *> $null
    return ($LASTEXITCODE -eq 0)
}

function Start-EngineIfNeeded {
    # The Podman machine had to be started by hand; the Kiri engine does not:
    # it lives in a WSL2 distribution the host keeps alive, so there is no
    # "machine start" to run and no orphan proxy (gvproxy) to clean. What is
    # left is the readiness wait -- the engine may still be coming up right
    # after a reboot.
    Write-Step 'Docker engine (Kiri)'
    if (Test-EngineResponding) {
        Write-Host '    o motor ja responde - nada a fazer' -ForegroundColor DarkGray
        return $true
    }

    Write-Host '    aguardando o motor responder...'
    for ($i = 0; $i -lt 60; $i++) {
        if (Test-EngineResponding) {
            Write-Host '    motor respondendo' -ForegroundColor Green
            return $true
        }
        Start-Sleep -Seconds 3
    }
    Write-Problem 'o motor Docker (Kiri) nao respondeu apos 180s'
    return $false
}

function Invoke-Step([string]$Label, [string]$ScriptPath, [string[]]$ScriptArgs) {
    Write-Step $Label
    if (-not (Test-Path $ScriptPath)) {
        Write-Problem "script ausente: $ScriptPath"
        return $false
    }
    & pwsh.exe -NoProfile -File $ScriptPath @ScriptArgs
    if ($LASTEXITCODE -ne 0) {
        Write-Problem "$Label falhou (exit $LASTEXITCODE)"
        return $false
    }
    return $true
}

function Show-Summary {
    Write-Host ''
    Write-Host '=== estado final ===' -ForegroundColor Cyan
    $rows = @(
        @{ label = 'CloudPilot frontend'; url = 'http://localhost:5174/' },
        @{ label = 'CloudPilot API';      url = 'http://localhost:8000/health' },
        @{ label = 'CIP API';             url = 'http://localhost:8001/health' },
        @{ label = 'azure-sim';           url = 'http://localhost:8080/healthz' },
        @{ label = 'gcp-sim';             url = 'http://localhost:8085/healthz' },
        @{ label = 'aws-sim';             url = 'http://localhost:8086/healthz' },
        @{ label = 'k8s-sim';             url = 'http://localhost:8089/healthz' }
    )
    foreach ($r in $rows) {
        try {
            $resp = Invoke-WebRequest -Uri $r.url -UseBasicParsing -TimeoutSec 8
            Write-Host ("    {0,-20} {1}" -f $r.label, $resp.StatusCode) -ForegroundColor Green
        } catch {
            Write-Host ("    {0,-20} FALHOU" -f $r.label) -ForegroundColor Red
            $script:Problems.Add("endpoint $($r.label) nao respondeu") | Out-Null
        }
    }

    Write-Host ''
    Write-Host '=== containers ===' -ForegroundColor Cyan
    & $DockerBin ps -a --format '{{.Names}} | {{.Status}}' 2>$null | Sort-Object | ForEach-Object {
        Write-Host "    $_"
    }
}

# ── main ────────────────────────────────────────────────────────────────────
Write-Host '=== cold start: CloudPilot + simuladores ===' -ForegroundColor Cyan

if (-not $SkipEngine) {
    if (-not (Start-EngineIfNeeded)) {
        Show-Summary
        Write-Host ''
        Write-Host 'FALHOU: o motor Docker (Kiri) nao respondeu.' -ForegroundColor Red
        exit 2
    }
} else {
    Write-Step 'Docker engine (assumido no ar)'
}

Invoke-Step 'stack CloudPilot + CIP' $ComposeLocal @('-Action', 'up') | Out-Null

if (-not $SkipSimulators) {
    Invoke-Step 'planos de nuvem sintetica (azure/gcp/aws)' $SimulatorsUp @() | Out-Null
} else {
    Write-Step 'planos de nuvem sintetica (pulados)'
}

if (-not $SkipIntegration) {
    Invoke-Step 'integracao CloudPilot <-> simulador (aliases/CA/estate/k8s-sim)' $EnsureScript @('-Quiet') | Out-Null
} else {
    Write-Step 'integracao (pulada)'
}

Show-Summary

Write-Host ''
if ($script:Problems.Count -eq 0) {
    Write-Host 'COLD START OK - ambiente completo.' -ForegroundColor Green
    exit 0
}
Write-Host ("COLD START COM {0} PROBLEMA(S):" -f $script:Problems.Count) -ForegroundColor Red
foreach ($p in $script:Problems) { Write-Host "  - $p" }
exit 1
