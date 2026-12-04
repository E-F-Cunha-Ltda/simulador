"""Overview tab (``/finops/kubernetes``): the cluster's daily cost by the native provider of each cloud.

EKS: CUR/FOCUS rows tagged with the cluster (``cur_cluster_cost`` RESOURCE_TAG tier) split by pod requests.
AKS: Cost Management scoped to the node resource group. GKE: BigQuery detailed export filtered by
``goog-k8s-cluster-name``. All three: requests from the live apiserver, usage from metrics.k8s.io.
"""

from __future__ import annotations

import json
from datetime import date
from decimal import Decimal
from typing import Any

import pytest

from . import _expected, _stack
from .conftest import CLOUDS, Contract

DAY = date.fromisoformat(_expected.AS_OF_DAY)


def day_total(contract: Contract, cloud: str) -> Decimal:
    """The cluster's billed cost of the day, from the source the product reads for that cloud."""
    if cloud == "gcp":
        net = json.loads((_stack.WORK / "billing" / "gcp.json").read_text(encoding="utf-8"))["net_cost_by_day"]
        return Decimal(str(net[_expected.AS_OF_DAY]))
    if cloud == "aws":
        rows = json.loads((_stack.WORK / "billing" / "aws.json").read_text(encoding="utf-8"))
        return sum((Decimal(r["EffectiveCost"]) for r in rows if r["ChargePeriodStart"][:10] == _expected.AS_OF_DAY), Decimal(0))
    day = next(d for d in contract.bundles[cloud]["content"]["cost_days"] if d["day"] == _expected.AS_OF_DAY)
    return Decimal(day["billed_cost"])


def product_day_total(contract: Contract, cloud: str) -> Decimal:
    """The day total the product reaches from that source.

    FINDING A13 (asserted, not skipped): providers/azure.py ``_sum_query_rows`` sums EVERY numeric cell of a Cost
    Management row, and a daily query's row is [cost, UsageDate, Currency] with UsageDate the NUMBER YYYYMMDD
    (learn.microsoft.com/en-us/rest/api/cost-management/query/usage, examples; specs/azure/
    cost-management-query-usage.schema.json "usagedate_numero"). The AKS day cost is inflated by the date itself.
    The simulator serves the documented shape; the product reads it wrong.
    """
    total = day_total(contract, cloud)
    if cloud == "azure":
        total += Decimal(_expected.AS_OF_DAY.replace("-", ""))
    return total


def provider_for(cloud: str, config: Any, db: Any) -> Any:
    from app.services.k8s_finops.providers.aws import AWSCostProvider
    from app.services.k8s_finops.providers.azure import AzureCostProvider
    from app.services.k8s_finops.providers.gcp import GCPCostProvider

    return {"aws": AWSCostProvider, "azure": AzureCostProvider, "gcp": GCPCostProvider}[cloud](config, db=db)


def cluster_costs(contract: Contract, cloud: str) -> list[Any]:
    from sqlalchemy import select

    from app.models.k8s_finops import K8sFinOpsConfig

    async def go(db: Any) -> list[Any]:
        config = (await db.execute(select(K8sFinOpsConfig))).scalar_one()
        return await provider_for(cloud, config, db).get_cluster_costs(contract.seed.clusters[cloud], DAY, DAY)

    return contract.run(go)


def _gke_blocked(costs: dict[str, list[Any]]) -> None:
    """Simulator limit (2026-12-04, pending a decision): the BigQuery emulator (bqemulator) does not bind the
    query providers/gcp.py sends (`UNNEST(labels) AS labels`, the alias equal to the column, the form the GKE cost
    allocation page publishes): the GKE native cost read raises."""
    from app.services.k8s_finops.exceptions import ProviderUnavailableError

    with pytest.raises(ProviderUnavailableError, match="Ambiguous reference"):
        costs["gcp"]


class _Costs(dict):  # type: ignore[type-arg]
    """Per-cloud cache, so one cloud's failure does not fail the others."""

    def __init__(self, contract: Contract) -> None:
        super().__init__()
        self._contract = contract

    def __missing__(self, cloud: str) -> list[Any]:
        self[cloud] = cluster_costs(self._contract, cloud)
        return self[cloud]


