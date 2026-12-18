"""Deterministic content of ONE managed Kubernetes cluster per cloud, derived from the estate.

``select_cluster`` picks the cluster (largest billed cost in the window, tie-break by uuid).
``build_cluster_content`` builds everything that runs inside it. ``usage_at`` is the single
utilization function shared by the seeder, the k8s-sim fixture and the Prometheus stub.

Determinism: every id is a UUIDv5 of ``(cluster uuid, kind, namespace, name)``; every suffix is a
hash; ``as_of`` is a parameter; nothing reads the clock or a global random stream.

Cost coherence: the node fleet is sized from the cluster's BILLED node-hours (the estate bills a
cluster as ``pricing_quantity`` hours of a node SKU). ``cost_days`` carries, per billed day, the
node-hours, the catalog (contracted) unit price and the billed cost, so
``sum(node_hours x unit_price)`` equals the billed amount. The estate bills no separate control
plane line, so the control plane fee is ``0``.

What is NOT emitted (``unverified`` in the contract): spot offerings (the estate has no spot
price), the AKS ``scalesetpriority`` values, the GKE on-demand pool-node capacity label, the
Karpenter AKS ``sku-*`` labels and the AWS ``topology.k8s.aws/zone-id`` (varies per account).
"""
from __future__ import annotations

import hashlib
import math
import re
import uuid
from collections import defaultdict
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

from tools.synthetic_clouds.model.estate import CanonicalEstate
from tools.synthetic_clouds.model.identity import azure_subscription_guid
from tools.synthetic_clouds.model.kubernetes import (
    CATEGORY_NEW,
    CATEGORY_OVERSIZED,
    CATEGORY_RIGHTSIZED,
    CATEGORY_UNDERSIZED,
    ClusterContent,
    ClusterIdentity,
    ContainerSpec,
    CostDay,
    EventSpec,
    HpaSpec,
    JobSpec,
    NamespaceSpec,
    NodeClaimSpec,
    NodeClassSpec,
    NodePoolSpec,
    NodeSpec,
    OwnerRef,
    PdbSpec,
    PodSpec,
    PvcSpec,
    ReplicaSetSpec,
    UtilizationProfile,
    VpaRecommendation,
    VpaSpec,
    WorkloadSpec,
)
from tools.synthetic_clouds.model.resource import Resource

CLOUDS = ("aws", "azure", "gcp")
CLUSTER_TYPES = {"aws": "eks_cluster", "azure": "aks_cluster", "gcp": "gke_cluster"}

#: The account of the HML CloudPilot per cloud (deploy/vps02/bin/seed_hml_accounts.py, seed 123).
#: GCP is the billing account because the seed registers the billing export, not one project.
#: K8S-FINAL: the cluster NAME repeats across GCP projects (gke-cluster-0077 exists in
#: contoso-prod-01/02/03). The HML CloudPilot configuration names the cluster in
#: contoso-prod-01 (seed_hml_accounts.K8S_CLUSTERS); a name pin prefers that project.
HML_CLUSTER_PROJECTS = {"gcp": "contoso-prod-01"}

HML_ACCOUNTS = {
    "aws": "911368690069",
    "azure": "61a34ffc-2128-56dd-b7ac-46c52a64fb77",
    "gcp": "ba-gcp-1",
}

#: Versions captured on the real clusters (real-clusters-report.md section 3, 2026-12-03).
KUBERNETES_VERSION = {"aws": "v1.37.1-eks-91f89a9", "azure": "1.36.5", "gcp": "1.36.4-gke.2377000"}

_NS = uuid.UUID("5b1c6f0e-7a4d-5c1e-9a55-0d6b6a4c2e11")
_SUFFIX_ALPHABET = "bcdfghjklmnpqrstvwxz2456789"
_DAILY_HOURS = 24
_MIN_NODES = 2

#: Allocatable of the instance types whose values were CAPTURED (real-clusters-report.md section 6).
#: ``alloc_eph`` None = not captured: the key is not emitted.
_NODE_TYPES: dict[str, dict[str, Any]] = {
    "aws": {
        "type": "t3.medium", "cpu": 2, "mem_ki": 3927860, "eph": "21395124224", "pods": 17,
        "alloc_cpu_m": 1930, "alloc_mem_ki": 3372852, "alloc_eph": "18181869946",
    },
    "azure": {
        "type": "Standard_D2s_v4", "cpu": 2, "mem_ki": 8127876, "eph": "63911928Ki", "pods": 250,
        "alloc_cpu_m": 1900, "alloc_mem_ki": 5928324, "alloc_eph": None,
    },
    "gcp": {
        "type": "e2-standard-2", "cpu": 2, "mem_ki": 8135280, "eph": "26588420Ki", "pods": 110,
        "alloc_cpu_m": 1930, "alloc_mem_ki": 6170224, "alloc_eph": "8397760472",
    },
}

#: namespace -> label mix: full (all four business labels on workloads), partial (team+environment),
#: none, ns_only (labels on the namespace only: auto-taggable).
LABEL_MIX: dict[str, str] = {
    "payments": "full", "checkout": "full", "catalog": "full", "identity": "full",
    "search": "partial", "notifications": "partial", "analytics": "partial",
    "observability-apps": "partial",
    "batch": "none", "ml-serving": "none",
    "platform-tools": "ns_only", "data-services": "ns_only",
}
_BUSINESS_KEYS = ("team", "environment", "product", "department")
_TEAM = {
    "payments": "fintech", "checkout": "storefront", "catalog": "storefront", "identity": "platform",
    "search": "storefront", "notifications": "platform", "analytics": "data",
    "observability-apps": "platform", "batch": "data", "ml-serving": "data",
    "platform-tools": "platform", "data-services": "data",
}
_DEPARTMENT = {"fintech": "finance", "storefront": "commerce", "platform": "engineering", "data": "analytics"}

