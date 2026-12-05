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

It also writes ``k8s_sim/fixtures/karpenter_metrics.<cloud>.json`` (aws and gcp only: AKS runs the managed NAP and
serves no Karpenter metrics) for the Karpenter metrics shim (``projections/karpenter_metrics.py``).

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


def _write(target: Path, document: dict[str, Any]) -> None:
    with target.open("w", encoding="utf-8", newline="\n") as handle:  # LF on every platform: stable bytes
        handle.write(json.dumps(document, sort_keys=True, indent=1) + "\n")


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


_BINARY = {"Ki": 1024, "Mi": 1024**2, "Gi": 1024**3}
#: Captured on the real clusters (real-clusters-report.md section 4.4): Karpenter 1.15.3 on EKS, provider v0.7.0 on GKE.
_BUILD_INFO = {
    "aws": {"version": "1.15.3", "commit": "8c91894", "goversion": "go1.26.11"},
    "gcp": {"version": "unspecified", "commit": "c3cc252", "goversion": "go1.27.0"},
}
#: Label key prefix of the provider labels that the metrics carry as ``instance_<x>`` (underscore form).
_PROVIDER_PREFIX = {"aws": "karpenter.k8s.aws/instance-", "gcp": "karpenter.k8s.gcp/instance-"}
_RESOURCES = ("cpu", "ephemeral_storage", "hugepages_1gi", "hugepages_2mi", "memory", "nodes", "pods")


def _quantity(text: str) -> float:
    """Kubernetes quantity -> base units (cores for cpu, bytes for memory/storage)."""
    if text.endswith("m"):
        return int(text[:-1]) / 1000
    for suffix, factor in _BINARY.items():
        if text.endswith(suffix):
            return float(int(text[:-2]) * factor)
    return float(text)


def _metric_node(node: dict[str, Any], claim_labels: dict[str, dict[str, str]], cloud: str) -> dict[str, Any]:
    managed = node["origin"] == "karpenter"
    labels = claim_labels.get(node["nodeclaim"] or "", {}) if managed else {}
    prefix = _PROVIDER_PREFIX[cloud]
    provider = {"instance_" + k[len(prefix):].replace("-", "_"): v for k, v in sorted(labels.items()) if k.startswith(prefix)}
    allocatable = {k.replace("-", "_"): _quantity(v) for k, v in node["allocatable"]}
    return {"name": node["name"], "nodepool": node["pool"] if managed else "", "managed": managed,
            "capacity_type": labels.get("karpenter.sh/capacity-type", ""), "instance_type": node["instance_type"],
            "zone": node["zone"], "region": node["region"], "arch": "amd64", "os": "linux", "created_at": node["created_at"],
            "allocatable": {**{"hugepages_1gi": 0.0, "hugepages_2mi": 0.0}, **allocatable}, "provider_labels": provider}


def distil_karpenter(bundle: dict[str, Any]) -> dict[str, Any]:
    content = bundle["content"]
    cloud = bundle["cloud"]
    claim_labels = {c["name"]: _pairs(c["labels"]) for c in content["nodeclaims"]}
    claim_storage = {c["nodepool"]: _quantity(_pairs(c["capacity"]).get("ephemeral-storage", "0")) for c in content["nodeclaims"]}
    pools = []
    for np in content["nodepools"]:
        res = _pairs(np["resources"])
        usage = {"cpu": _quantity(res["cpu"]), "memory": _quantity(res["memory"]), "nodes": float(res["nodes"]),
                 "pods": float(res["pods"]), "ephemeral_storage": claim_storage.get(np["name"], 0.0)}
        pools.append({"name": np["name"], "nodes": np["nodes"], "limits": {k: _quantity(v) for k, v in np["limits"]},
                      "usage": {k: usage.get(k, 0.0) for k in _RESOURCES}})
    nodes = [_metric_node(n, claim_labels, cloud) for n in content["nodes"]]
    price = float(content["unit_price_usd_per_node_hour"])
    offerings = sorted({(n["instance_type"], n["zone"]) for n in nodes})
    return {"schema_version": SCHEMA_VERSION, "cloud": cloud, "as_of": bundle["as_of"], "cluster": content["identity"]["name"],
            "build_info": _BUILD_INFO[cloud], "nodepools": pools, "nodes": nodes,
            "offerings": [{"instance_type": t, "zone": z, "price": price} for t, z in offerings]}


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
        _write(target, distil(bundle))
        print(f"wrote {target}")
        if cloud in _BUILD_INFO:
            karpenter_target = args.out / f"karpenter_metrics.{cloud}.json"
            _write(karpenter_target, distil_karpenter(bundle))
            print(f"wrote {karpenter_target}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
