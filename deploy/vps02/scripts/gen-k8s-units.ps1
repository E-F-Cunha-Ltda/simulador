<#
.SYNOPSIS
  Generate the Quadlet units of the Kubernetes simulators (FEAT-005): one pod per cloud (EKS, AKS, GKE) holding etcd,
  kube-apiserver, kube-controller-manager, kube-scheduler, kwok, metrics-server and Karpenter KWOK (+ the metrics shim
  on EKS/GKE), the bundle/seed/tick one-shots, the TLS front of the three apiserver hostnames and the tick timer.
.DESCRIPTION
  The committed files under deploy/vps02/{quadlet,systemd,nginx} are THIS script's output: edit the parameters
  below, run the script, commit both. `-Check` generates into a temporary directory and exits 1 when a committed
  file differs (tools/synthetic_clouds/tests/test_vps02_k8s_units.py runs it).
  Local only: writes nothing on any VPS.
.PARAMETER Check
  Compare instead of write; exit 0 when the committed units equal the generated ones.
.PARAMETER EksPrivate
  The EKS endpoint of the HML is PRIVATE in this scenario (SIM-AG-1): the front refuses the
  EKS hostname with 444 instead of proxying it to the kwok apiserver, and counts every
  attempt in its access log. The committed units are the PUBLIC ones: the private variant is
  generated on demand by deploy.ps1 -Action K8sPrivate -Mode On.
.PARAMETER AksPrivate
  The AKS endpoint of the HML is PRIVATE in this scenario (SIM-AG-1b): the front refuses the
  AKS hostname with 444 and counts every attempt in its access log, the same way the EKS
  variant does. The committed units are the PUBLIC ones.
.PARAMETER GkePrivate
  The GKE endpoint of the HML is PRIVATE in this scenario (SIM-AG-1b): the front refuses the
  GKE hostname (and the DNS endpoint of the cluster) with 444 and counts every attempt in
  access log. The committed units are the PUBLIC ones.
.PARAMETER AgentImage
  The image of the CloudPilot outbound agent (phase AG-2), BY DIGEST: ghcr.io/efcunha/cloudpilot-cluster-agent@sha256:<digest>.
  The units of the agent (sim-agent-eks|aks|gke) are written ONLY when this parameter is given: the
  digest is a fact of the published release and the repository cannot hold one that nobody published
  yet (a committed unit with a made-up digest would be a lie the deploy would later push to the host).
  The digest of the published release IS committed with the units (deploy/vps02/quadlet/sim-agent-eks|aks|gke.
  container): the image that runs in the HML is a fact of the repository, like the digest of every other
  image of the stack. The deploy renders the units on the host anyway, because the cluster id of each unit
  is the one the product registered (deploy.ps1 -Action AgentUnits).
#>
[CmdletBinding()]
param([switch]$Check, [switch]$EksPrivate, [switch]$AksPrivate, [switch]$GkePrivate, [string]$OutRoot = '', [string]$AgentImage = '')
$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest
$Vps02 = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
if (-not $OutRoot) { $OutRoot = $Vps02 }
$Target = if ($Check) { Join-Path ([IO.Path]::GetTempPath()) ("gen-k8s-units-" + [guid]::NewGuid().ToString('N')) } else { $OutRoot }

