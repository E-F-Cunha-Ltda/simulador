<#
.SYNOPSIS
  Local kwokctl harness: one fake Kubernetes cluster per cloud (kwok-eks, kwok-aks, kwok-gke) seeded with the
  estate's cluster content (FEAT-001 bundle).

.DESCRIPTION
  -Action up      create the cluster (apiserver of the captured version, static bearer token, metrics-server,
                  kube-controller-manager with the D3 allowlist, kube-scheduler)
  -Action seed    build the bundle, seed it (kcm stopped during the first pass, then started; second pass writes
                  the StatefulSet revision), then tick the usage at -At (default: now, read HERE, never by the generator)
  -Action tick    re-apply the usage annotations of usage_at(-At)
  -Action verify  compare the cluster with the bundle (counts, /version, VPA status, metrics.k8s.io usage at the last
                  tick), print `kubectl top pods -A` and 5 `docker stats` samples
  -Action gate    D3 stability gate: watch -Minutes (default 15) for pod uid/name/nodeName, ReplicaSet and
                  Deployment replica changes, then scale a Deployment and check the controllers + KWOK act
  -Action karpenter  run Karpenter KWOK for the cluster (outside it, KUBECONFIG), seed the Karpenter objects and,
                  on EKS/GKE, the metrics shim + the karpenter Service pod IP (FEAT-003). K8S_SEED_KARPENTER_LAB=0
                  skips the kwok-lab NodePool
  -Action karpenter-down  remove the Karpenter and shim containers of the cluster
  -Action status  list the cluster containers
  -Action down    delete the cluster and its state

  State (tokens, kubeconfigs, CA, rendered configs, bundles) lives in deploy/k8s-kwok/.state/<cloud>/, which is
  git-ignored and excluded from every image context. The token never appears in any tracked file or log.

.EXAMPLE
  pwsh -File deploy\k8s-kwok\cluster.ps1 -Action up -Cloud all
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory)][ValidateSet('up', 'down', 'status', 'verify', 'seed', 'tick', 'gate', 'karpenter', 'karpenter-down')][string]$Action,
    [ValidateSet('eks', 'aks', 'gke', 'all')][string]$Cloud = 'all',
    [string]$At = '',
    [string]$AsOf = '2026-02-10T12:00:00Z',
    [int]$Minutes = 15
)
$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest

$Here = $PSScriptRoot
$Repo = (Resolve-Path (Join-Path $Here '..\..')).Path
$StateRoot = Join-Path $Here '.state'
$Kwokctl = if ($env:KWOKCTL) { $env:KWOKCTL } else { 'D:\Projetos\_scratch\bin\kwokctl-windows-amd64.exe' }
$Python = if ($env:SIM_PYTHON) { $env:SIM_PYTHON } else { 'D:\Projetos\Simulador\.venv\Scripts\python.exe' }

