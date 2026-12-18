"""K8S-FINAL R2 (AKS): the node resource group Query answer comes from the served estate.

Invariant (Azure): for every day of the served estate's window, the Query at the node
resource group scope ``/subscriptions/<sub>/resourceGroups/MC_<rg>_<cluster>_<loc>`` equals the
Query at the subscription scope grouped by ``ResourceId`` and filtered to the cluster's
``Microsoft.ContainerService/managedClusters`` resource (tolerance 0.0001).

Measured on HML 2026-12-18: the node resource group answered 3.0453 for 2026-12-01 from the
bundle's ``cost_days`` (built from a different estate window), while the subscription scope —
the source CloudPilot ingests — answered 6.4142 for the cluster's managedClusters resource.
These tests fail before the node resource group projection is derived from the served estate.
"""

from __future__ import annotations

import json
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from azure_sim import k8s_bundle
from azure_sim.api.app import create_app
from azure_sim.config import load_settings
from azure_sim.projections.containerservice import project_managed_clusters

CA_PEM = "-----BEGIN CERTIFICATE-----\nTEST-CA\n-----END CERTIFICATE-----\n"
TOKEN = "front-static-token"  # noqa: S105 - a test value
# Deliberately NOT the estate's numbers: they are what the old bundle-sourced answer returned.
BUNDLE_COSTS = (("2026-02-08", "999.100000"), ("2026-02-09", "999.250000"), ("2026-02-10", "999.900000"))
TOLERANCE = 0.0001


def _bundle(
    tmp_path: Path,
    resource_name: str,
    scope_id: str,
    subscription: str,
    group: str,
    region: str,
    node_rg: str,
) -> Path:
    bundle = {
        "content": {
            "identity": {
                "cloud": "azure",
                "name": resource_name,
                "scope_id": scope_id,
                "native_scope": subscription,
                "resource_group": group,
                "node_resource_group": node_rg,
                "region": region,
                "kubernetes_version": "1.36.5",
            },
            "nodepools": [{"name": "default"}],
            "nodes": [
                {
                    "origin": "managed-pool",
                    "pool": "nodepool1",
                    "instance_type": "Standard_D2s_v4",
                    "labels": [["kubernetes.azure.com/agentpool", "nodepool1"]],
                }
            ],
            "cost_days": [{"day": d, "billed_cost": c} for d, c in BUNDLE_COSTS],
        }
    }
    path = tmp_path / "bundle.json"
    path.write_text(json.dumps(bundle), encoding="utf-8")
    (tmp_path / "ca.pem").write_text(CA_PEM, encoding="utf-8")
    (tmp_path / "token").write_text(TOKEN + "\n", encoding="utf-8")
    return path


@pytest.fixture()
def seeded(tmp_path: Path):
    probe = create_app(load_settings({}))
    estate = probe.state.estate
    row = project_managed_clusters(estate)[0]
    from tools.synthetic_clouds.model.azure_arm import arm_resource_id

    resource = next(
        r
        for r in estate.resources
        if r.resource_type == "aks_cluster"
        and arm_resource_id(r, seed=estate.seed) == row["id"]
    )
    arm = arm_resource_id(resource, seed=estate.seed)
    assert arm is not None
    subscription = arm.split("/")[2]
    group = arm.split("/")[4]
    node_rg = f"MC_{group}_{row['name']}_{resource.region_id}"
    bundle = _bundle(
        tmp_path, row["name"], resource.parent_scope_id, subscription, group, resource.region_id, node_rg
    )
    app = create_app(
        load_settings(
            {},
            azure_sim_k8s_bundle=str(bundle),
            azure_sim_k8s_front_ca_file=str(tmp_path / "ca.pem"),
            azure_sim_k8s_token_file=str(tmp_path / "token"),
        )
    )
    yield TestClient(app), arm, subscription, node_rg
    k8s_bundle.configure(None)


def _query(
    client: TestClient,
    scope: str,
    *,
    grouping: list[str] | None = None,
    start: str | None = None,
    end: str | None = None,
    aggregation: dict[str, str] | None = None,
):
    dataset: dict[str, object] = {
        "granularity": "Daily",
        "aggregation": aggregation or {"totalCost": {"name": "Cost", "function": "Sum"}},
    }
    if grouping is not None:
        dataset["grouping"] = [{"type": "Dimension", "name": name} for name in grouping]
    body: dict[str, object] = {"type": "ActualCost", "timeframe": "Custom", "dataset": dataset}
    if start is not None and end is not None:
        body["timePeriod"] = {"from": start, "to": end}
    return client.post(f"{scope}/providers/Microsoft.CostManagement/query?api-version=2025-03-01", json=body)


def _query_all(
    client: TestClient,
    scope: str,
    *,
    grouping: list[str] | None = None,
    start: str | None = None,
    end: str | None = None,
    aggregation: dict[str, str] | None = None,
):
    """Every page of a Query answer (the grouped subscription projection is larger than one page)."""
    response = _query(client, scope, grouping=grouping, start=start, end=end, aggregation=aggregation)
    assert response.status_code == 200, response.text
    payload = response.json()["properties"]
    columns = payload["columns"]
    rows = list(payload["rows"])
    while payload.get("nextLink"):
        page = client.get(payload["nextLink"])
        assert page.status_code == 200, page.text
        payload = page.json()["properties"]
        rows.extend(payload["rows"])
    return columns, rows


def _subscription_rows_by_resource(client: TestClient, subscription: str, start: str, end: str) -> list[list[Any]]:
    columns, rows = _query_all(
        client, f"/subscriptions/{subscription}", grouping=["ResourceId"], start=start, end=end
    )
    columns = [column["name"] for column in columns]
    assert columns == ["totalCost", "UsageDate", "ResourceId", "Currency"]
    return rows


