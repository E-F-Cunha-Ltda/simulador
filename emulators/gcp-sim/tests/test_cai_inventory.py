"""Contract tests for the Cloud Asset Inventory inventory surface (IAC-F6).

The surface the consumer's GCP inventory collector calls is the official GET
(``/v1/{scope}:searchAllResources``, query parameters ``pageSize``, ``pageToken``,
``readMask``), and the contract it has to honour is threefold:

* the envelope is ``{"results": [...], "nextPageToken": "..."}``;
* every result carries the official fields (``name``, ``assetType``,
  ``displayName``, ``location``, ``labels``) and the IaC marker inside
  ``labels``;
* the marker is on the assets the estate says are IaC-managed -- deterministically, and
  never as a field of its own.
"""

from __future__ import annotations

from fastapi.testclient import TestClient

_AUTH = {"Authorization": "Bearer synthetic-token"}
_PROJECT = "projects/contoso-prod-01"
_MARKER = "goog-terraform-provisioned"


def _estate():
    """The same estate the app booted with (cached per configuration)."""
    from gcp_sim.estate import load_estate

    return load_estate()


def _managed_keys(estate) -> set[tuple[str, str, str]]:
    """The (project, type, name) of every GCP asset the estate says is IaC-managed."""
    index = {r.identity.uuid: r for r in estate.resources}
    keys: set[tuple[str, str, str]] = set()
    for asset in estate.inventory:
        if not asset.managed_by_iac:
            continue
        resource = index.get(asset.resource_uuid)
        if resource is None or resource.identity.provider != "gcp":
            continue
        keys.add((resource.parent_scope_id, resource.resource_type, resource.resource_name))
    return keys


def _row_key(row: dict) -> tuple[str, str, str]:
    """The (project, type, name) a result row stands for."""
    project = str(row["project"]).removeprefix("projects/")
    asset_type = str(row["assetType"]).removesuffix(".googleapis.com")
    return (project, asset_type, str(row["displayName"]))


def test_cai_get_returns_the_official_result_fields(client: TestClient) -> None:
    resp = client.get(f"/v1/{_PROJECT}:searchAllResources", headers=_AUTH)
    assert resp.status_code == 200
    body = resp.json()
    assert "results" in body and "nextPageToken" in body
    assert body["results"]
    for row in body["results"]:
        assert set(row) >= {"name", "assetType", "displayName", "location", "labels"}
        assert row["name"].startswith("//")
        assert row["assetType"].endswith(".googleapis.com")
        assert isinstance(row["labels"], dict)
        assert all(isinstance(k, str) and isinstance(v, str) for k, v in row["labels"].items())


def test_cai_get_carries_the_terraform_marker_inside_labels(client: TestClient) -> None:
    """The marker is a LABEL (the provider's own convention), on the managed assets."""
    resp = client.get(f"/v1/{_PROJECT}:searchAllResources", headers=_AUTH)
    rows = resp.json()["results"]
    managed = _managed_keys(_estate())

    marked = [r for r in rows if r["labels"].get(_MARKER) == "true"]
    expected = {_row_key(r) for r in rows} & managed
    assert marked, "the estate marks a share of its assets as IaC-managed"
    assert {_row_key(r) for r in marked} == expected
    # The marker is a PARTIAL split: the rest of the assets carry no marker at all.
    assert len(marked) < len(rows)
    # And it never leaks as a field of its own.
    assert all("managedByIac" not in row for row in rows)


def test_cai_get_is_deterministic(client: TestClient) -> None:
    first = client.get(f"/v1/{_PROJECT}:searchAllResources", headers=_AUTH).json()
    second = client.get(f"/v1/{_PROJECT}:searchAllResources", headers=_AUTH).json()
    assert first == second


