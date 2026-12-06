#!/bin/sh
# One-shot (sim-k8s-bundle, generator image): write the Kubernetes cluster bundle and the Karpenter instance types of
# each cloud into /app/tools/synthetic_clouds/out/k8s/<eks|aks|gke>/ (the sim-k8s-state volume). Deterministic: the
# estate comes from SEED/PROFILE of the HML simulator (seed 123, aws medium, azure/gcp small) and the instant is
# K8S_AS_OF, passed in by the unit; nothing here reads the clock.
#
# K8S_SIM_START / K8S_WINDOW_DAYS widen the billing window, which is what decides how many cost_days the bundle
# carries (the profile gives 41 for azure small). The unit does not set them, so the committed behaviour is the
# profile's own window; a backfill run passes both and the bundle carries one cost day per day of the window instead
# of making the Azure projection wrap the profile.
set -eu
OUT=/app/tools/synthetic_clouds/out/k8s
extra=""
[ -n "${K8S_SIM_START:-}" ] && extra="$extra --sim-start $K8S_SIM_START"
[ -n "${K8S_WINDOW_DAYS:-}" ] && extra="$extra --window-days $K8S_WINDOW_DAYS"
for pair in eks:aws aks:azure gke:gcp; do
  c="${pair%%:*}"; cloud="${pair##*:}"
  # shellcheck disable=SC2086 # $extra is an option list, empty unless the caller asked for a wider window
  python -m tools.synthetic_clouds.k8s_content --cloud "$cloud" --as-of "$K8S_AS_OF" --out "$OUT/$c/bundle" $extra
  mkdir -p "$OUT/$c/karpenter"
  python -m tools.synthetic_clouds.k8s_content.karpenter_types --bundle "$OUT/$c/bundle/bundle.json" --out "$OUT/$c/karpenter/instance_types.json"
done
echo "bundles written"
