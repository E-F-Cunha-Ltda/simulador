"""FEAT-004: the AKS cluster seeded into kwok, as ARM and Cost Management answer it."""

from __future__ import annotations

import base64
import json
from datetime import date, timedelta
from pathlib import Path

import pytest
import yaml
from fastapi.testclient import TestClient

from azure_sim import k8s_bundle
from azure_sim.api.app import create_app
from azure_sim.config import load_settings
from azure_sim.projections.containerservice import project_managed_clusters

CA_PEM = "-----BEGIN CERTIFICATE-----\nTEST-CA\n-----END CERTIFICATE-----\n"
TOKEN = "front-static-token"  # noqa: S105 - a test value
COSTS = (("2026-02-08", "4.100000"), ("2026-02-09", "4.250000"), ("2026-02-10", "3.900000"))


@pytest.fixture()
def seeded(tmp_path: Path):
    probe = create_app(load_settings({}))
    estate = probe.state.estate
    rows = project_managed_clusters(estate)
    row = rows[0]
    resource = next(
        r for r in estate.resources if r.resource_type == "aks_cluster" and r.resource_name == row["name"]
    )
    subscription = str(row["id"]).split("/")[2]
    group = str(row["id"]).split("/")[4]
    node_rg = f"MC_{group}_{resource.resource_name}_{resource.region_id}"
    bundle = {
        "content": {
            "identity": {
                "cloud": "azure",
                "name": resource.resource_name,
                "scope_id": resource.parent_scope_id,
                "native_scope": subscription,
                "resource_group": group,
                "node_resource_group": node_rg,
                "region": resource.region_id,
                "kubernetes_version": "1.36.5",
            },
            "nodepools": [{"name": "default"}],
            "nodes": [
                {
                    "origin": "managed-pool",
                    "pool": "nodepool1",
                    "instance_type": "Standard_D2s_v4",
                    "labels": [["kubernetes.azure.com/agentpool", "nodepool1"]],
                },
                {"origin": "karpenter", "pool": "default", "instance_type": "Standard_D2s_v4", "labels": []},
            ],
            "cost_days": [{"day": d, "billed_cost": c} for d, c in COSTS],
        }
    }
    (tmp_path / "bundle.json").write_text(json.dumps(bundle), encoding="utf-8")
    (tmp_path / "ca.pem").write_text(CA_PEM, encoding="utf-8")
    (tmp_path / "token").write_text(TOKEN + "\n", encoding="utf-8")
    app = create_app(
        load_settings(
            {},
            azure_sim_k8s_bundle=str(tmp_path / "bundle.json"),
            azure_sim_k8s_front_ca_file=str(tmp_path / "ca.pem"),
            azure_sim_k8s_token_file=str(tmp_path / "token"),
        )
    )
    yield TestClient(app), resource, subscription, group, node_rg
    k8s_bundle.configure(None)


def _cluster_path(subscription: str, group: str, name: str) -> str:
    return f"/subscriptions/{subscription}/resourceGroups/{group}/providers/Microsoft.ContainerService/managedClusters/{name}"


def test_managed_cluster_carries_the_aks_blocks_the_bundle_backs(seeded) -> None:
    client, resource, subscription, group, node_rg = seeded
    row = client.get(f"{_cluster_path(subscription, group, resource.resource_name)}?api-version=2025-09-01").json()
    props = row["properties"]
    assert props["nodeResourceGroup"] == node_rg
    assert props["kubernetesVersion"] == "1.36" and props["currentKubernetesVersion"] == "1.36.5"
    assert props["nodeProvisioningProfile"]["mode"] == "Auto"
    pool = props["agentPoolProfiles"][0]
    assert (pool["name"], pool["count"], pool["vmSize"], pool["mode"]) == ("nodepool1", 1, "Standard_D2s_v4", "System")
    assert row["identity"]["type"] == "SystemAssigned" and row["sku"]["tier"] == "Free"
    assert props["fqdn"].endswith(".azmk8s.io")  # the original member stays


