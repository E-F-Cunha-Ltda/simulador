<#
.SYNOPSIS
  Deploy the simulator + HML CloudPilot to vps-02 (rootless Quadlet, user `deploy`).
  PHASE C ONLY: every action except -Action Plan writes to vps-02. Run it after the second
  explicit approval, with the images already pushed.
.DESCRIPTION
  Actions (run in this order the first time):
    Plan      render units locally into a staging dir and print what would be uploaded (no ssh).
    Snapshot  read-only pre-state on vps-02 saved to ~/backups/hml-pre-<ts>/ (units, podman ps,
              networks, ufw, df, free) -- the rollback reference.
    Images    docker save | ssh | podman load of the private images (simulador-*:<SimTag>,
              cloudpilot-backend:<CpTag>, cloudpilot-frontend:<CpTag>-hml); no GHCR token on vps-02.
    Env       upload bin/ + postgres-init/ + nginx.conf, run bin/init-env.sh (secrets generated ON
              the host, never printed).
    Certs     upload ca.crt, server*.crt/key from the local HML CA dir (never ca.key), then build
              ca-bundle.pem inside the backend image.
    Units     render and upload the Quadlet files, daemon-reload.
    Backup    pg_dump of cloudpilot_hml to ~/backups/hml-db-<ts>.sql.gz (mode 600). Up runs it itself right before
              hml-migrate (on every deploy, including the first, where the dump is just empty); a schema
              change from `alembic upgrade` can only be undone by restoring this file.
    Up        start data stores -> simulator -> pg_dump -> HML app, one health gate and one memory check per
              step; aborts if MemAvailable < 6 GB.
    Infisical bin/infisical_bootstrap.py in a backend one-shot: instance bootstrap, machine identity,
              KMS project and key, round-trip check, INFISICAL_* into hml-app.env (backup kept);
              then restarts hml-backend/worker/beat. Idempotent; prints no value.
    SyncProd  align HML to the CloudPilot tag production runs. Reads the tag from vps-01 (read-only `podman ps`,
              nothing there is touched), builds the frontend from a clean temporary worktree of that commit with the
              HML VITE_API_URL (tag <prod>-hml), loads backend + frontend into vps-02 over ssh, re-renders ONLY the
              five CloudPilot units (hml-backend/worker/beat/migrate/frontend; simulator units and their tags stay),
              takes the pre-migration backup, runs alembic upgrade head and restarts the app units. Idempotent:
              already-aligned images are not rebuilt or re-sent. -ProdTag overrides the detected tag.
    K8s       Kubernetes simulators (FEAT-005; NOT run yet, it needs the user's authorization): copies the karpenter-kwok image,
              pulls the digest-pinned registry.k8s.io images ON vps-02, uploads the cluster secrets (allow-list: never a ca.key),
              installs units + bin + nginx + kwok.yaml, then starts: bundle -> etcd/apiserver/kwok/metrics-server/scheduler/shim of the three
              pods -> seed stage 1 (kube-controller-manager still down) -> kcm -> seed stage 2 -> Karpenter -> sim-k8s-front -> restarts the
              three cloud sims (they read the bundles) -> enables sim-k8s-tick.timer. Aborts if MemAvailable < 6 GiB. Idempotent.
    K8sStatus read-only: k8s-* and sim-k8s-* units, container memory (podman stats), free.
    K8sPrivate the scenario of the private endpoint of one cloud (SIM-AG-1 for EKS, SIM-AG-1b for
              AKS and GKE): -Mode On publishes the cluster with a PRIVATE endpoint (the emulator
              reads the list of clusters from the scenario environment file of the unit) and makes
              the front REFUSE the hostname with 444 -- the counter of the front's access log
              proves that nobody dialed it. -Cloud eks|aks|gke|all chooses the cloud (default eks).
              It restarts the emulator of that cloud and the front only; the rollback is -Mode Off.
              the counter of the access log of the front is the proof that nobody dialed it directly;
              -Mode Off is the public scenario again (the rollback). It restarts sim-aws and
              sim-k8s-front ONLY (job-mode=ignore-requirements: sim-front Requires=sim-aws and would
              be restarted too): the hml-* units and the kwok clusters are not touched.
    AgentImages verify the signature of the agent image (cosign) and pull it by digest on vps-02.
    AgentUnits  install the units of the three agents (sim-agent-eks|aks|gke) with the digest of the
              published release and the cluster id the CloudPilot registered, apply the RBAC of the agent
              (the ClusterRole rendered from its chart) in the three clusters, and start them.
    AgentCreds  create the credential of the agent of each cluster (seed-hml-agent.ps1): one credential per
              cluster, the secret written on the host in 0600 and never printed.
    AgentVerify the verification of the agents of the HML (verify-agent.ps1): online, zero inbound,
              revocation, isolation, stale, private, precedence, billing and memory.
    Status    read-only: units, podman ps, free, df.
  Image tags are not recorded in the units: to roll back an image, re-run -Action Units with the previous -SimTag and -CpTag (read them from the earlier run output or from `podman ps` before deploying).
.PARAMETER GhcrReadToken
  Not accepted as a parameter on purpose: log in on vps-02 with `podman login ghcr.io` using a
  read:packages token typed on the host (stored in ~/.config/containers/auth.json, mode 600).
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory)][ValidateSet('Plan', 'Snapshot', 'Images', 'Env', 'Certs', 'Units', 'Backup', 'Up', 'Infisical', 'SyncProd', 'K8s', 'K8sStatus', 'K8sPrivate', 'AgentImages', 'AgentUnits', 'AgentCreds', 'AgentVerify', 'Status')][string]$Action,
    # Images only: load only the five simulator images; do not require or copy the two CloudPilot images.
    [switch]$OnlySimulatorImages,
    [string]$SimTag = '',
    [string]$CpTag = 'f8ac5a1c',
    # Tag of cloudpilot-backend when it differs from $CpTag (vps-02 runs f8ac5a1c-costfix-hml next to the frontend f8ac5a1c-hml).
    [string]$BackendTag = '',
    # Tag of simulador-generator when only that image was rebuilt (defaults to $SimTag).
    [string]$GeneratorTag = '',
    [string]$ProdTag = '',
    [string]$TlsDir = (Join-Path $env:LOCALAPPDATA 'simulador-vps02\tls'),
    [string]$CloudPilotRepo = 'D:\Projetos\cloudpilot-deploy',
    [string]$Vps01Host = '86.48.21.112',
    [int]$MinAvailableMiB = 6144,
    # K8sPrivate only: the scenario of the private EKS endpoint (On = private, Off = public).
    [ValidateSet('On', 'Off')][string]$Mode = 'On',
    # K8sPrivate only: the cloud whose endpoint is private (eks = the SIM-AG-1, aks and gke the SIM-AG-1b).
    [ValidateSet('eks', 'aks', 'gke', 'all')][string]$Cloud = 'eks',
    [string]$K8sDir = (Join-Path $env:LOCALAPPDATA 'simulador-vps02\k8s'),
    # The image of the outbound agent of the AG-2, BY DIGEST (sha256:<64 hex>): the release publishes it and
    # the orchestrator hands it over. A tag is refused: a tag can be moved, a digest cannot.
    [string]$AgentImage = '',
    # AgentCreds only: revoke an active credential of the agent whose secret is not on the host (the secret
    # is shown once, so such a credential is unusable) and create a new one.
    [switch]$RevokeStale,
    # AgentUnits only: the python that renders the RBAC of the agent (the render needs helm, not the
    # packages of the generator) and the chart of the agent, whose ClusterRole is rendered (read-only).
    [string]$PythonExe = 'python',
    [string]$AgentChart = 'D:\Projetos\cloudpilot-cluster-agent\charts\cloudpilot-cluster-agent'
)
. "$PSScriptRoot\_common.ps1"
# Get-SimTag lives in _common.ps1, which is not loaded yet when the param defaults are evaluated.
if (-not $SimTag) { $SimTag = Get-SimTag }
if (-not $BackendTag) { $BackendTag = $CpTag }
if (-not $GeneratorTag) { $GeneratorTag = $SimTag }

