"""Phase 3, Block 3: Azure Alerts Management alerts and Activity Log events derived from the estate's metric signals.

Requests are the ones CloudPilot sends (``cloud_health/azure_collector.py:113`` for alerts, ``:498`` for the
activity log: ``eventTimestamp ge '<since>'``, the SDK's ``/eventtypes/management/values`` path and
``api-version=2015-04-01``). Seed 1 is used because it holds Azure runs that are still open at the estate's
observation instant (seed 42 holds none), and a small page size so paging is exercised.

Documented enums: https://learn.microsoft.com/en-us/rest/api/alerts-management/alerts/alerts/get-all?view=rest-alerts-management-alerts-2019-03-01
and https://learn.microsoft.com/en-us/rest/api/monitor/activity-logs/list?view=rest-monitor-2015-04-01 (2026-11-29).
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any
from urllib.parse import quote

import pytest
from fastapi.testclient import TestClient
from tools.synthetic_clouds.model.signals import is_open_at, observation_instant

_WINDOW_HOURS = 24 * 45  # the whole simulated window (45 days)

DOC_SEVERITY = {"Sev0", "Sev1", "Sev2", "Sev3", "Sev4"}
DOC_SIGNAL_TYPE = {"Metric", "Log", "Unknown"}
DOC_ALERT_STATE = {"New", "Acknowledged", "Closed"}
DOC_MONITOR_CONDITION = {"Fired", "Resolved"}
DOC_LEVEL = {"Critical", "Error", "Warning", "Informational", "Verbose"}
DOC_ESSENTIALS = {
    "severity", "signalType", "alertState", "monitorCondition", "targetResource", "targetResourceName",
    "targetResourceGroup", "targetResourceType", "monitorService", "alertRule", "sourceCreatedId", "smartGroupId",
    "smartGroupingReason", "startDateTime", "lastModifiedDateTime", "monitorConditionResolvedDateTime",
    "lastModifiedUserName", "actionStatus", "description",
}  # fmt: skip
DOC_EVENT_DATA = {
    "authorization", "caller", "category", "claims", "correlationId", "description", "eventDataId", "eventName",
    "eventTimestamp", "httpRequest", "id", "level", "operationId", "operationName", "properties", "resourceGroupName",
    "resourceId", "resourceProviderName", "resourceType", "status", "subStatus", "submissionTimestamp",
    "subscriptionId", "tenantId",
}  # fmt: skip


@pytest.fixture(scope="module")
def served() -> Any:
    from azure_sim.api.app import create_app
    from azure_sim.config import load_settings

    app = create_app(load_settings(env={}, SEED="1", PROFILE="small", API_PAGE_SIZE=5))
    with TestClient(app) as client:
        yield client, app.state.estate


def _subscriptions(estate: Any) -> list[str]:
    from azure_sim.projections import arm

    labels = {r.parent_scope_id for r in estate.resources if r.identity.provider == "azure"}
    return [f"/subscriptions/{arm.subscription_id(estate, label)}" for label in sorted(labels)]


def _alerts(client: Any, sub: str, query: str = "") -> dict[str, Any]:
    response = client.get(f"{sub}/providers/Microsoft.AlertsManagement/alerts?api-version=2019-03-01&{query}")
    assert response.status_code == 200, response.text
    return response.json()  # type: ignore[no-any-return]


def _all_alerts(client: Any, sub: str, query: str) -> list[dict[str, Any]]:
    """Walk ``nextLink`` as a client would."""
    body = _alerts(client, sub, query)
    rows = list(body["value"])
    while body.get("nextLink"):
        body = client.get(body["nextLink"]).json()
        rows.extend(body["value"])
    return rows


def _expected(estate: Any, sub: str) -> list[Any]:
    """The signals of the subscription's resources the resource plane serves under an ARM id."""
    from azure_sim.projections import alertsmanagement

    return alertsmanagement.runs_for_subscription(estate, sub.rsplit("/", 1)[-1])


