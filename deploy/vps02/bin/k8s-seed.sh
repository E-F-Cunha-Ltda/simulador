#!/bin/sh
# One-shot (sim-k8s-seed, generator image): seed the three kwok clusters from the bundles in /k8s.
#   stage 1           wait for each apiserver, apply the harness objects (metrics API, CloudPilot RBAC), seed the
#                     cluster content and the Karpenter objects. kube-controller-manager must NOT be running yet:
#                     controllers have to see a complete world (FEAT-002 finding a).
#   stage 2           after kube-controller-manager started: wait for the StatefulSet revisions, seed again (settles
#                     the StatefulSet), point the EKS/GKE karpenter add-on pod at the pod address (the shim listens
#                     there) and tick the usage at the current instant.
# HML never seeds the kwok-lab pool (--no-lab): the lab NodePool/KWOKNodeClass and the kwok:// nodes are local
# harness only (the governed-write contract tests). --prune removes the objects a previous seed left behind.
# The clock is read here (date -u) and passed to the seeder; the generator never reads it.
# AKS has no karpenter Service/Pod (managed NAP): its pod-ip step does not exist.
set -eu
# deploy.ps1 writes the stage into the read-only mounted secrets directory before starting the unit.
STAGE="${K8S_SEED_STAGE:-$(cat /k8s-secrets/seed-stage)}"
seed() { # cluster cloud extra...
  c="$1"; cloud="$2"; shift 2
  python -m tools.synthetic_clouds.k8s_seed --cloud "$cloud" --bundle "/k8s/$c/bundle/bundle.json" \
    --server "https://k8s-$c:6443" --token-file "/k8s-secrets/$c/token" --ca "/k8s-secrets/$c/pki/ca.crt" "$@"
}
wait_ready() { # cluster
  python - "$1" <<'PY'
import ssl, sys, time, urllib.request
c = sys.argv[1]
ctx = ssl.create_default_context(cafile=f"/k8s-secrets/{c}/pki/ca.crt")
token = open(f"/k8s-secrets/{c}/token", encoding="utf-8").read().strip()
req = urllib.request.Request(f"https://k8s-{c}:6443/readyz", headers={"Authorization": f"Bearer {token}"})
deadline = time.monotonic() + 240
while True:
    try:
        if urllib.request.urlopen(req, timeout=5, context=ctx).status == 200:
            break
    except Exception as exc:  # noqa: BLE001 - any failure means "not ready yet"
        if time.monotonic() > deadline:
            sys.exit(f"{c}: apiserver not ready: {exc}")
    time.sleep(3)
PY
}
for pair in eks:aws aks:azure gke:gcp; do
  c="${pair%%:*}"; cloud="${pair##*:}"
  echo "== $c stage $STAGE"
  wait_ready "$c"
  if [ "$STAGE" = "1" ]; then
    seed "$c" "$cloud" --harness
    seed "$c" "$cloud" --karpenter --no-lab --prune
  else
    seed "$c" "$cloud" --wait-statefulsets 150
    seed "$c" "$cloud" --karpenter --no-lab --prune
    case "$c" in
      eks) seed "$c" "$cloud" --karpenter-pod-ip "${K8S_POD_IP_EKS:?}" ;;
      gke) seed "$c" "$cloud" --karpenter-pod-ip "${K8S_POD_IP_GKE:?}" ;;
    esac
    seed "$c" "$cloud" --tick "$(date -u +%Y-%m-%dT%H:%M:%SZ)"
  fi
done
echo "seed stage $STAGE done"