$stage = Join-Path ([IO.Path]::GetTempPath()) "hml-stage-$SimTag"

function New-Stage {
    if (Test-Path $stage) { Remove-Item $stage -Recurse -Force }
    New-Item -ItemType Directory -Force "$stage\containers\systemd", "$stage\systemd-user", "$stage\cloudpilot-hml\bin", "$stage\cloudpilot-hml\nginx", "$stage\cloudpilot-hml\k8s", "$stage\cloudpilot-hml\postgres-init" | Out-Null
    $quadletFiles = Get-ChildItem (Join-Path $script:Vps02Dir 'quadlet') -File
    Assert-SimulatorUnitsOnly -Names @($quadletFiles | ForEach-Object { $_.Name })
    $quadletFiles | ForEach-Object {
        $text = [IO.File]::ReadAllText($_.FullName).Replace('cloudpilot-backend:__CP_TAG__', "cloudpilot-backend:$BackendTag").Replace('simulador-generator:__SIM_TAG__', "simulador-generator:$GeneratorTag").Replace('__SIM_TAG__', $SimTag).Replace('__CP_TAG__', $CpTag)
        if ($text -match '__[A-Z_]+__') { throw "unresolved placeholder in $($_.Name): $($Matches[0])" }
        [IO.File]::WriteAllText((Join-Path "$stage\containers\systemd" $_.Name), $text.Replace("`r`n", "`n"))
    }
    Copy-Item (Join-Path $script:Vps02Dir 'systemd\*') "$stage\systemd-user"
    Copy-Item (Join-Path $script:Vps02Dir 'bin\*') "$stage\cloudpilot-hml\bin" -Exclude '*.pyc'
    Copy-Item (Join-Path $script:Vps02Dir 'postgres-init\*') "$stage\cloudpilot-hml\postgres-init"
    Copy-Item (Join-Path $script:RepoRoot 'deploy\synthetic-clouds\tls-front\nginx.conf') "$stage\cloudpilot-hml\nginx\nginx.conf"
    Copy-Item (Join-Path $script:Vps02Dir 'nginx\k8s-front.conf') "$stage\cloudpilot-hml\nginx\k8s-front.conf"
    Copy-Item (Join-Path $script:Vps02Dir 'nginx\agent-ingest.conf') "$stage\cloudpilot-hml\nginx\agent-ingest.conf"
    Copy-Item (Join-Path $script:Vps02Dir 'k8s\kwok.yaml') "$stage\cloudpilot-hml\k8s\kwok.yaml"
}

function Get-AvailableMiB {
    $line = & ssh -n -i $script:SshKey -o StrictHostKeyChecking=yes -o IdentitiesOnly=yes -o ConnectTimeout=30 -o ServerAliveInterval=30 "admin@$($script:Vps02Host)" "awk '/MemAvailable/ {print int(`$2/1024)}' /proc/meminfo"
    [int]$line
}

function Assert-Memory {
    $available = Get-AvailableMiB
    Write-Host "    MemAvailable: $available MiB"
    if ($available -lt $MinAvailableMiB) { throw "MemAvailable $available MiB < $MinAvailableMiB MiB: aborting before the next step" }
}

function Backup-HmlDatabase {
    # Dump of the application database only (the Infisical DB is rebuilt by its own bootstrap).
    # The password stays inside the container environment; nothing is printed.
    Write-Host '==> pg_dump cloudpilot_hml (pre-migration backup)'
    # The container-side command is single-quoted so $POSTGRES_USER is expanded by the container shell, not the host.
    # The dump goes to a file first: a failed pg_dump aborts here (Up stops before hml-migrate), and a dump without
    # pg_dump's completion trailer is rejected, so an empty or truncated backup cannot pass.
    Invoke-Vps02 'umask 077; mkdir -p /home/deploy/backups; f=/home/deploy/backups/hml-db-$(date +%Y%m%d-%H%M%S).sql; podman exec hml-postgres sh -c ''pg_dump -U "$POSTGRES_USER" --no-owner --clean --if-exists cloudpilot_hml'' > "$f" && grep -q "PostgreSQL database dump complete" "$f" && gzip "$f" && ls -l "$f.gz" || { rm -f "$f"; echo "pg_dump failed or incomplete" >&2; exit 1; }'
}
function Start-Step([string[]]$Units) {
    foreach ($unit in $Units) {
        Write-Host "==> start $unit"
        Invoke-Vps02 "systemctl --user start $unit.service"
        Assert-Memory
    }
}

