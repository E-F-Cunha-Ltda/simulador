"""FEAT-004: the seeded clusters are answered from the exported bundle; every other cluster keeps its old answer."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from k8s_sim.app import create_app
from k8s_sim.projections import cluster_content

FIXTURES = Path(cluster_content.__file__).resolve().parents[1] / "fixtures"
CLOUDS = [c for c in cluster_content.CLOUDS if (FIXTURES / f"cluster_content.{c}.json").is_file()]
MIB = 1024**2

pytestmark = pytest.mark.skipif(not CLOUDS, reason="no cluster_content fixture is shipped")


@pytest.fixture(scope="module")
def client() -> TestClient:
    return TestClient(create_app())


def _fixture(cloud: str) -> dict:
    return json.loads((FIXTURES / f"cluster_content.{cloud}.json").read_text(encoding="utf-8"))


def _content(cloud: str) -> cluster_content.Content:
    return next(c for c in cluster_content.seeded_clusters() if c.cloud == cloud)


@pytest.mark.parametrize("cloud", CLOUDS)
def test_usage_at_matches_the_bundle_expected_table(cloud: str) -> None:
    """The copy of ``usage_at`` gives the numbers the generator wrote into ``expected`` (parity pin)."""
    data = _fixture(cloud)
    at = datetime.fromisoformat(data["as_of"].replace("Z", "+00:00"))
    usage = cluster_content.namespace_usage(_content(cloud), at)
    expected = data["expected"]["by_namespace"]
    assert set(usage) == set(expected)
    for namespace, (cpu_m, mem_bytes) in usage.items():
        assert cpu_m == expected[namespace]["cpu_usage_m"], namespace
        assert mem_bytes == expected[namespace]["memory_usage_mi"] * MIB, namespace


@pytest.mark.parametrize("cloud", CLOUDS)
def test_allocation_by_namespace_equals_the_bundle_cost_split(client: TestClient, cloud: str) -> None:
    data = _fixture(cloud)
    day = data["expected"]["last_billed_day"]
    native = data["cluster"]["cluster_id"]
    body = client.get(
        "/allocation/compute",
        params={"window": f"{day},{day}", "aggregate": "namespace", "filter": f'cluster:"{native}"'},
    ).json()
    assert body["code"] == 200 and len(body["data"]) == 1
    allocations = body["data"][0]
    expected = data["expected"]["by_namespace"]
    assert set(allocations) == set(expected)
    for namespace, row in expected.items():
        assert round(allocations[namespace]["totalCost"], 4) == pytest.approx(float(Decimal(row["cost_usd_last_day"])), abs=1.5e-4)
        assert allocations[namespace]["properties"]["cluster"] == data["cluster"]["name"]
    assert sum(a["totalCost"] for a in allocations.values()) == pytest.approx(
        float(data["expected"]["last_billed_day_cost_usd"]), abs=1e-6
    )


@pytest.mark.parametrize("cloud", CLOUDS)
def test_controller_aggregation_and_namespace_filter(client: TestClient, cloud: str) -> None:
    data = _fixture(cloud)
    day = data["expected"]["last_billed_day"]
    namespace = next(iter(data["expected"]["workloads_by_namespace"]))
    body = client.get(
        "/allocation/compute",
        params={
            "window": f"{day},{day}",
            "aggregate": "namespace,controller",
            "filter": f'cluster:"{data["cluster"]["name"]}"+namespace:"{namespace}"',
        },
    ).json()
    keys = set(body["data"][0])
    assert keys and all(key.startswith(f"{namespace}/") for key in keys)
    assert {key.split("/", 1)[1] for key in keys} <= set(data["expected"]["workloads_by_namespace"][namespace])


@pytest.mark.parametrize("cloud", CLOUDS)
def test_a_day_without_cost_has_no_allocation_and_accumulate_sums_the_window(client: TestClient, cloud: str) -> None:
    data = _fixture(cloud)
    days = sorted(d["day"] for d in data["cost_days"])
    name = data["cluster"]["name"]
    outside = client.get(
        "/allocation/compute",
        params={"window": "2000-01-01,2000-01-01", "aggregate": "cluster", "filter": f'cluster:"{name}"'},
    ).json()
    assert outside["data"] == [{}]
    window = f"{days[0]},{days[2]}"
    summed = client.get(
        "/allocation/compute",
        params={"window": window, "aggregate": "cluster", "accumulate": "true", "filter": f'cluster:"{name}"'},
    ).json()["data"]
    assert len(summed) == 1
    expected = sum(float(d["billed_cost"]) for d in data["cost_days"] if d["day"] in days[:3])
    assert summed[0][name]["totalCost"] == pytest.approx(expected, abs=1e-6)


@pytest.mark.parametrize("cloud", CLOUDS)
def test_prometheus_series_are_per_namespace_usage(client: TestClient, cloud: str) -> None:
    data = _fixture(cloud)
    name = data["cluster"]["name"]
    at = datetime.fromisoformat(data["as_of"].replace("Z", "+00:00")).astimezone(UTC).timestamp()
    cpu = client.get(
        "/api/v1/query",
        params={
            "query": f'sum by (namespace) (rate(container_cpu_usage_seconds_total{{cluster="{name}",container!="",image!=""}}[5m])) * 1000',
            "time": str(at),
        },
    ).json()
    series = {s["metric"]["namespace"]: int(s["value"][1]) for s in cpu["data"]["result"]}
    assert series == {ns: row["cpu_usage_m"] for ns, row in data["expected"]["by_namespace"].items()}
    memory = client.get(
        "/api/v1/query",
        params={
            "query": f'sum by (namespace) (container_memory_working_set_bytes{{cluster="{name}",container!="",image!=""}})',
            "time": str(at),
        },
    ).json()
    mem_series = {s["metric"]["namespace"]: int(s["value"][1]) for s in memory["data"]["result"]}
    assert mem_series == {ns: row["memory_usage_mi"] * MIB for ns, row in data["expected"]["by_namespace"].items()}


@pytest.mark.parametrize("cloud", CLOUDS)
def test_kubecost_allocation_carries_the_request_averages(client: TestClient, cloud: str) -> None:
    data = _fixture(cloud)
    day = data["expected"]["last_billed_day"]
    body = client.get(
        "/model/allocation",
        params={"window": f"{day},{day}", "aggregate": "namespace", "step": "1d", "filterClusters": data["cluster"]["name"]},
    ).json()
    first = next(iter(body["data"][0].values()))
    assert "cpuCoreRequestAverage" in first and "ramByteRequestAverage" in first and "minutes" not in first


def test_other_clusters_keep_the_one_namespace_constant(client: TestClient) -> None:
    body = client.get(
        "/allocation/compute",
        params={"window": "2026-02-01,2026-02-01", "aggregate": "namespace"},
    ).json()
    assert list(body["data"][0]) == ["payments"]
    from k8s_sim.projections import allocation

    seeded_names = {c.name for c in cluster_content.seeded_clusters()}
    other = next(r["cluster_name"] for r in allocation.estate_clusters().values() if r["cluster_name"] not in seeded_names)
    prom = client.get(
        "/api/v1/query",
        params={
            "query": f'sum by (namespace) (container_memory_working_set_bytes{{cluster="{other}",container!="",image!=""}})'
        },
    ).json()
    assert [s["metric"]["namespace"] for s in prom["data"]["result"]] == ["payments"]


def test_request_sizing_stays_404(client: TestClient) -> None:
    assert client.get("/savings/requestSizing").status_code == 404
