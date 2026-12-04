"""``python -m tools.synthetic_clouds.k8s_seed --cloud <c> --bundle <bundle.json> --server <url> --token-file <path> --ca <path>``

Modes (default ``seed``):
  --prune          after seeding, delete objects the ``sim-seed`` manager applied that the bundle no longer has
  --tick <iso>     only (re)apply the usage annotations of ``usage_at(t)`` (field manager ``sim-tick``)
  --verify [<iso>] print the comparison with the bundle (counts, /version, VPA status, usage at <iso>)

The clock is read by the CALLER (``cluster.ps1``) and passed as ``--tick``; this module never reads it.
Prints one JSON document; exit 1 on ``--verify`` mismatch.
"""
from __future__ import annotations

import argparse
import json
from datetime import UTC, datetime
from pathlib import Path

from tools.synthetic_clouds.k8s_seed.client import KubeClient
from tools.synthetic_clouds.k8s_seed.seed import Seeder, load_bundle, tick
from tools.synthetic_clouds.k8s_seed.verify import verify


def _instant(text: str) -> datetime:
    return datetime.fromisoformat(text.replace("Z", "+00:00")).astimezone(UTC)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="python -m tools.synthetic_clouds.k8s_seed")
    p.add_argument("--cloud", required=True, choices=("aws", "azure", "gcp"))
    p.add_argument("--bundle", required=True, type=Path)
    p.add_argument("--server", required=True)
    p.add_argument("--token-file", required=True, type=Path)
    p.add_argument("--ca", type=Path, default=None)
    p.add_argument("--workers", type=int, default=16)
    p.add_argument("--prune", action="store_true")
    p.add_argument("--karpenter", action="store_true", help="also seed the Karpenter objects (FEAT-003)")
    p.add_argument("--no-lab", action="store_true", help="skip the kwok-lab NodePool (K8S_SEED_KARPENTER_LAB=0)")
    p.add_argument("--karpenter-pod-ip", metavar="IP", help="point the karpenter add-on pod at IP (metrics shim)")
    p.add_argument("--harness", action="store_true",
                   help="only apply what kwokctl registers locally (metrics API) and the CloudPilot RBAC (vps-02)")
    p.add_argument("--wait-statefulsets", type=float, metavar="SECONDS",
                   help="wait for the StatefulSet revisions kube-controller-manager computes (exit 1 if some stay pending)")
    mode = p.add_mutually_exclusive_group()
    mode.add_argument("--tick", metavar="ISO")
    mode.add_argument("--verify", nargs="?", const="", metavar="ISO")
    args = p.parse_args(argv)

    bundle = load_bundle(args.bundle)
    if bundle["cloud"] != args.cloud:
        p.error(f"bundle is for {bundle['cloud']!r}, not {args.cloud!r}")
    token = args.token_file.read_text(encoding="utf-8").strip()
    client = KubeClient(args.server, token, str(args.ca) if args.ca else None)

    if args.verify is not None:
        result = verify(client, bundle, _instant(args.verify) if args.verify else None, karpenter=args.karpenter)
        print(json.dumps(result, indent=1, sort_keys=True))
        return 0 if result["ok"] else 1
    if args.wait_statefulsets is not None:
        from tools.synthetic_clouds.k8s_seed.harness import wait_statefulset_revisions
        pending = wait_statefulset_revisions(client, args.wait_statefulsets)
        print(json.dumps({"mode": "wait-statefulsets", "pending": pending}))
        return 1 if pending else 0
    if args.harness:
        from tools.synthetic_clouds.k8s_seed.harness import apply_harness
        print(json.dumps({"mode": "harness", "applied": apply_harness(client)}))
        return 0
    if args.karpenter_pod_ip:
        from tools.synthetic_clouds.k8s_seed.karpenter import set_karpenter_pod_ip

        print(json.dumps({"mode": "karpenter-pod-ip", "pod": set_karpenter_pod_ip(client, bundle, args.karpenter_pod_ip)}))
        return 0
    if args.tick:
        report = tick(client, bundle, _instant(args.tick), workers=args.workers)
        print(json.dumps({"mode": "tick", "at": args.tick, **report.as_dict()}, sort_keys=True))
        return 0
    report = Seeder(client, bundle, workers=args.workers, karpenter=args.karpenter, lab=not args.no_lab).run(prune=args.prune)
    print(json.dumps({"mode": "seed", **report.as_dict()}, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