#: (namespace, name, kind, replicas, [(container, cpu_req, cpu_lim, mem_req, mem_lim)], category, age_days)
_APP_CATALOG: tuple[tuple[Any, ...], ...] = (
    ("payments", "payments-api", "Deployment", 2, (("app", 150, 300, 256, 512),), CATEGORY_OVERSIZED, 90),
    ("payments", "payments-worker", "Deployment", 1, (("worker", 100, 200, 192, 384),), CATEGORY_RIGHTSIZED, 90),
    ("checkout", "checkout-web", "Deployment", 2, (("web", 100, 250, 128, 256), ("proxy", 25, 50, 32, 64)), CATEGORY_RIGHTSIZED, 60),
    ("checkout", "cart-service", "Deployment", 1, (("app", 100, 200, 256, 384),), CATEGORY_UNDERSIZED, 45),
    ("catalog", "catalog-api", "Deployment", 1, (("app", 150, 300, 256, 512),), CATEGORY_OVERSIZED, 120),
    ("search", "search-api", "Deployment", 1, (("app", 100, 200, 256, 384),), CATEGORY_RIGHTSIZED, 75),
    ("identity", "auth-service", "Deployment", 2, (("app", 100, 200, 128, 256),), CATEGORY_RIGHTSIZED, 150),
    ("notifications", "notifier", "Deployment", 1, (("app", 50, 100, 64, 128),), CATEGORY_OVERSIZED, 30),
    ("analytics", "report-builder", "Deployment", 1, (("app", 100, 200, 256, 384),), CATEGORY_UNDERSIZED, 40),
    ("analytics", "nightly-aggregate", "CronJob", 1, (("job", 50, 100, 64, 128),), CATEGORY_RIGHTSIZED, 40),
    ("batch", "ingest-worker", "Deployment", 1, (("worker", 100, 200, 128, 256),), CATEGORY_OVERSIZED, 100),
    ("platform-tools", "internal-portal", "Deployment", 1, (("app", 50, 100, 64, 128),), CATEGORY_NEW, 2),
    ("data-services", "orders-db", "StatefulSet", 1, (("db", 200, 400, 512, 768),), CATEGORY_RIGHTSIZED, 200),
    ("ml-serving", "model-server", "Deployment", 1, (("server", 250, 500, 512, 768),), CATEGORY_OVERSIZED, 80),
    ("observability-apps", "metrics-agent", "DaemonSet", 1, (("agent", 20, 40, 32, 64),), CATEGORY_RIGHTSIZED, 150),
)

#: System workloads captured per cloud (kube-system etc.). Requests are simulator sizing (internal).
_SYSTEM: dict[str, tuple[tuple[Any, ...], ...]] = {
    "aws": (
        ("kube-system", "aws-node", "DaemonSet", 1, 25, 64),
        ("kube-system", "kube-proxy", "DaemonSet", 1, 100, 64),
        ("kube-system", "eks-pod-identity-agent", "DaemonSet", 1, 10, 32),
        ("kube-system", "coredns", "Deployment", 2, 100, 70),
        ("kube-system", "metrics-server", "Deployment", 2, 100, 200),
    ),
    "azure": (
        ("kube-system", "cilium", "DaemonSet", 1, 100, 128),
        ("kube-system", "azure-cns", "DaemonSet", 1, 40, 250),
        ("kube-system", "ip-masq-agent", "DaemonSet", 1, 10, 16),
        ("kube-system", "cloud-node-manager", "DaemonSet", 1, 50, 50),
        ("kube-system", "csi-azuredisk-node", "DaemonSet", 1, 30, 60),
        ("kube-system", "csi-azurefile-node", "DaemonSet", 1, 30, 60),
        ("kube-system", "coredns", "Deployment", 2, 100, 70),
        ("kube-system", "coredns-autoscaler", "Deployment", 1, 20, 10),
        ("kube-system", "konnectivity-agent", "Deployment", 2, 20, 20),
        ("kube-system", "metrics-server", "Deployment", 2, 44, 55),
        ("kube-system", "cilium-operator", "Deployment", 1, 50, 64),
    ),
    "gcp": (
        ("kube-system", "kube-dns", "Deployment", 2, 100, 70),
        ("kube-system", "kube-dns-autoscaler", "Deployment", 1, 20, 10),
        ("kube-system", "metrics-server-v1.36.0", "Deployment", 1, 50, 100),
        ("kube-system", "konnectivity-agent", "Deployment", 1, 20, 30),
        ("kube-system", "event-exporter-gke", "Deployment", 1, 10, 20),
        ("kube-system", "l7-default-backend", "Deployment", 1, 10, 20),
        ("kube-system", "node-local-dns", "DaemonSet", 1, 25, 5),
        ("kube-system", "fluentbit-gke", "DaemonSet", 1, 100, 200),
        ("kube-system", "gke-metrics-agent", "DaemonSet", 1, 6, 30),
        ("kube-system", "pdcsi-node", "DaemonSet", 1, 10, 20),
        ("gmp-system", "gmp-operator", "Deployment", 1, 10, 16),
        ("gmp-system", "rule-evaluator", "Deployment", 1, 10, 16),
        ("gmp-system", "collector", "DaemonSet", 1, 5, 16),
    ),
}
_SYSTEM_NAMESPACES = {
    "aws": ("default", "kube-node-lease", "kube-public", "kube-system"),
    "azure": ("default", "kube-node-lease", "kube-public", "kube-system"),
    "gcp": ("default", "kube-system", "kube-public", "kube-node-lease", "gmp-system", "gmp-public",
            "gke-managed-filestorecsi", "gke-managed-networking-dra-driver", "gke-managed-system",
            "gke-managed-volumepopulator"),
}

