"""Phase 3, Block 3: ``projects.alerts.list`` derived from the estate's CPU threshold crossings.

The request is the one ``googleapiclient`` builds for CloudPilot's ``_gcp_open_alerts``
(``cloud_health/gcp_collector.py:50-76``): ``GET /v3/projects/<p>/alerts?pageSize=1000[&pageToken=...]``.
Seed 123 (the gcp-sim default) holds GCP runs that are still open at the estate's observation instant.

Documented shapes: https://docs.cloud.google.com/monitoring/api/ref_v3/rest/v3/projects.alerts and
https://docs.cloud.google.com/monitoring/api/ref_v3/rest/v3/projects.alerts/list (2026-11-29).
"""

from __future__ import annotations

from typing import Any

import pytest
from tools.synthetic_clouds.model.signals import is_open_at, observation_instant

from gcp_sim import scope

AUTH = {"Authorization": "Bearer test-token"}
DOC_STATES = {"STATE_UNSPECIFIED", "OPEN", "CLOSED"}
DOC_ALERT_MEMBERS = {"name", "state", "openTime", "closeTime", "resource", "metadata", "metric", "log", "policy"}
DOC_LIST_MEMBERS = {"alerts", "nextPageToken", "totalSize"}
DOC_MONITORED_RESOURCES = {
    "gce_instance": {"project_id", "instance_id", "zone"},
    "cloudsql_database": {"project_id", "database_id", "region"},
}


def _projects(client: Any) -> list[str]:
    estate = client.app.state.estate
    return sorted({r.parent_scope_id for r in scope.resources(estate) if r.resource_type in ("compute_instance", "cloud_sql")})


def _list(client: Any, project: str, **params: Any) -> dict[str, Any]:
    response = client.get(f"/v3/projects/{project}/alerts", params=params, headers=AUTH)
    assert response.status_code == 200, response.text
    return response.json()  # type: ignore[no-any-return]


def _all(client: Any, project: str, **params: Any) -> list[dict[str, Any]]:
    """Walk ``nextPageToken`` as ``_gcp_open_alerts`` does."""
    rows: list[dict[str, Any]] = []
    token: str | None = None
    while True:
        page = _list(client, project, **({**params, "pageToken": token} if token else params))
        rows.extend(page["alerts"])
        token = page.get("nextPageToken")
        if not token:
            return rows


def test_open_alerts_as_cloudpilot_requests_them(client: Any) -> None:
    estate = client.app.state.estate
    now = observation_instant(estate.sim_now)
    by_uuid = {r.identity.uuid: r for r in scope.resources(estate)}
    opened = 0
    for project in _projects(client):
        rows = _all(client, project, pageSize=1000)
        expected = [
            s
            for s in estate.signals
            if s.metric_name == "cpu_utilization"
            and s.resource_uuid in by_uuid
            and by_uuid[s.resource_uuid].parent_scope_id == project
            and by_uuid[s.resource_uuid].resource_type in ("compute_instance", "cloud_sql")
            and s.first_crossing <= now
        ]
        assert len(rows) == len(expected)
        assert sum(r["state"] == "OPEN" for r in rows) == sum(is_open_at(s, now) for s in expected)
        opened += sum(r["state"] == "OPEN" for r in rows)
    assert opened > 0


def test_documented_members_and_enums_only(client: Any) -> None:
    for project in _projects(client):
        page = _list(client, project, pageSize=1000)
        assert set(page) <= DOC_LIST_MEMBERS and page["totalSize"] == len(page["alerts"])
        for alert in page["alerts"]:
            assert set(alert) <= DOC_ALERT_MEMBERS
            assert alert["state"] in DOC_STATES - {"STATE_UNSPECIFIED"}
            assert alert["name"].startswith(f"projects/{project}/alerts/")
            assert ("closeTime" in alert) == (alert["state"] == "CLOSED")
            assert alert["openTime"].endswith("Z")
            kind = alert["resource"]["type"]
            assert set(alert["resource"]["labels"]) <= DOC_MONITORED_RESOURCES[kind]
            assert alert["resource"]["labels"]["project_id"] == project
            assert alert["metric"]["type"].endswith("/cpu/utilization")
            assert "policy" not in alert  # unverified: no threshold policy in the estate


def test_alert_names_are_unique_and_stable(client: Any) -> None:
    names = [a["name"] for p in _projects(client) for a in _all(client, p)]
    assert len(set(names)) == len(names) > 0
    assert names == [a["name"] for p in _projects(client) for a in _all(client, p)]


def test_page_size_default_and_pagination(client: Any) -> None:
    project = max(_projects(client), key=lambda p: len(_all(client, p)))
    everything = _all(client, project)
    assert len(everything) > 3
    first = _list(client, project, pageSize=3)
    assert len(first["alerts"]) == 3 and first["nextPageToken"] and first["totalSize"] == len(everything)
    assert [a["name"] for a in _all(client, project, pageSize=3)] == [a["name"] for a in everything]
    if len(everything) > 50:
        assert len(_list(client, project)["alerts"]) == 50  # the documented default
    assert len(_list(client, project, pageSize=5000)["alerts"]) == min(1000, len(everything))  # coerced to 1000


def test_state_filter_and_order_by(client: Any) -> None:
    project = next(p for p in _projects(client) if _all(client, p, filter="state=OPEN"))
    opened = _all(client, project, filter='state="OPEN"')
    closed = _all(client, project, filter="state=CLOSED")
    assert opened and all(a["state"] == "OPEN" for a in opened) and all(a["state"] == "CLOSED" for a in closed)
    assert len(opened) + len(closed) == len(_all(client, project))
    default = [a["openTime"] for a in _all(client, project)]
    assert default == sorted(default, reverse=True)  # the documented default: openTime desc
    ascending = [a["openTime"] for a in _all(client, project, orderBy="openTime")]
    assert ascending == sorted(ascending)
    by_close = [a["closeTime"] for a in _all(client, project, orderBy="closeTime desc", filter="state=CLOSED")]
    assert by_close == sorted(by_close, reverse=True)


def test_project_without_alerts_is_the_documented_empty_page(client: Any) -> None:
    page = _list(client, "no-such-project")
    assert page == {"alerts": [], "totalSize": 0}


@pytest.mark.parametrize(
    ("params", "path"),
    [
        ({"filter": "severity=WARNING"}, "/v3/projects/p/alerts"),
        ({"orderBy": "name"}, "/v3/projects/p/alerts"),
        ({"pageToken": "garbage"}, "/v3/projects/p/alerts"),
        ({}, "/v3/folders/p/alerts"),
    ],
)
def test_invalid_requests_are_refused(client: Any, params: dict[str, str], path: str) -> None:
    response = client.get(path, params=params, headers=AUTH)
    assert response.status_code == 400
    assert response.json()["error"]["status"] == "INVALID_ARGUMENT"


def test_alerts_require_a_bearer(client: Any) -> None:
    assert client.get("/v3/projects/p/alerts").status_code == 401


def test_service_health_events_stay_the_documented_empty_envelope(client: Any) -> None:
    """No estate fact is a Google-side incident, so nothing is invented (blocking limitation)."""
    response = client.get("/v1/projects/p/locations/-/events", params={"filter": 'state="ACTIVE"', "pageSize": 10}, headers=AUTH)
    assert response.status_code == 200 and response.json()["events"] == []