function Send-K8sSecrets {
    # The cluster secrets leave this host through an explicit allow-list: the ca.key of each cluster is never uploaded.
    if (-not (Test-Path (Join-Path $K8sDir 'eks\pki\ca.crt'))) { throw "no kwok cluster PKI in $K8sDir (run gen-tls.ps1)" }
    $k8sStage = Join-Path ([IO.Path]::GetTempPath()) "hml-k8s-$SimTag"
    if (Test-Path $k8sStage) { Remove-Item $k8sStage -Recurse -Force }
    New-Item -ItemType Directory $k8sStage | Out-Null
    try {
        foreach ($c in 'eks', 'aks', 'gke') {
            New-Item -ItemType Directory "$k8sStage\$c\pki" | Out-Null
            foreach ($f in 'pki\ca.crt', 'pki\admin.crt', 'pki\admin.key', 'tokens.csv', 'token', 'cloudpilot-token', 'kubeconfig', 'kubeconfig-karpenter') {
                Copy-Item (Join-Path $K8sDir "$c\$f") "$k8sStage\$c\$f"
            }
        }
        Copy-Item (Join-Path $K8sDir 'front') "$k8sStage\front" -Recurse
        # The agent of the SIM-AG-2: the token of the static user (0600) and the RBAC rendered from its chart.
        if (Test-Path (Join-Path $K8sDir 'agent')) {
            Copy-Item (Join-Path $K8sDir 'agent') "$k8sStage\agent" -Recurse
        }
        # FEAT-006: the SSM document CloudPilot publishes (its read program runs on aws-sim's simulated node), read from
        # the CloudPilot repository with git show (read-only: the working tree is never touched).
        New-Item -ItemType Directory "$k8sStage\ssm" | Out-Null
        $document = git -C $CloudPilotRepo show 'HEAD:infra/ssm/cloudpilot-k8s-read.yaml'
        if ($LASTEXITCODE -ne 0) { throw "infra/ssm/cloudpilot-k8s-read.yaml not found in $CloudPilotRepo" }
        [IO.File]::WriteAllText("$k8sStage\ssm\cloudpilot-k8s-read.yaml", (($document -join "`n") + "`n"))
        if (Get-ChildItem $k8sStage -Recurse -File -Filter 'ca.key') { throw 'ca.key must never be uploaded' }
        Send-Tree $k8sStage "$($script:RemoteBase)/k8s"
    } finally { Remove-Item $k8sStage -Recurse -Force }
    # Files stay readable by the owner; the world-readable ones (public certs, kubeconfig-karpenter, cloudpilot-token) are
    # opened because their consumers run as another uid; the directory (mode 700) is what keeps other host users out.
    Invoke-Vps02 "chmod 700 $($script:RemoteBase)/k8s/agent && chmod 600 $($script:RemoteBase)/k8s/agent/*.token && chmod 644 $($script:RemoteBase)/k8s/agent/*.yaml"
    Invoke-Vps02 "chmod 700 $($script:RemoteBase)/k8s && chmod 600 $($script:RemoteBase)/k8s/*/pki/admin.key $($script:RemoteBase)/k8s/*/tokens.csv $($script:RemoteBase)/k8s/*/token && chmod 644 $($script:RemoteBase)/k8s/*/pki/*.crt $($script:RemoteBase)/k8s/*/kubeconfig $($script:RemoteBase)/k8s/*/kubeconfig-karpenter $($script:RemoteBase)/k8s/*/cloudpilot-token $($script:RemoteBase)/k8s/front/* $($script:RemoteBase)/k8s/ssm/*"
}
function Invoke-K8sSeed([int]$Stage) {
    # The stage is read by bin/k8s-seed.sh from a file in the (read-only mounted) secrets directory.
    Invoke-Vps02 "echo $Stage > $($script:RemoteBase)/k8s/seed-stage && systemctl --user restart sim-k8s-seed.service"
}
function Invoke-K8s {
    $karpenterLocal = 'localhost/karpenter-kwok:v1.15.1'
    docker image inspect $karpenterLocal *> $null
    if ($LASTEXITCODE -ne 0) { throw "image $karpenterLocal not found: build it first (deploy/k8s-kwok/karpenter-kwok/Containerfile header has the exact commands)" }
    $karpenter = "$($script:Registry)/simulador-karpenter-kwok:$SimTag"
    Invoke-Checked "docker tag $karpenter" { docker tag $karpenterLocal $karpenter }
    Assert-Memory
    Send-Image $karpenter
    # Third-party images are pulled ON vps-02 by digest (public registry, no credential); only our own images are copied.
    $refs = Get-ChildItem (Join-Path $script:Vps02Dir 'quadlet') -Filter 'k8s-*.container' | ForEach-Object {
        ([IO.File]::ReadAllLines($_.FullName) | Where-Object { $_ -like 'Image=registry.k8s.io/*' }) -replace '^Image=', ''
    } | Sort-Object -Unique
    foreach ($ref in $refs) { Write-Host "==> pull $ref"; Invoke-Vps02 "podman pull -q $ref" }
    Send-K8sSecrets
    New-Stage
    Send-Tree "$stage\cloudpilot-hml" $script:RemoteBase
    Invoke-Vps02 "chmod 755 $($script:RemoteBase)/bin/*.sh"
    Send-Tree "$stage\containers\systemd" $script:QuadletDir
    Send-Tree "$stage\systemd-user" '/home/deploy/.config/systemd/user'
    Invoke-Vps02 'systemctl --user daemon-reload'
    Start-Step @('sim-k8s-bundle')
    $clouds = 'eks', 'aks', 'gke'
    # etcd + apiserver first; kube-controller-manager only after the first seed (controllers must see a complete world).
    foreach ($c in $clouds) { Start-Step @("k8s-$c-apiserver", "k8s-$c-kwok", "k8s-$c-metrics-server", "k8s-$c-scheduler") }
    foreach ($c in 'eks', 'gke') { Start-Step @("k8s-$c-shim") }
    Invoke-K8sSeed 1
    foreach ($c in $clouds) { Start-Step @("k8s-$c-kcm") }
    Invoke-K8sSeed 2
    foreach ($c in $clouds) { Start-Step @("k8s-$c-karpenter") }
    Start-Step @('sim-k8s-front')
    # The cloud sims read the bundles at start: restart them (the Requires= cascade restarts what depends on them).
    Invoke-Vps02 'systemctl --user restart sim-aws.service sim-gcp.service sim-azure.service'
    Invoke-Vps02 'systemctl --user enable --now sim-k8s-tick.timer'
    Assert-Memory
    Write-Host 'K8s simulators started. Next: -Action Env (flags), restart hml-backend/worker/beat, seed-hml-accounts.ps1; then verify (README, Kubernetes simulators).'
}
function Invoke-K8sStatus {
    Invoke-Vps02 "systemctl --user list-units 'k8s-*' 'sim-k8s-*' --no-legend --no-pager; podman stats --no-stream --format '{{.Name}} {{.MemUsage}} {{.CPUPerc}}' | grep -E '^k8s-|^sim-k8s-'; free -m"
}
function Get-ProdCloudPilotTag {
    # READ-ONLY on vps-01: one `podman ps` listing images. Nothing is restarted, pulled or written there.
    $lines = & ssh -n -i $script:SshKey -o StrictHostKeyChecking=yes -o IdentitiesOnly=yes -o ConnectTimeout=30 "admin@$Vps01Host" "cd /tmp; sudo -n -u deploy env $($script:UserEnv) podman ps --format '{{.Names}} {{.Image}}'"
    if ($LASTEXITCODE -ne 0) { throw "cannot read the production containers on vps-01 (exit $LASTEXITCODE)" }
    $found = @{}
    foreach ($name in 'backend', 'celery-worker', 'celery-beat', 'frontend') {
        $m = @($lines | Where-Object { $_ -match "^$name ghcr\.io/efcunha/cloudpilot-(backend|frontend):([0-9a-f]{8})$" })
        if ($m.Count -ne 1) { throw "production unit '$name' not found with an 8-hex ghcr.io/efcunha/cloudpilot-* tag on vps-01" }
        $found[$name] = ($m[0] -split ':')[-1]
    }
    $tags = @($found.Values | Select-Object -Unique)
    if ($tags.Count -ne 1) { throw "production runs mixed tags ($($found.GetEnumerator() | ForEach-Object { "$($_.Key)=$($_.Value)" })); pass -ProdTag explicitly" }
    $tags[0]
}
function Invoke-Vps02Capture([string]$Command) {
    # Same transport as Invoke-Vps02, but returns the output lines instead of printing them.
    $remote = "cd /tmp; sudo -n -u deploy env $($script:UserEnv) sh -c '$($Command -replace "'", "'\''")'"
    $out = & ssh -n -i $script:SshKey -o StrictHostKeyChecking=yes -o IdentitiesOnly=yes -o ServerAliveInterval=30 "admin@$($script:Vps02Host)" $remote
    if ($LASTEXITCODE -ne 0) { throw "remote command failed (exit $LASTEXITCODE): $Command" }
    @($out)
}
function Get-Vps02HmlImages {
    Invoke-Vps02 "podman ps --format '{{.Names}} {{.Image}}' | grep -E '^hml-(backend|worker|beat|frontend) '"
}
function Invoke-SyncProd {
    $tag = if ($ProdTag) { $ProdTag } else { Get-ProdCloudPilotTag }
    if ($tag -notmatch '^[0-9a-f]{8}$') { throw "invalid tag '$tag'" }
    Write-Host "==> production tag on vps-01: $tag"
    Write-Host '==> HML before:'; Get-Vps02HmlImages
    $current = @(Invoke-Vps02Capture "podman ps --format '{{.Names}} {{.Image}}' | grep -E '^hml-(backend|worker|beat|frontend) '")
    $wanted = @("hml-backend ghcr.io/efcunha/cloudpilot-backend:$tag", "hml-worker ghcr.io/efcunha/cloudpilot-backend:$tag", "hml-beat ghcr.io/efcunha/cloudpilot-backend:$tag", "hml-frontend ghcr.io/efcunha/cloudpilot-frontend:$tag-hml")
    if (-not @($wanted | Where-Object { $current -notcontains $_ }).Count) { Write-Host "HML already runs $tag; nothing to do (no backup, no restart)."; return }
    $commit = (git -C $CloudPilotRepo rev-parse --verify "$tag^{commit}").Trim()
    if ($LASTEXITCODE -ne 0 -or -not $commit) { throw "commit $tag not found in $CloudPilotRepo" }
    Assert-Memory
    $backend = "$($script:Registry)/cloudpilot-backend:$tag"
    $frontend = "$($script:Registry)/cloudpilot-frontend:$tag-hml"
    # Backend: the production image itself. Use the local copy or pull it (needs `docker login ghcr.io` on this machine).
    docker image inspect $backend *> $null
    if ($LASTEXITCODE -ne 0) { Invoke-Checked "docker pull $backend" { docker pull $backend } }
    # Frontend: HML build from a clean temporary worktree of the commit, never from the working checkout.
    docker image inspect $frontend *> $null
    if ($LASTEXITCODE -ne 0) {
        $wt = Join-Path $CloudPilotRepo ".worktrees\hml-$tag"
        if (Test-Path $wt) { throw "$wt already exists; remove it (git worktree remove --force) or inspect it first" }
        Invoke-Checked "git worktree add $wt $tag --detach" { git -C $CloudPilotRepo worktree add $wt $commit --detach }
        try {
            # packages/ui/dist and node_modules are git-ignored inputs of the frontend Dockerfile: build them in the worktree.
            Push-Location (Join-Path $wt 'packages\ui')
            try {
                Invoke-Checked 'npm ci (packages/ui)' { npm ci --no-audit --no-fund }
                Invoke-Checked 'npm run build (packages/ui)' { npm run build }
            } finally { Pop-Location }
            & (Join-Path $PSScriptRoot 'build-frontend-hml.ps1') -CloudPilotRepo $wt -CpTag $tag
        } finally {
            git -C $CloudPilotRepo worktree remove --force $wt
            # `worktree remove` can leave empty directories behind (node_modules); drop them only when no file is left.
            if ((Test-Path $wt) -and -not (Get-ChildItem $wt -Recurse -Force -File -ErrorAction SilentlyContinue)) { Remove-Item -LiteralPath $wt -Recurse -Force }
            git -C $CloudPilotRepo worktree prune
        }
    } else { Write-Host "    frontend image already built: $frontend" }
    Send-Image $backend
    Send-Image $frontend
    # Only the five CloudPilot units are re-rendered: simulator units keep the tag they run today.
    $cpStage = Join-Path ([IO.Path]::GetTempPath()) "hml-sync-$tag"
    if (Test-Path $cpStage) { Remove-Item $cpStage -Recurse -Force }
    New-Item -ItemType Directory $cpStage | Out-Null
    try {
        # The hml-* units are the CloudPilot's: they live in the CloudPilot repo, and the Simulador
        # keeps no copy of them (SIM-K8S-F3). The tag is rewritten here, as before.
        $cpQuadlet = Join-Path $CloudPilotRepo 'infra\contabo\stack-vps02\quadlet'
        foreach ($n in 'hml-backend', 'hml-worker', 'hml-beat', 'hml-migrate', 'hml-frontend') {
            $cpUnit = Join-Path $cpQuadlet "$n.container"
            if (-not (Test-Path $cpUnit)) { throw "the CloudPilot unit $n.container is not in $cpQuadlet" }
            $text = [IO.File]::ReadAllText($cpUnit).Replace('__CP_TAG__', $tag)
            if ($text -match '__[A-Z_]+__') { throw "unresolved placeholder in ${n}: $($Matches[0])" }
            [IO.File]::WriteAllText((Join-Path $cpStage "$n.container"), $text.Replace("`r`n", "`n"))
        }
        Send-Tree $cpStage $script:QuadletDir
    } finally { Remove-Item $cpStage -Recurse -Force }
    Invoke-Vps02 'systemctl --user daemon-reload'
    Backup-HmlDatabase
    Write-Host '==> stop the app units, run alembic upgrade head, start them again'
    Invoke-Vps02 'systemctl --user stop hml-frontend.service hml-worker.service hml-beat.service hml-backend.service'
    Invoke-Vps02 'systemctl --user restart hml-migrate.service'
    Assert-Memory
    Start-Step @('hml-backend', 'hml-worker', 'hml-beat', 'hml-frontend')
    Write-Host '==> HML after:'; Get-Vps02HmlImages
    Invoke-Vps02 'podman exec hml-backend /app/.venv/bin/alembic current; podman exec hml-backend /app/.venv/bin/alembic heads'
    Write-Host "HML aligned to production tag $tag. Production was only read."
}
if ($Action -ne 'Plan') { Assert-HostKey }

