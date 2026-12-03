<#
.SYNOPSIS
  Build the simulator images on Windows (docker), prove none carries a private key, and push.
.DESCRIPTION
  Build always runs. Push needs -Push AND an authenticated `docker login ghcr.io`; without
  -Push nothing leaves this machine (Phase B). Order, per image:
    1. check_context_keys.py on the Containerfile + context (fails on any key / PEM armour);
    2. docker build;
    3. scan the BUILT image for key files and PEM armour in the baked trees;
    4. only then (with -Push) docker push.
  Tag = short git sha of this repo; refuses a dirty tree like deploy-vps.ps1.
.PARAMETER Push
  Push to ghcr.io/efcunha/simulador-* (Phase C, after the second approval).
.PARAMETER Only
  Subset of: azure, aws, gcp, k8s, generator.
#>
[CmdletBinding()]
param([switch]$Push, [string[]]$Only = @('azure', 'aws', 'gcp', 'k8s', 'generator'), [switch]$AllowDirty)
. "$PSScriptRoot\_common.ps1"

if (-not $AllowDirty) { Assert-CleanTree }
$tag = Get-SimTag
$python = Join-Path $script:RepoRoot '.venv\Scripts\python.exe'
$checker = Join-Path $script:Vps02Dir 'bin\check_context_keys.py'

# name -> (Containerfile, context)
$images = [ordered]@{
    azure     = @{ File = 'emulators/azure-sim/Containerfile'; Context = '.' ; Repo = 'simulador-azure-sim' }
    aws       = @{ File = 'emulators/aws-sim/Containerfile'; Context = '.'; Repo = 'simulador-aws-sim' }
    gcp       = @{ File = 'emulators/gcp-sim/Dockerfile'; Context = '.'; Repo = 'simulador-gcp-sim' }
    k8s       = @{ File = 'emulators/k8s-sim/Containerfile'; Context = 'emulators/k8s-sim'; Repo = 'simulador-k8s-sim' }
    generator = @{ File = 'deploy/vps02/Containerfile.generator'; Context = '.'; Repo = 'simulador-generator' }
}

# Shell run inside the built image: any key-like file or PEM armour in the baked trees fails.
$imageScan = 'find /app /opt/venv/share /home /root /srv -type f \( -name "*.key" -o -name "*.pem" -o -name "id_rsa*" -o -name "id_ed25519*" -o -name "*.p12" -o -name "*.pfx" \) 2>/dev/null | head -n 5; grep -rIl -e "-----BEGIN [A-Z ]*PRIVATE KEY-----" /app /home /root /srv 2>/dev/null | head -n 5'

Push-Location $script:RepoRoot
try {
    foreach ($name in $Only) {
        $spec = $images[$name]
        if (-not $spec) { throw "unknown image '$name'" }
        $ref = "$($script:Registry)/$($spec.Repo):$tag"

        Invoke-Checked "[$name] context key check" {
            & $python $checker --containerfile (Join-Path $script:RepoRoot $spec.File) --context (Join-Path $script:RepoRoot $spec.Context)
        }
        Invoke-Checked "[$name] docker build $ref" {
            docker build -f $spec.File -t $ref $spec.Context
        }
        Write-Host "==> [$name] scan built image for private keys"
        $found = docker run --rm --entrypoint sh $ref -c $imageScan
        if ($LASTEXITCODE -ne 0) { throw "[$name] image scan could not run" }
        if ($found) { throw "[$name] PRIVATE KEY MATERIAL IN IMAGE ${ref}:`n$found" }
        Write-Host "    clean: $ref"
        if ($Push) { Invoke-Checked "[$name] docker push $ref" { docker push $ref } }
    }
} finally { Pop-Location }
Write-Host "tag: $tag$(if (-not $Push) { '  (built locally, NOT pushed)' })"