def test_resources_list_serves_the_same_properties(seeded) -> None:
    client, resource, subscription, _, node_rg = seeded
    listing = client.get(
        f"/subscriptions/{subscription}/resources",
        params={"api-version": "2025-04-01", "$filter": "resourceType eq 'Microsoft.ContainerService/managedClusters'"},
    ).json()["value"]
    mine = next(r for r in listing if r["name"] == resource.resource_name)
    assert mine["properties"]["nodeResourceGroup"] == node_rg


def test_other_clusters_keep_the_original_row(seeded) -> None:
    client, resource, _, _, _ = seeded
    rows = project_managed_clusters(client.app.state.estate)
    others = [r for r in rows if r["name"] != resource.resource_name or r["id"] != rows[0]["id"]]
    assert others, "the estate has more than one cluster"
    assert set(others[0]["properties"]) == {"provisioningState", "fqdn"}  # type: ignore[arg-type]
    assert "identity" not in others[0]


def _query(client: TestClient, scope: str, **body: object):
    payload = {
        "type": "ActualCost",
        "timeframe": "Custom",
        "timePeriod": {"from": "2026-02-08", "to": "2026-02-11"},
        "dataset": {"granularity": "Daily", "aggregation": {"totalCost": {"name": "Cost", "function": "Sum"}}},
        **body,
    }
    return client.post(f"{scope}/providers/Microsoft.CostManagement/query?api-version=2024-08-01", json=payload)


def _all_rows(client: TestClient, response) -> list[list[object]]:
    """Every page of a Query answer (the grouped subscription projection spans several pages)."""
    payload = response.json()["properties"]
    rows = list(payload["rows"])
    while payload.get("nextLink"):
        page = client.get(payload["nextLink"])
        assert page.status_code == 200, page.text
        payload = page.json()["properties"]
        rows.extend(payload["rows"])
    return rows


def _subscription_cluster_by_day(client: TestClient, subscription: str) -> dict[int, float]:
    """The subscription-scope Query, grouped by ResourceId, filtered to this cluster's resource."""
    response = _query(
        client,
        f"/subscriptions/{subscription}",
        dataset={
            "granularity": "Daily",
            "aggregation": {"totalCost": {"name": "Cost", "function": "Sum"}},
            "grouping": [{"type": "Dimension", "name": "ResourceId"}],
        },
    )
    assert response.status_code == 200, response.text
    arm = project_managed_clusters(client.app.state.estate)[0]["id"]
    return {
        int(row[1]): float(row[0])
        for row in _all_rows(client, response)
        if str(row[2]).casefold() == str(arm).casefold()
    }


def test_cost_query_on_the_node_resource_group_returns_only_that_cluster(seeded) -> None:
    client, _, subscription, _, node_rg = seeded
    sub_scope = f"/subscriptions/{subscription}"
    whole = _query(client, sub_scope).json()["properties"]["rows"]
    mine = _query(client, f"{sub_scope}/resourceGroups/{node_rg}").json()["properties"]
    assert [row[1] for row in mine["rows"]] == [20260208, 20260209, 20260210]
    # K8S-FINAL R2: the number is the subscription-scope projection for the cluster's
    # managedClusters resource (not the bundle's cost_days).
    by_day = _subscription_cluster_by_day(client, subscription)
    for row in mine["rows"]:
        assert row[0] == pytest.approx(by_day[row[1]], abs=0.0001)
    assert [c["name"] for c in mine["columns"]] == ["totalCost", "UsageDate", "Currency"]
    assert sum(row[0] for row in whole) != pytest.approx(sum(row[0] for row in mine["rows"]))  # the subscription is the whole estate


def test_cost_query_on_another_node_resource_group_has_no_rows(seeded) -> None:
    client, _, subscription, _, _ = seeded
    body = _query(client, f"/subscriptions/{subscription}/resourceGroups/MC_other_cluster_westeurope").json()
    assert body["properties"]["rows"] == []


