"""Export the per-cloud cluster-content bundles into the k8s-sim fixtures.

A development tool. It reads the ``bundle.json`` files that
``python -m tools.synthetic_clouds.k8s_content --cloud <c> --as-of <iso> --out <dir>`` writes and
copies ONLY what the k8s-sim serves into ``k8s_sim/fixtures/cluster_content.<cloud>.json``:
the cluster identity, the namespaces, the workloads and pods (requests/limits), the node names and
the expected-value tables. ``k8s-sim`` never imports the generator (``pyproject.toml`` header): the
content reaches it as versioned data, exactly like ``clusters.json``.

Usage (from ``emulators/k8s-sim``)::

    python scripts/export_cluster_content.py --aws <dir>/bundle.json --azure <dir>/bundle.json \
        --gcp <dir>/bundle.json

The output is sorted and stable: the same bundle gives the same bytes. The usage VALUES are not
copied: the k8s-sim recomputes them from the same ``usage_at`` parameters (``profile`` per workload),
so the fixture keeps each workload's utilization profile instead of a table of samples.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

FIXTURES = Path(__file__).resolve().parents[1] / "k8s_sim" / "fixtures"
SCHEMA_VERSION = 1
CLOUDS = ("aws", "azure", "gcp")


def _pairs(value: Any) -> dict[str, str]:
    return {k: v for k, v in value}


def distil(bundle: dict[str, Any]) -> dict[str, Any]:
    content = bundle["content"]
    workloads = {w["uid"]: w for w in content["workloads"]}
    return {
        "schema_version": SCHEMA_VERSION,
        "source_bundle_schema_version": bundle["schema_version"],
        "cloud": bundle["cloud"],
        "as_of": bundle["as_of"],
        "cluster": {k: content["identity"][k] for k in ("name", "resource_uuid", "cluster_id", "region", "cloud")},
        "namespaces": [{"name": n["name"], "labels": _pairs(n["labels"])} for n in content["namespaces"]],
        "workloads": [
            {
                "uid": w["uid"], "kind": w["kind"], "namespace": w["namespace"], "name": w["name"],
                "replicas": w["replicas"], "labels": _pairs(w["labels"]), "profile": w["profile"],
                "containers": [
                    {k: c[k] for k in ("name", "cpu_request_m", "cpu_limit_m", "mem_request_mi", "mem_limit_mi")}
                    for c in w["containers"]
                ],
            }
            for w in content["workloads"]
        ],
        "pods": [
            {"uid": p["uid"], "name": p["name"], "namespace": p["namespace"], "node": p["node_name"],
             "workload": workloads[p["workload_uid"]]["name"]}
            for p in content["pods"]
        ],
        "nodes": [
            {"name": n["name"], "instance_type": n["instance_type"], "zone": n["zone"], "origin": n["origin"],
             "pool": n["pool"], "allocatable": _pairs(n["allocatable"])}
            for n in content["nodes"]
        ],
        "cost_days": content["cost_days"],
        "unit_price_usd_per_node_hour": content["unit_price_usd_per_node_hour"],
        "expected": bundle["expected"],
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    for cloud in CLOUDS:
        parser.add_argument(f"--{cloud}", type=Path, required=True, help=f"bundle.json of {cloud}")
    parser.add_argument("--out", type=Path, default=FIXTURES)
    args = parser.parse_args(argv)
    args.out.mkdir(parents=True, exist_ok=True)
    for cloud in CLOUDS:
        bundle = json.loads(getattr(args, cloud).read_text(encoding="utf-8"))
        if bundle["cloud"] != cloud:
            raise SystemExit(f"{getattr(args, cloud)} is a {bundle['cloud']} bundle, not {cloud}")
        target = args.out / f"cluster_content.{cloud}.json"
        target.write_text(json.dumps(distil(bundle), sort_keys=True, indent=1) + "\n", encoding="utf-8")
        print(f"wrote {target}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
