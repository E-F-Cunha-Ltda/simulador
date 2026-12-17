# History backfill on vps-02: generates and delivers past days with the same steps as sim-generate
# (bin/generate-day.sh), through bin/backfill-days.sh in a transient unit. Delivery never deletes
# anything from the emulator stores; retention only prunes generated day directories in the scratch root.
#   pwsh -File deploy\vps02\scripts\backfill.ps1 -Action Start  -From 2026-08-01 -To 2026-12-02
#   pwsh -File deploy\vps02\scripts\backfill.ps1 -Action Start  -From 2026-11-01 -To 2026-12-02 -Unit sim-backfill-b -SubDir bf-b
#   pwsh -File deploy\vps02\scripts\backfill.ps1 -Action Start  -From 2026-10-31 -To 2026-10-31 -Unit sim-backfill-fix -SubDir bf-fix -Targets aws -Redeliver
#   pwsh -File deploy\vps02\scripts\backfill.ps1 -Action Status [-Unit sim-backfill-b]   # unit state + log tail
# A second run in parallel must cover other months (a month's CUR/BigQuery rows are written in day order) and
# needs its own -SubDir, which gives it its own scheduler state and retention scratch root.
param(
    [ValidateSet('Start', 'Status')][string]$Action = 'Status',
    [string]$From,
    [string]$To,
    [string]$Tag = 'df5e39fb',  # generator image tag deployed on vps-02 (see deploy/vps02/README.md)
    [string]$SubDir = '',
    [string]$Unit = 'sim-backfill',
    [string]$Targets = 'aws,gcp,azure',
    # FEAT-006: the AWS surfaces are published into aws-sim's S3 store — the one CloudPilot's
    # AWS account reads (sim-generate.service uses the same endpoint). s3mock is NOT read by the
    # product; delivering there would produce days that the ingestion never sees.
    [string]$AwsEndpoint = 'http://aws-sim:8086',
    [switch]$Redeliver,
    # Regenerates every day with the current code, even when its directory already exists: an artifact
    # rendered by an older build wins over the code otherwise (SIM-K8S-F2: ten days of the HML window).
    [switch]$Regenerate
)
. "$PSScriptRoot\_common.ps1"
$log = if ($Unit -eq 'sim-backfill') { '/home/deploy/backfill.log' } else { "/home/deploy/$Unit.log" }
switch ($Action) {
    'Start' {
        if ($From -notmatch '^\d{4}-\d{2}-\d{2}$' -or $To -notmatch '^\d{4}-\d{2}-\d{2}$') { throw 'give -From and -To as YYYY-MM-DD' }
        Assert-HostKey
        Send-Tree -LocalDir (Join-Path $script:Vps02Dir 'bin') -RemoteDest "$script:RemoteBase/bin"
        $run = "podman run --rm --name $Unit --network cloudpilot-hml --memory=4g --oom-score-adj=500 --cap-drop=ALL --security-opt no-new-privileges " +
            "-v sim-out:/app/tools/synthetic_clouds/out/daily:U -v $script:RemoteBase/bin:/opt/hml-bin:ro --env-file $script:RemoteBase/env/sim.env " +
            "-e SUBDIR=$SubDir -e DELIVERY_TARGETS=$Targets -e REDELIVER=$(if ($Redeliver) { 1 } else { 0 }) -e REGENERATE=$(if ($Regenerate) { 1 } else { 0 }) -e DELIVERY_AWS_ENDPOINT=$AwsEndpoint -e DELIVERY_AWS_BUCKET=synthetic-focus12-daily-full -e DELIVERY_GCP_ENDPOINT=http://bigquery-emulator:9050 " +
            "-e DELIVERY_GCP_PROJECT=synthetic -e DELIVERY_AZURE_ENDPOINT=http://azure-sim:8080 -e DELIVERY_AZURITE_ENDPOINT=http://azurite:10000 " +
            "-e AZURE_SIM_URL=http://azure-sim:8080 -e TZ=America/Sao_Paulo --entrypoint sh $script:Registry/simulador-generator:$Tag /opt/hml-bin/backfill-days.sh $From $To"
        Invoke-Vps02 "systemd-run --user --unit=$Unit --collect -p StandardOutput=append:$log -p StandardError=append:$log $run"
    }
    'Status' {
        Invoke-Vps02 "systemctl --user is-active $Unit; tail -n 15 $log"
    }
}