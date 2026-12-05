"""``python -m tools.synthetic_clouds.k8s_content --cloud aws|azure|gcp --as-of <iso> --out <dir>``"""
from __future__ import annotations

import argparse
from pathlib import Path

from tools.synthetic_clouds.k8s_content.bundle import HML_SEED, write_bundle


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m tools.synthetic_clouds.k8s_content")
    parser.add_argument("--cloud", required=True, choices=("aws", "azure", "gcp"))
    parser.add_argument("--as-of", required=True, help="ISO-8601 UTC instant, e.g. 2026-02-10T12:00:00Z")
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--seed", type=int, default=HML_SEED)
    parser.add_argument("--profile", default=None, choices=("small", "medium", "large"))
    args = parser.parse_args(argv)
    target = write_bundle(args.cloud, args.as_of, args.out, seed=args.seed, profile=args.profile)
    print(f"wrote {target}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
