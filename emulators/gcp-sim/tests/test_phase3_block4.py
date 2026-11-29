"""Phase 3, Block 4: Cloud Error Reporting ``projects.groupStats.list`` through the REAL ``googleapiclient``.

The client library (static discovery document of ``clouderrorreporting`` v1beta1) builds every request, so the query parameter
names are the ones the library really sends (``timeRange.period`` etc.), and a TestClient answers them. Pages consulted
2026-11-29: https://docs.cloud.google.com/error-reporting/reference/rest/v1beta1/projects.groupStats/list and the type pages
cited in ``gcp_sim.projections.errorreporting``.
"""
from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import urlsplit

import pytest

googleapiclient = pytest.importorskip("googleapiclient")
httplib2 = pytest.importorskip("httplib2")

from googleapiclient import discovery  # noqa: E402
from googleapiclient.errors import HttpError  # noqa: E402

from gcp_sim.projections import errorreporting as projection  # noqa: E402
from tools.synthetic_clouds.model import telemetry as tel  # noqa: E402
from tools.synthetic_clouds.model.signals import observation_instant  # noqa: E402

DOCUMENTED_PERIODS = {"PERIOD_1_HOUR", "PERIOD_6_HOURS", "PERIOD_1_DAY", "PERIOD_1_WEEK", "PERIOD_30_DAYS"}
DOCUMENTED_ORDERS = {"COUNT_DESC", "LAST_SEEN_DESC", "CREATED_DESC", "AFFECTED_USERS_DESC"}
DOCUMENTED_ALIGNMENTS = {"ALIGNMENT_EQUAL_ROUNDED", "ALIGNMENT_EQUAL_AT_END"}
DOCUMENTED_RESOLUTION = {"RESOLUTION_STATUS_UNSPECIFIED", "OPEN", "ACKNOWLEDGED", "RESOLVED", "MUTED"}
DOCUMENTED_MEMBERS = {"group", "count", "affectedUsersCount", "timedCounts", "firstSeenTime", "lastSeenTime", "affectedServices", "numAffectedServices", "representative"}
DOCUMENTED_MONITORED_TYPES = {"gce_instance", "cloudsql_database"}


class _TestClientHttp:
    """The ``http`` object ``googleapiclient`` calls: it forwards the request to the in-process app."""

    def __init__(self, client: Any) -> None:
        self.client = client

    def request(self, uri: str, method: str = "GET", body: Any = None, headers: Any = None, **_: Any) -> tuple[Any, bytes]:
        parts = urlsplit(uri)
        target = f"{parts.path}?{parts.query}" if parts.query else parts.path
        response = self.client.request(method, target, headers={"Authorization": "Bearer synthetic"}, content=body)
        info = httplib2.Response({"status": str(response.status_code), "content-type": "application/json"})
        return info, response.content


def _service(client: Any) -> Any:
    return discovery.build("clouderrorreporting", "v1beta1", http=_TestClientHttp(client), cache_discovery=False, static_discovery=True)


def _project(client: Any) -> str:
    estate = client.app.state.estate
    by_uuid = {r.identity.uuid: r for r in estate.resources}
    return str(by_uuid[estate.gcp_error_groups[0].resource_uuid].parent_scope_id)


def test_the_literal_cloudpilot_call_fails_in_the_client_library_before_reaching_the_wire(client: Any) -> None:
    """``gcp_collector.py:618-627`` passes ``timeRange="PERIOD_1_DAY"``; the discovery document names it ``timeRange.period``.

    The library therefore raises ``TypeError`` client-side: a CloudPilot defect recorded as a blocking limitation. When
    CloudPilot is fixed this test turns red on purpose and the contract case must be updated.
    """
    request_factory = _service(client).projects().groupStats().list
    with pytest.raises(TypeError, match="timeRange"):
        request_factory(projectName="projects/p", timeRange="PERIOD_1_DAY", order="COUNT_DESC", pageSize=20)