#: karpenter NodeClass per cloud: (kind, group, version, spec pairs).
_NODECLASS = {
    "aws": ("EC2NodeClass", "karpenter.k8s.aws", "v1", (("amiFamily", "AL2023"),)),
    "azure": ("AKSNodeClass", "karpenter.azure.com", "v1beta1", (("imageFamily", "Ubuntu"), ("osDiskSizeGB", "128"))),
    "gcp": ("GCENodeClass", "karpenter.k8s.gcp", "v1alpha1",
            (("imageSelectorTerms.family", "ContainerOptimizedOS"), ("imageSelectorTerms.channel", "cluster"))),
}
_NODECLASS_CONDITIONS = {
    "aws": ("AMIsReady", "CapacityReservationsReady", "PlacementGroupReady", "SubnetsReady",
            "SecurityGroupsReady", "InstanceProfileReady", "ValidationSucceeded", "Ready"),
    "azure": ("KubernetesVersionReady", "ImagesReady", "SubnetsReady", "ValidationSucceeded", "LocalDNSReady", "Ready"),
    "gcp": ("ImagesReady", "Ready"),
}


# ---------------------------------------------------------------------------------------------
# helpers


def _uid(cluster_uuid: str, *parts: str) -> str:
    return str(uuid.uuid5(_NS, "|".join((cluster_uuid, *parts))))


def _digest(*parts: str) -> int:
    return int.from_bytes(hashlib.sha256("|".join(parts).encode()).digest()[:8], "big")


def _suffix(n: int, *parts: str) -> str:
    value = _digest(*parts)
    out = []
    for _ in range(n):
        value, rem = divmod(value, len(_SUFFIX_ALPHABET))
        out.append(_SUFFIX_ALPHABET[rem])
    return "".join(out)


def _hex(n: int, *parts: str) -> str:
    return hashlib.sha256("|".join(parts).encode()).hexdigest()[:n]


def _parse(ts: str) -> datetime:
    return datetime.fromisoformat(ts.replace("Z", "+00:00")).astimezone(UTC)


def _iso(moment: datetime) -> str:
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _pairs(mapping: dict[str, str]) -> tuple[tuple[str, str], ...]:
    return tuple(sorted(mapping.items()))


def _slug(value: str) -> str:
    """DNS-label-safe form of an estate name (the estate adds noise such as spaces and capitals)."""
    return re.sub(r"[^a-z0-9]+", "-", value.lower()).strip("-")


def _container_name(workload: str) -> str:
    """A container name is a DNS label (no dots): GKE's ``metrics-server-v1.36.0`` Deployment runs a container
    named ``metrics-server`` (capture 2026-12-03); the apiserver rejects the dotted name."""
    return re.sub(r"-v\d[\w.]*$", "", workload)


def _round(value: float) -> int:
    return int(math.floor(value + 0.5))


# ---------------------------------------------------------------------------------------------
# cluster selection


def _window_lines(estate: CanonicalEstate, resource_uuid: str, until: str | None = None) -> list[Any]:
    limit = _parse(until).date() if until else None
    return [
        line
        for line in estate.billing_lines
        if line.resource_uuid == resource_uuid
        and not line.is_duplicate
        and not line.is_restatement
        and (limit is None or line.charge_period_start.date() <= limit)
    ]


def _account_matches(estate: CanonicalEstate, resource: Resource, account: str, lines: list[Any]) -> bool:
    scope = resource.parent_scope_id
    if account in (scope, azure_subscription_guid(estate.seed, scope)):
        return True
    return any(line.billing_account_id == account for line in lines)


def select_cluster(estate: CanonicalEstate, account: str, cloud: str, *, pin: str | None = None) -> Resource:
    """The ONE cluster of ``cloud`` owned by ``account``: largest billed cost, tie-break by uuid.

    ``pin`` overrides the rule with an explicit cluster name or resource uuid. That is what the HML needs: the
    winner of "largest billed cost in the window" **changes when the window changes**, so widening the bundle to
    seven months picked ``aks_cluster-0016`` and left CloudPilot asking about ``aks_cluster-0043_FINAL_v2``, whose
    node resource group the bundle no longer carried — every Cost Management query answered zero rows (measured on
    vps-02, 2026-12-06). The pin keeps the bundle describing the cluster the workspace actually knows.
    """
    wanted = CLUSTER_TYPES[cloud]
    if pin:
        # K8S-FINAL: the pin names the cluster, and the cluster NAME repeats across
        # accounts (the HML AWS estate has eks-cluster-0171 in three accounts). The
        # pin therefore only picks among the resources OWNED by the account.
        candidates = [
            r for r in sorted(estate.resources, key=lambda r: r.identity.uuid)
            if r.resource_type == wanted and pin in (r.identity.uuid, r.resource_name)
        ]
        preferred = HML_CLUSTER_PROJECTS.get(cloud)
        if preferred:
            for resource in candidates:
                if resource.parent_scope_id == preferred:
                    return resource
        for resource in candidates:
            if _account_matches(estate, resource, account, _window_lines(estate, resource.identity.uuid)):
                return resource
        if candidates:
            return candidates[0]
        raise ValueError(f"no {wanted} named/uuid {pin!r} in the estate")
    best: tuple[Decimal, str, Resource] | None = None
    for resource in sorted(estate.resources, key=lambda r: r.identity.uuid):
        if resource.resource_type != wanted:
            continue
        lines = _window_lines(estate, resource.identity.uuid)
        if not _account_matches(estate, resource, account, lines):
            continue
        cost = sum((line.billed_cost for line in lines), Decimal(0))
        key = (cost, resource.identity.uuid)
        if best is None or cost > best[0] or (cost == best[0] and key[1] < best[1]):
            best = (cost, resource.identity.uuid, resource)
    if best is None:
        raise ValueError(f"no {wanted} owned by account {account!r}")
    return best[2]


# ---------------------------------------------------------------------------------------------
# utilization


