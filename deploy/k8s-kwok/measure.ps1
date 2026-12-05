<#
.SYNOPSIS
Measure RAM/CPU of the three kwok clusters (+ Karpenter KWOK and the metrics shims) in four phases (FEAT-006).

.DESCRIPTION
`docker stats --no-stream` of every container of the clusters (kwok-kwok-<c>-*, karpenter-kwok-<c>,
karpenter-shim-<c>), -Samples times per phase:

  idle    the clusters seeded and at rest
  seed    while `cluster.ps1 -Action seed -Cloud all -At <as_of>` runs (its wall time is the seeding time)
  burst   while the CloudPilot read contract runs (tests/contract_cloudpilot test_operations.py + test_nodes.py,
          the CloudPilot interpreter, K8S_CONTRACT=1)
  scale   after `kubectl scale deployment/<name> --replicas=2` on every cluster (kcm + scheduler + KWOK create the
          pod), before scaling back to the seed's replica count

plus the latency of `kubectl top pods -A` per cluster. Writes deploy/k8s-kwok/.state/measure/measure.json
(git-ignored) and replaces the block between the markers `<!-- measure:begin -->` / `<!-- measure:end -->` of
docs/regression/k8s-cobertura-abas.md with the tables (peak and mean per component and per cluster, N samples).

    pwsh -File deploy\k8s-kwok\measure.ps1 [-Samples 5] [-AsOf 2026-02-10T12:00:00Z] [-ScaleDeployment catalog-api]
#>
param(
    [int]$Samples = 5,
    [string]$AsOf = '2026-02-10T12:00:00Z',
    [string]$ScaleDeployment = 'catalog-api',
    [string]$ScaleNamespace = 'catalog'
)
$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest
$Here = $PSScriptRoot
$Repo = (Resolve-Path (Join-Path $Here '..\..')).Path
$State = Join-Path $Here '.state'
$Clusters = @('eks', 'aks', 'gke')
$CloudPilotPython = 'D:\Projetos\cloudpilot-deploy\backend\.venv\Scripts\python.exe'
$Doc = Join-Path $Repo 'docs\regression\k8s-cobertura-abas.md'

function ConvertTo-MiB([string]$text) {
    if ($text -notmatch '^\s*([\d.]+)\s*([KMG]i?B|B)') { return 0.0 }
    $v = [double]$Matches[1]
    switch -Regex ($Matches[2]) { '^G' { return $v * 1024 } '^M' { return $v } '^K' { return $v / 1024 } default { return $v / 1MB } }
}

function Get-Sample {
    $lines = docker stats --no-stream --format '{{.Name}}|{{.MemUsage}}|{{.CPUPerc}}' 2>$null
    foreach ($line in $lines) {
        $name, $mem, $cpu = $line -split '\|'
        if ($name -notmatch '^(kwok-kwok-(eks|aks|gke)-|karpenter-(kwok|shim)-(eks|aks|gke)$)') { continue }
        $cluster = if ($name -match '-(eks|aks|gke)(-|$)') { $Matches[1] } else { '?' }
        $component = ($name -replace "^kwok-kwok-$cluster-", '') -replace "-$cluster$", ''
        [pscustomobject]@{ cluster = $cluster; component = $component; mib = [math]::Round((ConvertTo-MiB ($mem -split '/')[0]), 1); cpu = [double]($cpu.TrimEnd('%')) }
    }
}

function Measure-Phase([string]$phase, [scriptblock]$during = $null) {
    $job = if ($during) { Start-Job -ScriptBlock $during } else { $null }
    $rows = @()
    for ($i = 0; $i -lt $Samples; $i++) {
        $rows += Get-Sample | ForEach-Object { $_ | Add-Member -NotePropertyName phase -NotePropertyValue $phase -PassThru }
        Start-Sleep -Seconds 2
    }
    if ($job) { Wait-Job $job | Out-Null; $out = Receive-Job $job; Remove-Job $job; return @{ rows = $rows; out = $out } }
    return @{ rows = $rows; out = $null }
}

$all = @()
Write-Host "[measure] idle"
$all += (Measure-Phase 'idle').rows

Write-Host "[measure] seed"
$seedStart = Get-Date
$seed = Measure-Phase 'seed' ([scriptblock]::Create("pwsh -NoProfile -File '$Here\cluster.ps1' -Action seed -Cloud all -At $AsOf *> '$State\measure-seed.log'; `$LASTEXITCODE"))
$seedSeconds = [math]::Round(((Get-Date) - $seedStart).TotalSeconds, 1)
$all += $seed.rows

Write-Host "[measure] burst (CloudPilot read contract)"
$burst = Measure-Phase 'burst' ([scriptblock]::Create("Set-Location '$Repo'; `$env:K8S_CONTRACT='1'; `$env:PYTHONDONTWRITEBYTECODE='1'; & '$CloudPilotPython' -m pytest tests\contract_cloudpilot\test_operations.py tests\contract_cloudpilot\test_nodes.py -p no:cacheprovider -q -W ignore *> '$State\measure-burst.log'; `$LASTEXITCODE"))
$all += $burst.rows