# ---- parameters -------------------------------------------------------------------------------------------------------
# Versions and digests: deploy/k8s-kwok/VERSIONS.md (the local harness runs the same images).
$Etcd = 'registry.k8s.io/etcd:3.6.10-0@sha256:f65c61039e7b7fd6e651f7ec2459b880589892cb13cf79c2f71c92aa08fc5144'
$Kwok = 'registry.k8s.io/kwok/kwok:v0.8.0@sha256:6d25aa8fbdfe78845423160bf125b5513f9522e2770981f0945c2a250c2b26f0'
$MetricsServer = 'registry.k8s.io/metrics-server/metrics-server:v0.8.1@sha256:b2d2efaf5ac3b366ed0f839d2412a2c4279d4fc2a2a733f12c52133faed36c41'
# Decision D3 (plan.md): no horizontalpodautoscaling, nodelifecycle, podgc or garbage-collector.
$Controllers = 'deployment,replicaset,statefulset,daemonset,job,cronjob,endpointslice,endpoint,namespace,serviceaccount,disruption'
$AsOf = '2026-12-18T12:00:00Z'
$Config = '%h/.config/cloudpilot-hml'
# Pod addresses on hml.network (10.90.0.0/24, gateway .1): the top of the range, away from the sequential allocator.
# The Karpenter add-on pod of EKS/GKE is pointed at the pod address (the shim listens there), see bin/k8s-seed.sh.
$Clusters = [ordered]@{
    eks = @{ cloud = 'aws'; version = 'v1.37.1'; ip = '10.90.0.201'; ns = 'kube-system'; shim = $true
        apiserver = 'registry.k8s.io/kube-apiserver:v1.37.1@sha256:e190f914a6cc21cab9268485d1ae7282fdeab1315ac64b668aa42d732fd1061d'
        kcm = 'registry.k8s.io/kube-controller-manager:v1.37.1@sha256:d470c1b85aebb466e971c06239cc6a31a4ac337a78600cef80375a79a1be1641'
        scheduler = 'registry.k8s.io/kube-scheduler:v1.37.1@sha256:b6e2474a6c20309f0df1e7337364281fda95c6a0722259ba7f032a1e177d3f29'
        hosts = @('ip-10-77-235-233.ec2.internal', 'ip-10-77-100-79.ec2.internal')
        server = '~^[0-9a-f]+\.gr7\.[a-z0-9-]+\.eks\.amazonaws\.com$'; alias = 'ff27be19366b1597.gr7.us-east-1.eks.amazonaws.com'; dns = '' }
    aks = @{ cloud = 'azure'; version = 'v1.36.5'; ip = '10.90.0.202'; ns = 'kube-system'; shim = $false
        apiserver = 'registry.k8s.io/kube-apiserver:v1.36.5@sha256:4b3e69973a1d58d3c1f670d3477a9b9f14a03a271823113e8e0c9a333eb84f48'
        kcm = 'registry.k8s.io/kube-controller-manager:v1.36.5@sha256:2d717af134451db77ea053c3426bc82edc0e55415eb36e1260313c636ebe9a4d'
        scheduler = 'registry.k8s.io/kube-scheduler:v1.36.5@sha256:3804f66442962cefbe11fcd5330d5e7a797bfb3dc8535c322d005637b404a85f'
        hosts = @('aks-nodepool1-64325254-vmss000000', 'default-b6cwd')
        server = '~^[a-z0-9-]+\.[a-z0-9-]+\.azmk8s\.io$'; alias = 'aks-cluster-0043-3d216905be.westeurope.azmk8s.io'; dns = '' }
    gke = @{ cloud = 'gcp'; version = 'v1.36.4'; ip = '10.90.0.203'; ns = 'karpenter-system'; shim = $true
        apiserver = 'registry.k8s.io/kube-apiserver:v1.36.4@sha256:cfcdb01653308b975d589b528bfafe54011dfae925d85059177d95963a622748'
        kcm = 'registry.k8s.io/kube-controller-manager:v1.36.4@sha256:232878d552ad5395562c8a9091a6c963f897ffbcf08f39be8f57ba8776bb3821'
        scheduler = 'registry.k8s.io/kube-scheduler:v1.36.4@sha256:7d84d58f091f16399673c87ccf579de50ac6ede39a2d6b82946c2dd5d7838ffc'
        hosts = @('gke-gke-cluster-0077-default-pool-f6a8479a-2lhb', 'karpenter-default-m4xrd')
        server = '"~^[0-9a-f-]{36}\.container\.googleapis\.com$"'; alias = '7d60cd54-8c70-5ec0-b90f-5a716f946b3f.container.googleapis.com'
        # The DNS endpoint of the control plane (SIM-AG-1b): the shape the Kubernetes Engine publishes
        # (uid.<location>.gke.goog), the location of the seeded cluster. The front serves it in the
        # scenario where the cluster HAS a route (the DNS-only variant) and refuses it in the private one.
        dns = 'uid.southamerica-east1.gke.goog' }
}
# Memory per container (MiB) = peak of the `docker stats` samples on the local harness + 30 %, rounded up: FEAT-005 idle peaks,
# raised by the FEAT-006 measurement over four phases (idle, seed, CloudPilot read burst, kcm scale; deploy/k8s-kwok/measure.ps1,
# 2026-12-04) where the new peak + 30 % exceeded them: apiserver 318.8, etcd 56.1, shim 103.1 MiB. MemoryHigh is 85 % of it, so systemd throttles before the cgroup OOM killer acts.
# vps-02 (podman 6.1.4 rootless, 2026-12-04): those Docker-measured limits did not fit. The service cgroup that carries MemoryHigh
# also counts conmon and the page cache of the binaries, and every unit sat at MemoryHigh (memory.events high 800-74 000, load
# average 64 on 8 vCPU, apiserver "Handler timeout", kcm losing its watches and exiting). Raised inside the 4 GiB budget.
# vps-02 recalibration (caps phases of 2026-12-09..13, applied on the host and copied back in the PR that versioned the
# host state): each limit carries its own swap allowance (--memory-swap = memory + swap, MemorySwapMax = swap), MemoryMax
# equals the limit, MemoryHigh is 80 % of it, and the pod containers get oom-score-adj 700 (the one-shots 400), so the
# kernel picks a kwok component before an emulator when the VPS runs short.
$Memory = [ordered]@{ etcd = 160; apiserver = 640; kcm = 128; scheduler = 128; kwok = 128; 'metrics-server' = 128; karpenter = 160; shim = 192 }
$Swap = [ordered]@{ etcd = 64; apiserver = 128; kcm = 0; scheduler = 0; kwok = 0; 'metrics-server' = 0; karpenter = 64; shim = 64 }