def _node_rows(client: TestClient, subscription: str, node_rg: str, start: str, end: str) -> list[list[Any]]:
    columns, rows = _query_all(
        client, f"/subscriptions/{subscription}/resourceGroups/{node_rg}", start=start, end=end
    )
    columns = [column["name"] for column in columns]
    assert columns == ["totalCost", "UsageDate", "Currency"]
    return rows


def test_node_resource_group_query_equals_the_subscription_query_for_the_cluster_each_day(seeded) -> None:
    client, arm, subscription, node_rg = seeded
    estate = client.app.state.estate
    start = estate.sim_start.isoformat()
    end = (estate.sim_now + timedelta(days=1)).isoformat()

    subscribed = _subscription_rows_by_resource(client, subscription, start, end)
    mine = [row for row in subscribed if str(row[2]).casefold() == arm.casefold()]
    assert mine, "the served estate bills the cluster's managedClusters resource"

    node = _node_rows(client, subscription, node_rg, start, end)
    node_by_day = {int(row[1]): float(row[0]) for row in node}
    sub_by_day = {int(row[1]): float(row[0]) for row in mine}

    assert node_by_day, "the node resource group answers the served estate's days"
    assert set(node_by_day) == set(sub_by_day), "one row per day on both scopes"
    assert any(value > 0 for value in sub_by_day.values())
    for day, expected in sorted(sub_by_day.items()):
        assert abs(node_by_day[day] - expected) <= TOLERANCE, (day, node_by_day[day], expected)


def test_the_node_resource_group_answer_does_not_come_from_the_bundles_cost_days(seeded) -> None:
    """Changing the bundle's cost profile must not change the Query answer: the estate is the source."""
    client, arm, subscription, node_rg = seeded
    estate = client.app.state.estate
    start = estate.sim_start.isoformat()
    end = (estate.sim_now + timedelta(days=1)).isoformat()
    before = _node_rows(client, subscription, node_rg, start, end)

    # The old answer was the bundle's cost_days (wrapped outside its horizon). These are not the
    # estate's numbers, so an answer equal to them is reading the bundle.
    bundle_total = sum(float(cost) for _, cost in BUNDLE_COSTS)
    assert abs(sum(float(row[0]) for row in before) - bundle_total) > 1.0

    # Swap the bundle's profile for an even more different one: the served estate did not change.
    bundle_path = Path(client.app.state.settings.k8s_bundle)
    document = json.loads(bundle_path.read_text(encoding="utf-8"))
    document["content"]["cost_days"] = [
        {"day": "2026-02-08", "billed_cost": "12345.000000"},
        {"day": "2026-02-09", "billed_cost": "12345.000000"},
    ]
    bundle_path.write_text(json.dumps(document), encoding="utf-8")
    k8s_bundle.configure(k8s_bundle.load(str(bundle_path)))
    after = _node_rows(client, subscription, node_rg, start, end)
    assert after == before


def test_a_day_inside_the_served_window_answers_the_estate_value(seeded) -> None:
    client, arm, subscription, node_rg = seeded
    estate = client.app.state.estate
    day = estate.sim_start
    expected = float(
        next(
            row[0]
            for row in _subscription_rows_by_resource(
                client, subscription, day.isoformat(), (day + timedelta(days=1)).isoformat()
            )
            if str(row[2]).casefold() == arm.casefold()
        )
    )
    rows = _node_rows(client, subscription, node_rg, day.isoformat(), (day + timedelta(days=1)).isoformat())
    assert len(rows) == 1 and rows[0][1] == int(day.isoformat().replace("-", ""))
    assert abs(float(rows[0][0]) - expected) <= TOLERANCE


def test_a_day_outside_the_served_estate_has_no_rows(seeded) -> None:
    """The bundle's old wall-clock wrapping is gone: the served estate has no rows for that day."""
    client, _, subscription, node_rg = seeded
    rows = _node_rows(client, subscription, node_rg, "2030-01-01", "2030-01-05")
    assert rows == []


def test_the_node_resource_group_usage_quantity_equals_the_subscription_row(seeded) -> None:
    """The same single-source derivation holds for the other measure the projection caps at 24h/day."""
    client, arm, subscription, node_rg = seeded
    estate = client.app.state.estate
    start = estate.sim_start.isoformat()
    end = (estate.sim_now + timedelta(days=1)).isoformat()
    aggregation = {"totalUsage": {"name": "UsageQuantity", "function": "Sum"}}

    columns, subscribed = _query_all(
        client,
        f"/subscriptions/{subscription}",
        grouping=["ResourceId"],
        start=start,
        end=end,
        aggregation=aggregation,
    )
    assert [column["name"] for column in columns] == ["totalUsage", "UsageDate", "ResourceId", "Currency"]
    by_day = {
        int(row[1]): float(row[0]) for row in subscribed if str(row[2]).casefold() == arm.casefold()
    }

    columns, node = _query_all(
        client,
        f"/subscriptions/{subscription}/resourceGroups/{node_rg}",
        start=start,
        end=end,
        aggregation=aggregation,
    )
    assert [column["name"] for column in columns] == ["totalUsage", "UsageDate", "Currency"]
    node_by_day = {int(row[1]): float(row[0]) for row in node}
    assert by_day and set(node_by_day) == set(by_day)
    assert any(value > 0 for value in by_day.values())
    for day, expected in sorted(by_day.items()):
        assert abs(node_by_day[day] - expected) <= TOLERANCE, (day, node_by_day[day], expected)
