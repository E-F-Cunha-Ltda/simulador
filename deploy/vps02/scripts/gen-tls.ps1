<#
.SYNOPSIS
  Generate the HML-only CA and the two leaf certificates, OUTSIDE the repository.
.DESCRIPTION
  The CA private key (ca.key) stays on this Windows host under
  %LOCALAPPDATA%\simulador-vps02\tls and is never uploaded. A new HML-only CA is used (not the
  local developer CA) so a leaked HML leaf is not trusted by the local stack. Only ca.crt,
  server.crt/key and server-clouds.crt/key go to vps-02 (deploy.ps1 -Action Certs).
  Local only: writes nothing on any VPS.
#>
[CmdletBinding()]
param([string]$OutDir = (Join-Path $env:LOCALAPPDATA 'simulador-vps02\tls'), [switch]$Force)
. "$PSScriptRoot\_common.ps1"

$resolvedOut = [IO.Path]::GetFullPath($OutDir)
if ($resolvedOut.StartsWith($script:RepoRoot, [StringComparison]::OrdinalIgnoreCase)) {
    throw "refusing to write key material inside the repository: $resolvedOut"
}
$python = Join-Path $script:RepoRoot '.venv\Scripts\python.exe'
Push-Location $script:RepoRoot
try {
    if ((Test-Path (Join-Path $resolvedOut 'ca.crt')) -and -not $Force) {
        Write-Host "CA already exists in $resolvedOut (use -Force to regenerate); checking the front leaf only."
    } else {
        Invoke-Checked 'generate CA + Azure leaf' { & $python emulators\azure-sim\scripts\gen_dev_tls.py --out $resolvedOut }
    }
    # The front leaf must name every sim-front alias (opencost.synthetic-clouds.test is not a generator default).
    Invoke-Checked 'generate/verify cloud-front leaf' { & $python (Join-Path $PSScriptRoot 'front_leaf.py') $resolvedOut }
    # Kubernetes simulators (FEAT-005): CA + apiserver certificate + tokens per kwok cluster, next to the tls dir and never
    # inside the repository. The ca.key of each cluster stays here; deploy.ps1 uploads an explicit allow-list.
    $k8sDir = Join-Path (Split-Path $resolvedOut -Parent) 'k8s'
    Invoke-Checked 'generate/verify kwok cluster PKI' { & $python (Join-Path $PSScriptRoot 'gen_k8s_pki.py') $k8sDir }
} finally { Pop-Location }

# Lock the directory down to the current user (ca.key must not be readable by others).
icacls $resolvedOut /inheritance:r /grant:r "$($env:USERNAME):(OI)(CI)F" | Out-Null
icacls (Join-Path (Split-Path $resolvedOut -Parent) 'k8s') /inheritance:r /grant:r "$($env:USERNAME):(OI)(CI)F" | Out-Null
Write-Host "wrote $resolvedOut"
Write-Host ("ca.crt sha256: " + (Get-FileHash (Join-Path $resolvedOut 'ca.crt')).Hash)
