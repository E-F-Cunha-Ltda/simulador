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
  # K8S_CLUSTER_<CLOUD> pins the cluster. It matters because the winner of "largest billed cost in the window"
  # changes when the window changes: the 213-day run picked aks_cluster-0016 and CloudPilot kept asking about
  # aks_cluster-0043_FINAL_v2, which answered zero rows (vps-02, 2026-12-06).

  case "$c" in
    eks) pinned="${K8S_CLUSTER_EKS:-}" ;;
    aks) pinned="${K8S_CLUSTER_AKS:-}" ;;
    gke) pinned="${K8S_CLUSTER_GKE:-}" ;;
    *) pinned="" ;;
  esac
  # The pin goes as its own argument: a GKE cluster name carries a space ("gke_cluster-0077 (do not delete)"),
  # and building "--cluster $pinned" unquoted split it into three arguments (measured on vps-02, 2026-12-06).
  # shellcheck disable=SC2086 # $extra is an option list, empty unless the caller asked for a wider window
  if [ -n "$pinned" ]; then
    python -m tools.synthetic_clouds.k8s_content --cloud "$cloud" --as-of "$K8S_AS_OF" --out "$OUT/$c/bundle" $extra --cluster "$pinned"
  else
    python -m tools.synthetic_clouds.k8s_content --cloud "$cloud" --as-of "$K8S_AS_OF" --out "$OUT/$c/bundle" $extra
  fi
  mkdir -p "$OUT/$c/karpenter"
  python -m tools.synthetic_clouds.k8s_content.karpenter_types --bundle "$OUT/$c/bundle/bundle.json" --out "$OUT/$c/karpenter/instance_types.json"
done
echo "bundles written"
