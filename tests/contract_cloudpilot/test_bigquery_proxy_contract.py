"""The gcp-sim BigQuery proxy answers the GKE cost allocation queries the same as the emulator answers them with the
alias renamed by hand: the workaround changes nothing but the colliding alias (decision A, 2026-12-04).

Queries: https://docs.cloud.google.com/kubernetes-engine/docs/how-to/cost-allocations ("Get cluster costs before
credits", "Get total GKE-related costs by SKU"), read 2026-12-04, with the documented placeholder table replaced
by the seeded export table. The proxy is ``emulators/gcp-sim/gcp_sim/routers/bigquery_proxy.py``; it is a workaround
of a limit of the third-party emulator (``ghcr.io/jjviscomi/bqemulator``), not of the BigQuery contract.
"""

from __future__ import annotations

import json
import ssl
import urllib.request
from typing import Any

import pytest

from . import _stack
from .conftest import Contract

CLUSTER_BEFORE_CREDITS = """SELECT
  SUM(cost) AS cost_before_credits,
  labels.value AS cluster_name
FROM  `{table}`
LEFT JOIN UNNEST(labels) as labels
  ON labels.key = "goog-k8s-cluster-name"
GROUP BY labels.value
;"""

COSTS_BY_SKU = """SELECT
  project.id AS project_id,
  labels.value AS cluster_name,
  sku.id AS sku_id,
  sku.description AS sku_description,
  SUM(cost) AS cost
FROM `{table}`
JOIN UNNEST(labels) AS labels
  ON labels.key = "goog-k8s-cluster-name"
GROUP BY
  cluster_name, project_id, sku_description, sku_id
;"""


def _query(base: str, sql: str, context: ssl.SSLContext | None = None) -> list[Any]:
    body = json.dumps({"query": sql, "useLegacySql": False}).encode()
    request = urllib.request.Request(  # noqa: S310 - loopback
        f"{base}/bigquery/v2/projects/synthetic/queries", data=body,
        headers={"Content-Type": "application/json"}, method="POST",
    )
    with urllib.request.urlopen(request, timeout=120, context=context) as response:  # noqa: S310
        answer = json.loads(response.read())
    return sorted(json.dumps(row, sort_keys=True) for row in answer.get("rows", []))


@pytest.mark.parametrize("published", [CLUSTER_BEFORE_CREDITS, COSTS_BY_SKU], ids=["cluster", "sku"])
def test_published_query_answers_the_same_through_the_proxy(contract: Contract, published: str) -> None:  # noqa: ARG001
    table = json.loads((_stack.WORK / "billing" / "gcp.json").read_text(encoding="utf-8"))["table"]
    sql = published.format(table=table)
    renamed = sql.replace("labels.", "l.").replace("UNNEST(labels) as labels", "UNNEST(labels) AS l").replace(
        "UNNEST(labels) AS labels", "UNNEST(labels) AS l"
    )
    assert "labels" in renamed and " labels." not in renamed
    direct = _query(f"http://127.0.0.1:{_stack.PORTS['bq']}", renamed)
    context = ssl.create_default_context(cafile=str(_stack.TLS / "ca.crt"))
    context.check_hostname = False  # the leaf names bigquery.googleapis.com; the harness dials the loopback port
    proxied = _query(f"https://127.0.0.1:{_stack.PORTS['gcp']}", sql, context)
    assert direct, "the seeded export has no GKE cluster rows"
    assert proxied == direct
