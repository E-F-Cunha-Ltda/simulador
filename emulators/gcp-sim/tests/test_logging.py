"""Cloud Logging route tests: the VPC Flow Logs read the way the API publishes them.

The contract these tests hold the service to:

* ``logs.list`` answers with ``logNames`` and lists ONLY the logs that have entries;
* ``entries.list`` answers with ``entries`` and the entries are the ESTATE'S OWN flow
  logs -- the records the generator renders, projected into ``LogEntry`` objects;
* the entry's timestamp is the timestamp of the event that originated it, never a clock
  of the simulator's own;
* a filter the emulator does not read is REFUSED, never ignored.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from typing import Any

import pytest
from fastapi.testclient import TestClient

from tools.synthetic_clouds.model.estate import CanonicalEstate
from tools.synthetic_clouds.render.gcp_flow_logs import GcpFlowLogsRenderer

_AUTH = {"Authorization": "Bearer synthetic-token"}

#: A project of the estate that carries flow logs.
_PROJECT = "contoso-prod-01"

#: A project the estate does not carry.
_ABSENT_PROJECT = "contoso-prod-does-not-exist"

#: The log the subnet flow logs live in.
_LOG_NAME = f"projects/{_PROJECT}/logs/compute.googleapis.com%2Fvpc_flows"


@pytest.fixture(scope="module")
def estate() -> CanonicalEstate:
    """The frozen estate the service reads (the same one the app boots with)."""
    from gcp_sim.estate import load_estate

    return load_estate()


def _records(estate: CanonicalEstate) -> list[dict[str, Any]]:
    """The estate's flow log records, as the generator renders them."""
    return GcpFlowLogsRenderer().build_records(estate)


def _expected_payload(record: Mapping[str, Any]) -> dict[str, Any]:
    """The record's populated fields, nested -- written here independently of the service.

    The service builds the payload with its own helper; this one is written from the
    record format itself, so the two agreeing is a check and not a tautology.
    """

    def empty(value: Any) -> bool:
        if value is None:
            return True
        if isinstance(value, str):
            return value.strip().lower() in {"", "{}", "[]", "null", "none", "nan"}
        if isinstance(value, (list, tuple, dict, set)):
            return len(value) == 0
        return False

    payload: dict[str, Any] = {}
    for path, value in record.items():
        if empty(value):
            continue
        node = payload
        parts = path.split(".")
        for part in parts[:-1]:
            node = node.setdefault(part, {})
        node[parts[-1]] = value
    return payload


def _post(client: TestClient, body: dict[str, Any]) -> Any:
    return client.post("/v2/entries:list", headers=_AUTH, json=body)


# ── logs.list ─────────────────────────────────────────────────────────────────


def test_logs_list_publishes_the_flow_log(client: TestClient) -> None:
    resp = client.get(f"/v2/projects/{_PROJECT}/logs", headers=_AUTH)
    assert resp.status_code == 200
    assert resp.json() == {"logNames": [_LOG_NAME]}


def test_logs_list_of_a_project_without_entries_is_empty(client: TestClient) -> None:
    resp = client.get(f"/v2/projects/{_ABSENT_PROJECT}/logs", headers=_AUTH)
    assert resp.status_code == 200
    assert resp.json() == {"logNames": []}


def test_logs_list_missing_bearer_401(client: TestClient) -> None:
    resp = client.get(f"/v2/projects/{_PROJECT}/logs")
    assert resp.status_code == 401
    assert resp.json()["error"]["status"] == "UNAUTHENTICATED"


def test_logs_list_parent_that_is_not_a_project_400(client: TestClient) -> None:
    resp = client.get("/v2/organizations/900900900/logs", headers=_AUTH)
    assert resp.status_code == 400
    assert resp.json()["error"]["status"] == "INVALID_ARGUMENT"


def test_logs_list_resource_names_add_the_parent(client: TestClient) -> None:
    """``resourceNames`` narrows the list of resources; the parent is ADDED to it."""
    resp = client.get(
        f"/v2/projects/{_PROJECT}/logs",
        headers=_AUTH,
        params={"resourceNames": f"projects/{_ABSENT_PROJECT}"},
    )
    assert resp.status_code == 200
    assert resp.json() == {"logNames": [_LOG_NAME]}


def test_logs_list_resource_name_that_is_not_a_project_400(client: TestClient) -> None:
    resp = client.get(
        f"/v2/projects/{_PROJECT}/logs",
        headers=_AUTH,
        params={"resourceNames": "organizations/900900900"},
    )
    assert resp.status_code == 400
    assert resp.json()["error"]["status"] == "INVALID_ARGUMENT"


