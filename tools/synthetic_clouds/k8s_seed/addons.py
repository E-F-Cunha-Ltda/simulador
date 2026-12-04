"""Add-on workloads CloudPilot's detector looks for (``addons/detector.py`` + ``registry.py``, read-only).

The detector matches a Deployment by name or ``app.kubernetes.io/name``: ``karpenter``, ``vpa-recommender``,
``goldilocks-controller`` (``metrics-server`` is detected by the ``metrics.k8s.io`` API group, which the
kwokctl metrics-server serves; its Deployment is already a system workload of the bundle).

Each entry is written in the SAME shape as a bundle workload so the seeder turns it into a Deployment, a
ReplicaSet and pods with the same code. Names and uids are derived deterministically (sha256), never random.
Requests are simulator sizing (internal) unless a source is named.

* ``karpenter`` runs on EKS (kube-system, image and requests of the captured Deployment, 2026-12-03) and on
  GKE (karpenter-system, chart ``cloudpilot-ai/karpenter-provider-gcp`` v0.7.0 values: image repository
  ``public.ecr.aws/cloudpilotai/gcp/karpenter``, requests 500m/500Mi; 1 replica as captured). **Never on AKS**:
  NAP is managed and the real AKS has no Karpenter Deployment, Service or Pod (aks-real-cluster-report.md).
* ``vpa-recommender`` (image tag = the VPA CRD tag 1.8.1) and ``goldilocks-controller`` (v4.16.5, latest
  release on 2026-12-04) on the three clouds. ``cluster-autoscaler`` is not seeded: none of the three
  captured clusters ran it.
"""
from __future__ import annotations

import hashlib
import uuid
from typing import Any

_ALPHABET = "bcdfghjklmnpqrstvwxz2456789"
_NS = uuid.UUID("0b8f5d3e-2c1a-5e7b-9f44-1d2c3b4a5e6f")

ADDON_NAMESPACES = {"aws": ("goldilocks",), "azure": ("goldilocks",), "gcp": ("goldilocks", "karpenter-system")}

#: (cloud set, namespace, name, container, labels, image, cpu_req_m, cpu_lim_m, mem_req_mi, mem_lim_mi)
_ADDONS: tuple[tuple[Any, ...], ...] = (
    (("aws",), "kube-system", "karpenter", "controller",
     {"app.kubernetes.io/name": "karpenter", "app.kubernetes.io/instance": "karpenter", "app.kubernetes.io/version": "1.15.3"},
     "public.ecr.aws/karpenter/controller:1.15.3", 200, 1000, 512, 1024),
    (("gcp",), "karpenter-system", "karpenter", "controller",
     {"app.kubernetes.io/name": "karpenter", "app.kubernetes.io/instance": "karpenter"},
     "public.ecr.aws/cloudpilotai/gcp/karpenter:v0.7.0", 500, None, 500, None),
    (("aws", "azure", "gcp"), "kube-system", "vpa-recommender", "recommender",
     {"app.kubernetes.io/name": "vpa-recommender", "app.kubernetes.io/component": "recommender"},
     "registry.k8s.io/autoscaling/vpa-recommender:1.8.1", 20, None, 64, None),
    (("aws", "azure", "gcp"), "goldilocks", "goldilocks-controller", "goldilocks",
     {"app.kubernetes.io/name": "goldilocks", "app.kubernetes.io/component": "controller"},
     "us-docker.pkg.dev/fairwinds-ops/oss/goldilocks:v4.16.5", 10, None, 32, None),
)


def _digest(*parts: str) -> int:
    return int.from_bytes(hashlib.sha256("|".join(parts).encode()).digest()[:8], "big")


def _suffix(n: int, *parts: str) -> str:
    value, out = _digest(*parts), []
    for _ in range(n):
        value, idx = divmod(value, len(_ALPHABET))
        out.append(_ALPHABET[idx])
    return "".join(out)


def _uid(cluster_uuid: str, *parts: str) -> str:
    return str(uuid.uuid5(_NS, "|".join((cluster_uuid, *parts))))


