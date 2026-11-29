"""Consumer contract (FEAT-004): every gcp-sim read CloudPilot makes, as a PINNED FIXTURE.

CloudPilot reads GCP through the Google client libraries (snake_case attributes) or ``httpx``;
neither is importable here, so each ``covered``/``partial`` GCP row of
``fidelity/cloudpilot_reads.py`` pins the REST JSON paths the consumer reads
(``Contract.keys``, from ``READS[i].cloudpilot_ref``), the SDK-side tokens that must still occur in
the cited CloudPilot file (``Contract.pins``, drift check) and, for ``partial`` rows, the declared
gap (``absent`` / ``empty``). ``_cloudpilot_contract.check`` also asserts the contract equals the
status in ``READS``, so the table cannot drift.

Runs from ``emulators/gcp-sim`` in the root ``.venv``.
"""
from __future__ import annotations

from typing import Any

import pytest

from tools.synthetic_clouds.model.drift import project_drift_views
from tools.synthetic_clouds.tests import _cloudpilot_contract as contract
from tools.synthetic_clouds.tests._cloudpilot_contract import Contract

_AUTH = {"Authorization": "Bearer synthetic-token"}
_RECOMMENDER = "google.compute.instance.IdleResourceRecommender"


def _project(client: Any) -> str:
    return str(client.get("/v1/projects", headers=_AUTH).json()["projects"][0]["projectId"])


def _flatten(scoped: dict[str, Any], key: str) -> list[Any]:
    """``aggregatedList`` answers ``{items: {scope: {<key>: [...]}}}``; the consumer iterates every scope."""
    return [item for scope in scoped.values() for item in scope.get(key, [])]


def _aggregated(path: str, key: str) -> Any:
    def build(client: Any) -> dict[str, Any]:
        body = client.get(path.format(p=_project(client)), headers=_AUTH).json()
        return {"value": _flatten(body.get("items", {}), key)}

    return build


def _with_data(path: str, key: str) -> Any:
    """The aggregated list of the first project whose answer carries rows (not every project holds each resource)."""

    def build(client: Any) -> dict[str, Any]:
        for project in client.get("/v1/projects", headers=_AUTH).json()["projects"]:
            body = client.get(path.format(p=project["projectId"]), headers=_AUTH).json()
            flat = _flatten(body.get("items", {}), key)
            if flat:
                return {"value": flat}
        raise AssertionError(f"no project of the estate answers rows for {path}")

    return build


def _get(path: str) -> Any:
    return lambda client: client.get(path.format(p=_project(client)), headers=_AUTH).json()


def _alerts(client: Any) -> dict[str, Any]:
    """``gcp_collector.py:50-76``: ``projects().alerts().list(parent, pageSize=1000)`` of the first project holding alerts."""
    for project in client.get("/v1/projects", headers=_AUTH).json()["projects"]:
        body = client.get(f"/v3/projects/{project['projectId']}/alerts", params={"pageSize": 1000}, headers=_AUTH).json()
        if body["alerts"]:
            return body  # type: ignore[no-any-return]
    raise AssertionError("no project of the estate answers alerts")


def _error_groups(client: Any) -> dict[str, Any]:
    """``gcp_collector.py:618-627``: ``groupStats().list(projectName, timeRange.period=PERIOD_1_DAY, order=COUNT_DESC, pageSize=20)``.

    The consumer spells the range ``timeRange=`` (rejected by googleapiclient, see ``test_phase3_block4.py``); the wire request of the
    corrected call is the one made here.
    """
    estate = client.app.state.estate
    by_uuid = {r.identity.uuid: r for r in estate.resources}
    project = by_uuid[estate.gcp_error_groups[0].resource_uuid].parent_scope_id
    params = {"timeRange.period": "PERIOD_1_DAY", "order": "COUNT_DESC", "pageSize": 20}
    return client.get(f"/v1beta1/projects/{project}/groupStats", params=params, headers=_AUTH).json()  # type: ignore[no-any-return]

def _drift(client: Any) -> dict[str, Any]:
    name = project_drift_views(client.app.state.estate).gcp_resource_drifts[0].name
    parts = name.split("/")
    path = f"/v1/projects/{parts[1]}/locations/{parts[3]}/previews/{parts[5]}/resourceDrifts"
    return client.get(path, headers={"Authorization": "Bearer synthetic"}).json()  # type: ignore[no-any-return]


def _logging(client: Any) -> dict[str, Any]:
    return client.post("/v2/entries:list", headers=_AUTH, json={"resourceNames": [f"projects/{_project(client)}"]}).json()  # type: ignore[no-any-return]


def _attached_disks(client: Any) -> dict[str, Any]:
    """The aggregated disk list narrowed to disks the estate attaches (the consumer reads ``users``)."""
    disks = _aggregated("/compute/v1/projects/{p}/aggregated/disks", "disks")(client)["value"]
    return {"value": [disk for disk in disks if disk.get("users")]}


def _gke_get(client: Any) -> dict[str, Any]:
    project = _project(client)
    cluster = client.get(f"/container/v1/projects/{project}/locations/-/clusters", headers=_AUTH).json()["clusters"][0]
    return client.get(  # type: ignore[no-any-return]
        f"/container/v1/projects/{project}/locations/{cluster['location']}/clusters/{cluster['name']}", headers=_AUTH
    ).json()


