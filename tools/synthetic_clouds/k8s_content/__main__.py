"""``python -m tools.synthetic_clouds.k8s_content --cloud aws|azure|gcp --as-of <iso> --out <dir>``

``--sim-start`` and ``--window-days`` widen the estate's billing window, which is what decides how many
``cost_days`` the bundle carries. The HML profiles are 45 (``small``) and 120 (``medium``) days, so a
cluster whose cost the product needs to backfill for seven months carries 45 — and the Azure projection
then has to wrap that profile. Passing ``--window-days 213`` makes the bundle carry 213 real billed days
instead, without changing the resource set the profile implies.
"""
from __future__ import annotations

import argparse
from datetime import date
from pathlib import Path

from tools.synthetic_clouds.k8s_content.bundle import HML_SEED, write_bundle


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m tools.synthetic_clouds.k8s_content")
    parser.add_argument("--cloud", required=True, choices=("aws", "azure", "gcp"))
    parser.add_argument("--as-of", required=True, help="ISO-8601 UTC instant, e.g. 2026-02-10T12:00:00Z")
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--seed", type=int, default=HML_SEED)
    parser.add_argument("--profile", default=None, choices=("small", "medium", "large"))
    parser.add_argument("--sim-start", default=None, help="first day of the billing window, YYYY-MM-DD")
    parser.add_argument(
        "--cluster",
        default=None,
        help="pin the bundle to this cluster (name or resource uuid) instead of the largest-cost rule",
    )
    parser.add_argument(
        "--window-days",
        type=int,
        default=None,
        help="length of the billing window in days (default: the profile's own window)",
    )
    args = parser.parse_args(argv)
    sim_start = date.fromisoformat(args.sim_start) if args.sim_start else None
    target = write_bundle(
        args.cloud,
        args.as_of,
        args.out,
        seed=args.seed,
        profile=args.profile,
        sim_start=sim_start,
        window_days=args.window_days,
        cluster_pin=args.cluster,
    )
    print(f"wrote {target}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