def test_cai_get_paginates_by_next_page_token(client: TestClient) -> None:
    whole = client.get(f"/v1/{_PROJECT}:searchAllResources", headers=_AUTH).json()["results"]

    page = client.get(f"/v1/{_PROJECT}:searchAllResources", headers=_AUTH, params={"pageSize": 2}).json()
    assert len(page["results"]) == 2
    assert page["nextPageToken"]

    seen: list[dict] = list(page["results"])
    token = page["nextPageToken"]
    while token:
        page = client.get(
            f"/v1/{_PROJECT}:searchAllResources",
            headers=_AUTH,
            params={"pageSize": 2, "pageToken": token},
        ).json()
        assert len(page["results"]) <= 2
        seen.extend(page["results"])
        token = page["nextPageToken"]

    assert len(seen) == len(whole)
    assert [r["name"] for r in seen] == [r["name"] for r in whole]


def test_cai_get_caps_the_page_size_at_500(client: TestClient) -> None:
    """The official cap is 500; a larger request is clamped, not rejected."""
    resp = client.get(f"/v1/{_PROJECT}:searchAllResources", headers=_AUTH, params={"pageSize": 5000})
    assert resp.status_code == 200
    assert len(resp.json()["results"]) <= 500


def test_cai_get_read_mask_narrows_the_fields(client: TestClient) -> None:
    resp = client.get(
        f"/v1/{_PROJECT}:searchAllResources",
        headers=_AUTH,
        params={"readMask": "name,assetType"},
    )
    assert resp.status_code == 200
    rows = resp.json()["results"]
    assert rows
    for row in rows:
        assert set(row) == {"name", "assetType"}


def test_cai_get_scope_selects_one_project(client: TestClient) -> None:
    """A project the estate carries answers with that project's resources only."""
    one = client.get("/v1/projects/contoso-prod-01:searchAllResources", headers=_AUTH).json()["results"]
    two = client.get("/v1/projects/contoso-prod-02:searchAllResources", headers=_AUTH).json()["results"]
    assert one and two
    assert all(row["project"] == "projects/contoso-prod-01" for row in one)
    assert all(row["project"] == "projects/contoso-prod-02" for row in two)


def test_cai_get_missing_bearer_401(client: TestClient) -> None:
    resp = client.get(f"/v1/{_PROJECT}:searchAllResources")
    assert resp.status_code == 401
    assert resp.json()["error"]["status"] == "UNAUTHENTICATED"


def test_cai_get_bad_scope_400(client: TestClient) -> None:
    resp = client.get("/v1/garbage-scope:searchAllResources", headers=_AUTH)
    assert resp.status_code == 400
    assert resp.json()["error"]["status"] == "INVALID_ARGUMENT"


def test_cai_get_malformed_page_token_400(client: TestClient) -> None:
    resp = client.get(
        f"/v1/{_PROJECT}:searchAllResources",
        headers=_AUTH,
        params={"pageToken": "@@garbage@@"},
    )
    assert resp.status_code == 400
    assert resp.json()["error"]["status"] == "INVALID_ARGUMENT"


def test_cai_get_rows_match_the_audited_renderer(client: TestClient) -> None:
    """The live route and the audited artifact describe the SAME resources.

    The renderer is the audited contract (``render/gcp_cai_search_all_resources.py``);
    the route serves the estate live. The two must agree on every field the renderer
    publishes -- the marker aside, which the artifact does not carry.
    """
    from tools.synthetic_clouds.render.gcp_cai_search_all_resources import search_all_resources

    rendered = search_all_resources(_estate())
    by_name = {row["name"]: row for row in rendered["results"]}

    served = client.get(f"/v1/{_PROJECT}:searchAllResources", headers=_AUTH).json()["results"]
    assert served
    for row in served:
        reference = by_name[row["name"]]
        assert row["assetType"] == reference["assetType"]
        assert row["displayName"] == reference["displayName"]
        assert row["location"] == reference["location"]
        assert row["project"] == reference["project"]
        assert {k: v for k, v in row["labels"].items() if k != _MARKER} == reference["labels"]
