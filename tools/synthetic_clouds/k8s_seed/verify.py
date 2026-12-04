"""Compare a seeded cluster with its bundle: counts, ``/version`` and ``metrics.k8s.io`` usage at the tick time."""
from __future__ import annotations

import re
from datetime import datetime
from typing import Any

from tools.synthetic_clouds.k8s_seed import manifests as m
from tools.synthetic_clouds.k8s_seed.client import KubeClient, Resource
from tools.synthetic_clouds.k8s_seed.seed import DEFERRED_EVENT_KINDS, expected_usage, with_addons

POD_METRICS = Resource("metrics.k8s.io/v1beta1", "PodMetrics", "pods", True)
_VERSION = re.compile(r"v?(\d+)\.(\d+)\.(\d+)")


def core_version(text: str) -> str:
    match = _VERSION.match(text)
    return ".".join(match.groups()) if match else text


def cpu_m(quantity: str) -> float:
    if quantity.endswith("n"):
        return int(quantity[:-1]) / 1e6
    if quantity.endswith("u"):
        return int(quantity[:-1]) / 1e3
    if quantity.endswith("m"):
        return float(quantity[:-1])
    return float(quantity) * 1000


def mem_mi(quantity: str) -> float:
    units = {"Ki": 1 / 1024, "Mi": 1.0, "Gi": 1024.0}
    for suffix, factor in units.items():
        if quantity.endswith(suffix):
            return float(quantity[: -len(suffix)]) * factor
    return float(quantity) / (1024 * 1024)


def _names(client: KubeClient, kind: str) -> set[tuple[str, str]]:
    return {((o["metadata"].get("namespace") or ""), o["metadata"]["name"]) for o in client.list(m.R[kind])}


def counts(client: KubeClient, bundle: dict[str, Any], karpenter: bool = False) -> dict[str, dict[str, int]]:
    """For every kind: how many the bundle declares and how many of THOSE the cluster has.

    ``karpenter``: the Karpenter objects were seeded (FEAT-003): their kinds and the NodeClaim events count too."""
    c = bundle["content"]
    full = with_addons(bundle)
    wanted: dict[str, set[tuple[str, str]]] = {
        "Namespace": {("", n["name"]) for n in c["namespaces"]},
        "Node": {("", n["name"]) for n in c["nodes"]},
        "Pod": {(p["namespace"], p["name"]) for p in full["pods"]},
        "ReplicaSet": {(r["namespace"], r["name"]) for r in full["replicasets"]},
        "Job": {(j["namespace"], j["name"]) for j in c["jobs"]},
        "PersistentVolumeClaim": {(p["namespace"], p["name"]) for p in c["pvcs"]},
        "HorizontalPodAutoscaler": {(h["namespace"], h["name"]) for h in c["hpas"]},
        "PodDisruptionBudget": {(p["namespace"], p["name"]) for p in c["pdbs"]},
        "VerticalPodAutoscaler": {(v["namespace"], v["name"]) for v in c["vpas"]},
    }
    if karpenter:
        wanted["NodePool"] = {("", p["name"]) for p in c["nodepools"]}
        wanted["NodeClaim"] = {("", n["name"]) for n in c["nodeclaims"]}
        kind = {"aws": "EC2NodeClass", "azure": "AKSNodeClass", "gcp": "GCENodeClass"}[bundle["cloud"]]
        wanted[kind] = {("", n["name"]) for n in c["nodeclasses"]}
    for kind in ("Deployment", "StatefulSet", "DaemonSet", "CronJob"):
        wanted[kind] = {(w["namespace"], w["name"]) for w in full["workloads"] if w["kind"] == kind}
    out = {}
    for kind, names in wanted.items():
        present = _names(client, kind)
        out[kind] = {"bundle": len(names), "cluster": len(names & present)}
    events = client.list(m.R["Event"])
    seeded = [e for e in events if any(f.get("manager") == "sim-seed" for f in e["metadata"].get("managedFields") or [])]
    out["Event"] = {"bundle": sum(1 for e in c["events"] if karpenter or e["involved_kind"] not in DEFERRED_EVENT_KINDS),
                    "cluster": len(seeded)}
    running = sum(1 for p in client.list(m.R["Pod"])
                  if (p["metadata"]["namespace"], p["metadata"]["name"]) in wanted["Pod"]
                  and (p.get("status") or {}).get("phase") == "Running")
    # KWOK completes Job pods: they are Succeeded, every other seeded pod must be Running.
    out["PodRunning"] = {"bundle": sum(1 for p in full["pods"] if p["owner"]["kind"] != "Job"), "cluster": running}
    return out


def vpa_status_ok(client: KubeClient, bundle: dict[str, Any]) -> bool:
    for v in bundle["content"]["vpas"]:
        got = client.get(m.R["VerticalPodAutoscaler"], v["namespace"], v["name"]) or {}
        status = got.get("status") or {}
        if not status.get("conditions"):
            return False
        if v["recommendations"] and not (status.get("recommendation") or {}).get("containerRecommendations"):
            return False
    return True


def usage(client: KubeClient, bundle: dict[str, Any], at: datetime, cpu_tolerance_m: float = 2.0) -> dict[str, Any]:
    """metrics.k8s.io vs ``usage_at``: CPU within ``max(tol, 2%)`` (it is a counter rate), memory exact (1 MiB)."""
    expected = expected_usage(bundle, at)
    # Completed (Job) pods have no live usage: metrics-server reports running containers only.
    for pod in with_addons(bundle)["pods"]:
        if pod["owner"]["kind"] == "Job":
            expected.pop((pod["namespace"], pod["name"]), None)
    _, body = client.request("GET", POD_METRICS.path())
    got = {(i["metadata"]["namespace"], i["metadata"]["name"]): {c["name"]: c["usage"] for c in i["containers"]}
           for i in (body or {}).get("items", [])}
    bad, checked = [], 0
    for key, containers in sorted(expected.items()):
        for name, (cpu, mem) in containers.items():
            checked += 1
            value = got.get(key, {}).get(name)
            if value is None:
                bad.append(f"{key[0]}/{key[1]}/{name}: no metrics")
                continue
            gcpu, gmem = cpu_m(value["cpu"]), mem_mi(value["memory"])
            if abs(gcpu - cpu) > max(cpu_tolerance_m, cpu * 0.02) or abs(gmem - mem) > 1:
                bad.append(f"{key[0]}/{key[1]}/{name}: got {gcpu:.1f}m/{gmem:.0f}Mi want {cpu}m/{mem}Mi")
    return {"containers": checked, "mismatches": len(bad), "first_mismatches": bad[:10]}


def verify(client: KubeClient, bundle: dict[str, Any], at: datetime | None, karpenter: bool = False) -> dict[str, Any]:
    _, version = client.request("GET", "/version")
    captured = bundle["content"]["identity"]["kubernetes_version"]
    result: dict[str, Any] = {
        "version": {"cluster": version["gitVersion"], "captured": captured,
                    "match": core_version(version["gitVersion"]) == core_version(captured)},
        "counts": counts(client, bundle, karpenter),
        "vpa_status": vpa_status_ok(client, bundle),
    }
    if at is not None:
        result["usage"] = usage(client, bundle, at)
    result["ok"] = (result["version"]["match"] and result["vpa_status"]
                    and all(v["bundle"] == v["cluster"] for v in result["counts"].values())
                    and (at is None or result["usage"]["mismatches"] == 0))
    return result