# Versions and digests: deploy/k8s-kwok/VERSIONS.md.
$Clusters = [ordered]@{
    eks = @{ bundle = 'aws'; version = 'v1.37.1'; port = 16443
        apiserver = 'registry.k8s.io/kube-apiserver:v1.37.1@sha256:e190f914a6cc21cab9268485d1ae7282fdeab1315ac64b668aa42d732fd1061d'
        kcm = 'registry.k8s.io/kube-controller-manager:v1.37.1@sha256:d470c1b85aebb466e971c06239cc6a31a4ac337a78600cef80375a79a1be1641'
        scheduler = 'registry.k8s.io/kube-scheduler:v1.37.1@sha256:b6e2474a6c20309f0df1e7337364281fda95c6a0722259ba7f032a1e177d3f29' }
    aks = @{ bundle = 'azure'; version = 'v1.36.5'; port = 16444
        apiserver = 'registry.k8s.io/kube-apiserver:v1.36.5@sha256:4b3e69973a1d58d3c1f670d3477a9b9f14a03a271823113e8e0c9a333eb84f48'
        kcm = 'registry.k8s.io/kube-controller-manager:v1.36.5@sha256:2d717af134451db77ea053c3426bc82edc0e55415eb36e1260313c636ebe9a4d'
        scheduler = 'registry.k8s.io/kube-scheduler:v1.36.5@sha256:3804f66442962cefbe11fcd5330d5e7a797bfb3dc8535c322d005637b404a85f' }
    gke = @{ bundle = 'gcp'; version = 'v1.36.4'; port = 16445
        apiserver = 'registry.k8s.io/kube-apiserver:v1.36.4@sha256:cfcdb01653308b975d589b528bfafe54011dfae925d85059177d95963a622748'
        kcm = 'registry.k8s.io/kube-controller-manager:v1.36.4@sha256:232878d552ad5395562c8a9091a6c963f897ffbcf08f39be8f57ba8776bb3821'
        scheduler = 'registry.k8s.io/kube-scheduler:v1.36.4@sha256:7d84d58f091f16399673c87ccf579de50ac6ede39a2d6b82946c2dd5d7838ffc' }
}
$Etcd = 'registry.k8s.io/etcd:3.6.10-0@sha256:f65c61039e7b7fd6e651f7ec2459b880589892cb13cf79c2f71c92aa08fc5144'
$Kwok = 'registry.k8s.io/kwok/kwok:v0.8.0@sha256:6d25aa8fbdfe78845423160bf125b5513f9522e2770981f0945c2a250c2b26f0'
$MetricsServer = 'registry.k8s.io/metrics-server/metrics-server:v0.8.1@sha256:b2d2efaf5ac3b366ed0f839d2412a2c4279d4fc2a2a733f12c52133faed36c41'
# Decision D3 (plan.md): no horizontalpodautoscaling, nodelifecycle, podgc or garbage-collector.
$Controllers = 'deployment,replicaset,statefulset,daemonset,job,cronjob,endpointslice,endpoint,namespace,serviceaccount,disruption'

function Get-Names { if ($Cloud -eq 'all') { @($Clusters.Keys) } else { @($Cloud) } }
function Get-State([string]$c) { $d = Join-Path $StateRoot $c; New-Item -ItemType Directory -Force $d | Out-Null; $d }
function Get-Container([string]$c, [string]$component) { "kwok-kwok-$c-$component" }

function New-Token([string]$state) {
    $tokenFile = Join-Path $state 'token'
    if (-not (Test-Path $tokenFile)) {
        $bytes = [Security.Cryptography.RandomNumberGenerator]::GetBytes(32)
        Set-Content -Path $tokenFile -Value ([Convert]::ToHexString($bytes).ToLower()) -NoNewline -Encoding ascii
    }
    $token = (Get-Content $tokenFile -Raw).Trim()
    # token,user,uid,"group" (kube-apiserver --token-auth-file). system:masters: the harness is local-only.
    Set-Content -Path (Join-Path $state 'tokens.csv') -Value "$token,sim-seed,sim-seed,system:masters" -Encoding ascii
    $token
}