# ── entries.list ──────────────────────────────────────────────────────────────


def test_entries_list_answers_the_estate_flow_logs(client: TestClient) -> None:
    resp = _post(client, {"resourceNames": [f"projects/{_PROJECT}"], "pageSize": 1000})
    assert resp.status_code == 200
    entries = resp.json()["entries"]
    assert entries
    for entry in entries:
        assert entry["logName"] == _LOG_NAME
        assert entry["resource"]["type"] == "gce_subnetwork"
        assert entry["resource"]["labels"]["project_id"] == _PROJECT
        assert entry["resource"]["labels"]["subnetwork_name"]
        assert entry["insertId"]
        assert entry["jsonPayload"]


def test_entries_are_the_estate_flow_logs_not_a_version_of_them(
    client: TestClient, estate: CanonicalEstate
) -> None:
    """Every entry is one rendered record -- same payload, same count."""
    resp = _post(client, {"resourceNames": [f"projects/{_PROJECT}"], "pageSize": 1000})
    entries = resp.json()["entries"]
    published = {json.dumps(entry["jsonPayload"], sort_keys=True) for entry in entries}
    expected = {
        json.dumps(_expected_payload(record), sort_keys=True)
        for record in _records(estate)
        if _reporting_project(record) == _PROJECT
    }
    assert published == expected


def _reporting_project(record: Mapping[str, Any]) -> str:
    """The project of the side that reported the flow -- the log's own project."""
    side = "src" if record["reporter"] == "SRC" else "dest"
    return str(record[f"{side}_vpc.project_id"] or "")


def test_entry_timestamp_is_the_timestamp_of_the_event(
    client: TestClient, estate: CanonicalEstate
) -> None:
    """The entry's timestamp is the record's own ``end_time`` -- never a clock of ours."""
    resp = _post(client, {"resourceNames": [f"projects/{_PROJECT}"], "pageSize": 1000})
    entries = resp.json()["entries"]
    ends = {record["end_time"] for record in _records(estate)}
    for entry in entries:
        assert entry["timestamp"] in ends
        assert entry["receiveTimestamp"] == entry["timestamp"]
        assert entry["jsonPayload"]["end_time"] == entry["timestamp"]


def test_entries_list_default_page_size_is_fifty(client: TestClient) -> None:
    resp = _post(client, {"resourceNames": [f"projects/{_PROJECT}"]})
    assert resp.status_code == 200
    body = resp.json()
    assert len(body["entries"]) == 50
    assert "nextPageToken" in body


def test_entries_list_paginates(client: TestClient) -> None:
    first = _post(client, {"resourceNames": [f"projects/{_PROJECT}"], "pageSize": 2})
    body = first.json()
    assert len(body["entries"]) == 2
    token = body["nextPageToken"]
    second = _post(
        client, {"resourceNames": [f"projects/{_PROJECT}"], "pageSize": 2, "pageToken": token}
    )
    assert second.status_code == 200
    following = second.json()["entries"]
    assert len(following) == 2
    assert {entry["insertId"] for entry in body["entries"]}.isdisjoint(
        {entry["insertId"] for entry in following}
    )


def test_entries_list_order_by_timestamp_desc(client: TestClient) -> None:
    ascending = _post(client, {"resourceNames": [f"projects/{_PROJECT}"], "pageSize": 20}).json()
    descending = _post(
        client, {"resourceNames": [f"projects/{_PROJECT}"], "pageSize": 20, "orderBy": "timestamp desc"}
    ).json()
    assert [entry["timestamp"] for entry in ascending["entries"]] == sorted(
        entry["timestamp"] for entry in ascending["entries"]
    )
    assert [entry["timestamp"] for entry in descending["entries"]] == sorted(
        (entry["timestamp"] for entry in descending["entries"]), reverse=True
    )


def test_entries_list_of_a_project_the_estate_does_not_carry_is_empty(client: TestClient) -> None:
    resp = _post(client, {"resourceNames": [f"projects/{_ABSENT_PROJECT}"]})
    assert resp.status_code == 200
    assert resp.json() == {"entries": []}


def test_entries_list_requires_resource_names(client: TestClient) -> None:
    resp = _post(client, {})
    assert resp.status_code == 400
    assert resp.json()["error"]["status"] == "INVALID_ARGUMENT"


def test_entries_list_resource_name_that_is_not_a_project_400(client: TestClient) -> None:
    resp = _post(client, {"resourceNames": ["organizations/900900900"]})
    assert resp.status_code == 400
    assert resp.json()["error"]["status"] == "INVALID_ARGUMENT"


