#!/bin/sh
# bq-watchdog.sh — keeps the BigQuery emulator answering.
#
# Why it exists (measured on vps-02, 2026-12-06/07): with 7 months of billing loaded the bqemulator
# grows past 8 GB and, after a while, stops answering — a trivial `SELECT 1` times out (> 60 s) while
# the container still reports "running". The product then reads 0 rows for the GCP surfaces, and the
# budget card falls to zero even though the data is in the table.
#
# Runs as the `deploy` user (the owner of the rootless podman store), so it calls podman directly — no
# sudo (deploy is not in sudoers, and the unit already runs as deploy).
#
# It probes through a throwaway container on the HML network (the emulator has no published port) and,
# after two consecutive failures, restarts ONLY the container: no unit cascade, so the app keeps
# running. It never touches the data volume, the ledgers or the app units.
set -u
: "${XDG_RUNTIME_DIR:=/run/user/1000}"
export XDG_RUNTIME_DIR
PROBE_TIMEOUT=${PROBE_TIMEOUT:-20}
FAILURES_BEFORE_RESTART=${FAILURES_BEFORE_RESTART:-2}
STATE_DIR=${STATE_DIR:-$HOME/.local/state}
STATE_FILE=${STATE_FILE:-$STATE_DIR/bq-watchdog.failures}
IMAGE=${IMAGE:-ghcr.io/efcunha/simulador-generator:387ede3d}
mkdir -p "$STATE_DIR" 2>/dev/null || true

probe() {
  podman run --rm --network cloudpilot-hml --entrypoint python "$IMAGE" -c "
import json, sys, urllib.request
body = json.dumps({'query': 'SELECT 1 AS x', 'useLegacySql': False}).encode()
req = urllib.request.Request('http://bigquery-emulator:9050/bigquery/v2/projects/synthetic/queries',
                             data=body, headers={'Content-Type': 'application/json'})
try:
    with urllib.request.urlopen(req, timeout=$PROBE_TIMEOUT) as r:
        sys.exit(0 if r.status == 200 else 1)
except Exception:
    sys.exit(1)
" >/dev/null 2>&1
}

failures=0
[ -f "$STATE_FILE" ] && failures=$(cat "$STATE_FILE" 2>/dev/null || echo 0)

if probe; then
  echo "[bq-watchdog] $(date -Iseconds) ok"
  [ "$failures" != "0" ] && echo 0 >"$STATE_FILE"
  exit 0
fi

failures=$((failures + 1))
echo "$failures" >"$STATE_FILE" 2>/dev/null || true
echo "[bq-watchdog] $(date -Iseconds) unresponsive (failure $failures/$FAILURES_BEFORE_RESTART)"

if [ "$failures" -lt "$FAILURES_BEFORE_RESTART" ]; then
  exit 0
fi

echo "[bq-watchdog] $(date -Iseconds) restarting sim-bq (container only, no cascade)"
podman restart sim-bq >/dev/null 2>&1
sleep 40
if probe; then
  echo "[bq-watchdog] $(date -Iseconds) recovered"
  echo 0 >"$STATE_FILE"
else
  echo "[bq-watchdog] $(date -Iseconds) STILL unresponsive after restart"
fi
