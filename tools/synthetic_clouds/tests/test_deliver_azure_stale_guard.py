"""The Azure delivery refuses a billing artifact that names a cluster nobody publishes.

SIM-K8S-F3. On Azure the cluster of a cluster-scoped cost line is named by the node
resource group scope ("MC_<rg>_<cluster>_<location>") and by the cluster tag. The HML
had carried the name the estate published before SIM-K8S-F1 (FR-D3 was retired on
2026-12-16): "aks_cluster-0043_FINAL_v2" and the other off-standard forms. A cost
whose cluster name no cluster publishes cannot be attributed to a cluster, so the
delivery refuses it and the day is regenerated instead of published.

The name the estate publishes is the one
tools.synthetic_clouds.generate.naming.resource_name builds ("aks-cluster-0043").
"""
from __future__ import annotations

import json

import pytest

from tools.synthetic_clouds.deliver import cluster_names

#: The name the estate publishes for the AKS cluster.
PUBLISHED = "aks-cluster-0043"

#: The names the estate carried before SIM-K8S-F1.
STALE_NAMES = (
    "aks_cluster-0043",
    "aks_cluster-0043_FINAL_v2",
    "aks_cluster-0043 (do not delete)",
    "TEMP-aks_cluster-0043",
)


def _scope(cluster: str) -> str:
    """The ARM id of the node resource group of an AKS cluster."""
    return (
        "/subscriptions/61a34ffc-2128-56dd-b7ac-46c52a64fb77"
        f"/resourceGroups/MC_sub-01_{cluster}_westeurope"
    )


@pytest.mark.parametrize("name", STALE_NAMES)
def test_a_stale_cluster_name_is_refused(name: str) -> None:
    """Every shape the estate carried before SIM-K8S-F1 is refused."""
    problems = cluster_names.azure_artifact_problems([{"ResourceId": _scope(name)}])
    assert problems, name
    assert name in problems[0]


def test_the_published_cluster_name_has_no_problem() -> None:
    """The name the API publishes is the one the delivery accepts."""
    assert cluster_names.azure_artifact_problems([{"ResourceId": _scope(PUBLISHED)}]) == []


def test_a_cluster_tag_with_a_stale_name_is_refused() -> None:
    """The tag is the other shape that names the cluster."""
    row = {"Tags": json.dumps([["aks-cluster-name", "aks_cluster-0043_FINAL_v2"]])}
    problems = cluster_names.azure_artifact_problems([row])
    assert problems
    assert "aks_cluster-0043_FINAL_v2" in problems[0]


def test_a_row_without_a_cluster_name_is_not_a_problem() -> None:
    """A cost line that names no cluster is not the guard's business."""
    row = {"ResourceId": "/subscriptions/x/resourceGroups/rg-01/providers/Microsoft.Compute/virtualMachines/vm-01"}
    assert cluster_names.azure_artifact_problems([row]) == []