Write-Host "[measure] scale"
foreach ($c in $Clusters) { kubectl --kubeconfig (Join-Path $State "$c\kubeconfig") scale "deployment/$ScaleDeployment" -n $ScaleNamespace --replicas=2 | Out-Null }
Start-Sleep -Seconds 10
$all += (Measure-Phase 'scale').rows
foreach ($c in $Clusters) { kubectl --kubeconfig (Join-Path $State "$c\kubeconfig") scale "deployment/$ScaleDeployment" -n $ScaleNamespace --replicas=1 | Out-Null }

$top = @{}
foreach ($c in $Clusters) {
    $ms = (Measure-Command { kubectl --kubeconfig (Join-Path $State "$c\kubeconfig") top pods -A 2>&1 | Out-Null }).TotalMilliseconds
    $top[$c] = [math]::Round($ms)
}

$perComponent = $all | Group-Object cluster, component | ForEach-Object {
    $m = $_.Group | Measure-Object mib -Maximum -Average
    $p = $_.Group | Measure-Object cpu -Maximum -Average
    [pscustomobject]@{ cluster = $_.Group[0].cluster; component = $_.Group[0].component; n = $_.Count
        peak_mib = [math]::Round($m.Maximum, 1); mean_mib = [math]::Round($m.Average, 1)
        peak_cpu = [math]::Round($p.Maximum, 2); mean_cpu = [math]::Round($p.Average, 2) }
} | Sort-Object cluster, component
# Per cluster and phase: the sum of the components of one sample, then peak/mean over the samples of the phase.
$perCluster = $all | Group-Object cluster, phase | ForEach-Object {
    $byComponent = $_.Group | Group-Object component
    $n = ($byComponent | Measure-Object Count -Minimum).Minimum
    $totals = for ($i = 0; $i -lt $n; $i++) { ($byComponent | ForEach-Object { $_.Group[$i].mib } | Measure-Object -Sum).Sum }
    $cpus = for ($i = 0; $i -lt $n; $i++) { ($byComponent | ForEach-Object { $_.Group[$i].cpu } | Measure-Object -Sum).Sum }
    [pscustomobject]@{ cluster = $_.Group[0].cluster; phase = $_.Group[0].phase; n = $n
        peak_mib = [math]::Round(($totals | Measure-Object -Maximum).Maximum, 1); mean_mib = [math]::Round(($totals | Measure-Object -Average).Average, 1)
        peak_cpu = [math]::Round(($cpus | Measure-Object -Maximum).Maximum, 2); mean_cpu = [math]::Round(($cpus | Measure-Object -Average).Average, 2) }
} | Sort-Object cluster, phase

$result = [ordered]@{
    measured_at = (Get-Date).ToUniversalTime().ToString('yyyy-MM-ddTHH:mm:ssZ'); samples_per_phase = $Samples
    seed_seconds_all_clusters = $seedSeconds; seed_exit = ($seed.out | Select-Object -Last 1); burst_exit = ($burst.out | Select-Object -Last 1)
    kubectl_top_ms = $top; per_component = $perComponent; per_cluster_phase = $perCluster
}
New-Item -ItemType Directory -Force (Join-Path $State 'measure') | Out-Null
$result | ConvertTo-Json -Depth 6 | Set-Content (Join-Path $State 'measure\measure.json') -Encoding utf8

$md = @("Medido em $($result.measured_at) (Docker 27.5.1 / Kiri, $Samples amostras ``docker stats --no-stream`` por fase; MiB e % de CPU de 1 núcleo).", '',
    "Semeadura dos três clusters (``cluster.ps1 -Action seed -Cloud all``): **$seedSeconds s** (saída $($result.seed_exit)). Rajada de leitura do contrato: saída $($result.burst_exit).",
    "Latência de ``kubectl top pods -A``: EKS $($top.eks) ms, AKS $($top.aks) ms, GKE $($top.gke) ms.", '',
    '| Cluster | Fase | N | Pico MiB | Média MiB | Pico CPU % | Média CPU % |', '|---|---|---|---|---|---|---|')
$md += $perCluster | ForEach-Object { "| $($_.cluster) | $($_.phase) | $($_.n) | $($_.peak_mib) | $($_.mean_mib) | $($_.peak_cpu) | $($_.mean_cpu) |" }
$md += @('', '| Cluster | Componente | N | Pico MiB | Média MiB | Pico CPU % | Média CPU % |', '|---|---|---|---|---|---|---|')
$md += $perComponent | ForEach-Object { "| $($_.cluster) | $($_.component) | $($_.n) | $($_.peak_mib) | $($_.mean_mib) | $($_.peak_cpu) | $($_.mean_cpu) |" }
if (Test-Path $Doc) {
    $text = [IO.File]::ReadAllText($Doc)
    $begin = '<!-- measure:begin -->'; $end = '<!-- measure:end -->'
    $a = $text.IndexOf($begin); $b = $text.IndexOf($end)
    if ($a -ge 0 -and $b -gt $a) {
        $text = $text.Substring(0, $a + $begin.Length) + "`n" + ($md -join "`n") + "`n" + $text.Substring($b)
        [IO.File]::WriteAllText($Doc, $text.Replace("`r`n", "`n"))
    }
}
Write-Host ($md -join "`n")
