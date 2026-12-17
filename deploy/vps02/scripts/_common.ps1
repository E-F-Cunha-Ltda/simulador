# Shared helpers for the vps-02 scripts. Dot-source it: . "$PSScriptRoot\_common.ps1"
# Nothing here prints a secret; remote writes happen only in deploy.ps1 / rollback.ps1 /
# seed-hml-accounts.ps1, which are Phase C actions (second explicit approval).

$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest

$script:RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot '..\..\..')).Path
$script:Vps02Dir = Join-Path $script:RepoRoot 'deploy\vps02'
$script:Registry = 'ghcr.io/efcunha'
$script:SshKey = Join-Path $env:USERPROFILE '.ssh\id_ed25519_contabo'
# Host key recorded in AGENTS.md (ED25519). ssh refuses the connection if known_hosts differs.
$script:Vps02Host = '85.208.156.93'
$script:Vps02HostKey = 'SHA256:fudm3517dGgCIbEtXWJakNcz1Cdxn9uqcW8bhyKhfHk'
$script:RemoteBase = '/home/deploy/.config/cloudpilot-hml'
$script:QuadletDir = '/home/deploy/.config/containers/systemd'
# Rootless user manager of `deploy` (uid 1000); there is no stackctl on vps-02.
$script:UserEnv = 'XDG_RUNTIME_DIR=/run/user/1000'

function Invoke-Checked {
    param([string]$Description, [scriptblock]$Block)
    Write-Host "==> $Description"
    & $Block
    if ($LASTEXITCODE -ne 0) { throw "$Description failed (exit $LASTEXITCODE)" }
}

function Assert-CleanTree {
    $dirty = git -C $script:RepoRoot status --porcelain
    if ($dirty) { throw "working tree is dirty; commit first so the image tag names a real commit`n$dirty" }
}

function Assert-SimulatorUnitsOnly {
    # The hml-* units are the CloudPilot's: they live in the CloudPilot repo
    # (infra/contabo/stack-vps02/quadlet/). A copy here would overwrite the owner with a
    # stale one on every -Action Units, which is what SIM-K8S-F3 closed.
    # The network (hml.network) is the one the simulator's own units join and stays.
    param([string[]]$Names)
    $hml = @($Names | Where-Object { $_ -like 'hml-*' -and $_ -ne 'hml.network' })
    if ($hml) {
        throw ("the hml-* units belong to the CloudPilot repo (infra/contabo/stack-vps02/quadlet/); " +
            "remove the copies from deploy/vps02/quadlet: " + ($hml -join ', '))
    }
}

function Get-SimTag {
    (git -C $script:RepoRoot rev-parse --short=8 HEAD).Trim()
}

function Assert-HostKey {
    # Fail closed: the key in known_hosts must be the one recorded in AGENTS.md.
    $line = ssh-keygen -F $script:Vps02Host 2>$null
    if (-not $line) { throw "$($script:Vps02Host) is not in known_hosts; verify the fingerprint $($script:Vps02HostKey) on the Contabo console, then connect once" }
    $tmp = New-TemporaryFile
    try {
        Set-Content -Path $tmp -Value $line -Encoding ascii
        $fp = (ssh-keygen -lf $tmp -E sha256) -join ' '
    } finally { Remove-Item $tmp -Force }
    if ($fp -notmatch [regex]::Escape($script:Vps02HostKey)) {
        throw "known_hosts fingerprint for $($script:Vps02Host) differs from $($script:Vps02HostKey)"
    }
}

function Invoke-Vps02 {
    # Runs a command as the `deploy` user (rootless podman/systemd --user) on vps-02.
    param([Parameter(Mandatory)][string]$Command, [string]$StdinFile)
    # cd /tmp: admin's home is not readable by deploy; -n: never prompt for a sudo password.
    $remote = "cd /tmp; sudo -n -u deploy env $($script:UserEnv) sh -c '$($Command -replace "'", "'\''")'"
    $sshArgs = @('-i', $script:SshKey, '-o', 'StrictHostKeyChecking=yes', '-o', 'IdentitiesOnly=yes', '-o', 'ServerAliveInterval=30', '-o', 'ServerAliveCountMax=4', "admin@$($script:Vps02Host)", $remote)
    if ($StdinFile) { Get-Content -Raw -Path $StdinFile | & ssh @sshArgs } else { & ssh -n @sshArgs }
    if ($LASTEXITCODE -ne 0) { throw "remote command failed (exit $LASTEXITCODE): $Command" }
}

function Send-Image {
    # Copies a locally built image to the deploy user's podman store (no registry credential on vps-02).
    # cmd /c keeps the docker save stream binary-clean end to end.
    param([Parameter(Mandatory)][string]$Ref)
    $remote = "cd /tmp; sudo -n -u deploy env $($script:UserEnv) podman load"
    # Skips an image already in the store; -C compresses the (uncompressed) save stream on the wire.
    $have = & ssh -n -i $script:SshKey -o StrictHostKeyChecking=yes -o IdentitiesOnly=yes "admin@$($script:Vps02Host)" "cd /tmp; sudo -n -u deploy env $($script:UserEnv) podman image exists $Ref && echo present"
    if ($have -eq 'present') { Write-Host "    already loaded: $Ref"; return }
    cmd /c "docker save $Ref | ssh -C -i `"$($script:SshKey)`" -o StrictHostKeyChecking=yes -o IdentitiesOnly=yes admin@$($script:Vps02Host) `"$remote`""
    if ($LASTEXITCODE -ne 0) { throw "image transfer failed: $Ref" }
}
function Send-Tree {
    # Streams a local directory into $RemoteDest (as deploy) through tar over ssh.
    param([Parameter(Mandatory)][string]$LocalDir, [Parameter(Mandatory)][string]$RemoteDest)
    $remote = "cd /tmp; sudo -n -u deploy sh -c 'mkdir -p $RemoteDest && tar -C $RemoteDest -xf -'"
    tar -C $LocalDir -cf - . | ssh -i $script:SshKey -o StrictHostKeyChecking=yes -o IdentitiesOnly=yes "admin@$($script:Vps02Host)" $remote
    if ($LASTEXITCODE -ne 0) { throw "upload to $RemoteDest failed" }
}
