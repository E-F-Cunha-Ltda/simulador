"""Cost Management Query contract: request-driven columns + GET continuation.

The CloudPilot Azure reader sends an aggregation alias (``CostInBillingCurrency``)
and a grouping list; the REAL Query API echoes those names as columns and
continues a page with a plain ``GET`` of ``nextLink``. These two facts are what
let the reader consume the simulator without any adaptation, so they are pinned
here.
"""

from __future__ import annotations

from dataclasses import replace

_API_VERSION = "2025-03-01"
_SCOPE = "/subscriptions/0de2e68d-bb29-52ac-9934-b4d930c33902"
_QUERY = {
    "type": "ActualCost",
    "timeframe": "Custom",
    "dataset": {
        "granularity": "Daily",
        "aggregation": {"CostInBillingCurrency": {"name": "Cost", "function": "Sum"}},
        "grouping": [
            {"type": "Dimension", "name": "MeterCategory"},
            {"type": "Dimension", "name": "BillingPeriodStartDate"},
            {"type": "Dimension", "name": "BillingPeriodEndDate"},
        ],
    },
}


def test_query_echoes_requested_alias_and_dimensions(api_client) -> None:
    client, _app = api_client
    resp = client.post(
        f"{_SCOPE}/providers/Microsoft.CostManagement/query?api-version={_API_VERSION}",
        json=_QUERY,
    )
    assert resp.status_code == 200
    columns = [column["name"] for column in resp.json()["properties"]["columns"]]
    assert columns[0] == "CostInBillingCurrency", columns
    assert "PreTaxCost" not in columns
    assert "MeterCategory" in columns
    assert "BillingPeriodStartDate" in columns
    assert "BillingPeriodEndDate" in columns
    # Every row matches the column count (the echo is positional).
    rows = resp.json()["properties"]["rows"]
    assert rows and all(len(row) == len(columns) for row in rows)


def test_next_link_is_served_by_a_plain_get(api_client) -> None:
    client, app = api_client
    # Force a tiny page so the first response carries a nextLink.
    app.state.settings = replace(app.state.settings, api_page_size=2)
    first = client.post(
        f"{_SCOPE}/providers/Microsoft.CostManagement/query?api-version={_API_VERSION}",
        json=_QUERY,
    )
    assert first.status_code == 200
    link = first.json()["properties"]["nextLink"]
    assert link, "expected a continuation link with page size 2"

    second = client.get(link)
    assert second.status_code == 200, second.text
    second_rows = second.json()["properties"]["rows"]
    assert len(second_rows) == 2
    assert second_rows != first.json()["properties"]["rows"]


def test_envelope_conforms_to_the_published_query_result(api_client) -> None:
    """``QueryResult`` (api 2025-03-01): ``properties.{columns,rows,nextLink}``, no top-level link.

    Official page consulted 2026-11-28 (``specs/azure/cost-management-query-usage.schema.json``):
    ``UsageDate`` is a ``Number`` column whose cells are the integer ``YYYYMMDD``, and the
    only column types shown are ``Number`` and ``String``.
    """
    client, _app = api_client
    resp = client.post(
        f"{_SCOPE}/providers/Microsoft.CostManagement/query?api-version={_API_VERSION}",
        json=_QUERY,
    )
    assert resp.status_code == 200
    body = resp.json()
    assert set(body) == {"properties"}, "nextLink is a member of properties, not of the envelope"
    props = body["properties"]
    assert set(props) == {"columns", "rows", "nextLink"}
    types = {column["type"] for column in props["columns"]}
    assert types <= {"Number", "String"}, types
    names = [column["name"] for column in props["columns"]]
    index = names.index("UsageDate")
    assert props["columns"][index]["type"] == "Number"
    assert props["rows"] and all(
        isinstance(row[index], int) and 20000101 <= row[index] <= 20991231 for row in props["rows"]
    )


def test_query_accepts_every_version_the_page_lists(api_client) -> None:
    client, _app = api_client
    for version in ("2022-10-01", "2023-11-01", "2024-08-01", "2025-03-01", "2026-06-01"):
        resp = client.post(
            f"{_SCOPE}/providers/Microsoft.CostManagement/query?api-version={version}", json=_QUERY
        )
        assert resp.status_code == 200, (version, resp.text)