def test_fired_alerts_as_cloudpilot_requests_them(served: Any) -> None:
    """``azure_collector.py:113``: ``monitorCondition=Fired&timeRange=1d&pageCount=250``."""
    client, estate = served
    now = observation_instant(estate.sim_now)
    fired = 0
    for sub in _subscriptions(estate):
        rows = _all_alerts(client, sub, "monitorCondition=Fired&timeRange=1d&pageCount=250")
        open_runs = [run for run in _expected(estate, sub) if is_open_at(run.signal, now)]
        assert len(rows) == len(open_runs)
        for row in rows:
            essentials = row["properties"]["essentials"]
            assert essentials["monitorCondition"] == "Fired"
            assert essentials["alertRule"].rsplit("/", 1)[-1].startswith("alert-")  # the rule name CloudPilot reads
            assert essentials["targetResource"].startswith(sub)
            assert "monitorConditionResolvedDateTime" not in essentials
        fired += len(rows)
    assert fired > 0


def test_documented_members_and_enums_only(served: Any) -> None:
    client, estate = served
    seen = 0
    for sub in _subscriptions(estate):
        for row in _all_alerts(client, sub, "timeRange=30d&pageCount=250"):
            seen += 1
            assert set(row) == {"id", "type", "name", "properties"}
            assert row["type"] == "Microsoft.AlertsManagement/alerts"
            assert "/providers/Microsoft.AlertsManagement/alerts/" in row["id"]
            essentials = row["properties"]["essentials"]
            assert set(essentials) <= DOC_ESSENTIALS
            assert essentials["severity"] in DOC_SEVERITY
            assert essentials["signalType"] in DOC_SIGNAL_TYPE
            assert essentials["alertState"] in DOC_ALERT_STATE
            assert essentials["monitorCondition"] in DOC_MONITOR_CONDITION
            assert essentials["monitorService"] == "Platform"
            assert ("monitorConditionResolvedDateTime" in essentials) == (essentials["monitorCondition"] == "Resolved")
            assert "targetResourceRegion" not in essentials  # not defined by the 2019-03-01 schema
    assert seen > 0


def test_alert_ids_are_unique_and_deterministic(served: Any) -> None:
    client, estate = served
    first = [r["id"] for sub in _subscriptions(estate) for r in _all_alerts(client, sub, "timeRange=30d&pageCount=250")]
    again = [r["id"] for sub in _subscriptions(estate) for r in _all_alerts(client, sub, "timeRange=30d&pageCount=250")]
    assert first == again and len(set(first)) == len(first)


def test_page_count_pages_with_a_continuation_token(served: Any) -> None:
    client, estate = served
    sub = max(_subscriptions(estate), key=lambda s: len(_alerts(client, s, "timeRange=30d&pageCount=250")["value"]))
    everything = _alerts(client, sub, "timeRange=30d&pageCount=250")
    assert "nextLink" not in everything
    total = len(everything["value"])
    assert total > 3
    first = _alerts(client, sub, "timeRange=30d&pageCount=3")
    assert len(first["value"]) == 3 and "ctoken=" in first["nextLink"]
    walked = _all_alerts(client, sub, "timeRange=30d&pageCount=3")
    assert [r["id"] for r in walked] == [r["id"] for r in everything["value"]]


def test_filters_sort_and_select(served: Any) -> None:
    client, estate = served
    sub = max(_subscriptions(estate), key=lambda s: len(_alerts(client, s, "timeRange=30d&pageCount=250")["value"]))
    rows = _alerts(client, sub, "timeRange=30d&pageCount=250")["value"]
    stamps = [r["properties"]["essentials"]["lastModifiedDateTime"] for r in rows]
    assert stamps == sorted(stamps, reverse=True)  # the documented default sort
    asc = _alerts(client, sub, "timeRange=30d&pageCount=250&sortBy=startDateTime&sortOrder=asc")["value"]
    starts = [r["properties"]["essentials"]["startDateTime"] for r in asc]
    assert starts == sorted(starts)
    resolved = _alerts(client, sub, "timeRange=30d&pageCount=250&monitorCondition=Resolved")["value"]
    assert all(r["properties"]["essentials"]["monitorCondition"] == "Resolved" for r in resolved)
    target = rows[0]["properties"]["essentials"]["targetResource"]
    only = _alerts(client, sub, f"timeRange=30d&pageCount=250&targetResource={quote(target, safe='')}")["value"]
    assert only and all(r["properties"]["essentials"]["targetResource"] == target for r in only)
    assert _alerts(client, sub, "timeRange=30d&severity=Sev0")["value"] == []
    projected = _alerts(client, sub, "timeRange=30d&pageCount=1&select=severity,monitorCondition")["value"][0]
    assert set(projected["properties"]["essentials"]) == {"severity", "monitorCondition"}