# ---- helpers ----------------------------------------------------------------------------------------------------------
function Write-Unit([string]$RelPath, [string[]]$Lines) {
    $path = Join-Path $Target $RelPath
    New-Item -ItemType Directory -Force (Split-Path $path -Parent) | Out-Null
    [IO.File]::WriteAllText($path, (($Lines -join "`n") + "`n"), (New-Object Text.UTF8Encoding($false)))
}
function Get-High([int]$mib) { [int][math]::Round($mib * 0.8, [MidpointRounding]::AwayFromZero) }
function Get-PodmanArgs([int]$mib, [int]$swap, [int]$oom) { "PodmanArgs=--memory=${mib}m --memory-swap=$($mib + $swap)m --oom-score-adj=$oom" }
$Generated = '# GENERATED by deploy/vps02/scripts/gen-k8s-units.ps1: edit the script, not this file.'

function New-PodContainer {
    param([string]$Cloud, [string]$Component, [string]$Description, [string]$Image, [string[]]$Container,
          [string[]]$Requires = @(), [string[]]$Health = @(), [string]$Entrypoint = '', [string]$Exec = '')
    $k = $Clusters[$Cloud]; $mem = $Memory[$Component]; $swap = $Swap[$Component]; $name = "k8s-$Cloud-$Component"
    $after = @("k8s-$Cloud-pod.service") + $Requires
    $lines = @($Generated, '[Unit]', "Description=$Description", "After=$($after -join ' ')")
    if ($Requires) { $lines += "Requires=$($Requires -join ' ')" }
    $lines += @('[Container]', "ContainerName=$name", "Pod=k8s-$Cloud.pod", "Image=$Image")
    if ($Entrypoint) { $lines += "Entrypoint=$Entrypoint" }
    if ($Exec) { $lines += "Exec=$Exec" }
    $lines += $Container
    $lines += @('DropCapability=ALL', 'NoNewPrivileges=true', (Get-PodmanArgs $mem $swap 700))
    $lines += $Health
    $lines += @('[Service]', 'OOMScoreAdjust=700', "MemoryHigh=$(Get-High $mem)M", 'Restart=always', 'RestartSec=10', 'TimeoutStartSec=300',
        "MemoryMax=${mem}M", "MemorySwapMax=${swap}M", '[Install]', 'WantedBy=default.target')
    Write-Unit "quadlet/$name.container" $lines
}

