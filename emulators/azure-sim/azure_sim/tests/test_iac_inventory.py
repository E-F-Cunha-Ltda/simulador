"""Contract tests for the Resource Graph inventory surface (IAC-F6).

The surface the consumer's Azure inventory collector calls is the official POST
(``/providers/Microsoft.ResourceGraph/resources?api-version=2022-10-01``) whose
continuation travels in the BODY (``options.$skipToken``) and comes back in the
response as an opaque ``$skipToken``. The contract it has to honour is:

* the envelope is ``{"count": N, "data": [...], "$skipToken": "..."}``;
* every row carries ``id``, ``name``, ``type``, ``location``, ``tags``;
* the IaC marker lives INSIDE ``tags`` (``ManagedBy=terraform``), on the assets the
  estate says are IaC-managed, and never as a field of its own.
"""

from __future__ import annotations

_URL = "/providers/Microsoft.ResourceGraph/resources?api-version=2022-10-01"
_MARKER = "ManagedBy"


def _rows(client) -> list[dict]:
    resp = client.post(_URL, json={})
    assert resp.status_code == 200
    return resp.json()["data"]


def test_resource_graph_rows_carry_the_official_fields(api_client) -> None:
    client, _ = api_client
    rows = _rows(client)
    assert rows
    for row in rows:
        assert set(row) >= {"id", "name", "type", "location", "tags"}
        assert row["id"]
        assert isinstance(row["tags"], dict)
    # The ARM id is what a resource type with an ARM path carries; the types the estate
    # has no ARM path for keep the estate's own uuid (the emulator says so, and says why).
    assert any(row["id"].startswith("/subscriptions/") for row in rows)


def test_resource_graph_tags_carry_the_managedby_marker(api_client) -> None:
    """The marker is a TAG (a field Azure publishes), on the managed assets."""
    from azure_sim.projections import arm, scope

    client, app = api_client
    rows = _rows(client)
    marked = {row["id"] for row in rows if (row.get("tags") or {}).get(_MARKER) == "terraform"}
    assert marked, "the estate marks a share of its assets as IaC-managed"

    estate = app.state.estate
    expected = {
        arm.resource_id_for(estate, resource) or str(asset.resource_uuid)
        for asset, resource in scope.inventory(estate)
        if asset.managed_by_iac and resource is not None
    }
    assert marked == expected

    # The split is partial, and the simulator's join flag never reaches the wire.
    assert len(marked) < len(rows)
    assert all("managedByIac" not in row for row in rows)


def test_resource_graph_paginates_with_the_body_token(api_client) -> None:
    """The continuation travels in the BODY and comes back opaque."""
    client, _ = api_client
    first = client.post(_URL, json={"options": {"$top": 2}}).json()
    assert first["count"] == 2
    token = first["$skipToken"]
    assert token
    assert not token.startswith("http"), "the continuation is an opaque token, not a URL"

    second = client.post(_URL, json={"options": {"$top": 2, "$skipToken": token}}).json()
    assert second["count"] == 2
    assert {row["id"] for row in second["data"]}.isdisjoint({row["id"] for row in first["data"]})


def test_resource_graph_last_page_has_no_token(api_client) -> None:
    client, _ = api_client
    body = client.post(_URL, json={"options": {"$top": 1000}}).json()
    assert body["count"] > 0
    assert "$skipToken" not in body


def test_resource_graph_malformed_body_token_400(api_client) -> None:
    client, _ = api_client
    resp = client.post(_URL, json={"options": {"$skipToken": "@@garbage@@"}})
    assert resp.status_code == 400
    assert "error" in resp.json()


def test_resource_graph_unknown_version_400(api_client) -> None:
    client, _ = api_client
    resp = client.post(
        "/providers/Microsoft.ResourceGraph/resources?api-version=1999-01-01", json={}
    )
    assert resp.status_code == 400
    assert "error" in resp.json()
