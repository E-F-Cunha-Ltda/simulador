"""The GKE cluster the simulator seeds into kwok, as the Kubernetes Engine API sees it (FEAT-004).

``tools.synthetic_clouds.k8s_content`` writes ``bundle.json`` for the cloud ``gcp``: the identity of ONE estate
cluster, its nodes and its Karpenter node pools. The kwok apiserver holds the same content, so what
``clusters.get``/``list`` answer here agrees with it by construction.

Opt-in by environment, inert when unset (every projection behaves exactly as before):

``GCP_SIM_K8S_BUNDLE``         path of ``bundle.json`` (gcp)
``GCP_SIM_K8S_FRONT_CA_FILE``  PEM of the CA the TLS front signs the cluster endpoint with; replaces the
                               uuid-derived CA of the seeded cluster (a CA the front does not use would never verify)

Only the seeded cluster changes; the other estate clusters keep the row they always had.

**NAP fields are a derivation, not a capture.** The captured GKE cluster (2026-12-03) did not run node
auto-provisioning; the bundle carries Karpenter node pools instead. ``autoscaling.enableNodeAutoprovisioning``,
``resourceLimits`` and the ``autoprovisioned`` node pools are the GKE-API rendering of those pools (the shape
CloudPilot reads, ``addons/gke_nap.py``), so the NAP panel has something to show. ``unverified`` against a real
NAP cluster.
"""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

_ZONE_SUFFIX = re.compile(r"-[a-z]$")
_QUANTITY = re.compile(r"^(?P<n>\d+)(?P<unit>[A-Za-z]*)$")
_GIB_PER_UNIT = {"": 1 / 2**30, "Ki": 1 / 2**20, "Mi": 1 / 2**10, "Gi": 1.0, "Ti": 1024.0, "G": 1e9 / 2**30}
NAP_POOL_PREFIX = "nap-"  # the prefix CloudPilot's NAP_POOL_NAME_PREFIX recognises
API_HOST = "https://container.googleapis.com/v1"


@dataclass(frozen=True, slots=True)
class PoolSpec:
    name: str
    machine_type: str
    count: int
    autoprovisioned: bool


@dataclass(frozen=True, slots=True)
class SeededCluster:
    name: str
    project: str
    location: str
    kubernetes_version: str  # full, e.g. ``1.36.4-gke.2377000``
    cpu_limit: str | None
    memory_gib_limit: str | None
    pools: tuple[PoolSpec, ...]
    front_ca_pem: str

    @property
    def zonal(self) -> bool:
        return bool(_ZONE_SUFFIX.search(self.location))

    @property
    def self_link(self) -> str:
        """The full URL the API publishes: ``zones/`` for a zonal cluster, ``locations/`` for a regional one."""
        segment = "zones" if self.zonal else "locations"
        return f"{API_HOST}/projects/{self.project}/{segment}/{self.location}/clusters/{self.name}"

    def members(self) -> dict[str, Any]:
        """The ``Cluster`` members the bundle backs (merged over the estate row)."""
        limits: list[dict[str, Any]] = []
        if self.cpu_limit is not None:
            limits.append({"resourceType": "cpu", "minimum": "1", "maximum": self.cpu_limit})
        if self.memory_gib_limit is not None:
            limits.append({"resourceType": "memory", "minimum": "1", "maximum": self.memory_gib_limit})
        return {
            "selfLink": self.self_link,
            "currentMasterVersion": self.kubernetes_version,
            "autoscaling": {
                "enableNodeAutoprovisioning": bool(self.pools and any(p.autoprovisioned for p in self.pools)),
                "resourceLimits": limits,
                "autoscalingProfile": "BALANCED",
            },
            "nodePools": [
                {
                    "name": pool.name,
                    "initialNodeCount": pool.count,
                    "version": self.kubernetes_version,
                    "status": "RUNNING",
                    "config": {"machineType": pool.machine_type},
                    **({"autoprovisioned": True} if pool.autoprovisioned else {}),
                }
                for pool in self.pools
            ],
        }


_ACTIVE: SeededCluster | None = None


def _gib(quantity: str) -> str | None:
    """``64Gi`` -> ``"64"``: ``resourceLimits`` memory is gigabytes, an int64 rendered as a string."""
    match = _QUANTITY.match(quantity.strip())
    if match is None or match.group("unit") not in _GIB_PER_UNIT:
        return None
    return str(int(int(match.group("n")) * _GIB_PER_UNIT[match.group("unit")]))


def _pools(content: dict[str, Any]) -> tuple[PoolSpec, ...]:
    pools: list[PoolSpec] = []
    managed: dict[str, list[dict[str, Any]]] = {}
    for node in content.get("nodes", ()):
        if node.get("origin") == "managed-pool":
            managed.setdefault(str(node.get("pool") or "default-pool"), []).append(node)
    for name, nodes in sorted(managed.items()):
        pools.append(PoolSpec(name, str(nodes[0].get("instance_type") or ""), len(nodes), False))
    karpenter: dict[str, list[dict[str, Any]]] = {}
    for node in content.get("nodes", ()):
        if node.get("origin") == "karpenter":
            karpenter.setdefault(str(node.get("pool") or "default"), []).append(node)
    for name, nodes in sorted(karpenter.items()):
        pools.append(PoolSpec(f"{NAP_POOL_PREFIX}{name}", str(nodes[0].get("instance_type") or ""), len(nodes), True))
    return tuple(pools)


def load(bundle_path: str, *, front_ca_file: str = "") -> SeededCluster:
    document = json.loads(Path(bundle_path).read_text(encoding="utf-8"))
    content = document["content"]
    identity = content["identity"]
    if identity.get("cloud") != "gcp":
        raise ValueError(f"the bundle is for cloud {identity.get('cloud')!r}, gcp-sim needs 'gcp'")
    limits = {key: value for key, value in (content.get("nodepools") or [{}])[0].get("limits", ())}
    return SeededCluster(
        name=str(identity["name"]),
        project=str(identity["native_scope"]),
        location=str(identity["region"]),
        kubernetes_version=str(identity["kubernetes_version"]),
        cpu_limit=str(limits["cpu"]) if "cpu" in limits else None,
        memory_gib_limit=_gib(str(limits["memory"])) if "memory" in limits else None,
        pools=_pools(content),
        front_ca_pem=Path(front_ca_file).read_text(encoding="utf-8") if front_ca_file else "",
    )


def configure_from_env(env: dict[str, str] | None = None) -> SeededCluster | None:
    """Install the seeded cluster named by the environment (or clear it). Fails closed on a bad path."""
    source = os.environ if env is None else env
    bundle = source.get("GCP_SIM_K8S_BUNDLE", "").strip()
    ca = source.get("GCP_SIM_K8S_FRONT_CA_FILE", "").strip()
    for key, path in (("GCP_SIM_K8S_BUNDLE", bundle), ("GCP_SIM_K8S_FRONT_CA_FILE", ca)):
        if path and not os.path.isfile(path):
            raise ValueError(f"{key} must name an existing file, got {path!r}")
    cluster = load(bundle, front_ca_file=ca) if bundle else None
    configure(cluster)
    return cluster


def configure(cluster: SeededCluster | None) -> None:
    global _ACTIVE  # noqa: PLW0603 - one process-wide registry, set once per app
    _ACTIVE = cluster


def active() -> SeededCluster | None:
    return _ACTIVE


def is_seeded(name: str, project: str) -> SeededCluster | None:
    cluster = _ACTIVE
    if cluster is not None and cluster.name == name and cluster.project == project:
        return cluster
    return None