#: The clouds of the private scenario: the unit of the emulator, the environment file of the
#: scenario and the variable the emulator reads. EKS is the SIM-AG-1, AKS and GKE the SIM-AG-1b.
$K8sPrivateClouds = [ordered]@{
    eks = @{ unit = 'sim-aws'; env = 'sim-aws-private-env'; variable = 'AWS_SIM_EKS_PRIVATE_CLUSTERS' }
    aks = @{ unit = 'sim-azure'; env = 'sim-azure-private-env'; variable = 'AZURE_SIM_AKS_PRIVATE_CLUSTERS' }
    gke = @{ unit = 'sim-gcp'; env = 'sim-gcp-private-env'; variable = 'GCP_SIM_GKE_PRIVATE_CLUSTERS' }
}

function Get-K8sClusterName {
    # The cluster of the HML, read from the committed unit that seeds it: one place, no drift.
    param([Parameter(Mandatory)][ValidateSet('eks', 'aks', 'gke')][string]$Cloud)
    $unit = Join-Path $script:Vps02Dir 'quadlet\sim-k8s-bundle.container'
    $match = Select-String -Path $unit -Pattern "^Environment=K8S_CLUSTER_$($Cloud.ToUpper())=(.+)$" | Select-Object -First 1
    if (-not $match) { throw "the $Cloud cluster name is not declared in $unit" }
    $match.Matches[0].Groups[1].Value
}
function Get-K8sPrivateClouds {
    # The clouds the action applies to: one name, or all of them.
    param([string]$Cloud = 'eks')
    if ($Cloud -eq 'all') { return @($K8sPrivateClouds.Keys) }
    return @($Cloud)
}
function Get-K8sPrivateEnvFile { param([Parameter(Mandatory)][string]$Cloud) "$($script:RemoteBase)/$($K8sPrivateClouds[$Cloud].env)" }
function Set-K8sPrivateState {
    # The environment of the emulator: the list of the clusters published with a PRIVATE endpoint.
    # On writes the file and points the unit at it with EnvironmentFile=<absolute path>; Off
    # removes both, and the absence is the public scenario. There is no "-" optional-file
    # prefix: Quadlet hands EnvironmentFile= to `podman --env-file`, which on podman 6.1.4 does
    # not accept one (it resolves the value as a relative path and fails to open it). The file
    # exists while the line exists, and the toggle never rewrites the committed unit.
    param([Parameter(Mandatory)][ValidateSet('On', 'Off')][string]$Mode, [Parameter(Mandatory)][string]$Cloud, [string]$Cluster)
    $spec = $K8sPrivateClouds[$Cloud]
    $envFile = Get-K8sPrivateEnvFile -Cloud $Cloud
    $unitPath = "$($script:QuadletDir)/$($spec.unit).container"
    if ($Mode -eq 'On') {
        Invoke-Vps02 "echo $($spec.variable)=$Cluster > $envFile"
        # The line is added once and only once (idempotent): the unit of the repository does
        # not carry it, because the scenario is a decision of the HML, not of the repository.
        Invoke-Vps02 "grep -q '$($spec['env'])' $unitPath || sed -i '/^\[Container\]/a EnvironmentFile=$envFile' $unitPath"
    } else {
        Invoke-Vps02 "rm -f $envFile"
        Invoke-Vps02 "sed -i '/$($spec['env'])/d' $unitPath"
    }
}
function Get-K8sPrivateCloudsOn {
    # The clouds whose private scenario is ON: the environment file of the scenario is the
    # state, and its presence is what says so.
    $on = @()
    foreach ($cloud in $K8sPrivateClouds.Keys) {
        $envFile = Get-K8sPrivateEnvFile -Cloud $cloud
        $present = ((Invoke-Vps02Capture "test -f $envFile && echo yes || echo no") -join '').Trim()
        if ($present -eq 'yes') { $on += $cloud }
    }
    return $on
}
function Send-K8sFrontConf {
    # The conf of the front is GENERATED (gen-k8s-units.ps1): the private variant refuses the
    # hostname of the private cloud with 444. The committed file is the public one; the variant is built here.
    param([string[]]$Clouds = @())
    $frontStage = Join-Path ([IO.Path]::GetTempPath()) ("hml-front-" + [guid]::NewGuid().ToString('N'))
    try {
        $gen = Join-Path $script:Vps02Dir 'scripts\gen-k8s-units.ps1'
        $genArgs = @('-NoProfile', '-File', $gen)
        if ($Clouds -contains 'eks') { $genArgs += '-EksPrivate' }
        if ($Clouds -contains 'aks') { $genArgs += '-AksPrivate' }
        if ($Clouds -contains 'gke') { $genArgs += '-GkePrivate' }
        $genArgs += @('-OutRoot', $frontStage)
        & pwsh @genArgs
        if ($LASTEXITCODE -ne 0) { throw 'the generation of the units failed' }
        Send-Tree "$frontStage\nginx" "$($script:RemoteBase)/nginx"
    } finally { Remove-Item $frontStage -Recurse -Force }
}
function Show-K8sPrivateState {
    param([string[]]$Clouds = @())
    foreach ($cloud in $Clouds) {
        $envFile = Get-K8sPrivateEnvFile -Cloud $cloud
        $value = ((Invoke-Vps02Capture "cat $envFile 2>/dev/null || true") -join ' ').Trim()
        Write-Host "    $($K8sPrivateClouds[$cloud].variable): $(if ($value) { $value } else { '(unset: the public scenario)' })"
    }
    $refusals = ((Invoke-Vps02Capture "grep -c 'return 444' $($script:RemoteBase)/nginx/k8s-front.conf || true") -join '').Trim()
    $attempts = ((Invoke-Vps02Capture "podman logs sim-k8s-front 2>&1 | grep -c ' 444 ' || true") -join '').Trim()
    Write-Host "    front refuses the private hostname(s): $refusals block(s)"
    Write-Host "    direct attempts counted by the front: $attempts"
}
function Invoke-K8sPrivate {
    # The switch of the scenario (SIM-AG-1, SIM-AG-1b). It touches the environment of the
    # emulator of the cloud and the conf of the front, and it restarts those two units ONLY:
    # the hml-* units and the kwok clusters are not touched. The rollback is the same command
    # with -Mode Off.
    param([Parameter(Mandatory)][ValidateSet('On', 'Off')][string]$Mode, [string[]]$Clouds = @('eks'))
    Write-Host "==> private scenario: $Mode (cloud(s) $($Clouds -join ', '))"
    # The same guard of the other actions, before any change: an emulator alone asks for 1,8 GiB.
    Assert-Memory
    foreach ($cloud in $Clouds) {
        $cluster = Get-K8sClusterName -Cloud $cloud
        Set-K8sPrivateState -Mode $Mode -Cloud $cloud -Cluster $cluster
    }
    # The conf of the front carries the refusal of EVERY cloud whose scenario is on, not only
    # the ones of this command: the scenario of a cloud is the state of its environment file.
    Send-K8sFrontConf -Clouds (Get-K8sPrivateCloudsOn)
    Invoke-Vps02 'systemctl --user daemon-reload'
    # The front has Requires= on the emulators: a plain restart of an emulator is propagated and
    # restarts the front too. ignore-requirements keeps the switch to the units named here.
    $units = @($Clouds | ForEach-Object { "$($K8sPrivateClouds[$_].unit).service" }) + @('sim-k8s-front.service')
    Invoke-Vps02 "systemctl --user --job-mode=ignore-requirements restart $($units -join ' ')"
    Show-K8sPrivateState -Clouds $Clouds
    if ($Mode -eq 'On') { Write-Host '==> rollback: -Action K8sPrivate -Mode Off' }
}
function Restore-K8sPrivateState {
    # -Action Env / -Action Units re-upload the committed conf and the committed unit: the
    # private scenario would be lost with them. The state of the scenario is the env file on the
    # VPS, so it is re-applied here (the same units, the same rollback).
    $on = Get-K8sPrivateCloudsOn
    if ($on.Count -eq 0) { return }
    Write-Host "==> the private scenario was on ($($on -join ', ')): restoring it after the upload"
    Invoke-K8sPrivate -Mode On -Clouds $on
}
function Invoke-AgentImages {
    # The image of the agent: pulled on vps-02 BY DIGEST (public registry, no credential) and verified
    # with cosign BEFORE it is used. A failed verification (or a missing cosign) stops here: an image
    # nobody verified is an image nobody may run.
    param([Parameter(Mandatory)][string]$Image)
    if ($Image -notmatch '^sha256:[0-9a-f]{64}$') { throw "the image of the agent is not a digest: $Image" }
    $ref = "$($script:Registry)/cloudpilot-cluster-agent@$Image"
    Assert-Memory
    $cosign = ((Invoke-Vps02Capture 'command -v cosign || true') -join '').Trim()
    if (-not $cosign) {
        throw 'cosign is not installed on vps-02: the image of the agent cannot be verified, so it is not pulled'
    }
    Write-Host "==> verify the signature of $ref"
    Invoke-Vps02 "cosign verify --certificate-identity-regexp '^https://github\.com/efcunha/cloudpilot-cluster-agent/\.github/workflows/release\.yml@refs/tags/v[0-9]+\.[0-9]+\.[0-9]+$' --certificate-oidc-issuer 'https://token.actions.githubusercontent.com' $ref"
    Write-Host "==> pull $ref"
    Invoke-Vps02 "podman pull -q $ref"
}

