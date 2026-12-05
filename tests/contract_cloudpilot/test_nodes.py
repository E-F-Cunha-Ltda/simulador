"""Nodes tab (``?tab=nodes``): add-on detection, Karpenter objects and metrics, node inventory, NAP signals."""

from __future__ import annotations

import asyncio
import json
from typing import Any

import pytest

from . import _stack
from .conftest import CLOUDS, Contract

#: Where each cloud's Karpenter lives (captured; FEAT-002/003): EKS kube-system, GKE karpenter-system, AKS none (NAP).
KARPENTER_NS = {"aws": "kube-system", "azure": "kube-system", "gcp": "karpenter-system"}
PROVIDER_ADDON = {"aws": "karpenter_aws", "azure": "aks_nap", "gcp": "karpenter_gcp"}


def _account_client(contract: Contract, cloud: str) -> Any:
    """The provider's own Azure/GCP client of the seeded account (what the NAP readers receive)."""
    from sqlalchemy import select

    from app.models.cloud_account import CloudAccount
    from app.models.k8s_finops import K8sFinOpsConfig
    from app.services.k8s_finops.providers.azure import AzureCostProvider
    from app.services.k8s_finops.providers.gcp import GCPCostProvider

    async def go(db: Any) -> Any:
        config = (await db.execute(select(K8sFinOpsConfig))).scalar_one()
        account = (await db.execute(select(CloudAccount).where(CloudAccount.id == contract.seed.accounts[cloud]))).scalar_one()
        provider = AzureCostProvider(config, db=db) if cloud == "azure" else GCPCostProvider(config, db=db)
        return await (provider._get_azure_client(account) if cloud == "azure" else provider._get_gcp_client(account))

    return contract.run(go)


@pytest.mark.parametrize("cloud", CLOUDS)
def test_karpenter_nodepools_nodeclaims_and_nodeclass(contract: Contract, cloud: str) -> None:
    from app.services.k8s_finops.addons.karpenter.reader import KarpenterReader

    content = contract.bundles[cloud]["content"]
    pool, claim, klass = content["nodepools"][0], content["nodeclaims"][0], content["nodeclasses"][0]

    async def read(api: Any) -> tuple[Any, Any, Any]:
        reader = KarpenterReader(api, namespace=KARPENTER_NS[cloud])
        return await reader.list_nodepools(), await reader.list_nodeclaims(), await reader.list_node_classes(PROVIDER_ADDON[cloud])

    pools, claims, classes = contract.read(cloud, read)
    by_name = {p.name: p for p in pools}
    # The fidelity pool of the estate and the KWOK lab pool (D2: both coexist; the lab one is the declared divergence).
    assert set(by_name) == {pool["name"], "kwok-lab"}
    seen = by_name[pool["name"]]
    assert (seen.node_class_kind, seen.node_class_name, seen.node_class_group) == (
        pool["node_class_kind"], pool["node_class_name"], pool["node_class_group"])
    assert (seen.limits.cpu, seen.limits.memory) == tuple(dict(pool["limits"])[k] for k in ("cpu", "memory"))
    reqs = {key: values for key, _op, values in pool["requirements"]}
    assert seen.capacity_types == tuple(reqs["karpenter.sh/capacity-type"])
    assert seen.architectures == tuple(reqs["kubernetes.io/arch"])
    assert by_name["kwok-lab"].node_class_kind == "KWOKNodeClass"
    fidelity_claims = [c for c in claims if c.node_pool == pool["name"]]
    assert [c.name for c in fidelity_claims] == [claim["name"]]
    got = fidelity_claims[0]
    labels = dict(claim["labels"])
    assert (got.instance_type, got.zone, got.capacity_type) == (claim["instance_type"], claim["zone"], labels["karpenter.sh/capacity-type"])
    assert got.ready is True
    assert [(c.kind, c.name) for c in classes if c.name == klass["name"]] == [(klass["kind"], klass["name"])]


