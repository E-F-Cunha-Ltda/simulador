"""The cluster names a delivery may publish: only the names the cloud publishes.

SIM-K8S-F3. The billing that reaches the CloudPilot names the cluster of every
cluster-scoped cost line (the AWS-generated tag "aws:eks:cluster-name", and the
"MC_<rg>_<cluster>_<location>" node resource group scope on Azure). Those names are
read by the consumer, so a name the provider would never accept -- or a name that no
cluster publishes -- makes the cost unattributable.

The published name of a cluster is NOT a second rule: it is what
tools.synthetic_clouds.generate.naming.resource_name builds for that resource type and
index ("eks-cluster-0171", "aks-cluster-0043", "gke-cluster-0077"). This module is the
ONE place that decides whether a name is a published one, so the delivery (AWS, Azure)
and the emulators (the Azure export) judge by the same rule the generator writes by.

The names this refuses are the ones the estate carried before SIM-K8S-F1 (FR-D3 was
retired on 2026-12-16): the legacy underscore form ("eks_cluster-0171") and the
decorations of the off-standard rule ("TEMP-eks_cluster-0081",
"prodeks_cluster-0171COPY", "eks_cluster-0021_FINAL_v2",
"eks_cluster-0201 (do not delete)").
"""
from __future__ import annotations

import json
import re
from collections.abc import Iterable

from tools.synthetic_clouds.generate.naming import resource_name

#: The resource types whose name identifies a Kubernetes cluster.
EKS_CLUSTER_TYPE = "eks_cluster"
AKS_CLUSTER_TYPE = "aks_cluster"
GKE_CLUSTER_TYPE = "gke_cluster"

#: The AWS-generated cost allocation tag that names the EKS cluster of a cost line
#: (render/aws_cluster_tag.py cites the source of the tag).
EKS_CLUSTER_NAME_TAG = "aws:eks:cluster-name"

#: The Azure node resource group of an AKS cluster: "MC_<rg>_<cluster>_<location>"
#: (generate/k8s_content.py builds it; the Cost Management API answers it). The
#: cluster name is everything between the resource group and the location, because
#: the cluster name itself may carry underscores ("aks_cluster-0043_FINAL_v2" -- the
#: off-standard form the estate carried before SIM-K8S-F1).
_AKS_NODE_SCOPE = re.compile(r"^MC_(?P<group>[^_]+)_(?P<cluster>.+)_(?P<location>[^_]+)$", re.IGNORECASE)


def is_published_cluster_name(resource_type: str, value: str) -> bool:
    """True when "value" is the name the estate publishes for that cluster type.

    The name is the one resource_name builds, so a name that is not the published one
    -- the legacy underscore form, a decorated off-standard name, or the name of a
    cluster that does not exist -- is refused.
    """
    _, _, index = value.rpartition("-")
    if not index.isdigit():
        return False
    return resource_name(resource_type, int(index)) == value


def aks_cluster_name_from_scope(scope: str) -> str | None:
    """The AKS cluster name inside a node resource group scope, or None.

    The scope is the last segment of the ARM id
    (".../resourceGroups/MC_<rg>_<cluster>_<location>"), and the cluster name is the
    segment between the resource group and the location.
    """
    segment = scope.rstrip("/").rsplit("/", 1)[-1]
    match = _AKS_NODE_SCOPE.match(segment)
    return match.group("cluster") if match else None


def tag_pairs(raw: object) -> list[tuple[str, str]]:
    """The (key, value) pairs of a FOCUS "Tags" cell (a JSON list of pairs)."""
    if isinstance(raw, (list, tuple)):
        pairs: object = raw
    elif isinstance(raw, str) and raw:
        try:
            decoded = json.loads(raw)
        except ValueError:
            return []
        pairs = decoded
    else:
        return []
    if not isinstance(pairs, (list, tuple)):
        return []
    out: list[tuple[str, str]] = []
    for pair in pairs:
        if isinstance(pair, (list, tuple)) and len(pair) == 2:
            out.append((str(pair[0]), str(pair[1])))
    return out


def azure_artifact_problems(rows: Iterable[dict[str, object]]) -> list[str]:
    """Why the Azure billing rows of a day must not be delivered (empty: deliverable).

    Two shapes carry a cluster name on Azure: the node resource group scope of the
    cost line ("MC_<rg>_<cluster>_<location>") and a cluster tag. Both must name a
    cluster the estate publishes.
    """
    problems: list[str] = []
    for row in rows:
        for field in ("ResourceId", "resource_id", "InstanceId", "instance_id", "scope"):
            value = str(row.get(field) or "")
            if not value:
                continue
            name = aks_cluster_name_from_scope(value)
            if name and not is_published_cluster_name(AKS_CLUSTER_TYPE, name):
                problems.append(
                    f"{field} {value!r} names the AKS cluster {name!r}, which is not a published cluster name"
                )
        for key, value in tag_pairs(row.get("Tags") or row.get("tags")):
            if "aks" in key.lower() and "cluster" in key.lower():
                if not is_published_cluster_name(AKS_CLUSTER_TYPE, value):
                    problems.append(
                        f"tag {key!r} names the AKS cluster {value!r}, which is not a published cluster name"
                    )
    return problems


__all__ = [
    "AKS_CLUSTER_TYPE",
    "EKS_CLUSTER_NAME_TAG",
    "EKS_CLUSTER_TYPE",
    "GKE_CLUSTER_TYPE",
    "aks_cluster_name_from_scope",
    "azure_artifact_problems",
    "is_published_cluster_name",
    "tag_pairs",
]
