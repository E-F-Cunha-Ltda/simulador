"""Config tab (``?tab=config``): discover-clusters, test-connection, kubeconfig test, AKS credential, EKS token."""

from __future__ import annotations

from typing import Any

import pytest

from . import _net
from .conftest import CLOUDS, Contract


def _discover(contract: Contract, cloud: str) -> Any:
    from app.services.k8s_finops.cluster_discovery import ClusterDiscoveryService

    async def go(db: Any) -> Any:
        return await ClusterDiscoveryService(db, contract.seed.workspace_id).discover(provider=cloud)

    return contract.run(go)


@pytest.mark.parametrize("cloud", CLOUDS)
def test_discover_clusters_finds_the_seeded_cluster(contract: Contract, cloud: str) -> None:
    results = _discover(contract, cloud)
    assert len(results) == 1 and results[0].error is None, (results, _net.HITS)
    names = {c.name: c for c in results[0].clusters}
    identity = contract.bundles[cloud]["content"]["identity"]
    assert identity["name"] in names
    found = names[identity["name"]]
    if cloud == "gcp":
        # The GKE discovery keys the cluster by the full selfLink URL (cluster_discovery._discover_gcp); the
        # bundle id is the resource path inside it.
        assert found.cluster_id.endswith("/" + identity["cluster_id"])
    else:
        assert found.cluster_id == identity["cluster_id"]


@pytest.mark.parametrize("cloud", CLOUDS)
def test_provider_test_connection(contract: Contract, cloud: str) -> None:
    from app.services.k8s_finops.providers.aws import AWSCostProvider
    from app.services.k8s_finops.providers.azure import AzureCostProvider
    from app.services.k8s_finops.providers.gcp import GCPCostProvider

    provider_class = {"aws": AWSCostProvider, "azure": AzureCostProvider, "gcp": GCPCostProvider}[cloud]

    async def go(db: Any) -> Any:
        from sqlalchemy import select

        from app.models.k8s_finops import K8sFinOpsConfig

        config = (await db.execute(select(K8sFinOpsConfig))).scalar_one()
        return await provider_class(config, db=db).test_connection()

    result = contract.run(go)
    assert result.success, result.error_message


@pytest.mark.parametrize("cloud", CLOUDS)
def test_cluster_api_read_client_reaches_the_seeded_apiserver(contract: Contract, cloud: str) -> None:
    """``cluster_api_client`` READ: EKS by describe_cluster + presigned STS token, GKE by the container API +
    Google token, AKS by listClusterUserCredential + AAD token. All through the front, CA verified."""
    from kubernetes import client

    async def go(db: Any) -> str:
        import asyncio

        async with contract.api_client(db, cloud) as api:
            version = await asyncio.to_thread(client.VersionApi(api).get_code)
            return str(version.git_version)

    expected = contract.bundles[cloud]["content"]["identity"]["kubernetes_version"]
    # The vendor suffix (-eks-…, -gke.…) cannot come from an upstream kube-apiserver (FEAT-002): major.minor.patch.
    assert contract.run(go) == "v" + expected.removeprefix("v").split("-")[0]
    hosts = {host for host, _ in _net.HITS}
    assert any(host.endswith({"aws": ".eks.amazonaws.com", "azure": ".azmk8s.io", "gcp": ".container.googleapis.com"}[cloud]) for host in hosts)


def test_kubeconfig_connection_with_static_token(contract: Contract) -> None:
    """The kubeconfig path (ConnectionTester): server + static bearer + CA, as an uploaded kubeconfig gives."""
    from app.services.k8s_finops.connection_tester import ConnectionTester

    from . import _stack

    token = (_stack.STATE / "eks" / "token").read_text(encoding="utf-8").strip()
    ca = (_stack.STATE / "eks" / "ca.crt").read_text(encoding="utf-8")
    result = contract.run_plain(
        ConnectionTester().test_kubeconfig_connection(f"https://127.0.0.1:{_stack.APISERVERS['aws']}", token, ca)
    )
    assert result.success, result
    namespaces = {n["name"] for n in contract.bundles["aws"]["content"]["namespaces"]}
    assert result.namespace_count >= len(namespaces)