# ---- per cluster ------------------------------------------------------------------------------------------------------
foreach ($c in $Clusters.Keys) {
    $k = $Clusters[$c]
    $state = "$Config/k8s/$c"
    $pki = "$state/pki:/etc/kubernetes/pki:ro"
    $kubeconfig = "$state/kubeconfig:/root/.kube/config:ro"

    $pod = @($Generated, '[Unit]',
        "Description=kwok $c cluster pod (etcd, kube-apiserver, kube-controller-manager, kube-scheduler, kwok, metrics-server, Karpenter KWOK$(if ($k.shim) { ', metrics shim' }))",
        'After=hml-network.service', '[Pod]', "PodName=k8s-$c", 'Network=hml.network', "IP=$($k.ip)", "NetworkAlias=k8s-$c")
    $pod += $k.hosts | ForEach-Object { "AddHost=${_}:127.0.0.1" }
    $pod += @('[Service]', 'Restart=always', '[Install]', 'WantedBy=default.target')
    Write-Unit "quadlet/k8s-$c.pod" $pod
    Write-Unit "quadlet/k8s-$c-etcd.volume" @($Generated, "# etcd data of the kwok $c cluster. Regenerable (bin/k8s-seed.sh); removed only after explicit confirmation.", '[Volume]', "VolumeName=k8s-$c-etcd")

    New-PodContainer $c 'etcd' "etcd of the kwok $c cluster" $Etcd @("Volume=k8s-$c-etcd.volume:/etcd-data") -Entrypoint 'etcd' `
        -Exec '--name=node0 --auto-compaction-retention=1 --quota-backend-bytes=2147483648 --data-dir=/etcd-data --listen-client-urls=http://127.0.0.1:2379 --advertise-client-urls=http://127.0.0.1:2379 --listen-peer-urls=http://127.0.0.1:2380 --initial-advertise-peer-urls=http://127.0.0.1:2380 --initial-cluster=node0=http://127.0.0.1:2380'

    # The kube-apiserver binary carries the file capability cap_net_bind_service: with DropCapability=ALL the bounding set lacks
    # it and exec fails with EPERM (measured on vps-02, podman 6.1.4 rootless, 2026-12-04). NET_BIND_SERVICE is the only one kept.
    New-PodContainer $c 'apiserver' "kube-apiserver $($k.version) of the kwok $c cluster (static token auth, TaintNodesByCondition off)" $k.apiserver `
        @("Volume=$pki", "Volume=$state/tokens.csv:/etc/sim/tokens.csv:ro", 'AddCapability=NET_BIND_SERVICE') -Requires @("k8s-$c-etcd.service") -Entrypoint 'kube-apiserver' `
        -Exec '--etcd-prefix=/registry --allow-privileged=true --etcd-servers=http://127.0.0.1:2379 --authorization-mode=Node,RBAC --bind-address=0.0.0.0 --secure-port=6443 --tls-cert-file=/etc/kubernetes/pki/admin.crt --tls-private-key-file=/etc/kubernetes/pki/admin.key --client-ca-file=/etc/kubernetes/pki/ca.crt --service-account-key-file=/etc/kubernetes/pki/admin.key --service-account-signing-key-file=/etc/kubernetes/pki/admin.key --service-account-issuer=https://kubernetes.default.svc.cluster.local --proxy-client-key-file=/etc/kubernetes/pki/admin.key --proxy-client-cert-file=/etc/kubernetes/pki/admin.crt --token-auth-file=/etc/sim/tokens.csv --event-ttl=8760h --disable-admission-plugins=TaintNodesByCondition'

    New-PodContainer $c 'kcm' "kube-controller-manager of the kwok $c cluster (D3 controller allowlist)" $k.kcm @("Volume=$kubeconfig", "Volume=$pki") `
        -Requires @("k8s-$c-apiserver.service") -Entrypoint 'kube-controller-manager' `
        -Exec "--node-monitor-period=25s --node-monitor-grace-period=3m20s --kubeconfig=/root/.kube/config --authorization-always-allow-paths=/healthz,/readyz,/livez,/metrics --bind-address=127.0.0.1 --secure-port=10257 --root-ca-file=/etc/kubernetes/pki/ca.crt --service-account-private-key-file=/etc/kubernetes/pki/admin.key --controllers=$Controllers"

    New-PodContainer $c 'scheduler' "kube-scheduler of the kwok $c cluster" $k.scheduler @("Volume=$kubeconfig", "Volume=$pki") `
        -Requires @("k8s-$c-apiserver.service") -Entrypoint 'kube-scheduler' `
        -Exec '--kubeconfig=/root/.kube/config --authorization-always-allow-paths=/healthz,/readyz,/livez,/metrics --bind-address=127.0.0.1 --secure-port=10259'

    New-PodContainer $c 'kwok' "kwok controller of the kwok $c cluster (nodes, pods, usage metrics)" $Kwok `
        @("Volume=$kubeconfig", "Volume=$pki", "Volume=$Config/k8s/kwok.yaml:/root/.kwok/kwok.yaml:ro") -Requires @("k8s-$c-apiserver.service") -Entrypoint 'kwok' `
        -Exec "--manage-all-nodes=true --kubeconfig=/root/.kube/config --config=/root/.kwok/kwok.yaml --tls-cert-file=/etc/kubernetes/pki/admin.crt --tls-private-key-file=/etc/kubernetes/pki/admin.key --node-ip= --node-name=k8s-$c-kwok --node-port=10247 --server-address=127.0.0.1:10247 --node-lease-duration-seconds=200"

    # The node Hostname addresses resolve to 127.0.0.1 through the pod's AddHost: metrics-server scrapes the kwok controller there.
    New-PodContainer $c 'metrics-server' "metrics-server of the kwok $c cluster (metrics.k8s.io)" $MetricsServer `
        @('User=root', "Volume=$kubeconfig", "Volume=$pki") -Requires @("k8s-$c-kwok.service") -Entrypoint '/metrics-server' `
        -Exec '--kubelet-preferred-address-types=Hostname --kubelet-use-node-status-port --kubelet-insecure-tls --metric-resolution=15s --bind-address=127.0.0.1 --secure-port=4443 --kubeconfig=/root/.kube/config --authentication-kubeconfig=/root/.kube/config --authorization-kubeconfig=/root/.kube/config --tls-cert-file=/etc/kubernetes/pki/admin.crt --tls-private-key-file=/etc/kubernetes/pki/admin.key'

    # Karpenter KWOK runs for every cloud; only EKS/GKE have the karpenter Service/Pod the shim answers for. HML never
    # seeds the kwok-lab pool (bin/k8s-seed.sh --no-lab), so the shim does not scrape the lab controller: no
    # nodepool="kwok-lab" series can reach CloudPilot. The local harness (deploy/k8s-kwok) still sets KARPENTER_SCRAPE_URL.
    # Its metrics move to 8082 (probes 8083): 8080 belongs to the shim, the port the apiserver proxy dials on the pod address.
    New-PodContainer $c 'karpenter' "Karpenter KWOK v1.15.1 for the kwok $c cluster (outside the cluster, kubeconfig)" 'ghcr.io/efcunha/simulador-karpenter-kwok:__SIM_TAG__' `
        @("Volume=$state/kubeconfig-karpenter:/etc/karpenter/kubeconfig:ro", 'Volume=sim-k8s-state.volume:/k8s:ro',
            'Environment=KUBECONFIG=/etc/karpenter/kubeconfig', "Environment=SYSTEM_NAMESPACE=$($k.ns)", 'Environment=DISABLE_LEADER_ELECTION=true',
            "Environment=INSTANCE_TYPES_FILE_PATH=/k8s/$c/karpenter/instance_types.json", 'Environment=METRICS_PORT=8082', 'Environment=HEALTH_PROBE_PORT=8083', 'Environment=LOG_LEVEL=info') `
        -Requires @("k8s-$c-apiserver.service")

    if ($k.shim) {
        $probe = 'HealthCmd=python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen(''http://127.0.0.1:8080/healthz'', timeout=3).status==200 else 1)"'
        New-PodContainer $c 'shim' "Karpenter metrics shim ($($k.cloud)) of the kwok $c cluster: the apiserver Service proxy dials this pod address" 'ghcr.io/efcunha/simulador-k8s-sim:__SIM_TAG__' `
            @("Environment=K8S_SIM_KARPENTER_CLOUD=$($k.cloud)") `
            -Health @($probe, 'HealthInterval=30s', 'HealthRetries=3', 'HealthStartPeriod=20s') `
            -Exec 'python -m uvicorn k8s_sim.app:create_app --factory --host 0.0.0.0 --port 8080'
    }
}