def usage_at(workload: WorkloadSpec, container: ContainerSpec, t: datetime, pod_uid: str = "") -> tuple[int, int]:
    """CPU (millicores) and memory (MiB) a container uses at ``t`` (UTC). Pure and deterministic.

    Daily + weekly cycle plus noise seeded by the workload uid. Mean usage is below the request;
    memory never exceeds the limit. Undersized workloads peak above their CPU request.
    """
    t = t.astimezone(UTC)
    hour = t.hour + t.minute / 60.0
    diurnal = math.sin(2 * math.pi * (hour - 14.0) / 24.0 + math.pi / 2)  # peaks at 14:00
    weekly = 0.75 if t.weekday() >= 5 else 1.0
    stamp = t.strftime("%Y%m%d%H")
    noise = ((_digest(workload.uid, container.name, pod_uid, stamp) % 2001) - 1000) / 1000.0
    profile = workload.profile
    cpu = container.cpu_request_m * profile.cpu_ratio * weekly * (1 + 0.25 * diurnal + 0.06 * noise)
    if profile.peak_factor > 1.0 and diurnal > 0:
        cpu *= 1 + (profile.peak_factor - 1.0) * diurnal
    mem = container.mem_request_mi * profile.mem_ratio * (1 + 0.04 * diurnal + 0.02 * noise)
    if container.mem_limit_mi is not None:
        mem = min(mem, float(container.mem_limit_mi))
    return max(1, _round(cpu)), max(1, _round(mem))


_PROFILES = {
    CATEGORY_OVERSIZED: UtilizationProfile(CATEGORY_OVERSIZED, 0.18, 0.30, 1.0),
    CATEGORY_RIGHTSIZED: UtilizationProfile(CATEGORY_RIGHTSIZED, 0.62, 0.68, 1.0),
    CATEGORY_UNDERSIZED: UtilizationProfile(CATEGORY_UNDERSIZED, 0.80, 0.85, 1.45),
    CATEGORY_NEW: UtilizationProfile(CATEGORY_NEW, 0.55, 0.60, 1.0),
}
_SYSTEM_PROFILE = UtilizationProfile(CATEGORY_RIGHTSIZED, 0.50, 0.60, 1.0)


# ---------------------------------------------------------------------------------------------
# cost reconciliation and fleet


def _cost_days(estate: CanonicalEstate, resource: Resource, as_of: str) -> tuple[tuple[CostDay, ...], Decimal]:
    price = next((p.unit_price for p in estate.contracted_prices if p.sku_id == resource.sku_id), None)
    if price is None:
        price = next(p.unit_price for p in estate.list_prices if p.sku_id == resource.sku_id)
    hours: dict[str, Decimal] = defaultdict(Decimal)
    billed: dict[str, Decimal] = defaultdict(Decimal)
    for line in _window_lines(estate, resource.identity.uuid, as_of):
        day = line.charge_period_start.date().isoformat()
        hours[day] += line.pricing_quantity
        billed[day] += line.billed_cost
    days = tuple(
        CostDay(day=d, node_hours=str(hours[d]), unit_price=str(price), billed_cost=str(billed[d]))
        for d in sorted(hours)
    )
    return days, price


def _fleet_hours(days: tuple[CostDay, ...]) -> tuple[int, float]:
    """(node count, billed hours of the last billed day). The fleet is never below two nodes."""
    peak = max((float(d.node_hours) for d in days), default=0.0)
    last = float(days[-1].node_hours) if days else 0.0
    return max(_MIN_NODES, math.ceil(peak / _DAILY_HOURS)), last


# ---------------------------------------------------------------------------------------------
# builder


@dataclass(slots=True)
class _Node:
    spec: NodeSpec
    cpu_left: int
    mem_left: int
    pods_left: int


def _zone(cloud: str, region: str, index: int) -> str:
    if cloud == "aws":
        return f"{region}{'ab'[index % 2]}"
    if cloud == "azure":
        return f"{region}-{index % 3 + 1}"
    return f"{region}-{'ab'[index % 2]}"


def _identity(cloud: str, resource: Resource, estate: CanonicalEstate) -> ClusterIdentity:
    name, region, scope = resource.resource_name, resource.region_id, resource.parent_scope_id
    node_rg = rg = None
    if cloud == "aws":
        native = scope
        cluster_id = f"arn:aws:eks:{region}:{scope}:cluster/{name}"
    elif cloud == "azure":
        native = azure_subscription_guid(estate.seed, scope)
        rg = scope
        node_rg = f"MC_{rg}_{name}_{region}"
        cluster_id = (
            f"/subscriptions/{native}/resourceGroups/{rg}"
            f"/providers/Microsoft.ContainerService/managedClusters/{name}"
        )
    else:
        native = scope
        cluster_id = f"projects/{scope}/locations/{region}/clusters/{name}"
    return ClusterIdentity(
        cloud=cloud, resource_uuid=resource.identity.uuid, name=name, scope_id=scope, native_scope=native,
        region=region, kubernetes_version=KUBERNETES_VERSION[cloud], cluster_id=cluster_id,
        node_resource_group=node_rg, resource_group=rg,
    )


def _node_names(cloud: str, ident: ClusterIdentity, index: int, origin: str, claim: str | None) -> tuple[str, str]:
    """(node name, providerID) per the formats captured in real-clusters-report.md section 7."""
    key = ident.resource_uuid
    ip_a, ip_b = _digest(key, "ip", str(index)) % 250 + 1, _digest(key, "ipb", str(index)) % 250 + 2
    zone = _zone(cloud, ident.region, index)
    if cloud == "aws":
        domain = "ec2.internal" if ident.region == "us-east-1" else f"{ident.region}.compute.internal"
        return f"ip-10-77-{ip_a}-{ip_b}.{domain}", f"aws:///{zone}/i-{_hex(17, key, 'iid', str(index))}"
    if cloud == "azure":
        prefix = f"/subscriptions/{ident.native_scope}/resourceGroups/{(ident.node_resource_group or '').lower()}"
        if origin == "karpenter":
            name = claim or ""
            return name, f"azure://{prefix}/providers/Microsoft.Compute/virtualMachines/{name}"
        scale = f"aks-nodepool1-{_digest(key, 'vmss') % 90000000 + 10000000}"
        return (
            f"{scale}-vmss{index:06d}",
            f"azure://{prefix}/providers/Microsoft.Compute/virtualMachineScaleSets/{scale}-vmss/virtualMachines/{index}",
        )
    project = ident.scope_id
    if origin == "karpenter":
        name = f"karpenter-default-{(claim or '').split('-')[-1]}"
    else:
        name = f"gke-{_slug(ident.name)}-default-pool-{_hex(8, key, 'pool')}-{_suffix(4, key, 'n', str(index))}"
    return name, f"gce://{project}/{zone}/{name}"


