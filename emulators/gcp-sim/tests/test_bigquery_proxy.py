"""The BigQuery proxy: a workaround of the third-party emulator's UNNEST alias collision, nothing more.

The queries below are the ones the GKE cost allocation page publishes
(https://docs.cloud.google.com/kubernetes-engine/docs/how-to/cost-allocations, read 2026-12-04) and the one
CloudPilot sends (``k8s_finops/providers/gcp.py::_fetch_gke_cluster_cost``). The live proof that the rewritten
query answers the same as the hand-renamed one is in ``tests/contract_cloudpilot/test_bigquery_proxy_contract.py``.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from gcp_sim.routers import bigquery_proxy
from gcp_sim.routers.bigquery_proxy import rewrite_colliding_unnest_alias as rewrite

TABLE = "`project-ID.dataset.gcp_billing_export_resource_v1_XXXXXX-XXXXXX-XXXXXX`"

DOC_CLUSTER_BEFORE_CREDITS = f"""SELECT
  SUM(cost) AS cost_before_credits,
  labels.value AS cluster_name
FROM  {TABLE}
LEFT JOIN UNNEST(labels) as labels
  ON labels.key = "goog-k8s-cluster-name"
GROUP BY labels.value
;"""

DOC_NAMESPACE_AFTER_CREDITS = f"""SELECT
  labels.value as namespace,
  SUM(cost) + SUM(IFNULL((SELECT SUM(c.amount) FROM UNNEST(credits) c), 0)) AS cost_after_credits,
FROM {TABLE}
LEFT JOIN UNNEST(labels) as labels
  ON labels.key = "k8s-namespace"
GROUP BY namespace
;"""

CLOUDPILOT_GKE = (
    "SELECT SUM(cost) + SUM(IFNULL((SELECT SUM(c.amount) FROM UNNEST(credits) c), 0)) AS net_cost "
    f"FROM {TABLE}, UNNEST(labels) AS labels "
    "WHERE DATE(usage_start_time) >= '2026-11-01' "
    "AND labels.key IN ('goog-k8s-cluster-name','k8s-cluster-name') AND labels.value = 'gke-prod'"
)


def test_doc_cluster_query_renames_only_the_colliding_alias() -> None:
    assert rewrite(DOC_CLUSTER_BEFORE_CREDITS) == DOC_CLUSTER_BEFORE_CREDITS.replace(
        "labels.value", "labels__unnest.value"
    ).replace("labels.key", "labels__unnest.key").replace("as labels\n", "as labels__unnest\n")


def test_doc_namespace_query_keeps_the_non_colliding_credits_alias() -> None:
    out = rewrite(DOC_NAMESPACE_AFTER_CREDITS)
    assert "UNNEST(credits) c)" in out and "c.amount" in out
    assert "UNNEST(labels) as labels__unnest" in out
    assert "labels__unnest.value as namespace" in out and 'labels__unnest.key = "k8s-namespace"' in out


def test_cloudpilot_query_is_rewritten() -> None:
    out = rewrite(CLOUDPILOT_GKE)
    assert "UNNEST(labels) AS labels__unnest" in out
    assert "labels__unnest.key IN" in out and "labels__unnest.value = 'gke-prod'" in out
    assert " labels." not in out


def test_query_without_collision_is_unchanged() -> None:
    sql = f"SELECT l.value, SUM(cost) FROM {TABLE}, UNNEST(labels) AS l WHERE l.key = 'k8s-namespace' GROUP BY 1"
    assert rewrite(sql) == sql


def test_member_references_are_not_touched() -> None:
    sql = f"SELECT t.labels.key, project.labels, labels.value FROM {TABLE} t, UNNEST(labels) AS labels"
    out = rewrite(sql)
    assert "t.labels.key" in out and "project.labels" in out
    assert "labels__unnest.value" in out


@pytest.fixture()
def proxied(
    fixtures_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> tuple[TestClient, list[tuple[str, str, bytes | None]]]:
    monkeypatch.setenv("GCP_SIM_FIXTURES_DIR", str(fixtures_dir))
    monkeypatch.setenv(bigquery_proxy.UPSTREAM_VARIABLE, "http://bq.invalid:9050")
    seen: list[tuple[str, str, bytes | None]] = []

    def forward(method: str, url: str, headers: dict[str, str], body: bytes | None) -> tuple[int, bytes, dict[str, str]]:
        seen.append((method, url, body))
        return 200, b'{"ok": true}', {"Content-Type": "application/json"}

    monkeypatch.setattr(bigquery_proxy, "_forward", forward)
    from gcp_sim.app import create_app

    return TestClient(create_app()), seen


def test_jobs_query_body_is_rewritten_and_forwarded(proxied: tuple[TestClient, list[Any]]) -> None:
    client, seen = proxied
    answer = client.post("/bigquery/v2/projects/p/queries?prettyPrint=false", json={"query": CLOUDPILOT_GKE})
    assert answer.status_code == 200 and answer.json() == {"ok": True}
    method, url, body = seen[-1]
    assert method == "POST" and url == "http://bq.invalid:9050/bigquery/v2/projects/p/queries?prettyPrint=false"
    assert json.loads(body)["query"] == rewrite(CLOUDPILOT_GKE)


def test_jobs_insert_body_is_rewritten(proxied: tuple[TestClient, list[Any]]) -> None:
    client, seen = proxied
    job = {"configuration": {"query": {"query": DOC_CLUSTER_BEFORE_CREDITS, "useLegacySql": False}}}
    client.post("/bigquery/v2/projects/p/jobs", json=job)
    sent = json.loads(seen[-1][2])
    assert sent["configuration"]["query"]["query"] == rewrite(DOC_CLUSTER_BEFORE_CREDITS)
    assert sent["configuration"]["query"]["useLegacySql"] is False


def test_other_requests_are_forwarded_byte_for_byte(proxied: tuple[TestClient, list[Any]]) -> None:
    client, seen = proxied
    raw = b'{"rows": [{"json": {"labels": "x"}}]}'
    client.post("/bigquery/v2/projects/p/datasets/d/tables/t/insertAll", content=raw)
    assert seen[-1][2] == raw
    client.get("/bigquery/v2/projects/p/queries/job-1?location=US")
    assert seen[-1][:2] == ("GET", "http://bq.invalid:9050/bigquery/v2/projects/p/queries/job-1?location=US")


def test_router_is_not_mounted_without_upstream(client: TestClient) -> None:
    assert not bigquery_proxy.upstream()
    assert client.post("/bigquery/v2/projects/p/queries", json={"query": "SELECT 1"}).status_code == 404