def test_window_without_data_is_the_documented_empty_page(served: Any) -> None:
    client, estate = served
    sub = _subscriptions(estate)[0]
    far = "2000-01-01T00:00:00Z/2000-01-02T00:00:00Z"
    body = _alerts(client, sub, f"customTimeRange={quote(far, safe='/')}")
    assert body == {"value": []}
    assert _alerts(client, "/subscriptions/00000000-0000-0000-0000-000000000000")["value"] == []


def test_invalid_parameters_are_refused(served: Any) -> None:
    client, estate = served
    sub = _subscriptions(estate)[0]
    for query in ("severity=Sev9", "monitorCondition=Open", "timeRange=2d", "pageCount=0", "pageCount=251", "sortBy=color",
                  "timeRange=1d&customTimeRange=a/b", "select=notAField"):  # fmt: skip
        response = client.get(f"{sub}/providers/Microsoft.AlertsManagement/alerts?api-version=2019-03-01&{query}")
        assert response.status_code == 400, query
        assert response.json()["error"]["code"] == "BadRequest"
    bad_version = client.get(f"{sub}/providers/Microsoft.AlertsManagement/alerts?api-version=1999-01-01")
    assert bad_version.status_code == 400


# --- Activity Log -------------------------------------------------------------------------------------------------


def _log(client: Any, sub: str, flt: str, extra: str = "", path: str | None = None) -> Any:
    base = path or f"{sub}/providers/Microsoft.Insights/eventtypes/management/values"
    return client.get(base, params={"api-version": "2015-04-01", "$filter": flt, **({"$select": extra} if extra else {})})


def _since(estate: Any, hours: int) -> str:
    return (observation_instant(estate.sim_now) - timedelta(hours=hours)).strftime("%Y-%m-%dT%H:%M:%SZ")


def test_activity_log_as_cloudpilot_requests_it(served: Any) -> None:
    """``azure_collector.py:498``: the SDK sends only ``eventTimestamp ge '<since>'``."""
    client, estate = served
    total = 0
    for sub in _subscriptions(estate):
        response = _log(client, sub, f"eventTimestamp ge '{_since(estate, _WINDOW_HOURS)}'")
        assert response.status_code == 200, response.text
        total += len(response.json()["value"])
    assert total > 0


def test_activity_log_events_carry_documented_members_only(served: Any) -> None:
    client, estate = served
    sub = _subscriptions(estate)[0]
    rows = _log(client, sub, f"eventTimestamp ge '{_since(estate, _WINDOW_HOURS)}'").json()["value"]
    assert rows
    for row in rows:
        assert set(row) <= DOC_EVENT_DATA
        assert row["level"] in DOC_LEVEL
        assert row["category"]["value"] == "Alert" and row["eventName"]["value"] == "Alert"
        assert row["operationName"]["value"] == "Microsoft.Insights/AlertRules/Resolved/Action"
        assert row["status"]["value"] == "Resolved"
        assert set(row["properties"]) == {
            "RuleUri", "RuleName", "Threshold", "WindowSizeInMinutes", "Aggregation", "Operator", "MetricName", "MetricUnit",
        }  # fmt: skip
        assert all(isinstance(v, str) for v in row["properties"].values())  # a Dictionary<String,String>
        assert row["resourceId"].startswith(sub)
        assert row["id"].startswith(row["resourceId"] + "/events/")
    stamps = [r["eventTimestamp"] for r in rows]
    assert stamps == sorted(stamps, reverse=True)


def test_activity_log_events_match_resolved_runs(served: Any) -> None:
    client, estate = served
    now = observation_instant(estate.sim_now)
    for sub in _subscriptions(estate):
        resolved = [run for run in _expected(estate, sub) if not is_open_at(run.signal, now)]
        rows: list[dict[str, Any]] = []
        body = _log(client, sub, f"eventTimestamp ge '{_since(estate, _WINDOW_HOURS)}'").json()
        rows.extend(body["value"])
        while body.get("nextLink"):
            body = client.get(body["nextLink"]).json()
            rows.extend(body["value"])
        assert len(rows) == len(resolved)