def _node_labels(cloud: str, ident: ClusterIdentity, name: str, ntype: str, zone: str, origin: str) -> dict[str, str]:
    labels = {
        "kubernetes.io/arch": "amd64",
        "kubernetes.io/hostname": name,
        "kubernetes.io/os": "linux",
        "node.kubernetes.io/instance-type": ntype,
        "topology.kubernetes.io/region": ident.region,
        "topology.kubernetes.io/zone": zone,
    }
    karpenter = {
        "karpenter.sh/capacity-type": "on-demand",
        "karpenter.sh/initialized": "true",
        "karpenter.sh/nodepool": "default",
        "karpenter.sh/registered": "true",
    }
    if cloud == "aws":
        if origin == "karpenter":
            family, size = ntype.split(".")
            labels.update(karpenter)
            labels.update({
                "karpenter.k8s.aws/ec2nodeclass": "default",
                "karpenter.k8s.aws/instance-category": family[0],
                "karpenter.k8s.aws/instance-family": family,
                "karpenter.k8s.aws/instance-generation": family[1:],
                "karpenter.k8s.aws/instance-size": size,
            })
        else:
            labels.update({
                "eks.amazonaws.com/capacityType": "ON_DEMAND",
                "eks.amazonaws.com/nodegroup": f"{_slug(ident.name)}-ng",
            })
    elif cloud == "azure":
        labels["kubernetes.azure.com/cluster"] = (ident.node_resource_group or "").lower()
        if origin == "karpenter":
            labels.update(karpenter)
            labels["karpenter.azure.com/aksnodeclass"] = "default"
        else:
            labels.update({"kubernetes.azure.com/agentpool": "nodepool1", "kubernetes.azure.com/mode": "system"})
    else:
        labels["topology.gke.io/zone"] = zone
        labels["cloud.google.com/machine-family"] = "e2"
        if origin == "karpenter":
            labels.update(karpenter)
            labels.update({
                "karpenter.k8s.gcp/gcenodeclass": "default",
                "karpenter.k8s.gcp/instance-cpu": "2",
                "karpenter.k8s.gcp/instance-family": "e2",
                "karpenter.k8s.gcp/instance-generation": "2",
                "karpenter.k8s.gcp/instance-local-ssd-count": "0",
                "karpenter.k8s.gcp/instance-memory": "8192",
                "karpenter.k8s.gcp/instance-shape": "standard",
                "karpenter.k8s.gcp/instance-size": "2",
                "topology.k8s.gcp/zone-id": zone,
            })
        else:
            labels["cloud.google.com/gke-nodepool"] = "default-pool"
    return labels


def _build_nodes(
    cloud: str, ident: ClusterIdentity, count: int, last_hours: float, as_of: datetime
) -> tuple[list[NodeSpec], list[NodeClaimSpec]]:
    nt = _NODE_TYPES[cloud]
    capacity = {"cpu": str(nt["cpu"]), "ephemeral-storage": nt["eph"], "memory": f"{nt['mem_ki']}Ki", "pods": str(nt["pods"])}
    allocatable = {"cpu": f"{nt['alloc_cpu_m']}m", "memory": f"{nt['alloc_mem_ki']}Ki", "pods": str(nt["pods"])}
    if nt["alloc_eph"] is not None:
        allocatable["ephemeral-storage"] = nt["alloc_eph"]
    nodes: list[NodeSpec] = []
    claims: list[NodeClaimSpec] = []
    for index in range(count):
        origin = "managed-pool" if index == 0 else "karpenter"
        claim = f"default-{_suffix(5, ident.resource_uuid, 'claim', str(index))}" if origin == "karpenter" else None
        name, provider_id = _node_names(cloud, ident, index, origin, claim)
        zone = _zone(cloud, ident.region, index)
        labels = _node_labels(cloud, ident, name, nt["type"], zone, origin)
        created = as_of - (timedelta(days=60) if index == 0 else timedelta(hours=3 + 5 * index))
        if cloud == "azure" and origin == "managed-pool":
            pool = "nodepool1"
        elif cloud == "gcp" and origin == "managed-pool":
            pool = "default-pool"
        elif origin == "karpenter":
            pool = "default"
        else:
            pool = f"{_slug(ident.name)}-ng"
        hours = round(min(float(_DAILY_HOURS), max(0.0, last_hours - _DAILY_HOURS * index)), 6)
        node_uid = _uid(ident.resource_uuid, "Node", name)
        nodes.append(NodeSpec(
            name=name, uid=node_uid, provider_id=provider_id, instance_type=nt["type"], zone=zone,
            region=ident.region, labels=_pairs(labels), annotations=(), taints=(),
            capacity=_pairs(capacity), allocatable=_pairs(allocatable),
            internal_ip=f"10.77.{_digest(ident.resource_uuid, 'ip', str(index)) % 250 + 1}."
                        f"{_digest(ident.resource_uuid, 'ipb', str(index)) % 250 + 2}",
            created_at=_iso(created), origin=origin, pool=pool, nodeclaim=claim, billed_hours_on_as_of_day=hours,
        ))
        if claim:
            claim_labels = {k: v for k, v in labels.items() if k != "kubernetes.io/hostname"}
            claim_labels.pop("kubernetes.io/os", None)
            claims.append(NodeClaimSpec(
                name=claim, uid=_uid(ident.resource_uuid, "NodeClaim", claim), nodepool="default", node_name=name,
                provider_id=provider_id, instance_type=nt["type"], zone=zone, labels=_pairs(claim_labels),
                capacity=_pairs(capacity), allocatable=_pairs(allocatable), created_at=_iso(created),
                conditions=tuple((c, "True") for c in ("Launched", "Registered", "Initialized", "Consolidatable", "Ready")),
            ))
    return nodes, claims