def test_entries_list_negative_page_size_is_refused(client: TestClient) -> None:
    resp = _post(client, {"resourceNames": [f"projects/{_PROJECT}"], "pageSize": -1})
    assert resp.status_code == 400
    assert resp.json()["error"]["status"] == "INVALID_ARGUMENT"


def test_entries_list_unknown_order_by_is_refused(client: TestClient) -> None:
    resp = _post(client, {"resourceNames": [f"projects/{_PROJECT}"], "orderBy": "bytes asc"})
    assert resp.status_code == 400
    assert resp.json()["error"]["status"] == "INVALID_ARGUMENT"


def test_entries_list_missing_bearer_401(client: TestClient) -> None:
    resp = client.post("/v2/entries:list", json={"resourceNames": [f"projects/{_PROJECT}"]})
    assert resp.status_code == 401
    assert resp.json()["error"]["status"] == "UNAUTHENTICATED"


def test_entries_list_malformed_body_400(client: TestClient) -> None:
    resp = client.post(
        "/v2/entries:list", headers={**_AUTH, "content-type": "application/json"}, content=b"{"
    )
    assert resp.status_code == 400
    assert resp.json()["error"]["status"] == "INVALID_ARGUMENT"


# ── the filter ────────────────────────────────────────────────────────────────


def test_entries_list_filter_by_log_name(client: TestClient) -> None:
    resp = _post(
        client,
        {"resourceNames": [f"projects/{_PROJECT}"], "pageSize": 5, "filter": f'logName="{_LOG_NAME}"'},
    )
    assert resp.status_code == 200
    entries = resp.json()["entries"]
    assert entries
    assert {entry["logName"] for entry in entries} == {_LOG_NAME}


def test_entries_list_filter_by_log_name_that_matches_nothing(client: TestClient) -> None:
    resp = _post(
        client,
        {
            "resourceNames": [f"projects/{_PROJECT}"],
            "filter": 'logName="projects/contoso-prod-01/logs/compute.googleapis.com%2Factivity"',
        },
    )
    assert resp.status_code == 200
    assert resp.json() == {"entries": []}


def test_entries_list_filter_by_resource_type(client: TestClient) -> None:
    resp = _post(
        client,
        {"resourceNames": [f"projects/{_PROJECT}"], "pageSize": 5, "filter": 'resource.type="gce_subnetwork"'},
    )
    assert resp.status_code == 200
    entries = resp.json()["entries"]
    assert entries
    assert {entry["resource"]["type"] for entry in entries} == {"gce_subnetwork"}


def test_entries_list_filter_by_json_payload(client: TestClient) -> None:
    everything = _post(client, {"resourceNames": [f"projects/{_PROJECT}"], "pageSize": 1000}).json()
    protocol = everything["entries"][0]["jsonPayload"]["connection"]["protocol"]
    resp = _post(
        client,
        {
            "resourceNames": [f"projects/{_PROJECT}"],
            "pageSize": 1000,
            "filter": f"jsonPayload.connection.protocol={protocol}",
        },
    )
    assert resp.status_code == 200
    entries = resp.json()["entries"]
    assert entries
    assert {entry["jsonPayload"]["connection"]["protocol"] for entry in entries} == {protocol}


def test_entries_list_filter_that_is_not_read_is_refused(client: TestClient) -> None:
    """A filter this emulator does not read is REFUSED -- never silently ignored."""
    resp = _post(
        client,
        {
            "resourceNames": [f"projects/{_PROJECT}"],
            "filter": "severity>=WARNING AND resource.type=\"gce_subnetwork\"",
        },
    )
    assert resp.status_code == 400
    assert resp.json()["error"]["status"] == "INVALID_ARGUMENT"


def test_entries_list_filter_on_a_field_the_emulator_does_not_publish_is_refused(
    client: TestClient,
) -> None:
    resp = _post(
        client,
        {"resourceNames": [f"projects/{_PROJECT}"], "filter": 'httpRequest.status="200"'},
    )
    assert resp.status_code == 400
    assert resp.json()["error"]["status"] == "INVALID_ARGUMENT"


def test_entries_list_filter_longer_than_the_published_maximum_is_refused(
    client: TestClient,
) -> None:
    resp = _post(client, {"resourceNames": [f"projects/{_PROJECT}"], "filter": "a" * 20_001})
    assert resp.status_code == 400
    assert resp.json()["error"]["status"] == "INVALID_ARGUMENT"
