#!/bin/sh
# Hourly (sim-k8s-tick.timer): re-apply the usage annotations of usage_at(now) to the three clusters, so metrics.k8s.io
# follows the day. The clock is read HERE and passed as --tick; the generator never reads it. A cluster that is down
# is skipped (reported), not fatal for the others.
set -u
now="$(date -u +%Y-%m-%dT%H:%M:%SZ)"
rc=0
for pair in eks:aws aks:azure gke:gcp; do
  c="${pair%%:*}"; cloud="${pair##*:}"
  python -m tools.synthetic_clouds.k8s_seed --cloud "$cloud" --bundle "/k8s/$c/bundle/bundle.json" \
    --server "https://k8s-$c:6443" --token-file "/k8s-secrets/$c/token" --ca "/k8s-secrets/$c/pki/ca.crt" --tick "$now" || { echo "tick failed: $c" >&2; rc=1; }
done
exit $rc
