"""Shape of the per-cloud cluster content (model + builder)."""
from __future__ import annotations

import dataclasses
import re

import pytest

from tools.synthetic_clouds.generate.k8s_content import HML_ACCOUNTS, LABEL_MIX, select_cluster
from tools.synthetic_clouds.model import kubernetes as m
from tools.synthetic_clouds.tests.k8s_content_support import AS_OF, CLOUDS, content_for, estate_for

PROVIDER_ID = {
    "aws": re.compile(r"^aws:///[a-z0-9-]+[a-z]/i-[0-9a-f]{17}$"),
    "azure": re.compile(r"^azure:///subscriptions/[0-9a-f-]{36}/resourceGroups/mc_[^/]+/providers/Microsoft\.Compute/"
                        r"(virtualMachineScaleSets/[^/]+/virtualMachines/\d+|virtualMachines/[^/]+)$"),
    "gcp": re.compile(r"^gce://[^/]+/[a-z0-9-]+-[a-z]/[^/]+$"),
}


def _labels(pairs: tuple[tuple[str, str], ...]) -> dict[str, str]:
    return dict(pairs)


@pytest.mark.parametrize("cloud", CLOUDS)
def test_selection_is_deterministic_and_belongs_to_the_hml_account(cloud: str) -> None:
    estate = estate_for(cloud)
    first = select_cluster(estate, HML_ACCOUNTS[cloud], cloud)
    assert first.identity.uuid == select_cluster(estate, HML_ACCOUNTS[cloud], cloud).identity.uuid
    assert content_for(cloud).identity.resource_uuid == first.identity.uuid


@pytest.mark.parametrize("cloud", CLOUDS)
def test_every_model_dataclass_is_frozen(cloud: str) -> None:
    for name in dir(m):
        obj = getattr(m, name)
        if dataclasses.is_dataclass(obj):
            assert getattr(obj, "__dataclass_params__").frozen, name  # noqa: B009
    assert "ClusterContent" not in {f.name for f in dataclasses.fields(type(estate_for(cloud)))}


@pytest.mark.parametrize("cloud", CLOUDS)
def test_namespaces_and_workload_kinds(cloud: str) -> None:
    content = content_for(cloud)
    apps = [ns for ns in content.namespaces if not ns.system]
    assert len(apps) >= 8
    assert {ns.name for ns in apps} == set(LABEL_MIX)
    kinds = {w.kind for w in content.workloads}
    assert kinds == set(m.WORKLOAD_KINDS)
    assert any(ns.name == "kube-system" for ns in content.namespaces)


@pytest.mark.parametrize("cloud", CLOUDS)
def test_nodes_use_the_captured_provider_id_and_label_formats(cloud: str) -> None:
    content = content_for(cloud)
    assert len(content.nodes) >= 2
    for node in content.nodes:
        assert PROVIDER_ID[cloud].match(node.provider_id), node.provider_id
        labels = _labels(node.labels)
        assert labels["node.kubernetes.io/instance-type"] == node.instance_type
        assert labels["topology.kubernetes.io/zone"] == node.zone
        assert node.taints == ()
    if cloud == "azure":
        assert content.identity.node_resource_group and content.identity.node_resource_group.startswith("MC_")
        assert all("/resourceGroups/mc_" in n.provider_id for n in content.nodes)  # lowercase mc_
        assert re.match(r"^[a-z0-9-]+-[1-3]$", content.nodes[0].zone)
    if cloud == "gcp":
        assert re.match(r"^[a-z0-9-]+-[ab]$", content.nodes[0].zone)
    managed = [n for n in content.nodes if n.origin == "managed-pool"]
    karp = [n for n in content.nodes if n.origin == "karpenter"]
    assert managed and karp
    for n in karp:
        labels = _labels(n.labels)
        assert labels["karpenter.sh/nodepool"] == "default"
        assert labels["karpenter.sh/capacity-type"] == "on-demand"
    for n in managed:
        assert "karpenter.sh/nodepool" not in _labels(n.labels)


@pytest.mark.parametrize("cloud", CLOUDS)
def test_unverified_labels_are_not_emitted(cloud: str) -> None:
    keys = {k for n in content_for(cloud).nodes for k, _ in n.labels}
    assert not keys & {"kubernetes.azure.com/scalesetpriority", "kubernetes.azure.com/priority",
                       "cloud.google.com/gke-spot", "cloud.google.com/gke-provisioning",
                       "topology.k8s.aws/zone-id", "goldilocks.fairwinds.com/enabled"}
    assert not any(k.startswith("karpenter.azure.com/sku-") for k in keys)


@pytest.mark.parametrize("cloud", CLOUDS)
def test_karpenter_objects_use_the_clouds_own_nodeclass_and_list_conditions(cloud: str) -> None:
    content = content_for(cloud)
    (pool,) = content.nodepools
    (klass,) = content.nodeclasses
    expected = {"aws": ("EC2NodeClass", "v1"), "azure": ("AKSNodeClass", "v1beta1"), "gcp": ("GCENodeClass", "v1alpha1")}
    assert (klass.kind, klass.version) == expected[cloud]
    assert pool.node_class_kind == klass.kind and "KWOK" not in pool.node_class_kind
    assert isinstance(pool.conditions, tuple) and len(pool.conditions) == 4
    assert pool.nodes == len(content.nodeclaims)
    assert {c.node_name for c in content.nodeclaims} == {n.name for n in content.nodes if n.nodeclaim}


@pytest.mark.parametrize("cloud", CLOUDS)
def test_vpa_hpa_pdb_pvc_and_cronjob(cloud: str) -> None:
    content = content_for(cloud)
    assert content.vpas and content.hpas and content.pdbs and content.pvcs and content.jobs
    reasons = {c[0] for v in content.vpas for c in v.conditions}
    assert {"RecommendationProvided", "LowConfidence", "FetchingHistory"} <= reasons
    for v in content.vpas:
        assert v.update_mode == "Off"
        for r in v.recommendations:
            assert r.lower_cpu_m <= r.target_cpu_m <= r.upper_cpu_m
            assert r.lower_mem_mi <= r.target_mem_mi <= r.upper_mem_mi
    names = {w.name for w in content.workloads}
    assert {"orders-db", "nightly-aggregate"} <= names


def test_deterministic_ids_survive_a_second_build() -> None:
    from tools.synthetic_clouds.generate.k8s_content import build_cluster_content

    estate = estate_for("gcp")
    cluster = select_cluster(estate, HML_ACCOUNTS["gcp"], "gcp")
    again = build_cluster_content(estate, cluster, seed=123, as_of=AS_OF, cloud="gcp")
    assert again == content_for("gcp")