@pytest.mark.parametrize("cloud", CLOUDS)
def test_karpenter_metrics_through_the_real_service_proxy(contract: Contract, cloud: str, caplog: pytest.LogCaptureFixture) -> None:
    """EKS/GKE: the apiserver's Service proxy reaches the shim (D1). AKS: no Service exists (NAP), the product degrades.

    FINDING A13 (asserted): ``metrics_source._read_service_proxy`` calls ``ApiClient.call_api(..., _preload_content=
    False)``, a keyword the kubernetes client 37 no longer accepts (CloudPilot venv 37.0.1, uv.lock 37.0.3; the
    positional layout changed between 36 and 37, cluster_api.py says so). The product therefore reports
    ``service_proxy_unreachable`` on EVERY cloud. The simulator side is proven by the same apiserver path through the
    product's client library (``connect_get_namespaced_service_proxy_with_path``) parsed by the product's OWN
    ``parse_prom_text`` + ``build_metrics``.
    """
    from kubernetes import client

    from app.services.k8s_finops.addons.karpenter.metrics_source import (
        KarpenterMetricsSource,
        MetricsIntegration,
        build_metrics,
    )
    from app.services.k8s_finops.addons.karpenter.prom_text import parse_prom_text

    integration = MetricsIntegration(metrics_source="service_proxy", karpenter_service_ref=f"{KARPENTER_NS[cloud]}/karpenter")

    async def read(api: Any) -> tuple[Any, Any]:
        product = await KarpenterMetricsSource(api_client=api, integration=integration).read()
        try:
            body = await asyncio.to_thread(
                client.CoreV1Api(api).connect_get_namespaced_service_proxy_with_path,
                "karpenter:http-metrics", KARPENTER_NS[cloud], "metrics",
            )
        except client.exceptions.ApiException as exc:
            body = exc
        return product, body

    product, body = contract.read(cloud, read)
    assert product.unavailable_reason == "service_proxy_unreachable", product
    if cloud == "azure":
        # Documented limit: the AKS has no karpenter Service (captured): the apiserver answers 404.
        assert isinstance(body, Exception) and getattr(body, "status", None) == 404
        return
    assert "_preload_content" in caplog.text
    metrics = build_metrics(parse_prom_text(str(body)), source="service_proxy")
    pool = contract.bundles[cloud]["content"]["nodepools"][0]
    assert metrics.unavailable_reason is None
    assert metrics.nodes_by_nodepool.get(pool["name"]) == pool["nodes"]
    assert metrics.nodes_by_capacity_type.get("on-demand", 0) >= pool["nodes"]
    assert metrics.cluster_state_synced is True


def test_prometheus_mode_only_with_the_ssrf_guard_stubbed(contract: Contract, monkeypatch: pytest.MonkeyPatch) -> None:
    """Documented limit: ``validate_outbound_endpoint`` (cluster_api.py:451) refuses every private address, so the
    prometheus mode cannot reach the shim in HML. Exercised here with the guard replaced, in this test only, and the
    product's REAL scrape (``build_prometheus_http_get``) through the front (which substitutes the cluster token)."""
    from app.services.k8s_finops import cluster_api
    from app.services.k8s_finops.addons.karpenter import metrics_source

    host = json.loads((_stack.STATE / "front" / "hosts.json").read_text(encoding="utf-8"))["aws"]
    url = f"https://{host}/api/v1/namespaces/kube-system/services/karpenter:http-metrics/proxy/metrics"
    with pytest.raises(cluster_api.EndpointNotAllowedError):  # the real guard: the name resolves to loopback here
        cluster_api.validate_outbound_endpoint(url)
    monkeypatch.setattr(metrics_source, "validate_outbound_endpoint", lambda _url: None)
    integration = metrics_source.MetricsIntegration(metrics_source="prometheus", metrics_endpoint=url)
    source = metrics_source.KarpenterMetricsSource(integration=integration, http_get=metrics_source.build_prometheus_http_get(endpoint=url))
    metrics = contract.run_plain(source.read())
    assert metrics.unavailable_reason is None, metrics
    assert metrics.nodes_by_nodepool.get("default") == contract.bundles["aws"]["content"]["nodepools"][0]["nodes"]

@pytest.mark.parametrize("cloud", CLOUDS)
def test_node_inventory_groups_by_pool_capacity_type_instance_type_zone(contract: Contract, cloud: str) -> None:
    from app.services.k8s_finops.addons.nodes.inventory import aggregate_pod_requests, normalize_node
    from app.services.k8s_finops.cluster_api import read_cluster_nodes, read_cluster_pods

    async def read(api: Any) -> tuple[list[Any], list[Any]]:
        return await read_cluster_nodes(api), await read_cluster_pods(api)

    nodes, pods = contract.read(cloud, read)
    requests = aggregate_pod_requests(pods)
    rows = {r.node_name: r for r in (normalize_node(n, requested=requests.get(n["metadata"]["name"])) for n in nodes)}
    for node in contract.bundles[cloud]["content"]["nodes"]:
        row = rows[node["name"]]
        labels = dict(node["labels"])
        assert row.node_pool == node["pool"], (row, node["pool"])
        assert row.instance_type == node["instance_type"]
        assert row.zone == labels["topology.kubernetes.io/zone"]
        assert row.cpu_allocatable_millicores is not None and row.cpu_requested_millicores
    claim = contract.bundles[cloud]["content"]["nodeclaims"][0]
    # The seeded Karpenter node keeps the REAL providerID format of its cloud (aws:///, azure:///, gce://).
    assert rows[claim["node_name"]].provider_id == claim["provider_id"]
    # Documented divergence (D2): nodes Karpenter-KWOK creates for kwok-lab carry providerID kwok:// (none while idle).
    assert all(r.provider_id.startswith("kwok://") for r in rows.values() if r.node_pool == "kwok-lab")