def test_cost_query_on_the_seeded_group_refuses_grouping(seeded) -> None:
    client, _, subscription, _, node_rg = seeded
    response = _query(
        client,
        f"/subscriptions/{subscription}/resourceGroups/{node_rg}",
        dataset={"granularity": "Daily", "grouping": [{"type": "Dimension", "name": "ServiceName"}]},
    )
    assert response.status_code == 400


def test_list_cluster_user_credential_returns_a_kubeconfig_for_the_front(seeded) -> None:
    client, resource, subscription, group, _ = seeded
    url = f"{_cluster_path(subscription, group, resource.resource_name)}/listClusterUserCredential?api-version=2025-04-01&format=azure"
    body = client.post(url).json()
    assert body["kubeconfigs"][0]["name"] == "clusterUser"
    config = yaml.safe_load(base64.b64decode(body["kubeconfigs"][0]["value"]))
    cluster = config["clusters"][0]["cluster"]
    fqdn = project_managed_clusters(client.app.state.estate)[0]["properties"]["fqdn"]  # type: ignore[index]
    assert cluster["server"] == f"https://{fqdn}:443"
    assert base64.b64decode(cluster["certificate-authority-data"]).decode() == CA_PEM
    assert config["users"][0]["user"]["token"] == TOKEN


def test_list_cluster_user_credential_is_refused_for_an_unseeded_cluster(seeded) -> None:
    client, resource, subscription, group, _ = seeded
    url = f"{_cluster_path(subscription, group, 'another-cluster')}/listClusterUserCredential?api-version=2025-04-01"
    assert client.post(url).status_code == 404


def test_inert_without_a_bundle() -> None:
    k8s_bundle.configure(None)
    client = TestClient(create_app(load_settings({})))
    row = project_managed_clusters(client.app.state.estate)[0]
    assert set(row["properties"]) == {"provisioningState", "fqdn"}  # type: ignore[arg-type]

def test_a_window_outside_the_served_estate_has_no_rows(seeded) -> None:
    """The old bundle-profile wrapping is gone: a day the served estate does not bill has no row.

    K8S-FINAL R2 (2026-12-18): the node resource group answer is the subscription-scope
    projection of the cluster's managedClusters resource over the served estate. Wrapping the
    bundle's cost_days was a second source and answered a different number for the same day.
    """
    client, _, subscription, _, node_rg = seeded
    rows = _query(
        client,
        f"/subscriptions/{subscription}/resourceGroups/{node_rg}",
        timePeriod={"from": "2026-12-01", "to": "2026-12-06"},
    ).json()["properties"]["rows"]
    assert rows == []


def test_the_per_day_query_the_sync_sends_answers_one_non_zero_row(seeded) -> None:
    """``k8s_finops_sync._sync_cluster`` calls ``get_cluster_costs(id, d, d)``, one day per call."""
    client, _, subscription, _, node_rg = seeded
    for day in ("2026-02-03", "2026-02-04"):
        rows = _query(
            client,
            f"/subscriptions/{subscription}/resourceGroups/{node_rg}",
            timePeriod={"from": day, "to": (date.fromisoformat(day) + timedelta(days=1)).isoformat()},
        ).json()["properties"]["rows"]
        assert len(rows) == 1, rows
        assert rows[0][1] == int(day.replace("-", ""))
        assert rows[0][0] > 0


def test_a_day_inside_the_served_estate_is_answered_from_the_subscription_projection(seeded) -> None:
    client, _, subscription, _, node_rg = seeded
    rows = _query(
        client,
        f"/subscriptions/{subscription}/resourceGroups/{node_rg}",
        timePeriod={"from": "2026-02-09", "to": "2026-02-10"},
    ).json()["properties"]["rows"]
    assert [row[1] for row in rows] == [20260209]
    assert rows[0][0] == pytest.approx(_subscription_cluster_by_day(client, subscription)[20260209], abs=0.0001)