def addon_objects(bundle: dict[str, Any]) -> dict[str, list[dict[str, Any]]]:
    """Workloads, ReplicaSets and pods of the add-ons, in bundle shape. Pods are placed later (node_name="")."""
    cloud = bundle["cloud"]
    content = bundle["content"]
    cid = content["identity"]["resource_uuid"]
    created = content["as_of"]
    workloads: list[dict[str, Any]] = []
    replicasets: list[dict[str, Any]] = []
    pods: list[dict[str, Any]] = []
    for clouds, namespace, name, container_name, labels, image, cpu_r, cpu_l, mem_r, mem_l in _ADDONS:
        if cloud not in clouds:
            continue
        w_uid = _uid(cid, "addon", namespace, name)
        container = {"name": container_name, "image": image,
                     "cpu_request_m": cpu_r, "cpu_limit_m": cpu_l, "mem_request_mi": mem_r, "mem_limit_mi": mem_l}
        if name == "karpenter":
            # The Service `karpenter` names its target port `http-metrics` (captured, 8080): endpoints need the pod port.
            container["ports"] = [{"name": "http-metrics", "containerPort": 8080, "protocol": "TCP"}]
        pod_labels = sorted([k, v] for k, v in labels.items() if k != "app.kubernetes.io/version")
        workloads.append({"uid": w_uid, "kind": "Deployment", "namespace": namespace, "name": name, "replicas": 1,
                          "labels": sorted([k, v] for k, v in labels.items()), "pod_labels": pod_labels,
                          "containers": [container], "created_at": created, "system": True, "addon": True,
                          "schedule": None, "service_name": None, "pvc_template": None,
                          "profile": {"category": "rightsized", "cpu_ratio": 0.5, "mem_ratio": 0.6, "peak_factor": 1.0}})
        pth = _suffix(10, cid, "addon-rs", namespace, name)
        rs_uid = _uid(cid, "addon-rs", namespace, name)
        rs_name = f"{name}-{pth}"
        replicasets.append({"uid": rs_uid, "name": rs_name, "namespace": namespace, "deployment_uid": w_uid,
                            "pod_template_hash": pth, "replicas": 1})
        pods.append({"uid": _uid(cid, "addon-pod", namespace, name), "name": f"{rs_name}-{_suffix(5, cid, 'addon-pod', name)}",
                     "namespace": namespace, "workload_uid": w_uid, "node_name": "", "labels": pod_labels,
                     "containers": [container], "phase": "Running", "created_at": created, "pvc_name": None,
                     "owner": {"api_version": "apps/v1", "kind": "ReplicaSet", "name": rs_name, "uid": rs_uid, "controller": True}})
    return {"workloads": workloads, "replicasets": replicasets, "pods": pods}


def _cpu(c: dict[str, Any]) -> int:
    return int(c["cpu_request_m"])


def place_addon_pods(bundle: dict[str, Any], pods: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Put each add-on pod on the node with the most free CPU request (ties: node name). Deterministic."""
    content = bundle["content"]
    free: dict[str, list[int]] = {}
    for node in content["nodes"]:
        alloc = dict(node["allocatable"])
        free[node["name"]] = [_milli(alloc["cpu"]), _mebi(alloc["memory"]), int(alloc["pods"])]
    for pod in content["pods"]:
        row = free[pod["node_name"]]
        row[0] -= sum(_cpu(c) for c in pod["containers"])
        row[1] -= sum(int(c["mem_request_mi"]) for c in pod["containers"])
        row[2] -= 1
    placed = []
    for pod in pods:
        cpu = sum(_cpu(c) for c in pod["containers"])
        mem = sum(int(c["mem_request_mi"]) for c in pod["containers"])
        fits = [n for n, r in free.items() if r[0] >= cpu and r[1] >= mem and r[2] >= 1]
        if not fits:
            raise ValueError(f"add-on pod {pod['namespace']}/{pod['name']} does not fit any node of the bundle")
        node = sorted(fits, key=lambda n: (-free[n][0], n))[0]
        free[node][0] -= cpu
        free[node][1] -= mem
        free[node][2] -= 1
        placed.append({**pod, "node_name": node})
    return placed


def _milli(q: str) -> int:
    return int(q[:-1]) if q.endswith("m") else int(float(q) * 1000)


def _mebi(q: str) -> int:
    if q.endswith("Ki"):
        return int(q[:-2]) // 1024
    if q.endswith("Mi"):
        return int(q[:-2])
    if q.endswith("Gi"):
        return int(q[:-2]) * 1024
    return int(q) // (1024 * 1024)