function Write-Config([string]$c, [string]$state) {
    $k = $Clusters[$c]
    $tokens = (Join-Path $state 'tokens.csv').Replace('\', '/')
    $yaml = @"
kind: KwokctlConfiguration
apiVersion: config.kwok.x-k8s.io/v1alpha1
options:
  runtime: docker
  kubeVersion: $($k.version)
  kubeApiserverPort: $($k.port)
  kubeAuthorization: true
  kubeApiserverCertSANs: [localhost, 127.0.0.1, kwok-$c, kwok-$c.synthetic-clouds.test]
  etcdQuotaBackendSize: 2Gi
  etcdImage: $Etcd
  kubeApiserverImage: $($k.apiserver)
  kubeControllerManagerImage: $($k.kcm)
  kubeSchedulerImage: $($k.scheduler)
  kwokControllerImage: $Kwok
  metricsServerImage: $MetricsServer
componentsPatches:
- name: kube-apiserver
  extraArgs:
  - {key: token-auth-file, value: /etc/sim/tokens.csv}
  - {key: event-ttl, value: 8760h}
  # Karpenter waits for the node.kubernetes.io/not-ready:NoSchedule taint to disappear (KnownEphemeralTaintsExist) and
  # only the nodelifecycle controller (off, D3) removes it: without the admission plugin that adds it, a node Karpenter
  # creates becomes Initialized (measured on kwok-eks, 2026-12-04).
  - {key: disable-admission-plugins, value: TaintNodesByCondition}
  extraVolumes:
  - {hostPath: '$tokens', mountPath: /etc/sim/tokens.csv, readOnly: true, pathType: File}
- name: kube-controller-manager
  extraArgs:
  - {key: controllers, value: '$Controllers'}
# The nodes carry the captured InternalIP (10.x of the real VPC), which nothing answers here. metrics-server
# reaches the kwok controller by the node Hostname instead, an alias of the kwok controller (Set-NodeAliases).
- name: metrics-server
  extraArgs:
  - {key: kubelet-preferred-address-types, value: Hostname, override: true}
---
# Usage per container (seeder annotation), then the documented pod annotation, then 1m/1Mi.
# Replaces kwokctl's embedded usage-from-annotation (it is only embedded when the config has none).
kind: ClusterResourceUsage
apiVersion: kwok.x-k8s.io/v1alpha1
metadata:
  name: sim-usage-from-annotation
spec:
  usages:
  - usage:
      cpu:
        expression: |
          ("usage.synthetic-clouds.test/cpu." + container.name) in pod.metadata.annotations
          ? Quantity(pod.metadata.annotations["usage.synthetic-clouds.test/cpu." + container.name])
          : ("kwok.x-k8s.io/usage-cpu" in pod.metadata.annotations
             ? Quantity(pod.metadata.annotations["kwok.x-k8s.io/usage-cpu"]) : Quantity("1m"))
      memory:
        expression: |
          ("usage.synthetic-clouds.test/memory." + container.name) in pod.metadata.annotations
          ? Quantity(pod.metadata.annotations["usage.synthetic-clouds.test/memory." + container.name])
          : ("kwok.x-k8s.io/usage-memory" in pod.metadata.annotations
             ? Quantity(pod.metadata.annotations["kwok.x-k8s.io/usage-memory"]) : Quantity("1Mi"))
"@
    $path = Join-Path $state 'kwokctl.yaml'
    Set-Content -Path $path -Value $yaml -Encoding utf8
    $path
}

function Write-Kubeconfig([string]$c, [string]$state, [string]$token) {
    $ca = Join-Path $state 'ca.crt'
    Copy-Item (Join-Path $HOME ".kwok\clusters\kwok-$c\pki\ca.crt") $ca -Force
    $caData = [Convert]::ToBase64String([IO.File]::ReadAllBytes($ca))
    $kc = @"
apiVersion: v1
kind: Config
clusters:
- name: kwok-$c
  cluster: {server: 'https://127.0.0.1:$($Clusters[$c].port)', certificate-authority-data: $caData}
users:
- name: sim-seed
  user: {token: $token}
contexts:
- name: kwok-$c
  context: {cluster: kwok-$c, user: sim-seed}
current-context: kwok-$c
"@
    Set-Content -Path (Join-Path $state 'kubeconfig') -Value $kc -Encoding utf8
}

function Test-Cluster([string]$c) {
    $names = docker ps -a --filter "name=kwok-kwok-$c-" --format '{{.Names}}'
    [bool]($names | Where-Object { $_ -eq (Get-Container $c 'kube-apiserver') })
}

function Invoke-Seeder([string]$c, [string[]]$extra) {
    $state = Get-State $c
    $args_ = @('-m', 'tools.synthetic_clouds.k8s_seed', '--cloud', $Clusters[$c].bundle,
        '--bundle', (Join-Path $state 'bundle\bundle.json'), '--server', "https://127.0.0.1:$($Clusters[$c].port)",
        '--token-file', (Join-Path $state 'token'), '--ca', (Join-Path $state 'ca.crt')) + $extra
    Push-Location $Repo
    try { & $Python @args_; if ($LASTEXITCODE -ne 0) { throw "seeder $($extra -join ' ') failed for $c (exit $LASTEXITCODE)" } }
    finally { Pop-Location }
}

function Set-NodeAliases([string]$c) {
    # Every node Hostname resolves to the kwok controller (metrics-server scrapes it there). Kiri cannot
    # disconnect a container from its first network, so the aliases live on a second network, shared with
    # metrics-server only.
    $bundle = Get-Content (Join-Path (Get-State $c) 'bundle\bundle.json') -Raw | ConvertFrom-Json
    $hosts = @(foreach ($n in $bundle.content.nodes) { foreach ($pair in $n.labels) { if ($pair[0] -eq 'kubernetes.io/hostname') { $pair[1] } } })
    $ctr = Get-Container $c 'kwok-controller'; $ms = Get-Container $c 'metrics-server'; $net = "kwok-kwok-$c-nodes"
    if (-not (docker network ls --filter "name=^$net$" --format '{{.Name}}')) { docker network create $net | Out-Null }
    $nets = docker inspect $ctr --format '{{json .NetworkSettings.Networks}}' | ConvertFrom-Json
    if ($nets.PSObject.Properties.Name -contains $net) {
        $current = @($nets.$net.Aliases)
        if (-not ($hosts | Where-Object { $current -notcontains $_ })) { return }
        docker network disconnect $net $ctr | Out-Null
    }
    $aliases = @($hosts | ForEach-Object { '--alias'; $_ })
    docker network connect @aliases $net $ctr | Out-Null
    if ($LASTEXITCODE -ne 0) { throw "could not alias the node hostnames on $net" }
    $msNets = docker inspect $ms --format '{{json .NetworkSettings.Networks}}' | ConvertFrom-Json
    if ($msNets.PSObject.Properties.Name -notcontains $net) { docker network connect $net $ms | Out-Null }
}

$KarpenterImage = 'localhost/karpenter-kwok:v1.15.1'
$ShimImage = 'localhost/k8s-sim:feat003'
# Namespace Karpenter keeps its leases/events in (the real one per cloud; AKS runs NAP, kube-system here).
$KarpenterNs = @{ eks = 'kube-system'; aks = 'kube-system'; gke = 'karpenter-system' }

function Get-ContainerIp([string]$name, [string]$network) {
    $nets = docker inspect $name --format '{{json .NetworkSettings.Networks}}' | ConvertFrom-Json
    $nets.$network.IPAddress
}

function Write-KarpenterKubeconfig([string]$c, [string]$state) {
    # The apiserver is reached by its container name on the cluster network; the serving cert covers `localhost`.
    $token = (Get-Content (Join-Path $state 'token') -Raw).Trim()
    $caData = [Convert]::ToBase64String([IO.File]::ReadAllBytes((Join-Path $state 'ca.crt')))
    $kc = @"
apiVersion: v1
kind: Config
clusters:
- name: kwok-$c
  cluster: {server: 'https://$(Get-Container $c 'kube-apiserver'):6443', tls-server-name: localhost, certificate-authority-data: $caData}
users:
- name: karpenter
  user: {token: $token}
contexts:
- name: kwok-$c
  context: {cluster: kwok-$c, user: karpenter}
current-context: kwok-$c
"@
    $path = Join-Path $state 'kubeconfig-karpenter'
    Set-Content -Path $path -Value $kc -Encoding utf8
    $path
}

function Invoke-Karpenter([string]$c) {
    if (-not (Test-Cluster $c)) { throw "kwok-$c is not up" }
    $state = Get-State $c
    $net = "kwok-kwok-$c"
    $lab = if ($env:K8S_SEED_KARPENTER_LAB -eq '0') { @('--no-lab') } else { @() }
    $bundleFile = Join-Path $state 'bundle\bundle.json'
    if (-not (Test-Path $bundleFile)) { throw "no bundle for ${c}: run -Action seed first" }
    $kdir = Join-Path $state 'karpenter'
    New-Item -ItemType Directory -Force $kdir | Out-Null
    Push-Location $Repo
    try {
        & $Python -m tools.synthetic_clouds.k8s_content.karpenter_types --bundle $bundleFile --out (Join-Path $kdir 'instance_types.json')
        if ($LASTEXITCODE -ne 0) { throw "instance types failed for $c" }
    } finally { Pop-Location }
    $kubeconfig = Write-KarpenterKubeconfig $c $state
    Invoke-Seeder $c (@('--karpenter') + $lab)
    $name = "karpenter-kwok-$c"
    docker rm -f $name 2>$null | Out-Null
    docker run -d --name $name --network $net --restart unless-stopped --memory 512m `
        -v "${kubeconfig}:/etc/karpenter/kubeconfig:ro" -v "$(Join-Path $kdir 'instance_types.json'):/etc/karpenter/instance_types.json:ro" `
        -e KUBECONFIG=/etc/karpenter/kubeconfig -e SYSTEM_NAMESPACE=$($KarpenterNs[$c]) -e DISABLE_LEADER_ELECTION=true `
        -e INSTANCE_TYPES_FILE_PATH=/etc/karpenter/instance_types.json -e METRICS_PORT=8080 -e LOG_LEVEL=info $KarpenterImage | Out-Null
    if ($LASTEXITCODE -ne 0) { throw "could not start $name" }
    Write-Host "$name started on $net ($(Get-ContainerIp $name $net))"

    # EKS and GKE: the metrics the CloudPilot service proxy asks for come from the k8s-sim shim, which also appends the
    # lab pool's scrape of the real controller. AKS (managed NAP) has no Karpenter Service/Pod: nothing to point at.
    $shimCloud = @{ eks = 'aws'; gke = 'gcp' }[$c]
    if ($shimCloud) {
        $shim = "karpenter-shim-$c"
        docker rm -f $shim 2>$null | Out-Null
        docker run -d --name $shim --network $net --restart unless-stopped --memory 128m --no-healthcheck -e K8S_SIM_KARPENTER_CLOUD=$shimCloud `
            -e "KARPENTER_SCRAPE_URL=http://${name}:8080/metrics" $ShimImage `
            python -m uvicorn k8s_sim.app:create_app --factory --host 0.0.0.0 --port 8080 | Out-Null
        if ($LASTEXITCODE -ne 0) { throw "could not start $shim" }
        $ip = Get-ContainerIp $shim $net
        $deadline = (Get-Date).AddSeconds(120)
        do {
            Start-Sleep 3
            $phase = kubectl @(Get-Kubectl $c) get pods -n $KarpenterNs[$c] -l app.kubernetes.io/name=karpenter -o 'jsonpath={.items[0].status.phase}' 2>$null
        } while ($phase -ne 'Running' -and (Get-Date) -lt $deadline)
        Invoke-Seeder $c @('--karpenter-pod-ip', $ip)
        Write-Host "$shim started on $net ($ip); karpenter pod points at it"
    }
}

function Remove-Karpenter([string]$c) {
    docker rm -f "karpenter-kwok-$c" "karpenter-shim-$c" 2>$null | Out-Null
}
function Get-UpdateRevision($sts) {
    $status = $sts.PSObject.Properties['status']
    if (-not $status -or -not $status.Value) { return $null }
    $rev = $status.Value.PSObject.Properties['updateRevision']
    if ($rev) { $rev.Value } else { $null }
}

function Get-KarpenterArgs([string]$c) {
    # Karpenter runs for this cluster: every later seed/verify keeps writing (and counting) its objects.
    if (docker ps --filter "name=^karpenter-kwok-$c$" --format '{{.Names}}') { @('--karpenter') } else { @() }
}

function Get-Kubectl([string]$c) { @('--kubeconfig', (Join-Path (Get-State $c) 'kubeconfig')) }

function Invoke-Up([string]$c) {
    if (Test-Cluster $c) { Write-Host "kwok-$c already exists"; return }
    $state = Get-State $c
    $token = New-Token $state
    $config = Write-Config $c $state
    & $Kwokctl create cluster --name "kwok-$c" --config $config --enable metrics-server `
        --kubeconfig (Join-Path $state 'kubeconfig-admin') --wait 5m --quiet-pull
    if ($LASTEXITCODE -ne 0) { throw "kwokctl create cluster kwok-$c failed" }
    Write-Kubeconfig $c $state $token
    $version = kubectl @(Get-Kubectl $c) version -o json | ConvertFrom-Json
    Write-Host "kwok-$c up: server $($version.serverVersion.gitVersion) on https://127.0.0.1:$($Clusters[$c].port)"
}

function Invoke-Seed([string]$c) {
    $state = Get-State $c
    Push-Location $Repo
    try {
        & $Python -m tools.synthetic_clouds.k8s_content --cloud $Clusters[$c].bundle --as-of $AsOf --out (Join-Path $state 'bundle')
        if ($LASTEXITCODE -ne 0) { throw "bundle failed for $c" }
    } finally { Pop-Location }
    $kcm = Get-Container $c 'kube-controller-manager'
    $sts = kubectl @(Get-Kubectl $c) get statefulsets -A -o json 2>$null | ConvertFrom-Json
    $settled = $sts -and @($sts.items).Count -gt 0 -and @($sts.items | Where-Object { -not (Get-UpdateRevision $_) }).Count -eq 0
    if (-not $settled) {
        # First seed: controllers must see a complete world, so kcm is stopped while owners and pods are written.
        docker stop $kcm | Out-Null
        try { Invoke-Seeder $c (Get-KarpenterArgs $c) } finally { docker start $kcm | Out-Null }
        $deadline = (Get-Date).AddSeconds(120)
        do {
            Start-Sleep 3
            $sts = kubectl @(Get-Kubectl $c) get statefulsets -A -o json | ConvertFrom-Json
            $pending = @($sts.items | Where-Object { -not (Get-UpdateRevision $_) })
        } while ($pending.Count -gt 0 -and (Get-Date) -lt $deadline)
        if ($pending.Count -gt 0) { throw "StatefulSet revision not computed for $c" }
    }
    Invoke-Seeder $c (Get-KarpenterArgs $c)          # settles the StatefulSet revision (or is the idempotent re-run)
    Set-NodeAliases $c
    Invoke-Tick $c
}

function Invoke-Tick([string]$c) {
    $when = if ($At) { $At } else { (Get-Date).ToUniversalTime().ToString('yyyy-MM-ddTHH:mm:ssZ') }
    Invoke-Seeder $c @('--tick', $when)
    Set-Content -Path (Join-Path (Get-State $c) 'tick.txt') -Value $when -NoNewline
}

function Invoke-Verify([string]$c) {
    $state = Get-State $c
    $tickFile = Join-Path $state 'tick.txt'
    $when = if (Test-Path $tickFile) { (Get-Content $tickFile -Raw).Trim() } else { '' }
    # Karpenter seeded for this cluster: its kinds and the NodeClaim events are part of what is verified.
    $withKarpenter = Get-KarpenterArgs $c
    Write-Host "== kwok-$c verify (usage at $when)"
    $ok = $true
    $deadline = (Get-Date).AddSeconds(150)
    # metrics-server scrapes every 15 s: retry until the usage of the last tick is served (quietly).
    while ($true) {
        $out = try { Invoke-Seeder $c (@('--verify', $when) + $withKarpenter) 6>&1 *>&1 } catch { $_ }
        $failed = $out | Where-Object { $_ -is [Management.Automation.ErrorRecord] }
        if (-not $failed) { $out | Write-Host; break }
        if ((Get-Date) -gt $deadline) { $out | Write-Host; $ok = $false; break }
        Start-Sleep 15
    }
    Write-Host "== idempotency (seed again: expect changes=0)"
    Invoke-Seeder $c $withKarpenter
    Write-Host "== kubectl top pods -A (kwok-$c)"
    kubectl @(Get-Kubectl $c) top pods -A --containers
    Write-Host "== docker stats (5 samples)"
    1..5 | ForEach-Object {
        docker stats --no-stream --format '{{.Name}} {{.MemUsage}} {{.CPUPerc}}' | Where-Object { $_ -like "kwok-kwok-$c-*" }
        Start-Sleep 2
    }
    if (-not $ok) { throw "verify failed for kwok-$c" }
}

function Get-Snapshot([string]$c) {
    $k = Get-Kubectl $c
    $cols = { param($kind, $spec) @(kubectl @k get $kind -A --no-headers -o "custom-columns=$spec" | Sort-Object) }
    [pscustomobject]@{
        pods = & $cols 'pods' 'NS:.metadata.namespace,NAME:.metadata.name,UID:.metadata.uid,NODE:.spec.nodeName'
        rs = & $cols 'replicasets' 'NS:.metadata.namespace,NAME:.metadata.name'
        replicas = & $cols 'deployments' 'NS:.metadata.namespace,NAME:.metadata.name,R:.spec.replicas'
    }
}

function Invoke-Gate([string]$c) {
    $start = Get-Snapshot $c
    Write-Host "kwok-$c gate: watching $Minutes min ($($start.pods.Count) pods, $($start.rs.Count) ReplicaSets)"
    $failures = @()
    $end = (Get-Date).AddMinutes($Minutes)
    while ((Get-Date) -lt $end) {
        Start-Sleep 60
        $now = Get-Snapshot $c
        foreach ($k in 'pods', 'rs', 'replicas') {
            # A pod ADDED by the CronJob controller (its nightly run) is cluster life, not instability:
            # only seeded pods that vanish or change uid/node, and any ReplicaSet/replica change, fail the gate.
            $diff = Compare-Object $start.$k $now.$k | Where-Object { $k -ne 'pods' -or $_.SideIndicator -eq '<=' }
            $added = Compare-Object $start.$k $now.$k | Where-Object { $k -eq 'pods' -and $_.SideIndicator -eq '=>' }
            if ($added) { $added | ForEach-Object { Write-Host "pod added (info): $($_.InputObject)" } }
            if ($diff) { $failures += "$k changed at $(Get-Date -Format o): $(($diff | ForEach-Object { "$($_.SideIndicator)$($_.InputObject)" }) -join '; ')" }
        }
        if ($failures) { break }
    }
    if ($failures) { $failures | ForEach-Object { Write-Warning $_ }; throw "stability gate FAILED for kwok-$c" }
    Write-Host "kwok-$c stable for $Minutes min"
    # Scale through the controllers: kubectl scale (the scale subresource), up then back.
    $k = Get-Kubectl $c; $ns = 'catalog'; $name = 'catalog-api'
    $orig = [int](kubectl @k get deployment -n $ns $name -o 'jsonpath={.spec.replicas}')
    $up = $orig + 1
    kubectl @k scale "deployment/$name" -n $ns "--replicas=$up" | Out-Null
    $deadline = (Get-Date).AddSeconds(90)
    do { Start-Sleep 3; $ready = [int]("0" + (kubectl @k get deployment -n $ns $name -o 'jsonpath={.status.readyReplicas}')) }
    while ($ready -lt $up -and (Get-Date) -lt $deadline)
    kubectl @k get pods -n $ns -o wide
    kubectl @k patch "deployment/$name" -n $ns --subresource=scale --type merge -p ('{"spec":{"replicas":' + $orig + '}}') | Out-Null
    $deadline = (Get-Date).AddSeconds(90)
    do {
        Start-Sleep 3
        $live = @(kubectl @k get pods -n $ns --no-headers -o 'custom-columns=N:.metadata.name,D:.metadata.deletionTimestamp' |
            Where-Object { $_ -like "$name-*" -and $_ -match '<none>\s*$' })
    } while ($live.Count -ne $orig -and (Get-Date) -lt $deadline)
    Write-Host "scale up (kubectl scale): ready $ready of $up; scale down (scale subresource PATCH): $($live.Count) pods of $orig"
    if ($ready -lt $up -or $live.Count -ne $orig) { throw "scale check FAILED for kwok-$c" }
}

foreach ($c in Get-Names) {
    switch ($Action) {
        'up' { Invoke-Up $c }
        'seed' { Invoke-Seed $c }
        'tick' { Invoke-Tick $c }
        'verify' { Invoke-Verify $c }
        'gate' { Invoke-Gate $c }
        'karpenter' { Invoke-Karpenter $c }
        'karpenter-down' { Remove-Karpenter $c }
        'status' { docker ps -a --filter "name=kwok-kwok-$c-" --format '{{.Names}}\t{{.Status}}\t{{.Image}}' }
        'down' {
            Remove-Karpenter $c
            & $Kwokctl delete cluster --name "kwok-$c"
            docker network rm "kwok-kwok-$c-nodes" 2>$null | Out-Null
            Remove-Item -Recurse -Force (Join-Path $StateRoot $c) -ErrorAction SilentlyContinue
        }
    }
}