function Invoke-AgentRbac {
    # The RBAC of the agent in the three clusters: the ClusterRole rendered from the chart of the agent
    # and the binding of the group cloudpilot-agent. The apiserver is reached from inside the network of
    # the HML (the host is not on it), with the seed token of the cluster (system:masters, inside the HML).
    $code = @'
"""Apply the RBAC of the outbound agent in the three kwok clusters (SIM-AG-2).

Runs inside the network of the HML (the host is not on it). The identity is the seed token of the
cluster (system:masters, inside the HML only). The objects are the ClusterRole rendered from the
chart of the agent and the binding of the group cloudpilot-agent: the agent READS the cluster and
never writes in it.
"""
import os
import secrets
import ssl
import urllib.error
import urllib.request

CLUSTERS = ("eks", "aks", "gke")
PATHS = {"ClusterRole": "clusterroles", "ClusterRoleBinding": "clusterrolebindings"}
AGENT_USER = "cloudpilot-agent"
AGENT_GROUP = "cloudpilot-agent"
AGENT_DIR = "/k8s/agent"


def ensure_identity(cloud):
    """The static user of the agent: a token of its own, added once to the token file of the apiserver.

    The token is written once (0600) and never rotated: the agent would lose the access in the middle
    of a cycle. The apiserver reads the token file when it starts, so the deploy restarts it after this.
    The token itself is NEVER printed.
    """
    os.makedirs(AGENT_DIR, exist_ok=True)
    os.chmod(AGENT_DIR, 0o700)
    path = os.path.join(AGENT_DIR, cloud + ".token")
    if os.path.exists(path):
        token = open(path, encoding="utf-8").read().strip()
        state = "kept"
    else:
        token = secrets.token_hex(32)
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(token)
        os.chmod(path, 0o600)
        state = "created"
    csv_path = "/k8s/%s/tokens.csv" % cloud
    text = open(csv_path, encoding="utf-8").read() if os.path.exists(csv_path) else ""
    if ",%s," % AGENT_USER not in text:
        line = '%s,%s,%s,"%s"' % (token, AGENT_USER, AGENT_USER, AGENT_GROUP)
        with open(csv_path, "w", encoding="utf-8") as handle:
            handle.write(text.rstrip(chr(10)) + chr(10) + line + chr(10))
        os.chmod(csv_path, 0o600)
        state += "+line"
    return state


def meta_name(text: str) -> str:
    """The name of the object: the first name: of the metadata block."""
    inside = False
    for line in text.splitlines():
        if line.startswith("metadata:"):
            inside = True
            continue
        if inside:
            if line.startswith("  name:"):
                return line.split(":", 1)[1].strip()
            if line and not line.startswith(" "):
                break
    return ""


for cloud in CLUSTERS:
    print(cloud, "identity", ensure_identity(cloud))
    token = open(f"/k8s/{cloud}/token", encoding="utf-8").read().strip()
    context = ssl.create_default_context(cafile=f"/k8s/{cloud}/pki/ca.crt")
    base = f"https://k8s-{cloud}:6443/apis/rbac.authorization.k8s.io/v1"
    for file_name, kind in ((f"{cloud}.role.yaml", "ClusterRole"), (f"{cloud}.binding.yaml", "ClusterRoleBinding")):
        body = open(f"/k8s/agent/{file_name}", "rb").read()
        name = meta_name(body.decode("utf-8"))
        headers = {"Content-Type": "application/yaml", "Authorization": f"Bearer {token}"}
        request = urllib.request.Request(f"{base}/{PATHS[kind]}", data=body, method="POST", headers=headers)
        try:
            with urllib.request.urlopen(request, timeout=30, context=context) as response:
                print(cloud, kind, name, response.status)
        except urllib.error.HTTPError as error:
            if error.code != 409:
                print(cloud, kind, name, "FAILED", error.code)
                continue
            # It is already there: the object is replaced, so a chart that changed is applied.
            request = urllib.request.Request(f"{base}/{PATHS[kind]}/{name}", data=body, method="PUT", headers=headers)
            try:
                with urllib.request.urlopen(request, timeout=30, context=context) as response:
                    print(cloud, kind, name, "replaced", response.status)
            except urllib.error.HTTPError as replace_error:
                print(cloud, kind, name, "FAILED", replace_error.code)
'@
    $tmp = Join-Path ([IO.Path]::GetTempPath()) ("hml-agent-rbac-" + [guid]::NewGuid().ToString('N') + '.py')
    [IO.File]::WriteAllText($tmp, $code.Replace([string][char]13 + [string][char]10, [string][char]10))
    try {
        # The image is the one the HML RUNS (the backend): the script is stdlib python and the image of
        # the generator would have to be pushed for every commit of the repository.
        $backendImage = ((Invoke-Vps02Capture "podman ps --filter name=hml-backend --format '{{.Image}}' | head -1") -join '').Trim()
        if (-not $backendImage) { throw 'the hml-backend container is not running: the RBAC of the agent cannot be applied' }
        Invoke-Vps02 "podman run --rm -i --user 0 --network cloudpilot-hml --entrypoint /app/.venv/bin/python -v $($script:RemoteBase)/k8s:/k8s $backendImage -" -StdinFile $tmp
    } finally { Remove-Item $tmp -Force }
}

