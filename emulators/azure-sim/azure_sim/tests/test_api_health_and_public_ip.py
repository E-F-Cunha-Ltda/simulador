"""Resource Health and Alerts Management reads (documented envelope, no invented rows) and the Public IP read.

FEAT-003. The estate carries no health state, no service-health event and no fired alert, so
those reads answer the published envelope with an empty ``value`` (see ``api/health.py``). The
public IP read serves the estate's ``PublicIpProfile`` rows (Phase 2 / Block 2).
"""
from __future__ import annotations

import pytest

_SUB = "/subscriptions/0de2e68d-bb29-52ac-9934-b4d930c33902"

_CASES = (
    (f"{_SUB}/providers/Microsoft.ResourceHealth/availabilityStatuses", "2022-10-01"),
    (f"{_SUB}/providers/Microsoft.ResourceHealth/events", "2022-10-01"),
    (f"{_SUB}/providers/Microsoft.AlertsManagement/alerts", "2019-03-01"),
)
_PUBLIC_IP = f"{_SUB}/providers/Microsoft.Network/publicIPAddresses"


@pytest.mark.parametrize(("path", "version"), _CASES)
def test_envelope_is_served_with_no_invented_rows(api_client, path: str, version: str) -> None:
    client, _app = api_client
    resp = client.get(f"{path}?api-version={version}")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["value"] == []
    assert set(body) <= {"value", "nextLink"}
    assert not body.get("nextLink")


@pytest.mark.parametrize("version", ["2026-03-01", "2025-05-01"])
def test_public_ips_serve_the_estate_profiles(api_client, version: str) -> None:
    client, app = api_client
    resp = client.get(f"{_PUBLIC_IP}?api-version={version}")
    assert resp.status_code == 200, resp.text
    rows = resp.json()["value"]
    estate = app.state.estate
    profiles = {p.resource_uuid: p for p in estate.public_ip_profiles}
    nics = {i.resource_uuid: i.interface_id for i in estate.network_interfaces}
    assert profiles and len(rows) == len(profiles)
    by_name = {}
    for resource in estate.resources:
        if resource.identity.uuid in profiles:
            by_name.setdefault(resource.resource_name, []).append(resource)
    bound = unbound = 0
    for row in rows:
        assert row["type"] == "Microsoft.Network/publicIPAddresses"
        props = row["properties"]
        assert props["ipAddress"].startswith(("198.18.", "198.19."))
        if "ipConfiguration" in props:
            bound += 1
            assert props["ipConfiguration"]["id"].endswith("/ipConfigurations/ipconfig1")
            assert props["ipConfiguration"]["id"].rsplit("/ipConfigurations/", 1)[0] in set(nics.values())
        else:
            unbound += 1
    assert bound and unbound, "both states are exercised"
    assert len({row["properties"]["ipAddress"] for row in rows}) == len(rows), "addresses are unique"


@pytest.mark.parametrize("path", sorted({case[0] for case in _CASES} | {_PUBLIC_IP}))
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