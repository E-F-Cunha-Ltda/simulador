"""The azure-sim refuses a bundle that names a cluster nobody publishes (SIM-K8S-F3).

The bundle mounted on the host (sim-k8s-state) is an artifact: a build older than
SIM-K8S-F1 wrote the off-standard cluster name ("aks_cluster-0043_FINAL_v2"), and the
Cost Management answer for its node resource group would publish the cost of a cluster
that does not exist. The loader refuses it, so the bundle is regenerated.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from azure_sim import k8s_bundle

#: The name the estate publishes for the AKS cluster.
PUBLISHED = "aks-cluster-0043"

#: The name the estate carried before SIM-K8S-F1.
OFF_STANDARD = "aks_cluster-0043_FINAL_v2"


def _bundle(path: Path, name: str) -> Path:
    document = {
        "content": {
            "identity": {
                "cloud": "azure",
                "name": name,
                "scope_id": "sub-01",
                "native_scope": "61a34ffc-2128-56dd-b7ac-46c52a64fb77",
                "resource_group": "rg-01",
                "node_resource_group": f"MC_sub-01_{name}_westeurope",
                "region": "westeurope",
                "kubernetes_version": "v1.36.5",
            },
            "nodes": [],
            "cost_days": [],
        }
    }
    path.write_text(json.dumps(document), encoding="utf-8")
    return path


def test_the_published_cluster_name_is_accepted(tmp_path: Path) -> None:
    """The name the API publishes is the one the loader accepts."""
    cluster = k8s_bundle.load(str(_bundle(tmp_path / "bundle.json", PUBLISHED)))
    assert cluster.name == PUBLISHED
    assert cluster.node_resource_group == f"MC_sub-01_{PUBLISHED}_westeurope"


def test_an_off_standard_cluster_name_is_refused(tmp_path: Path) -> None:
    """The name the estate carried before SIM-K8S-F1 is refused."""
    with pytest.raises(ValueError) as erro:
        k8s_bundle.load(str(_bundle(tmp_path / "bundle.json", OFF_STANDARD)))
    assert OFF_STANDARD in str(erro.value)
