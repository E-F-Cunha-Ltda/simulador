#!/bin/sh
# One-shot (sim-k8s-bundle, generator image): write the Kubernetes cluster bundle and the Karpenter instance types of
# each cloud into /app/tools/synthetic_clouds/out/k8s/<eks|aks|gke>/ (the sim-k8s-state volume). Deterministic: the
# estate comes from SEED/PROFILE of the HML simulator (seed 123, aws medium, azure/gcp small) and the instant is
# K8S_AS_OF, passed in by the unit; nothing here reads the clock.
set -eu
OUT=/app/tools/synthetic_clouds/out/k8s
for pair in eks:aws aks:azure gke:gcp; do
  c="${pair%%:*}"; cloud="${pair##*:}"
  python -m tools.synthetic_clouds.k8s_content --cloud "$cloud" --as-of "$K8S_AS_OF" --out "$OUT/$c/bundle"
  mkdir -p "$OUT/$c/karpenter"
  python -m tools.synthetic_clouds.k8s_content.karpenter_types --bundle "$OUT/$c/bundle/bundle.json" --out "$OUT/$c/karpenter/instance_types.json"
done
echo "bundles written"