# ---- state volume, bundle, seed, tick ----------------------------------------------------------------------------------
Write-Unit 'quadlet/sim-k8s-state.volume' @($Generated, '# Bundles + Karpenter instance types of the three clusters (sim-k8s-bundle writes, everything else reads). Regenerable.', '[Volume]', 'VolumeName=sim-k8s-state')

function New-Oneshot {
    param([string]$Name, [string]$Description, [string[]]$After, [string[]]$Container, [int]$MemoryMiB, [string]$Script, [switch]$Remain, [int]$SwapMiB = 0, [switch]$AsOfEnv)
    $lines = @($Generated, '[Unit]', "Description=$Description", "After=$($After -join ' ')")
    $lines += @('[Container]', "ContainerName=$Name", 'Network=hml.network', 'Image=ghcr.io/efcunha/simulador-generator:__SIM_TAG__')
    $lines += $Container
    # Only the bundle reads K8S_AS_OF (deploy/vps02/bin/k8s-bundle.sh passes it to k8s_content); seed and tick read the bundle itself.
    if ($AsOfEnv) { $lines += "Environment=K8S_AS_OF=$AsOf" }
    $lines += @("Exec=sh /opt/hml-bin/$Script", 'DropCapability=ALL', 'NoNewPrivileges=true',
        (Get-PodmanArgs $MemoryMiB $SwapMiB 400), '[Service]', 'OOMScoreAdjust=400', "MemoryHigh=$(Get-High $MemoryMiB)M", 'Type=oneshot')
    if ($Remain) { $lines += 'RemainAfterExit=yes' }
    $lines += @('Restart=no', 'TimeoutStartSec=1800', "MemoryMax=${MemoryMiB}M", "MemorySwapMax=${SwapMiB}M")
    if ($Remain) { $lines += @('[Install]', 'WantedBy=default.target') }
    Write-Unit "quadlet/$Name.container" $lines
}
New-Oneshot 'sim-k8s-bundle' 'One-shot: write the cluster bundles and the Karpenter instance types of the three clouds into sim-k8s-state' @('hml-network.service') `
    @('Volume=sim-k8s-state.volume:/app/tools/synthetic_clouds/out/k8s:U', 'Volume=%h/.config/cloudpilot-hml/bin:/opt/hml-bin:ro', 'Environment=SEED=123', 'Environment=K8S_CLUSTER_EKS=eks-cluster-0171', 'Environment=K8S_CLUSTER_AKS=aks-cluster-0043', 'Environment=K8S_CLUSTER_GKE=gke-cluster-0077', 'Environment=K8S_SIM_START=2026-12-01', 'Environment=K8S_WINDOW_DAYS=18') 1536 'k8s-bundle.sh' -Remain -SwapMiB 256 -AsOfEnv

$seedEnv = @('Volume=sim-k8s-state.volume:/k8s:ro', "Volume=$Config/k8s:/k8s-secrets:ro", "Volume=$Config/bin:/opt/hml-bin:ro", 'UserNS=keep-id:uid=10001,gid=10001')
# Only EKS/GKE have a karpenter Service/Pod to point at the pod address; AKS (managed NAP) has none.
foreach ($c in $Clusters.Keys) { if ($Clusters[$c].shim) { $seedEnv += "Environment=K8S_POD_IP_$($c.ToUpper())=$($Clusters[$c].ip)" } }
New-Oneshot 'sim-k8s-seed' 'One-shot: seed the kwok clusters from the bundles (stage 1 before kube-controller-manager starts, stage 2 after); the stage is the content of k8s/seed-stage' `
    @('hml-network.service', 'sim-k8s-bundle.service') $seedEnv 512 'k8s-seed.sh'