def _business_labels(namespace: str, mix: str, name: str) -> dict[str, str]:
    team = _TEAM[namespace]
    full = {"team": team, "environment": "production", "product": namespace, "department": _DEPARTMENT[team]}
    if mix == "full":
        return full
    if mix == "partial":
        # one workload per partial namespace stays without any business label
        if _digest(namespace, name) % 3 == 0:
            return {}
        return {k: full[k] for k in ("team", "environment")}
    return {}


def _containers(spec: tuple[Any, ...], image_ns: str, name: str) -> tuple[ContainerSpec, ...]:
    return tuple(
        ContainerSpec(name=c[0], image=f"registry.synthetic.invalid/{image_ns}/{name}:v1", cpu_request_m=c[1],
                      cpu_limit_m=c[2], mem_request_mi=c[3], mem_limit_mi=c[4])
        for c in spec
    )


def _workloads(cloud: str, ident: ClusterIdentity, as_of: datetime, replicas_cut: dict[str, int]) -> list[WorkloadSpec]:
    key = ident.resource_uuid
    out: list[WorkloadSpec] = []
    for ns, name, kind, replicas, cpu_m, mem_mi in _SYSTEM[cloud]:
        out.append(WorkloadSpec(
            uid=_uid(key, kind, ns, name), kind=kind, namespace=ns, name=name, replicas=replicas,
            labels=(), pod_labels=(("app.kubernetes.io/name", name),),
            containers=(ContainerSpec(_container_name(name), f"registry.synthetic.invalid/system/{name}:v1", cpu_m, None, mem_mi, None),),
            profile=_SYSTEM_PROFILE, created_at=_iso(as_of - timedelta(days=60)), system=True,
        ))
    for ns, name, kind, replicas, cspec, category, age in _APP_CATALOG:
        mix = LABEL_MIX[ns]
        business = _business_labels(ns, mix, name)
        labels = {"app.kubernetes.io/name": name, **business}
        out.append(WorkloadSpec(
            uid=_uid(key, kind, ns, name), kind=kind, namespace=ns, name=name,
            replicas=replicas_cut.get(name, replicas), labels=_pairs(business), pod_labels=_pairs(labels),
            containers=_containers(cspec, ns, name), profile=_PROFILES[category],
            created_at=_iso(as_of - timedelta(days=age)), system=False,
            schedule="0 2 * * *" if kind == "CronJob" else None,
            service_name=name if kind == "StatefulSet" else None,
            pvc_template="data" if kind == "StatefulSet" else None,
        ))
    return out


