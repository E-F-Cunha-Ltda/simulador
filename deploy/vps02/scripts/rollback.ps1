<#
.SYNOPSIS
  Roll back the HML stack on vps-02. PHASE C. Touches only `hml-*` / `sim-*` units.
.DESCRIPTION
  Stop     stop every hml-*/sim-* service and the generation timer (data kept).
  Remove   Stop + delete the unit files and daemon-reload (volumes and env kept).
  Purge    Remove + delete the named volumes and ~/.config/cloudpilot-hml. Needs -Confirm:$true
           typed by the operator; the volumes hold only regenerable synthetic data.
  Plane, AFFiNE and observability units are never named here. After any action, check that the
  non-HML container count is unchanged (24 at 2026-12-03) and that vps-01 `stackctl healthcheck`
  still says HEALTHY.
#>
[CmdletBinding(SupportsShouldProcess, ConfirmImpact = 'High')]
param([Parameter(Mandatory)][ValidateSet('Stop', 'Remove', 'Purge')][string]$Action)
. "$PSScriptRoot\_common.ps1"
Assert-HostKey

$stop = "systemctl --user stop sim-generate.timer; for u in `$(systemctl --user list-units 'hml-*' 'sim-*' --all --no-legend --plain | awk '{print `$1}' | grep -E '\.service$'); do systemctl --user stop `$u; done"
Invoke-Vps02 $stop
if ($Action -eq 'Stop') { Invoke-Vps02 "podman ps --format '{{.Names}}' | grep -cvE '^(hml|sim)-' "; return }

Invoke-Vps02 "cd $($script:QuadletDir) && rm -f hml*.container hml*.volume hml.network sim-*.container sim-*.volume sim-generate.timer && rm -f /home/deploy/.config/systemd/user/sim-generate.timer && systemctl --user daemon-reload"
if ($Action -eq 'Remove') { return }

if ($PSCmdlet.ShouldProcess('vps-02 hml-*/sim-* volumes and ~/.config/cloudpilot-hml', 'DELETE data')) {
    Invoke-Vps02 "podman volume rm -f hml-pg-data hml-redis-data hml-infisical-data sim-azurite-data sim-s3-data sim-bq-data sim-render sim-out; podman network rm -f cloudpilot-hml; rm -rf $($script:RemoteBase)"
}