_INSTANCE = ("name", "machineType", "status", "zone", "labels")
CASES: tuple[tuple[Contract, Any], ...] = (
    (Contract("gcp-compute-instances", "value", _INSTANCE, pins=("machine_type", "status")), _aggregated("/compute/v1/projects/{p}/aggregated/instances", "instances")),
    (Contract("gcp-compute-disks", "value", ("name", "status", "type", "sizeGb", "users"), pins=("size_gb", "users")), _attached_disks),
    (Contract("gcp-compute-addresses", "value", ("name", "address", "status", "selfLink", "users"), pins=("aggregated_list", "self_link", "address", "status", "users", "name")), _with_data("/compute/v1/projects/{p}/aggregated/addresses", "addresses")),
    (Contract("gcp-compute-global-addresses", "items", empty=True, pins=("GlobalAddresses",)), _get("/compute/v1/projects/{p}/global/addresses")),
    (Contract("gcp-sqladmin", "items", ("name", "state", "region", "databaseVersion", "settings.tier"), pins=("databaseVersion", "tier")), _get("/sql/v1beta4/projects/{p}/instances")),
    (Contract("gcp-storage-buckets", "items", ("name", "location", "storageClass", "labels"), pins=("location", "storage_class")), _get("/storage/v1/b?project={p}")),
    (Contract("gcp-functions", "functions", ("name", "status", "labels"), pins=("functions",)), _get("/v1/projects/{p}/locations/-/functions")),
    (Contract("gcp-firewalls", "items", ("name", "direction", "allowed", "sourceRanges", "disabled", "priority"), pins=("source_ranges", "allowed", "direction")), _get("/compute/v1/projects/{p}/global/firewalls")),
    (Contract("gcp-scc-findings", "listFindingsResults", ("finding.category", "finding.severity", "finding.resourceName", "finding.state", "finding.name"), pins=("category", "severity", "resource_name", "state")), _get("/v1/projects/{p}/sources/-/findings")),
    (Contract("gcp-commitments", "value", ("name", "region", "status", "type", "startTimestamp", "endTimestamp", "resources"), pins=("name", "region", "status", "type", "startTimestamp", "endTimestamp", "resources", "amount"), source="backend/app/services/providers/gcp/commitment_mapper.py"), _with_data("/compute/v1/projects/{p}/aggregated/commitments", "commitments")),
    (Contract("gcp-crm-projects", "projects", ("projectId", "name", "lifecycleState"), pins=("projects",)), _get("/v1/projects")),
    (Contract("gcp-drift", "resourceDrifts", ("name",), pins=("resourceDrifts",)), _drift),
    (Contract("gcp-time-series", "timeSeries", ("metric.type", "points", "resource.type"), absent=("metric.labels.check_id",), pins=("check_id", "list_time_series")), _get("/v3/projects/{p}/timeSeries")),
    (Contract("gcp-instances-nonrunning", "value", ("name", "status", "zone"), pins=("status",)), _aggregated("/compute/v1/projects/{p}/aggregated/instances", "instances")),
    (Contract("gcp-error-reporting", "errorGroupStats", ("count", "affectedUsersCount"), absent=("representativeError", "groupId"), pins=("groupStats", "errorGroupStats", "representativeError", "affectedUsersCount", "serviceContext", "groupId")), _error_groups),
    (Contract("gcp-logging-entries", "entries", ("insertId", "logName", "resource", "timestamp"), pins=("entries", "logName")), _logging),
    (
        Contract(
            "gcp-health-alerts",
            "alerts",
            ("name", "state", "openTime", "resource.type", "resource.labels", "metric.type"),
            absent=("policy.displayName", "policy.severity"),
            pins=("alerts", "openTime", "displayName", "severity", "nextPageToken", "labels"),
        ),
        _alerts,
    ),
    (Contract("gcp-service-health", "events", empty=True, pins=("events",)), _get("/v1/projects/{p}/locations/global/events")),
    (Contract("gcp-recommender", "recommendations", ("name", "stateInfo.state"), pins=("recommendations",)), _get(f"/v1/projects/{{p}}/locations/global/recommenders/{_RECOMMENDER}/recommendations")),
    (Contract("gcp-gke-get", "", ("name", "selfLink", "location"), absent=("nodePools",), pins=("nodePools", "autoprovisioned")), _gke_get),
    (Contract("gcp-alert-policies", "alertPolicies", ("name", "displayName"), absent=("severity",), pins=("display_name", "severity", "list_alert_policies")), _get("/v3/projects/{p}/alertPolicies")),
    (Contract("gcp-gke-list", "clusters", ("name", "location", "selfLink"), pins=("selfLink", "location")), _get("/container/v1/projects/{p}/locations/-/clusters")),
)


@pytest.mark.parametrize("case", CASES, ids=lambda case: case[0].row)
def test_gcp_live_read_contract(client: Any, case: tuple[Contract, Any]) -> None:
    """PINNED FIXTURE: the gcp-sim answer carries what CloudPilot reads (cited file:line in READS)."""
    spec, build = case
    contract.check(spec, build(client))


@pytest.mark.parametrize("case", CASES, ids=lambda case: case[0].row)
def test_gcp_live_read_pins_have_not_drifted(case: tuple[Contract, Any]) -> None:
    """DRIFT: every pinned token still occurs in the CloudPilot file cited by the row."""
    contract.check_pins(case[0])


def test_every_gcp_live_row_has_a_contract() -> None:
    """The table cannot grow a covered/partial GCP row without a contract case.

    The BigQuery rows (``cost-gcp-bq-*``, ``gcp-bq-datasets``, ``gcp-bq-health``) are served by
    ``bqemulator`` and are proved in ``tools/synthetic_clouds/tests/test_cloudpilot_contract_cost_gcp.py``.
    """
    declared = {case[0].row for case in CASES}
    live = contract.covered_or_partial("gcp") - {"gcp-bq-datasets", "gcp-bq-health"}
    assert live <= declared
