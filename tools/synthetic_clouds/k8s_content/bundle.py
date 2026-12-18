"""Build and write the cluster-content bundle.

``bundle.json`` holds the cluster identity, the content, and the expected-value tables the contract
test compares CloudPilot's reads against. ``manifest.json`` carries the sha256 of every file.
Both are written with sorted keys and fixed separators: the same inputs give identical bytes.
"""
from __future__ import annotations

import dataclasses
import hashlib
import json
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path
from typing import Any

from tools.synthetic_clouds.generate.estate_builder import build_estate
from tools.synthetic_clouds.generate.k8s_content import (
    CLOUDS,
    HML_ACCOUNTS,
    _parse,
    build_cluster_content,
    select_cluster,
    usage_at,
)
from tools.synthetic_clouds.model.kubernetes import ClusterContent

BUNDLE_SCHEMA_VERSION = 1
#: HML estate per cloud (deploy/vps02/bin/init-env.sh: SEED=123, aws medium, azure/gcp small).
HML_PROFILE = {"aws": "medium", "azure": "small", "gcp": "small"}
HML_SEED = 123
#: K8S-FINAL (decision 2026-12-18): the cluster of the bundles is FIXED per cloud by
#: K8S_CLUSTER_EKS/AKS/GKE (the units set them): the "largest billed cost" rule
#: changes with the window - after the Hours cap the GKE winner became
#: gke-cluster-0057 instead of the gke-cluster-0077 the workspace seeds and CloudPilot
#: knows. The env var pins it; this map is the documented default.
HML_CLUSTER_PINS = {"aws": "eks-cluster-0171", "azure": "aks-cluster-0043", "gcp": "gke-cluster-0077"}
#: CloudPilot native allocation weights (backend/app/services/k8s_finops/providers/gcp.py:722).
CPU_WEIGHT, MEM_WEIGHT = Decimal("0.6"), Decimal("0.4")
_CENT = Decimal("0.0001")


def _expected(content: ClusterContent) -> dict[str, Any]:
    moment = _parse(content.as_of)
    workloads = {w.uid: w for w in content.workloads}
    per_ns: dict[str, dict[str, Any]] = {}
    for pod in content.pods:
        row = per_ns.setdefault(pod.namespace, {"pods": 0, "cpu_request_m": 0, "memory_request_mi": 0,
                                                 "cpu_usage_m": 0, "memory_usage_mi": 0})
        row["pods"] += 1
        w = workloads[pod.workload_uid]
        for c in pod.containers:
            cpu, mem = usage_at(w, c, moment, pod.uid)
            row["cpu_request_m"] += c.cpu_request_m
            row["memory_request_mi"] += c.mem_request_mi
            row["cpu_usage_m"] += cpu
            row["memory_usage_mi"] += mem
    total_cpu = sum(r["cpu_request_m"] for r in per_ns.values()) or 1
    total_mem = sum(r["memory_request_mi"] for r in per_ns.values()) or 1
    day_cost = Decimal(content.cost_days[-1].billed_cost) if content.cost_days else Decimal(0)
    for row in per_ns.values():
        share = CPU_WEIGHT * Decimal(row["cpu_request_m"]) / total_cpu + MEM_WEIGHT * Decimal(row["memory_request_mi"]) / total_mem
        row["cost_share"] = str(share.quantize(Decimal("0.000001"), ROUND_HALF_UP))
        row["cost_usd_last_day"] = str((day_cost * share).quantize(_CENT, ROUND_HALF_UP))
    return {
        "allocation_formula": "cluster_day_cost x (0.6 x cpu_request_share + 0.4 x memory_request_share)",
        "allocation_formula_source": "CloudPilot providers/gcp.py:722 (read-only); to be re-checked per cloud by the contract test",
        "last_billed_day": content.cost_days[-1].day if content.cost_days else None,
        "last_billed_day_cost_usd": str(day_cost),
        "by_namespace": {ns: per_ns[ns] for ns in sorted(per_ns)},
        "workloads_by_namespace": {
            ns: sorted(w.name for w in content.workloads if w.namespace == ns)
            for ns in sorted({w.namespace for w in content.workloads})
        },
        "node_names": sorted(n.name for n in content.nodes),
    }


def build_bundle(
    cloud: str,
    as_of: str,
    *,
    seed: int = HML_SEED,
    profile: str | None = None,
    sim_start: date | None = None,
    window_days: int | None = None,
    cluster_pin: str | None = None,
) -> dict[str, Any]:
    if cloud not in CLOUDS:
        raise ValueError(f"unknown cloud {cloud!r}")
    moment = _parse(as_of)
    profile = profile or HML_PROFILE[cloud]
    estate = build_estate(seed, profile, "USD", sim_start=sim_start, window_days=window_days)
    account = HML_ACCOUNTS[cloud]
    # K8S-FINAL: the pin is the rule for the HML bundles (see HML_CLUSTER_PINS)
    effective_pin = cluster_pin or HML_CLUSTER_PINS.get(cloud)
    cluster = select_cluster(estate, account, cloud, pin=effective_pin)
    content = build_cluster_content(estate, cluster, seed=seed, as_of=as_of, cloud=cloud)
    return {
        "schema_version": BUNDLE_SCHEMA_VERSION,
        "cloud": cloud,
        "estate": {"seed": seed, "profile": profile, "account": account, "sim_now": estate.sim_now.isoformat()},
        "as_of": content.as_of,
        "selection": {"rule": "largest billed cost in the window, tie-break uuid",
                      "cluster": content.identity.name, "resource_uuid": content.identity.resource_uuid},
        "content": dataclasses.asdict(content),
        "expected": _expected(content),
        "window_days": (moment.date() - estate.sim_start).days + 1,
    }


def write_bundle(
    cloud: str,
    as_of: str,
    out: Path,
    *,
    seed: int = HML_SEED,
    profile: str | None = None,
    sim_start: date | None = None,
    window_days: int | None = None,
    cluster_pin: str | None = None,
) -> Path:
    bundle = build_bundle(
        cloud,
        as_of,
        seed=seed,
        profile=profile,
        sim_start=sim_start,
        window_days=window_days,
        cluster_pin=cluster_pin,
    )
    out.mkdir(parents=True, exist_ok=True)
    payload = (json.dumps(bundle, sort_keys=True, separators=(",", ":"), ensure_ascii=True) + "\n").encode()
    target = out / "bundle.json"
    target.write_bytes(payload)
    manifest = {
        "schema_version": BUNDLE_SCHEMA_VERSION,
        "cloud": cloud,
        "as_of": bundle["as_of"],
        "cluster": bundle["selection"],
        "files": {"bundle.json": {"sha256": hashlib.sha256(payload).hexdigest(), "bytes": len(payload)}},
    }
    (out / "manifest.json").write_bytes((json.dumps(manifest, sort_keys=True, indent=2) + "\n").encode())
    return target


__all__ = ["BUNDLE_SCHEMA_VERSION", "HML_PROFILE", "build_bundle", "timedelta", "write_bundle"]