def test_aks_nap_state_from_the_arm_node_provisioning_profile(contract: Contract) -> None:
    from app.services.k8s_finops.addons.aks_nap import read_aks_nap_signal

    client = _account_client(contract, "azure")
    signal = contract.run_plain(read_aks_nap_signal(client, resource_id=contract.seed.clusters["azure"]))
    assert signal is not None and signal.enabled and signal.mode == "Auto"


def test_gke_nap_from_autoscaling_enable_node_autoprovisioning(contract: Contract) -> None:
    from app.services.k8s_finops.addons.gke_nap import parse_gke_cluster_resource, read_gke_nap_signal

    project, location, name = parse_gke_cluster_resource(contract.seed.clusters["gcp"])  # type: ignore[misc]
    client = _account_client(contract, "gcp")
    signal = contract.run_plain(read_gke_nap_signal(client, cluster_name=name, project_id=project, location=location))
    assert signal is not None and signal.enabled, signal
    pool = contract.bundles["gcp"]["content"]["nodepools"][0]
    assert signal.pools and any(p.name.endswith(pool["name"]) for p in signal.pools)


@pytest.mark.parametrize("cloud", CLOUDS)
def test_addon_detector_finds_karpenter_or_nap_and_vpa(contract: Contract, cloud: str) -> None:
    from app.services.k8s_finops.addons.detector import AddonDetector, KubernetesApiProbe

    async def read(api: Any) -> Any:
        return await AddonDetector(KubernetesApiProbe(api)).detect(contract.seed.clusters[cloud])

    statuses = {s.addon: s.status for s in contract.read(cloud, read)}
    # What the seeded cluster serves (FEAT-002/003): the Karpenter core CRDs and the cloud's own NodeClass CRD as the
    # real clusters served them, VPA + goldilocks on all three, metrics-server, no cluster-autoscaler and no
    # Prometheus (none of the captured clusters ran them). AKS: the NodeClass add-on is the managed NAP.
    expected = {"karpenter": "installed", "vpa": "installed", "goldilocks": "installed", "metrics_server": "installed",
                "cluster_autoscaler": "absent", "prometheus": "absent",
                "karpenter_aws": "installed" if cloud == "aws" else "absent",
                "karpenter_gcp": "installed" if cloud == "gcp" else "absent"}
    if cloud == "azure":
        expected["aks_nap"] = "installed"
    assert statuses == expected


def test_eks_node_price_is_absent_because_of_an_undocumented_filter(contract: Contract) -> None:
    """Decision 7 (2026-12-04), asserted: the product's Price List filter (tasks/k8s_cluster_management_sync.py
    ``_ec2_price_filters``) sends ``capacitystatus=Used``, an attribute no official page read documents, so the
    simulator does not emit it and the price is ABSENT (never zero). Without that filter the same lookup finds the
    bundle's node price: the absence is the filter, not the catalogue."""
    from sqlalchemy import select

    from app.models.cloud_account import CloudAccount
    from app.services.providers.aws.credential_bridge import get_aws_client_for_account
    from app.tasks.k8s_cluster_management_sync import (
        EC2_PRICE_SERVICE_CODE,
        _ec2_price_filters,
        _price_list_unit_price,
    )

    content = contract.bundles["aws"]["content"]
    instance_type, region = content["nodes"][0]["instance_type"], content["identity"]["region"]

    async def go(db: Any) -> tuple[Any, Any]:
        account = (await db.execute(select(CloudAccount).where(CloudAccount.id == contract.seed.accounts["aws"]))).scalar_one()
        pricing = (await get_aws_client_for_account(account, db)).client("pricing", region="us-east-1")
        product_price = await _price_list_unit_price(pricing, instance_type=instance_type, region=region)
        filters = {k: v for k, v in _ec2_price_filters(instance_type, region).items() if k != "capacitystatus"}
        answer = await asyncio.to_thread(
            pricing.get_products, ServiceCode=EC2_PRICE_SERVICE_CODE,
            Filters=[{"Type": "TERM_MATCH", "Field": k, "Value": v} for k, v in filters.items()], MaxResults=10,
        )
        return product_price, answer

    product_price, answer = contract.run(go)
    assert product_price is None
    assert content["unit_price_usd_per_node_hour"].rstrip("0") in str(answer["PriceList"])