def test_activity_log_window_filters_and_pages(served: Any) -> None:
    client, estate = served
    sub = max(
        _subscriptions(estate),
        key=lambda s: len(_log(client, s, f"eventTimestamp ge '{_since(estate, _WINDOW_HOURS)}'").json()["value"]),
    )
    first = _log(client, sub, f"eventTimestamp ge '{_since(estate, _WINDOW_HOURS)}'").json()
    assert len(first["value"]) == 5 and "skiptoken=" in first["nextLink"]
    assert first["nextLink"].startswith("http")
    narrow = _log(client, sub, f"eventTimestamp ge '{_since(estate, _WINDOW_HOURS)}' and eventTimestamp le '{_since(estate, (_WINDOW_HOURS - 24))}'")
    assert all(r["eventTimestamp"] <= _since(estate, (_WINDOW_HOURS - 24)) for r in narrow.json()["value"])
    group = first["value"][0]["resourceGroupName"]
    by_group = _log(client, sub, f"eventTimestamp ge '{_since(estate, _WINDOW_HOURS)}' and resourceGroupName eq '{group}'")
    assert by_group.json()["value"] and all(r["resourceGroupName"] == group for r in by_group.json()["value"])
    rid = first["value"][0]["resourceId"]
    by_resource = _log(client, sub, f"eventTimestamp ge '{_since(estate, _WINDOW_HOURS)}' and resourceUri eq '{rid}'")
    assert by_resource.json()["value"] and all(r["resourceId"] == rid for r in by_resource.json()["value"])
    selected = _log(client, sub, f"eventTimestamp ge '{_since(estate, _WINDOW_HOURS)}'", extra="eventTimestamp,level").json()
    assert set(selected["value"][0]) == {"eventTimestamp", "level"}


def test_activity_log_lowercase_next_link_path_is_served(served: Any) -> None:
    """The documented ``nextLink`` spells the provider in lower case and the client follows it verbatim."""
    client, estate = served
    sub = _subscriptions(estate)[0]
    path = f"{sub}/providers/microsoft.insights/eventtypes/management/values"
    assert _log(client, sub, f"eventTimestamp ge '{_since(estate, _WINDOW_HOURS)}'", path=path).status_code == 200


def test_activity_log_window_that_excludes_sim_now_is_empty(served: Any) -> None:
    client, estate = served
    sub = _subscriptions(estate)[0]
    response = _log(client, sub, "eventTimestamp ge '2000-01-01T00:00:00Z' and eventTimestamp le '2000-01-02T00:00:00Z'")
    assert response.status_code == 200 and response.json()["value"] == []
    future = _log(client, sub, "eventTimestamp ge '2999-01-01T00:00:00Z'")
    assert future.json()["value"] == []


@pytest.mark.parametrize(
    "flt",
    ["", "level eq 'Error'", "eventTimestamp eq '2026-01-01T00:00:00Z'", "resourceGroupName eq 'x'", "eventTimestamp ge 'yesterday'"],
)
def test_activity_log_rejects_what_the_page_does_not_allow(served: Any, flt: str) -> None:
    client, estate = served
    response = _log(client, _subscriptions(estate)[0], flt)
    assert response.status_code == 400 and response.json()["error"]["code"] == "BadRequest"


def test_activity_log_rejects_unknown_select(served: Any) -> None:
    client, estate = served
    response = _log(client, _subscriptions(estate)[0], f"eventTimestamp ge '{_since(estate, 24)}'", extra="bogus")
    assert response.status_code == 400


def test_resource_health_events_stay_the_documented_empty_envelope(served: Any) -> None:
    """No estate fact is a provider-side Service Health incident, so nothing is invented (blocking limitation)."""
    client, estate = served
    sub = _subscriptions(estate)[0]
    response = client.get(
        f"{sub}/providers/Microsoft.ResourceHealth/events",
        params={"api-version": "2022-10-01", "$filter": "properties/status eq 'Active'"},
    )
    assert response.status_code == 200 and response.json() == {"value": []}