function Invoke-AgentUnits {
    # The units of the agent: rendered with the digest of the published release and with the cluster id
    # the CloudPilot REGISTERED (read from the file the credential seeding wrote on the host: the agent
    # never rebuilds it). The RBAC of the agent is applied in the three clusters before the units start.
    param([Parameter(Mandatory)][string]$Image)
    Assert-Memory
    $agentStage = Join-Path ([IO.Path]::GetTempPath()) ("hml-agent-" + [guid]::NewGuid().ToString('N'))
    New-Item -ItemType Directory -Force $agentStage | Out-Null
    try {
        & pwsh -NoProfile -File (Join-Path $script:Vps02Dir 'scripts\gen-k8s-units.ps1') -AgentImage $Image -OutRoot $agentStage
        if ($LASTEXITCODE -ne 0) { throw 'the generation of the agent units failed' }
        # The cluster id of each agent: the id the CloudPilot registered, read on the host.
        foreach ($c in 'eks', 'aks', 'gke') {
            $id = ((Invoke-Vps02Capture "cat $($script:RemoteBase)/agent/$c.cluster-id 2>/dev/null || true") -join '').Trim()
            if (-not $id) { throw "the registered cluster id of `$c is not on the host (run -Action AgentCreds)" }
            $unit = Join-Path $agentStage "quadlet\sim-agent-$c.container"
            # The id of the unit is the one the product registered: the committed unit carries it and the
            # placeholder is replaced too (the unit is rendered with the digest of the release).
            $text = [regex]::Replace([IO.File]::ReadAllText($unit), '--cluster-id\s+\S+', "--cluster-id $id")
            $text = $text.Replace('__AGENT_CLUSTER_ID__', $id)
            [IO.File]::WriteAllText($unit, $text.Replace([string][char]13 + [string][char]10, [string][char]10))
        }
        Send-Tree "$agentStage\quadlet" $script:QuadletDir
        # The conf of the front of the ingest (the only route of the vhost of the agent).
        # The conf of the front of the ingest (the only route of the vhost of the agent).
        $nginxStage = Join-Path ([IO.Path]::GetTempPath()) ("hml-agent-nginx-" + [guid]::NewGuid().ToString("N"))
        New-Item -ItemType Directory -Force $nginxStage | Out-Null
        try {
            Copy-Item "$agentStage\nginx\agent-ingest.conf" $nginxStage
            Send-Tree $nginxStage "$($script:RemoteBase)/nginx"
        } finally { Remove-Item $nginxStage -Recurse -Force }
    } finally { Remove-Item $agentStage -Recurse -Force }
    # The RBAC of the agent: the ClusterRole RENDERED from the chart of the agent and the binding of its
    # group. The chart is a repository of the agent (read-only here): the render is local and the YAML is
    # uploaded, because the object is applied from inside the network of the HML.
    $rbacStage = Join-Path ([IO.Path]::GetTempPath()) ('hml-agent-rbac-' + [guid]::NewGuid().ToString('N'))
    New-Item -ItemType Directory -Force $rbacStage | Out-Null
    try {
        & $PythonExe (Join-Path $script:Vps02Dir 'scripts\gen_k8s_pki.py') $rbacStage --agent-rbac-only --agent-chart $AgentChart
        if ($LASTEXITCODE -ne 0) { throw 'the render of the RBAC of the agent failed' }
        Send-Tree (Join-Path $rbacStage 'agent') "$($script:RemoteBase)/k8s/agent"
    } finally { Remove-Item $rbacStage -Recurse -Force }
    Invoke-AgentRbac
    # The apiserver reads the token file when it starts: the static user of the agent needs that restart.
    Invoke-Vps02 'systemctl --user restart k8s-eks-apiserver.service k8s-aks-apiserver.service k8s-gke-apiserver.service'
    Invoke-Vps02 'systemctl --user daemon-reload'
    Start-Step @('sim-agent-ingest', 'sim-agent-eks', 'sim-agent-aks', 'sim-agent-gke')
    Assert-Memory
}
switch ($Action) {
    'Plan' {
        New-Stage
        Get-ChildItem $stage -Recurse -File | ForEach-Object { $_.FullName.Substring($stage.Length + 1) }
        Write-Host "staged at $stage (SimTag=$SimTag CpTag=$CpTag); nothing was sent"
    }
    'Snapshot' {
        $ts = Get-Date -Format 'yyyyMMdd-HHmmss'
        Invoke-Vps02 "d=/home/deploy/backups/hml-pre-$ts; mkdir -p `$d && { systemctl --user list-units --type=service --no-legend; } > `$d/units.txt; podman ps -a > `$d/podman-ps.txt; podman network ls > `$d/networks.txt; df -h > `$d/df.txt; free -m > `$d/free.txt; ls -la /home/deploy/.config/containers/systemd > `$d/quadlet-dir.txt; echo snapshot in `$d"
    }
    'Env' {
        New-Stage
        Send-Tree "$stage\cloudpilot-hml" $script:RemoteBase
        Invoke-Vps02 "sh $($script:RemoteBase)/bin/init-env.sh && chmod 755 $($script:RemoteBase)/bin/*.sh $($script:RemoteBase)/postgres-init/*.sh"
        # The upload carries the committed (public) conf of the front: the private scenario, if
        # it was on, is restored after it.
        Restore-K8sPrivateState
    }
    'Certs' {
        foreach ($f in 'ca.crt', 'server.crt', 'server.key', 'server-clouds.crt', 'server-clouds.key') {
            if (-not (Test-Path (Join-Path $TlsDir $f))) { throw "missing $f in $TlsDir (run gen-tls.ps1)" }
        }
        $tlsStage = Join-Path ([IO.Path]::GetTempPath()) "hml-tls-$SimTag"
        if (Test-Path $tlsStage) { Remove-Item $tlsStage -Recurse -Force }
        New-Item -ItemType Directory $tlsStage | Out-Null
        try {
            foreach ($f in 'ca.crt', 'server.crt', 'server.key', 'server-clouds.crt', 'server-clouds.key') { Copy-Item (Join-Path $TlsDir $f) $tlsStage }
            if (Test-Path (Join-Path $tlsStage 'ca.key')) { throw 'ca.key must never be uploaded' }
            Send-Tree $tlsStage "$($script:RemoteBase)/tls"
        } finally { Remove-Item $tlsStage -Recurse -Force }
        Invoke-Vps02 "chmod 700 $($script:RemoteBase)/tls && chmod 600 $($script:RemoteBase)/tls/*.key && chmod 644 $($script:RemoteBase)/tls/*.crt"
        if (Test-Path (Join-Path $K8sDir 'eks\pki\ca.crt')) { Send-K8sSecrets }
        Invoke-Vps02 "podman run --rm --user 0 --entrypoint /app/.venv/bin/python -v $($script:RemoteBase)/tls:/tls:ro -v $($script:RemoteBase)/ca:/out -v $($script:RemoteBase)/bin:/opt/hml-bin:ro $($script:Registry)/cloudpilot-backend:$CpTag /opt/hml-bin/build_ca_bundle.py"
        # Public certificates only. hml-worker/hml-beat run as uid 100 (setpriv), so the mounted /certs must be
        # traversable: with 0700 the worker's requests/azure clients failed "Could not find a suitable TLS CA
        # certificate bundle" (measured on vps-02, 2026-12-04).
        Invoke-Vps02 "chmod 755 $($script:RemoteBase)/ca && chmod 644 $($script:RemoteBase)/ca/ca-bundle.pem"
    }
    'Units' {
        New-Stage
        Send-Tree "$stage\containers\systemd" $script:QuadletDir
        Send-Tree "$stage\systemd-user" '/home/deploy/.config/systemd/user'
        Invoke-Vps02 'systemctl --user daemon-reload'
        # The upload carries the committed unit of sim-aws (without the scenario environment
        # file line): the private scenario, if it was on, is restored after it.
        Restore-K8sPrivateState
        Write-Host 'units installed; nothing started (Units never enables or disables sim-generate.timer)'
    }
    'Up' {
        Assert-Memory
        Start-Step @('hml-network', 'hml-postgres', 'hml-redis', 'sim-azurite', 'sim-s3', 'sim-bq', 'sim-render', 'sim-k8s-bundle', 'sim-aws', 'sim-gcp-provision', 'sim-gcp', 'sim-k8s', 'sim-front', 'sim-azure')
        Backup-HmlDatabase
        Start-Step @('hml-infisical', 'hml-migrate', 'hml-backend')
        Write-Host '==> create the HML admin (idempotent; the script is read from the CloudPilot checkout, not copied into this repo)'
        $adminScript = Join-Path $CloudPilotRepo 'backend\scripts\create_admin_user.py'
        if (-not (Test-Path $adminScript)) { throw "missing $adminScript" }
        Invoke-Vps02 'podman exec -i hml-backend /app/.venv/bin/python - --from-env --if-not-exists' -StdinFile $adminScript
        Start-Step @('hml-worker', 'hml-beat', 'hml-frontend')
        Write-Host 'The daily timer is NOT enabled here: measure one generate-day run first (README, step 5).'
    }
    'Images' {
        foreach ($repo in 'simulador-azure-sim', 'simulador-aws-sim', 'simulador-gcp-sim', 'simulador-k8s-sim', 'simulador-generator') {
            Write-Host "==> load $repo`:$SimTag"; Send-Image "$($script:Registry)/$repo`:$SimTag"
        }
        if (-not $OnlySimulatorImages) {
            foreach ($ref in "cloudpilot-backend:$CpTag", "cloudpilot-frontend:$CpTag-hml") {
                Write-Host "==> load $ref"; Send-Image "$($script:Registry)/$ref"
            }
        }
    }
    'Infisical' {
        New-Stage
        Send-Tree "$stage\cloudpilot-hml\bin" "$($script:RemoteBase)/bin"
        Invoke-Vps02 "podman run --rm --network cloudpilot-hml --user 0 --entrypoint /app/.venv/bin/python -v $($script:RemoteBase)/env:/env -v $($script:RemoteBase)/bin:/opt/hml-bin:ro $($script:Registry)/cloudpilot-backend:$CpTag /opt/hml-bin/infisical_bootstrap.py"
        Write-Host '==> restart the app units so they read the INFISICAL_* values'
        Invoke-Vps02 'systemctl --user restart hml-backend.service hml-worker.service hml-beat.service'
    }
    'SyncProd' { Invoke-SyncProd }
    'K8s' { Invoke-K8s }
    'K8sPrivate' { Invoke-K8sPrivate -Mode $Mode -Clouds (Get-K8sPrivateClouds -Cloud $Cloud) }
    'K8sStatus' { Invoke-K8sStatus }
    'Backup' { Backup-HmlDatabase }
    'AgentImages' { Invoke-AgentImages -Image $AgentImage }
    'AgentUnits' { Invoke-AgentUnits -Image $AgentImage }
    'AgentCreds' {
        $seedArgs = @{}
        if ($RevokeStale) { $seedArgs['RevokeStale'] = $true }
        & (Join-Path $PSScriptRoot 'seed-hml-agent.ps1') @seedArgs
    }
    'AgentVerify' { & (Join-Path $PSScriptRoot 'verify-agent.ps1') }
    'Status' {
        Invoke-Vps02 "systemctl --user list-units 'hml-*' 'sim-*' --no-legend --no-pager; podman ps --format '{{.Names}} {{.Status}}' | grep -E '^(hml|sim)-' ; free -m; df -h /"
    }
}