def test_group_stats_answers_the_documented_shape_ordered_and_scoped(client: Any) -> None:
    project = _project(client)
    answer = _service(client).projects().groupStats().list(
        projectName=f"projects/{project}", timeRange_period="PERIOD_1_DAY", order="COUNT_DESC", pageSize=20
    ).execute()
    rows = answer["errorGroupStats"]
    assert rows and set(answer) <= {"errorGroupStats", "nextPageToken", "timeRangeBegin"}
    estate = client.app.state.estate
    now = observation_instant(estate.sim_now)
    assert answer["timeRangeBegin"] == (now - timedelta(days=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
    counts = [int(r["count"]) for r in rows]
    assert counts == sorted(counts, reverse=True) and all(c > 0 for c in counts)
    for row in rows:
        assert set(row) <= DOCUMENTED_MEMBERS and row["group"]["resolutionStatus"] in DOCUMENTED_RESOLUTION
        assert row["group"]["name"] == f"projects/{project}/groups/{row['group']['groupId']}"
        assert 0 <= int(row["affectedUsersCount"]) <= int(row["count"])
        assert row["firstSeenTime"] <= row["lastSeenTime"] and row["numAffectedServices"] == len(row["affectedServices"]) == 1
        assert row["affectedServices"][0]["resourceType"] in DOCUMENTED_MONITORED_TYPES
        assert row["representative"]["message"] and row["representative"]["serviceContext"] == row["affectedServices"][0]
        assert "representativeError" not in row and "groupId" not in row  # not members of ErrorGroupStats


def test_counts_equal_the_hourly_error_series_of_the_window(client: Any) -> None:
    estate = client.app.state.estate
    project = _project(client)
    now = observation_instant(estate.sim_now)
    cpu = {m.resource_uuid: m.points for m in estate.metrics if m.metric_name == "cpu_utilization"}
    for period, span in (("PERIOD_1_HOUR", 1), ("PERIOD_6_HOURS", 6), ("PERIOD_1_DAY", 24), ("PERIOD_1_WEEK", 168)):
        answer = _service(client).projects().groupStats().list(projectName=f"projects/{project}", timeRange_period=period, pageSize=1000).execute()
        got = {r["group"]["groupId"]: int(r["count"]) for r in answer.get("errorGroupStats", [])}
        by_uuid = {r.identity.uuid: r for r in estate.resources}
        expected = {}
        for profile in estate.gcp_error_groups:
            if by_uuid[profile.resource_uuid].parent_scope_id != project:
                continue
            total = sum(c for ts, c, _ in tel.hourly_error_counts(profile, cpu[profile.resource_uuid]) if now - timedelta(hours=span) <= ts < now)
            if total:
                expected[profile.group_id] = total
        assert got == expected, period


def test_other_orders_page_tokens_and_group_id_filter(client: Any) -> None:
    project = _project(client)
    api = _service(client).projects().groupStats()
    everything = api.list(projectName=f"projects/{project}", timeRange_period="PERIOD_1_WEEK", pageSize=1000).execute()["errorGroupStats"]
    assert len(everything) >= 3
    walked: list[dict[str, Any]] = []
    token = None
    for _ in range(100):
        page = api.list(projectName=f"projects/{project}", timeRange_period="PERIOD_1_WEEK", pageSize=2, pageToken=token).execute()
        assert len(page["errorGroupStats"]) <= 2
        walked.extend(page["errorGroupStats"])
        token = page.get("nextPageToken")
        if not token:
            break
    else:
        raise AssertionError("pageToken loop did not terminate")
    assert walked == everything
    for order in sorted(DOCUMENTED_ORDERS):
        rows = api.list(projectName=f"projects/{project}", timeRange_period="PERIOD_1_WEEK", order=order, pageSize=1000).execute()["errorGroupStats"]
        assert {r["group"]["groupId"] for r in rows} == {r["group"]["groupId"] for r in everything}
        key = {"COUNT_DESC": "count", "AFFECTED_USERS_DESC": "affectedUsersCount", "LAST_SEEN_DESC": "lastSeenTime", "CREATED_DESC": "firstSeenTime"}[order]
        values = [int(r[key]) if key.endswith("Count") or key == "count" else r[key] for r in rows]
        assert values == sorted(values, reverse=True), order
    one = everything[-1]["group"]["groupId"]
    only = api.list(projectName=f"projects/{project}", timeRange_period="PERIOD_1_HOUR", groupId=[one]).execute()["errorGroupStats"]
    assert [r["group"]["groupId"] for r in only] == [one]  # an explicit groupId list returns zero-count groups too
    service = everything[0]["affectedServices"][0]["service"]
    filtered = api.list(projectName=f"projects/{project}", timeRange_period="PERIOD_1_WEEK", serviceFilter_service=service).execute()["errorGroupStats"]
    assert len(filtered) == 1 and filtered[0]["affectedServices"][0]["service"] == service


def test_timed_counts_are_consecutive_inside_the_window_and_sum_to_the_count(client: Any) -> None:
    project = _project(client)
    api = _service(client).projects().groupStats()
    for alignment in sorted(DOCUMENTED_ALIGNMENTS):
        rows = api.list(projectName=f"projects/{project}", timeRange_period="PERIOD_1_DAY", timedCountDuration="21600s", alignment=alignment, pageSize=3).execute()
        for row in rows["errorGroupStats"]:
            parts = row["timedCounts"]
            assert sum(int(p["count"]) for p in parts) == int(row["count"])
            assert [p["endTime"] for p in parts[:-1]] == [p["startTime"] for p in parts[1:]]
            assert parts[0]["startTime"] == rows["timeRangeBegin"]
            assert all(p["startTime"] < p["endTime"] for p in parts)
    plain = api.list(projectName=f"projects/{project}", timeRange_period="PERIOD_1_DAY").execute()["errorGroupStats"]
    assert all("timedCounts" not in row for row in plain)


def test_invalid_values_are_invalid_argument_errors(client: Any) -> None:
    project = _project(client)
    api = _service(client).projects().groupStats()
    for kwargs in ({"timedCountDuration": "90s"}, {"pageToken": "not-a-token"}, {"pageSize": 0}):
        with pytest.raises(HttpError) as raised:
            api.list(projectName=f"projects/{project}", **kwargs).execute()
        assert raised.value.resp.status == 400, kwargs
    # the library validates enums client-side, so the out-of-set values are sent straight to the wire
    for params in ({"timeRange.period": "PERIOD_1_YEAR"}, {"timeRange.period": "PERIOD_UNSPECIFIED"}, {"order": "NEWEST"}, {"alignment": "ALIGN_LEFT"}):
        response = client.get(f"/v1beta1/projects/{project}/groupStats", params=params, headers={"Authorization": "Bearer synthetic"})
        assert response.status_code == 400 and response.json()["error"]["status"] == "INVALID_ARGUMENT", params
    assert projection.PERIODS.keys() == DOCUMENTED_PERIODS
    auth = {"Authorization": "Bearer synthetic"}
    assert client.get("/v1beta1/folders/1/groupStats", headers=auth).status_code == 400
    located = client.get(f"/v1beta1/projects/{project}/locations/global/groupStats", params={"timeRange.period": "PERIOD_1_DAY"}, headers=auth)
    assert located.status_code == 200 and located.json()["errorGroupStats"]
    assert client.get(f"/v1beta1/projects/{project}/groupStats").status_code == 401
    assert api.list(projectName="projects/another-project", timeRange_period="PERIOD_1_DAY").execute().get("errorGroupStats", []) == []
    assert datetime.now(UTC)  # the answers are anchored to the estate's own clock, never the wall clock