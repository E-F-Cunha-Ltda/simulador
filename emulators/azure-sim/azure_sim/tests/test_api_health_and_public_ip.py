"""Resource Health and Alerts Management reads (documented envelope, no invented rows) and the Public IP read.

FEAT-003. The estate carries no health state, no service-health event and no fired alert, so
those reads answer the published envelope with an empty ``value`` (see ``api/health.py``). The
public IP read serves the estate's ``PublicIpProfile`` rows (Phase 2 / Block 2).
"""
from __future__ import annotations

import pytest

_SUB = "/subscriptions/0de2e68d-bb29-52ac-9934-b4d930c33902"

_CASES = (
    (f"{_SUB}/providers/Microsoft.ResourceHealth/events", "2022-10-01"),
    (f"{_SUB}/providers/Microsoft.AlertsManagement/alerts", "2019-03-01"),
)
_PUBLIC_IP = f"{_SUB}/providers/Microsoft.Network/publicIPAddresses"
_AVAILABILITY = f"{_SUB}/providers/Microsoft.ResourceHealth/availabilityStatuses"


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


@pytest.mark.parametrize("path", sorted({case[0] for case in _CASES} | {_PUBLIC_IP, _AVAILABILITY}))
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

def test_availability_statuses_value_the_vms_from_their_power_state(api_client) -> None:
    """Block 3: running -> Available; stopped -> Unavailable + UserInitiated; no other type is reported."""
    client, app = api_client
    resp = client.get(f"{_AVAILABILITY}?api-version=2022-10-01&$expand=recommendedactions")
    assert resp.status_code == 200, resp.text
    rows = resp.json()["value"]
    assert rows
    states = {row["properties"]["availabilityState"] for row in rows}
    assert states == {"Available", "Unavailable"}
    for row in rows:
        assert row["name"] == "current"
        assert row["type"] == "Microsoft.ResourceHealth/AvailabilityStatuses"
        assert "/providers/Microsoft.Compute/virtualMachines/" in row["id"]
        assert row["id"].endswith("/providers/Microsoft.ResourceHealth/availabilityStatuses/current")
        props = row["properties"]
        assert ("healthEventCause" in props) == (props["availabilityState"] == "Unavailable")
        assert set(props) <= {"availabilityState", "healthEventCause"}, "nothing the estate cannot source"
    estate = app.state.estate
    stopped = sum(1 for p in estate.instance_profiles if p.provider == "azure" and p.state == "stopped")
    assert stopped and stopped >= sum(1 for r in rows if r["properties"]["availabilityState"] == "Unavailable")
    assert client.get("/subscriptions/00000000-0000-0000-0000-000000000000/providers/Microsoft.ResourceHealth/availabilityStatuses?api-version=2022-10-01").json()["value"] == []


def test_managed_cluster_get_by_id_returns_the_list_row(api_client) -> None:
    client, _app = api_client
    listed = client.get(f"{_SUB}/providers/Microsoft.ContainerService/managedClusters?api-version=2025-01-01").json()["value"]
    assert listed
    one = listed[0]
    got = client.get(f"{one['id']}?api-version=2025-09-01")
    assert got.status_code == 200, got.text
    assert got.json() == one
    assert "nodeProvisioningProfile" not in got.json()["properties"], "the estate models no NAP state"
    missing = client.get(f"{_SUB}/resourceGroups/x/providers/Microsoft.ContainerService/managedClusters/nope?api-version=2025-09-01")
    assert missing.status_code == 404
    assert missing.json()["error"]["code"] == "ResourceNotFound"