New-Oneshot 'sim-k8s-tick' 'Hourly: re-apply the usage annotations of usage_at(now) to the three kwok clusters (the clock is read by the script, never by the generator)' `
    @('hml-network.service', 'sim-k8s-bundle.service') $seedEnv 256 'k8s-tick.sh'

Write-Unit 'systemd/sim-k8s-tick.timer' @($Generated, '[Unit]', 'Description=Hourly usage tick of the kwok clusters (metrics.k8s.io follows usage_at(now))',
    '[Timer]', 'OnCalendar=hourly', 'Persistent=true', 'Unit=sim-k8s-tick.service', '[Install]', 'WantedBy=timers.target')

# ---- TLS front of the three apiserver hostnames -------------------------------------------------------------------------
$front = @($Generated, '[Unit]', 'Description=TLS front: the three apiserver hostnames (EKS, AKS, GKE) -> kwok apiservers (static CloudPilot token)', 'After=hml-network.service',
    '[Container]', 'ContainerName=sim-k8s-front', 'Network=hml.network', 'Image=docker.io/library/nginx:1.27-alpine@sha256:65645c7bb6a0661892a8b03b89d0743208a18dd2f3f17a54ef4b76fb8e2f2a10')
foreach ($c in $Clusters.Keys) { $front += "NetworkAlias=$($Clusters[$c].alias)" }
$front += @("Volume=$Config/tls:/certs:ro", "Volume=$Config/nginx/k8s-front.conf:/etc/nginx/conf.d/default.conf:ro", "Volume=$Config/k8s/front:/etc/nginx/k8s:ro",
    'DropCapability=ALL', 'AddCapability=CHOWN SETGID SETUID NET_BIND_SERVICE DAC_OVERRIDE', 'NoNewPrivileges=true', (Get-PodmanArgs 192 64 700),
    'HealthCmd=wget -qO- http://127.0.0.1/healthz', 'HealthInterval=30s', 'HealthRetries=3', 'HealthStartPeriod=10s', 'Notify=healthy',
    '[Service]', 'OOMScoreAdjust=700', "MemoryHigh=$(Get-High 192)M", 'Restart=always', 'RestartSec=10', 'TimeoutStartSec=120', 'MemoryMax=192M', 'MemorySwapMax=64M', '[Install]', 'WantedBy=default.target')
Write-Unit 'quadlet/sim-k8s-front.container' $front

# conf.d of nginx:alpine is included at http level: the maps and the resolver live here. The pod alias k8s-<c> is
# resolved by aardvark-dns on the network gateway (10.90.0.1) at request time, so a cluster that is down does not stop the front.
$conf = @($Generated, '# Each cloud has its own hostname family; the front REPLACES the Authorization header with the least-privilege token',
    '# of the cluster (ClusterRole cloudpilot-hml). Tokens and kwok CAs live in ~/.config/cloudpilot-hml/k8s/front (gen_k8s_pki.py).',
    'include /etc/nginx/k8s/front-token.conf;', 'resolver 10.90.0.1 valid=10s ipv6=off;')
# SIM-AG-1 / SIM-AG-1b: which cloud is PRIVATE in this scenario. The switch of one cloud
# does not touch the others: the EKS one is the SIM-AG-1, the AKS and the GKE ones the SIM-AG-1b.
$Private = @{ eks = [bool]$EksPrivate; aks = [bool]$AksPrivate; gke = [bool]$GkePrivate }
foreach ($c in $Clusters.Keys) {
    if ($Private[$c]) {
        # The counter of the direct attempts to the private endpoint. One line per request, with
        # the host that was asked for: a client that dials the private endpoint leaves a line
        # here, and the proof that nobody dialed it is that the counter stayed at zero.
        $conf += @("log_format ${c}_host " + '$host $status "$request";')
    }
}
$conf += @('server {', '    listen 80;', '    location = /healthz { return 200 "ok"; }', '}')
foreach ($c in $Clusters.Keys) {
    $k = $Clusters[$c]
    # The DNS endpoint of the control plane (GKE, SIM-AG-1b) joins the hostname family of the
    # cluster: the front serves it when the cluster HAS a route and refuses it when it does not.
    $dns = if ($k.dns) { " $($k.dns)" } else { '' }
    if ($Private[$c]) {
        # The endpoint of this cloud is PRIVATE in this scenario: the front refuses it (444) and
        # does not proxy it to the kwok apiserver — there is no route to a private apiserver. The
        # TLS handshake still completes, so the attempt is counted instead of being a bare reset.
        $conf += @('server {', '    listen 443 ssl;', "    server_name $($k.server)$($dns);",
            "    access_log /dev/stdout ${c}_host;",
            '    ssl_certificate     /certs/server-clouds.crt;', '    ssl_certificate_key /certs/server-clouds.key;', '    ssl_protocols       TLSv1.2 TLSv1.3;',
            '    client_max_body_size 64m;',
            '    # SIM-AG-1: the endpoint is private: the front refuses the connection.',
            '    location / { return 444; }', '}')
        continue
    }
    $conf += @('server {', '    listen 443 ssl;', "    server_name $($k.server)$($dns);",
        '    ssl_certificate     /certs/server-clouds.crt;', '    ssl_certificate_key /certs/server-clouds.key;', '    ssl_protocols       TLSv1.2 TLSv1.3;',
        '    client_max_body_size 64m;', '    location / {', "        set `$kwok_upstream https://k8s-${c}:6443;", '        proxy_pass $kwok_upstream;',
        '        proxy_http_version 1.1;', '        proxy_ssl_server_name on;', '        proxy_ssl_name localhost;', '        proxy_ssl_verify on;',
        "        proxy_ssl_trusted_certificate /etc/nginx/k8s/kwok-ca-$c.crt;", "        proxy_set_header Authorization `"Bearer `$kwok_${c}_token`";",
        '        proxy_set_header Upgrade $http_upgrade;', '        proxy_set_header Connection $http_connection;', '        proxy_read_timeout 300s;',
        '        proxy_buffering off;', '    }', '}')
}
Write-Unit 'nginx/k8s-front.conf' $conf

