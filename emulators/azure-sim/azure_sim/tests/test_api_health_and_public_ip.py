"""Resource Health, Alerts Management and Public IP reads: the documented envelope, no invented rows.

FEAT-003. The estate carries no health state, no service-health event, no fired alert, and the
address/attachment of a public IP, so each read answers the published envelope with an empty
``value`` (see ``api/health.py`` and ``api/network.py`` for the reasoning).
"""
from __future__ import annotations

import pytest

_SUB = "/subscriptions/0de2e68d-bb29-52ac-9934-b4d930c33902"

_CASES = (
    (f"{_SUB}/providers/Microsoft.ResourceHealth/availabilityStatuses", "2022-10-01"),
    (f"{_SUB}/providers/Microsoft.ResourceHealth/events", "2022-10-01"),
    (f"{_SUB}/providers/Microsoft.AlertsManagement/alerts", "2019-03-01"),
    (f"{_SUB}/providers/Microsoft.Network/publicIPAddresses", "2026-03-01"),
    (f"{_SUB}/providers/Microsoft.Network/publicIPAddresses", "2025-05-01"),
)


@pytest.mark.parametrize(("path", "version"), _CASES)
def test_envelope_is_served_with_no_invented_rows(api_client, path: str, version: str) -> None:
    client, _app = api_client
    resp = client.get(f"{path}?api-version={version}")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["value"] == []
    assert set(body) <= {"value", "nextLink"}
    assert not body.get("nextLink")


@pytest.mark.parametrize("path", sorted({case[0] for case in _CASES}))
def test_unknown_api_version_is_an_azure_error_envelope(api_client, path: str) -> None:
    client, _app = api_client
    resp = client.get(f"{path}?api-version=1999-01-01")
    assert resp.status_code == 400
    assert set(resp.json()["error"]) >= {"code", "message"}


def test_the_consumed_resource_health_query_string_is_accepted(api_client) -> None:
    """The collector sends ``$expand=recommendedactions`` and the events filter."""
    client, _app = api_client
    path = f"{_SUB}/providers/Microsoft.ResourceHealth/availabilityStatuses"
    assert client.get(f"{path}?api-version=2022-10-01&$expand=recommendedactions").status_code == 200
    events = f"{_SUB}/providers/Microsoft.ResourceHealth/events"
    assert client.get(f"{events}?api-version=2022-10-01&$filter=properties/status eq 'Active'").status_code == 200
    alerts = f"{_SUB}/providers/Microsoft.AlertsManagement/alerts"
    assert client.get(f"{alerts}?api-version=2019-03-01&monitorCondition=Fired&timeRange=1d&pageCount=250").status_code == 200