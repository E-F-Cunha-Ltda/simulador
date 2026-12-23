"""Contract tests for the Resource Graph inventory surface (IAC-F6).

The surface the consumer's Azure inventory collector calls is the official POST
(``/providers/Microsoft.ResourceGraph/resources?api-version=2022-10-01``) whose
continuation travels in the BODY (``options.$skipToken``) and comes back in the
response as an opaque ``$skipToken``. The contract it has to honour is:

* the envelope is ``{"count": N, "data": [...], "$skipToken": "..."}``;
* every row carries ``id``, ``name``, ``type``, ``location``, ``tags``;
* the IaC marker lives INSIDE ``tags`` (``ManagedBy=terraform``), on the assets the
  estate says are IaC-managed, and never as a field of its own.

**These tests do not assume a page size.** The app is session-scoped and another
test replaces ``app.state.settings.api_page_size`` with 2 to exercise the Cost
Management paging, so a page here is whatever the emulator is configured to serve,
narrowed by ``options.$top``. Every assertion that needs "all the rows" therefore
PAGINATES to the end, following the token the emulator itself hands back.
"""

from __future__ import annotations

_URL = "/providers/Microsoft.ResourceGraph/resources?api-version=2022-10-01"
_MARKER = "ManagedBy"


def _pages(client, top: int = 1000) -> list[dict]:
    """Every page of the Resource Graph, following the continuation to the end."""
    pages: list[dict] = []
    token: str | None = None
    while True:
        options: dict[str, object] = {"$top": top}
        if token:
            options["$skipToken"] = token
        body = client.post(_URL, json={"options": options}).json()
        pages.append(body)
        token = body.get("$skipToken")
        if not token:
            break
    return pages


def _rows(client) -> list[dict]:
    """Every row of the Resource Graph."""
    rows: list[dict] = []
    for page in _pages(client):
        rows.extend(page["data"])
    return rows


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


def test_resource_graph_ends_without_a_token(api_client) -> None:
    """The last page carries no continuation; every earlier one does."""
    client, _ = api_client
    pages = _pages(client)
    assert pages
    for page in pages[:-1]:
        assert page["$skipToken"], "a page that is not the last one carries the continuation"
    assert "$skipToken" not in pages[-1]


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


_SECURITYRESOURCES_URL = "/providers/Microsoft.ResourceGraph/securityresources?api-version=2022-10-01"


def _collect(client, body: dict | None = None, url: str = _URL) -> list[dict]:
    """Every row of one Resource Graph table, following the continuation to the end."""
    rows: list[dict] = []
    token: str | None = None
    while True:
        options: dict[str, object] = {"$top": 1000}
        if token:
            options["$skipToken"] = token
        payload = dict(body or {})
        payload["options"] = options
        page = client.post(url, json=payload).json()
        rows.extend(page["data"])
        token = page.get("$skipToken")
        if not token:
            break
    return rows


def test_resource_graph_subscriptions_restrict_the_rows_to_one_subscription(api_client) -> None:
    """The F3 body selects one subscription and the answer must hold only that scope.

    F3 sends ``subscriptions: [self._subscription_id]`` (the GUID the account holds)
    and reads the resources of that one subscription. The emulator also accepts the
    estate's own subscription label here, like its other subscription-scoped surfaces.
    """
    from azure_sim.projections import scope
    from tools.synthetic_clouds.model.identity import azure_subscription_guid

    client, app = api_client
    estate = app.state.estate
    guid = azure_subscription_guid(estate.seed, "sub-01")
    expected = sum(1 for r in scope.resources(estate) if r.parent_scope_id == "sub-01")

    rows = _collect(client, {"subscriptions": [guid]})
    assert expected > 0
    assert len(rows) == expected
    assert {row["subscriptionId"] for row in rows} == {"sub-01"}
    assert _collect(client, {"subscriptions": ["sub-01"]}) == rows
    # Without the scope field the estate is still whole (the pre-existing contract).
    assert len(_collect(client)) > len(rows)


def test_resource_graph_unknown_subscription_selects_nothing(api_client) -> None:
    client, _ = api_client
    resp = client.post(
        _URL,
        json={
            "subscriptions": ["00000000-0000-0000-0000-000000000000"],
            "options": {"$top": 1000},
        },
    )
    assert resp.status_code == 200
    payload = resp.json()
    assert payload["count"] == 0
    assert payload["data"] == []
    assert "$skipToken" not in payload


def test_resource_graph_subscriptions_also_scope_securityresources(api_client) -> None:
    from tools.synthetic_clouds.model.identity import azure_subscription_guid

    client, app = api_client
    guid = azure_subscription_guid(app.state.estate.seed, "sub-01")
    resource_ids = {row["id"] for row in _collect(client, {"subscriptions": [guid]})}

    scoped = _collect(client, {"subscriptions": [guid]}, url=_SECURITYRESOURCES_URL)
    whole = _collect(client, url=_SECURITYRESOURCES_URL)

    assert scoped
    assert {row["id"] for row in scoped} == resource_ids
    assert len(scoped) < len(whole)