# ---- the outbound agent of the three clusters (SIM-AG-2) -------------------------------------------------------------
# The agent of the CloudPilot reads the cluster and PUSHES the inventory to the CloudPilot of the HML: it never
# listens on a port and no port of it is published. It runs as a podman unit of the hml.network, because the pods
# of the KWOK do not run containers.
# The image is referenced BY DIGEST: the release of the AG-2 publishes it and the orchestrator hands the digest to
# this generator. The units are written only when the digest is given (a unit with a made-up digest would be a lie
# the deploy would later push to the host). The digest of the published release is committed with the units; the
# deploy renders them on the host anyway, because the cluster id of each unit is the one the product registered
# (deploy.ps1 -Action AgentUnits).
$AgentRepo = 'ghcr.io/efcunha/cloudpilot-cluster-agent'
$AgentInterval = 120
$AgentMemory = 160
$AgentSwap = 32
$AgentHealth = '/tmp/health'
# The credential of the agent, the token of the static user cloudpilot-agent and the two CAs: files of the host,
# mounted read-only. The unit runs as the deploy user (UserNS=keep-id), so the 0600 files are readable and nobody
# else is.
if ($AgentImage) {
    $AgentRef = "$AgentRepo@$AgentImage"
    foreach ($c in $Clusters.Keys) {
        $apiserver = "k8s-$c"
        $lines = @($Generated, '[Unit]', "Description=CloudPilot outbound agent of the kwok $c cluster (outbound only: no port is published)",
            'After=hml-network.service', "Requires=$apiserver-apiserver.service",
            '[Container]', "ContainerName=sim-agent-$c", 'Network=hml.network', "Image=$AgentRef",
            'UserNS=keep-id:uid=1000,gid=1000',
            # The image runs as 65532 (distroless): the files of the host are 0600 and belong to the deploy
            # user, so the agent has to run AS the deploy user (keep-id maps it to the same uid outside).
            'User=1000',
            "Volume=$Config/agent/$($c).cred:/etc/cloudpilot-agent/credential:ro",
            "Volume=$Config/k8s/agent/$($c).token:/etc/cloudpilot-agent/kube-token:ro",
            "Volume=$Config/k8s/$($c)/pki/ca.crt:/etc/cloudpilot-agent/kube-ca.crt:ro",
            "Volume=$Config/tls/ca.crt:/etc/cloudpilot-agent/cloudpilot-ca.crt:ro",
            'Tmpfs=/tmp',
            "Exec=--cloudpilot-url https://agent-ingest.synthetic-clouds.test --credential-file /etc/cloudpilot-agent/credential --cluster-id __AGENT_CLUSTER_ID__ --interval $AgentInterval --apiserver-url https://$($apiserver):6443 --token-file /etc/cloudpilot-agent/kube-token --ca-file /etc/cloudpilot-agent/kube-ca.crt --ca-bundle /etc/cloudpilot-agent/cloudpilot-ca.crt --health-file $AgentHealth",
            'DropCapability=ALL', 'NoNewPrivileges=true', (Get-PodmanArgs $AgentMemory $AgentSwap 400),
            '[Service]', 'OOMScoreAdjust=400', "MemoryHigh=$(Get-High $AgentMemory)M", 'Restart=always', 'RestartSec=10', 'TimeoutStartSec=120',
            "MemoryMax=${AgentMemory}M", "MemorySwapMax=${AgentSwap}M", '[Install]', 'WantedBy=default.target')
        Write-Unit "quadlet/sim-agent-$c.container" $lines
    }
}