def _place(workloads: list[WorkloadSpec], nodes: list[NodeSpec]) -> list[tuple[WorkloadSpec, int, str]] | None:
    """First-fit placement honoring allocatable cpu/memory/pods; DaemonSets run on every node."""
    state: list[list[Any]] = []
    for node in nodes:
        alloc = dict(node.allocatable)
        state.append([node.name, int(alloc["cpu"].rstrip("m")), int(alloc["memory"].rstrip("Ki")) // 1024, int(alloc["pods"])])
    placed: list[tuple[WorkloadSpec, int, str]] = []
    daemon = [w for w in workloads if w.kind == "DaemonSet"]
    rest = sorted((w for w in workloads if w.kind != "DaemonSet"), key=lambda w: (-sum(c.cpu_request_m for c in w.containers), w.uid))
    for w in daemon:
        cpu = sum(c.cpu_request_m for c in w.containers)
        mem = sum(c.mem_request_mi for c in w.containers)
        for slot in state:
            slot[1] -= cpu
            slot[2] -= mem
            slot[3] -= 1
            placed.append((w, len([p for p in placed if p[0] is w]), slot[0]))
    for w in rest:
        cpu = sum(c.cpu_request_m for c in w.containers)
        mem = sum(c.mem_request_mi for c in w.containers)
        for ordinal in range(w.replicas):
            for slot in state:
                if slot[1] >= cpu and slot[2] >= mem and slot[3] >= 1:
                    slot[1] -= cpu
                    slot[2] -= mem
                    slot[3] -= 1
                    placed.append((w, ordinal, slot[0]))
                    break
            else:
                return None
    if any(slot[1] < 0 or slot[2] < 0 or slot[3] < 0 for slot in state):
        return None
    return placed


def build_cluster_content(
    estate: CanonicalEstate, cluster: Resource, *, seed: int, as_of: str, cloud: str | None = None
) -> ClusterContent:
    """Everything that runs inside ``cluster`` at ``as_of`` (ISO-8601 UTC)."""
    cloud = cloud or cluster.identity.provider
    moment = _parse(as_of)
    ident = _identity(cloud, cluster, estate)
    key = ident.resource_uuid
    days, price = _cost_days(estate, cluster, as_of)
    count, last_hours = _fleet_hours(days)
    nodes, claims = _build_nodes(cloud, ident, count, last_hours, moment)

    cuts: dict[str, int] = {}
    workloads = _workloads(cloud, ident, moment, cuts)
    placed = _place(workloads, nodes)
    while placed is None:
        candidates = [w for w in workloads if not w.system and w.kind == "Deployment" and cuts.get(w.name, w.replicas) > 1]
        if not candidates:
            raise ValueError("application workloads do not fit the billed node fleet")
        victim = max(candidates, key=lambda w: (cuts.get(w.name, w.replicas), w.name))
        cuts[victim.name] = cuts.get(victim.name, victim.replicas) - 1
        workloads = _workloads(cloud, ident, moment, cuts)
        placed = _place(workloads, nodes)

    namespaces = _namespaces(cloud, ident)
    replicasets: list[ReplicaSetSpec] = []
    jobs: list[JobSpec] = []
    pods: list[PodSpec] = []
    pvcs: list[PvcSpec] = []
    by_workload: dict[str, list[PodSpec]] = defaultdict(list)
    rs_of: dict[str, ReplicaSetSpec] = {}
    for w, ordinal, node_name in sorted(placed, key=lambda item: (item[0].namespace, item[0].name, item[1])):
        owner, pod_name, pvc_name = _owner_and_name(key, w, ordinal, node_name, moment, replicasets, jobs, rs_of)
        pod = PodSpec(
            uid=_uid(key, "Pod", w.namespace, pod_name), name=pod_name, namespace=w.namespace, workload_uid=w.uid,
            owner=owner, node_name=node_name, labels=w.pod_labels, containers=w.containers, phase="Running",
            created_at=w.created_at, pvc_name=pvc_name,
        )
        pods.append(pod)
        by_workload[w.uid].append(pod)
        if pvc_name:
            pvcs.append(PvcSpec(
                uid=_uid(key, "PersistentVolumeClaim", w.namespace, pvc_name), name=pvc_name, namespace=w.namespace,
                storage_class=_storage_class(cloud), request_gi=10, workload_uid=w.uid,
                volume_name=f"pvc-{_uid(key, 'PersistentVolume', w.namespace, pvc_name)}",
            ))

    hpas, pdbs = _hpa_pdb(key, workloads, by_workload)
    vpas = _vpas(key, workloads, moment)
    pools, classes = _karpenter_objects(cloud, ident, nodes, moment)
    events = _events(key, cloud, pods, nodes, claims, workloads, moment)
    return ClusterContent(
        identity=ident, as_of=_iso(moment), seed=seed, namespaces=tuple(namespaces),
        workloads=tuple(sorted(workloads, key=lambda w: (w.namespace, w.name))),
        replicasets=tuple(sorted(replicasets, key=lambda r: (r.namespace, r.name))),
        jobs=tuple(jobs), pods=tuple(pods), nodes=tuple(nodes), nodepools=tuple(pools), nodeclasses=tuple(classes),
        nodeclaims=tuple(claims), pvcs=tuple(pvcs), hpas=tuple(hpas), pdbs=tuple(pdbs), vpas=tuple(vpas),
        events=tuple(events), cost_days=days, unit_price_usd_per_node_hour=str(price),
        control_plane_fee_usd_per_day="0",
    )


def _storage_class(cloud: str) -> str:
    return {"aws": "gp2", "azure": "managed-csi", "gcp": "standard-rwo"}[cloud]


def _namespaces(cloud: str, ident: ClusterIdentity) -> list[NamespaceSpec]:
    out = []
    for name in _SYSTEM_NAMESPACES[cloud]:
        out.append(NamespaceSpec(name, _uid(ident.resource_uuid, "Namespace", name),
                                 (("kubernetes.io/metadata.name", name),), True))
    for name, mix in sorted(LABEL_MIX.items()):
        labels = {"kubernetes.io/metadata.name": name}
        if mix == "ns_only":
            team = _TEAM[name]
            labels.update({"team": team, "environment": "production", "product": name, "department": _DEPARTMENT[team]})
        out.append(NamespaceSpec(name, _uid(ident.resource_uuid, "Namespace", name), _pairs(labels), False))
    return out


def _owner_and_name(
    key: str, w: WorkloadSpec, ordinal: int, node: str, moment: datetime,
    replicasets: list[ReplicaSetSpec], jobs: list[JobSpec], rs_of: dict[str, ReplicaSetSpec],
) -> tuple[OwnerRef, str, str | None]:
    if w.kind == "Deployment":
        rs = rs_of.get(w.uid)
        if rs is None:
            tmpl = _suffix(10, key, "rs", w.namespace, w.name)
            rs = ReplicaSetSpec(_uid(key, "ReplicaSet", w.namespace, f"{w.name}-{tmpl}"), f"{w.name}-{tmpl}",
                                w.namespace, w.uid, tmpl, w.replicas)
            rs_of[w.uid] = rs
            replicasets.append(rs)
        return (OwnerRef("apps/v1", "ReplicaSet", rs.name, rs.uid),
                f"{rs.name}-{_suffix(5, key, 'pod', w.name, str(ordinal))}", None)
    if w.kind == "StatefulSet":
        return OwnerRef("apps/v1", "StatefulSet", w.name, w.uid), f"{w.name}-{ordinal}", f"{w.pvc_template}-{w.name}-{ordinal}"
    if w.kind == "DaemonSet":
        return OwnerRef("apps/v1", "DaemonSet", w.name, w.uid), f"{w.name}-{_suffix(5, key, 'ds', w.name, node)}", None
    stamp = int(moment.replace(hour=2, minute=0, second=0, microsecond=0).timestamp() // 60)
    job_name = f"{w.name}-{stamp}"
    job = JobSpec(_uid(key, "Job", w.namespace, job_name), job_name, w.namespace, w.uid,
                  _iso(moment.replace(hour=2, minute=0, second=0, microsecond=0)))
    if all(j.uid != job.uid for j in jobs):
        jobs.append(job)
    return OwnerRef("batch/v1", "Job", job.name, job.uid), f"{job_name}-{_suffix(5, key, 'job', w.name)}", None


def _hpa_pdb(key: str, workloads: list[WorkloadSpec], pods: dict[str, list[PodSpec]]) -> tuple[list[HpaSpec], list[PdbSpec]]:
    hpas, pdbs = [], []
    for w in workloads:
        if w.name in ("payments-api", "checkout-web"):
            current = len(pods[w.uid])
            hpas.append(HpaSpec(_uid(key, "HorizontalPodAutoscaler", w.namespace, w.name), w.name, w.namespace, w.uid,
                                1, 4, 70, current, current, 40 + _digest(w.uid) % 20))
        if w.name in ("payments-api", "auth-service"):
            count = len(pods[w.uid])
            pdbs.append(PdbSpec(_uid(key, "PodDisruptionBudget", w.namespace, w.name), w.name, w.namespace, w.uid,
                                1, count, count))
    return hpas, pdbs


_VPA_CONDITIONS = {
    "ok": (("RecommendationProvided", "True", "Recommendation provided"),),
    "low": (("RecommendationProvided", "True", "Recommendation provided"), ("LowConfidence", "True", "Not enough history")),
    "fetching": (("RecommendationProvided", "True", "Recommendation provided"),
                 ("FetchingHistory", "True", "Fetching history")),
}


def _pct(values: list[int], quantile: float) -> int:
    """Nearest-rank percentile of an ascending list."""
    return values[min(len(values) - 1, int(quantile * len(values)))]


def _vpas(key: str, workloads: list[WorkloadSpec], moment: datetime) -> list[VpaSpec]:
    out = []
    for w in workloads:
        if w.system or w.kind not in ("Deployment", "StatefulSet") or w.name in ("notifier", "ingest-worker"):
            continue
        samples = [moment - timedelta(hours=h) for h in range(1, 24 * 7 + 1)]
        recs = []
        for c in w.containers:
            cpu = sorted(usage_at(w, c, t)[0] for t in samples)
            mem = sorted(usage_at(w, c, t)[1] for t in samples)
            tcpu, tmem = max(10, _round(_pct(cpu, 0.9) * 1.15)), max(16, _round(_pct(mem, 0.9) * 1.15))
            recs.append(VpaRecommendation(
                c.name, tcpu, max(10, _round(_pct(cpu, 0.5) * 0.9)), _round(_pct(cpu, 0.99) * 1.3), tcpu,
                tmem, max(16, _round(_pct(mem, 0.5) * 0.9)), _round(_pct(mem, 0.99) * 1.3), tmem))
        age_days = (moment - _parse(w.created_at)).days
        cond = "low" if age_days < 7 else ("fetching" if w.profile.category == CATEGORY_UNDERSIZED else "ok")
        out.append(VpaSpec(_uid(key, "VerticalPodAutoscaler", w.namespace, w.name), w.name, w.namespace, w.uid,
                           "Off", tuple(recs), _VPA_CONDITIONS[cond]))
    return out


def _karpenter_objects(
    cloud: str, ident: ClusterIdentity, nodes: list[NodeSpec], moment: datetime
) -> tuple[list[NodePoolSpec], list[NodeClassSpec]]:
    kind, group, version, spec = _NODECLASS[cloud]
    key = ident.resource_uuid
    created = _iso(moment - timedelta(days=30))
    klass = NodeClassSpec(kind, group, version, "default", _uid(key, kind, "default"), spec, created,
                          tuple((c, "True", c) for c in _NODECLASS_CONDITIONS[cloud]))
    karp = [n for n in nodes if n.origin == "karpenter"]
    cpu = sum(int(dict(n.capacity)["cpu"]) for n in karp)
    mem = sum(int(dict(n.capacity)["memory"].rstrip("Ki")) for n in karp)
    nt = _NODE_TYPES[cloud]
    requirements = (
        ("karpenter.sh/capacity-type", "In", ("on-demand",)),
        ("kubernetes.io/arch", "In", ("amd64",)),
        ("node.kubernetes.io/instance-type", "In", (nt["type"],)),
    )
    pool = NodePoolSpec(
        name="default", uid=_uid(key, "NodePool", "default"), node_class_kind=kind, node_class_group=group,
        node_class_name="default", requirements=requirements, limits=(("cpu", "16"), ("memory", "64Gi")),
        labels=(), created_at=created, nodes=len(karp),
        resources=_pairs({"cpu": str(cpu), "memory": f"{mem}Ki", "nodes": str(len(karp)),
                          "pods": str(len(karp) * nt["pods"])}),
        conditions=tuple((c, "True", c) for c in ("ValidationSucceeded", "NodeClassReady", "NodeRegistrationHealthy", "Ready")),
    )
    return [pool], [klass]


def _events(key: str, cloud: str, pods: list[PodSpec], nodes: list[NodeSpec], claims: list[NodeClaimSpec],
            workloads: list[WorkloadSpec], moment: datetime) -> list[EventSpec]:
    out: list[EventSpec] = []
    when = _iso(moment - timedelta(minutes=30))
    for pod in pods:
        if pod.namespace in ("kube-system", "gmp-system"):
            continue
        out.append(EventSpec(_uid(key, "Event", pod.uid, "Scheduled"), pod.namespace, "Scheduled",
                             f"Successfully assigned {pod.namespace}/{pod.name} to {pod.node_name}", "Normal", "Pod",
                             pod.name, pod.uid, "default-scheduler", pod.created_at, 1))
    for claim in claims:
        for reason in ("Launched", "Registered", "Initialized"):
            out.append(EventSpec(_uid(key, "Event", claim.uid, reason), "", reason, f"NodeClaim {claim.name} {reason.lower()}",
                                 "Normal", "NodeClaim", claim.name, claim.uid, "karpenter", claim.created_at, 1))
    for node in nodes:
        out.append(EventSpec(_uid(key, "Event", node.uid, "NodeReady"), "", "NodeReady", f"Node {node.name} status is now: NodeReady",
                             "Normal", "Node", node.name, node.uid, "kubelet", node.created_at, 1))
    for w in workloads:
        if w.kind == "Deployment" and not w.system:
            out.append(EventSpec(_uid(key, "Event", w.uid, "ScalingReplicaSet"), w.namespace, "ScalingReplicaSet",
                                 f"Scaled up replica set {w.name} to {w.replicas}", "Normal", "Deployment", w.name, w.uid,
                                 "deployment-controller", when, 1))
    return sorted(out, key=lambda e: e.uid)