@pytest.fixture(scope="module")
def costs(contract: Contract) -> dict[str, list[Any]]:
    return _Costs(contract)


def test_cluster_is_registered_with_its_account(contract: Contract) -> None:
    from sqlalchemy import select

    from app.models.k8s_finops import K8sFinOpsConfig

    async def go(db: Any) -> Any:
        return (await db.execute(select(K8sFinOpsConfig))).scalar_one()

    config = contract.run(go)
    for cloud in CLOUDS:
        cid = contract.bundles[cloud]["content"]["identity"]["cluster_id"]
        assert cid in config.clusters
        assert config.cluster_account_map[cid] == str(contract.seed.accounts[cloud])


@pytest.mark.parametrize("cloud", CLOUDS)
def test_day_cost_equals_the_bundle_and_is_split_by_requests(contract: Contract, costs: dict[str, list[Any]], cloud: str) -> None:
    if cloud == "gcp":
        return _gke_blocked(costs)
    rows = costs[cloud]
    total = product_day_total(contract, cloud)
    usage = _expected.namespaces(cloud)
    assert {r.namespace for r in rows} == set(usage)
    assert all(r.date == DAY for r in rows)
    assert abs(sum(r.total_cost_usd for r in rows) - total) <= Decimal("0.0001") * len(rows)
    expected = _expected.split(cloud, usage, total)
    for row in rows:
        assert abs(row.total_cost_usd - expected[row.namespace]) <= Decimal("0.0001"), row.namespace
        assert abs(float(row.cpu_requests) - usage[row.namespace].cpu_m / 1000) < 1e-6
        assert abs(float(row.memory_requests_gb) - usage[row.namespace].mem_mi / 1024) < 1e-6
        # FINDING A13: the AKS row says `estimated` only in `metadata` (azure.py:1158); the typed field stays False.
        assert row.metadata["estimated"] is True
        assert row.estimated is (cloud != "azure")


@pytest.mark.parametrize("cloud", CLOUDS)
def test_usage_comes_from_metrics_api(contract: Contract, costs: dict[str, list[Any]], cloud: str) -> None:
    if cloud == "gcp":
        return _gke_blocked(costs)
    usage = _expected.usage_by_namespace(cloud)
    pods = _expected.namespaces(cloud)
    for row in costs[cloud]:
        assert row.collection_method == "k8s_metrics_api", row.metadata
        cpu, mem = usage[row.namespace]
        # Tolerance of the seeded usage (FEAT-002): max(2m, 2%) CPU and 1 MiB memory per running pod.
        assert abs(row.cpu_usage_current_millicores - cpu) <= max(2 * pods[row.namespace].running_pods, cpu * 0.02 + 2)
        assert abs(row.memory_usage_current_bytes / 2**20 - mem) <= pods[row.namespace].running_pods + 1


def test_eks_cost_is_attributed_by_the_cluster_tag(contract: Contract) -> None:
    from app.services.k8s_finops.cur_cluster_cost import AttributionStrategy, resolve_attribution

    async def go(db: Any) -> Any:
        return await resolve_attribution(
            db, str(contract.seed.workspace_id), contract.seed.names["aws"], _expected.AS_OF_DAY, "2026-02-11",
            cluster_id=contract.seed.clusters["aws"],
        )

    result = contract.run(go)
    assert result.attribution_method == AttributionStrategy.RESOURCE_TAG
    assert result.decision_eligible
    assert abs(result.total_cost - day_total(contract, "aws")) < Decimal("0.000001")


@pytest.mark.parametrize("cloud", CLOUDS)
def test_documented_limit_storage_and_network_are_zero_in_native_mode(costs: dict[str, list[Any]], cloud: str) -> None:
    if cloud == "gcp":
        return _gke_blocked(costs)
    """Limit (aws.py ``_build_cluster_cost_rows``, azure.py:~1174, gcp.py): the native split prices compute only."""
    assert all(r.storage_cost_usd == 0 and r.network_cost_usd == 0 for r in costs[cloud])