# ---- the TLS front of the ingest of the agent (SIM-AG-2) -------------------------------------------------------------
# The agent reaches the CloudPilot of the HML by ONE hostname of the network of the HML:
# agent-ingest.synthetic-clouds.test. The front is a unit of its own (not sim-front): the hostname carries ONE
# route and nothing else, so the egress of the agent cannot reach anything else of the product. No port is
# published.
$ingest = @($Generated, '[Unit]', 'Description=TLS front of the ingest of the outbound agent (agent-ingest.synthetic-clouds.test -> hml-backend)', 'After=hml-network.service',
    '[Container]', 'ContainerName=sim-agent-ingest', 'Network=hml.network', 'Image=docker.io/library/nginx:1.27-alpine@sha256:65645c7bb6a0661892a8b03b89d0743208a18dd2f3f17a54ef4b76fb8e2f2a10',
    'NetworkAlias=agent-ingest.synthetic-clouds.test',
    "Volume=$Config/tls:/certs:ro", "Volume=$Config/nginx/agent-ingest.conf:/etc/nginx/conf.d/default.conf:ro",
    'DropCapability=ALL', 'AddCapability=CHOWN SETGID SETUID NET_BIND_SERVICE DAC_OVERRIDE', 'NoNewPrivileges=true', (Get-PodmanArgs 192 64 700),
    'HealthCmd=wget -qO- http://127.0.0.1/healthz', 'HealthInterval=30s', 'HealthRetries=3', 'HealthStartPeriod=10s', 'Notify=healthy',
    '[Service]', 'OOMScoreAdjust=700', "MemoryHigh=$(Get-High 192)M", 'Restart=always', 'RestartSec=10', 'TimeoutStartSec=120', 'MemoryMax=192M', 'MemorySwapMax=64M', '[Install]', 'WantedBy=default.target')
Write-Unit 'quadlet/sim-agent-ingest.container' $ingest

# The conf of the ingest front: ONE hostname, ONE route. Everything else is 404.
$ingestConf = @($Generated,
    '# The hostname of the ingest of the outbound agent (SIM-AG-2). The ONLY route is the ingest itself:',
    '# the egress of the agent reaches the endpoint of the agent and nothing else of the product.',
    'log_format agent_host $host $status "$request";',
    'resolver 10.90.0.1 valid=10s ipv6=off;',
    'server {', '    listen 80;', '    location = /healthz { return 200 "ok"; }', '}',
    'server {', '    listen 443 ssl;', '    server_name agent-ingest.synthetic-clouds.test;',
    '    access_log /dev/stdout agent_host;',
    '    ssl_certificate     /certs/server-clouds.crt;', '    ssl_certificate_key /certs/server-clouds.key;', '    ssl_protocols       TLSv1.2 TLSv1.3;',
    '    client_max_body_size 8m;',
    '    location /api/v1/k8s/agent/ {',
    '        set $hml_backend http://hml-backend:8000;',
    '        proxy_pass $hml_backend;',
    '        proxy_set_header Host $host;',
    '        proxy_set_header X-API-Key $http_x_api_key;',
    '        proxy_read_timeout 120s;',
    '    }',
    '    location / { return 404; }',
    '}')
Write-Unit 'nginx/agent-ingest.conf' $ingestConf

# ---- compare ----------------------------------------------------------------------------------------------------------
if ($Check) {
    $bad = @()
    foreach ($f in Get-ChildItem $Target -Recurse -File) {
        $rel = $f.FullName.Substring($Target.Length + 1)
        $committed = Join-Path $OutRoot $rel
        if (-not (Test-Path $committed)) { $bad += "missing: $rel"; continue }
        if ([IO.File]::ReadAllText($committed).Replace("`r`n", "`n") -ne [IO.File]::ReadAllText($f.FullName)) { $bad += "differs: $rel" }
    }
    Remove-Item $Target -Recurse -Force
    if ($bad) { $bad | ForEach-Object { Write-Host $_ }; Write-Host 'committed units differ from gen-k8s-units.ps1 output'; exit 1 }
    Write-Host 'committed units equal the generated ones'
    exit 0
}
Write-Host "generated into $Target"
