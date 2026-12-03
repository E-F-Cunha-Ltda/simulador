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
    Status    read-only: units, podman ps, free, df.
  Image tags are not recorded in the units: to roll back an image, re-run -Action Units with the previous -SimTag and -CpTag (read them from the earlier run output or from `podman ps` before deploying).
.PARAMETER GhcrReadToken
  Not accepted as a parameter on purpose: log in on vps-02 with `podman login ghcr.io` using a
  read:packages token typed on the host (stored in ~/.config/containers/auth.json, mode 600).
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory)][ValidateSet('Plan', 'Snapshot', 'Images', 'Env', 'Certs', 'Units', 'Backup', 'Up', 'Infisical', 'Status')][string]$Action,
    [string]$SimTag = '',
    [string]$CpTag = 'a3ea27b0',
    [string]$TlsDir = (Join-Path $env:LOCALAPPDATA 'simulador-vps02\tls'),
    [string]$CloudPilotRepo = 'D:\Projetos\cloudpilot-deploy',
    [int]$MinAvailableMiB = 6144
)
. "$PSScriptRoot\_common.ps1"
# Get-SimTag lives in _common.ps1, which is not loaded yet when the param defaults are evaluated.
if (-not $SimTag) { $SimTag = Get-SimTag }

$stage = Join-Path ([IO.Path]::GetTempPath()) "hml-stage-$SimTag"

function New-Stage {
    if (Test-Path $stage) { Remove-Item $stage -Recurse -Force }
    New-Item -ItemType Directory -Force "$stage\containers\systemd", "$stage\systemd-user", "$stage\cloudpilot-hml\bin", "$stage\cloudpilot-hml\nginx", "$stage\cloudpilot-hml\postgres-init" | Out-Null
    Get-ChildItem (Join-Path $script:Vps02Dir 'quadlet') -File | ForEach-Object {
        $text = [IO.File]::ReadAllText($_.FullName).Replace('__SIM_TAG__', $SimTag).Replace('__CP_TAG__', $CpTag)
        if ($text -match '__[A-Z_]+__') { throw "unresolved placeholder in $($_.Name): $($Matches[0])" }
        [IO.File]::WriteAllText((Join-Path "$stage\containers\systemd" $_.Name), $text.Replace("`r`n", "`n"))
    }
    Copy-Item (Join-Path $script:Vps02Dir 'systemd\*') "$stage\systemd-user"
    Copy-Item (Join-Path $script:Vps02Dir 'bin\*') "$stage\cloudpilot-hml\bin" -Exclude '*.pyc'
    Copy-Item (Join-Path $script:Vps02Dir 'postgres-init\*') "$stage\cloudpilot-hml\postgres-init"
    Copy-Item (Join-Path $script:RepoRoot 'deploy\synthetic-clouds\tls-front\nginx.conf') "$stage\cloudpilot-hml\nginx\nginx.conf"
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

if ($Action -ne 'Plan') { Assert-HostKey }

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
        Invoke-Vps02 "podman run --rm --user 0 --entrypoint /app/.venv/bin/python -v $($script:RemoteBase)/tls:/tls:ro -v $($script:RemoteBase)/ca:/out -v $($script:RemoteBase)/bin:/opt/hml-bin:ro $($script:Registry)/cloudpilot-backend:$CpTag /opt/hml-bin/build_ca_bundle.py"
    }
    'Units' {
        New-Stage
        Send-Tree "$stage\containers\systemd" $script:QuadletDir
        Send-Tree "$stage\systemd-user" '/home/deploy/.config/systemd/user'
        Invoke-Vps02 'systemctl --user daemon-reload'
        Write-Host 'units installed; nothing started (Units never enables or disables sim-generate.timer)'
    }
    'Up' {
        Assert-Memory
        Start-Step @('hml-network', 'hml-postgres', 'hml-redis', 'sim-azurite', 'sim-s3', 'sim-bq', 'sim-render', 'sim-aws', 'sim-gcp-provision', 'sim-gcp', 'sim-k8s', 'sim-front', 'sim-azure')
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
        foreach ($ref in "cloudpilot-backend:$CpTag", "cloudpilot-frontend:$CpTag-hml") {
            Write-Host "==> load $ref"; Send-Image "$($script:Registry)/$ref"
        }
    }
    'Infisical' {
        New-Stage
        Send-Tree "$stage\cloudpilot-hml\bin" "$($script:RemoteBase)/bin"
        Invoke-Vps02 "podman run --rm --network cloudpilot-hml --user 0 --entrypoint /app/.venv/bin/python -v $($script:RemoteBase)/env:/env -v $($script:RemoteBase)/bin:/opt/hml-bin:ro $($script:Registry)/cloudpilot-backend:$CpTag /opt/hml-bin/infisical_bootstrap.py"
        Write-Host '==> restart the app units so they read the INFISICAL_* values'
        Invoke-Vps02 'systemctl --user restart hml-backend.service hml-worker.service hml-beat.service'
    }
    'Backup' { Backup-HmlDatabase }
    'Status' {
        Invoke-Vps02 "systemctl --user list-units 'hml-*' 'sim-*' --no-legend --no-pager; podman ps --format '{{.Names}} {{.Status}}' | grep -E '^(hml|sim)-' ; free -m; df -h /"
    }
}
