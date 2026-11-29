"""Consumer contract (FEAT-004): every azure-sim read CloudPilot makes, as a PINNED FIXTURE.

CloudPilot reads Azure through the Python SDK (attribute access) or ``httpx``; neither is importable
here, so each ``covered``/``partial`` Azure row of ``fidelity/cloudpilot_reads.py`` pins the ARM JSON
paths the consumer reads (``Contract.keys``, from ``READS[i].cloudpilot_ref``), the SDK-side tokens
that must still occur in the cited CloudPilot file (``Contract.pins``, drift check) and, for
``partial`` rows, the declared gap (``absent`` / ``empty``). ``_cloudpilot_contract.check`` also
asserts the contract equals the status in ``READS``, so the table cannot drift.

Runs from ``emulators/azure-sim`` in the root ``.venv``.
"""
from __future__ import annotations

from typing import Any

import pytest

from tools.synthetic_clouds.model.drift import project_drift_views
from tools.synthetic_clouds.tests import _cloudpilot_contract as contract
from tools.synthetic_clouds.tests._cloudpilot_contract import Contract

_SUB = "/subscriptions/sub-01"
_VM = f"{_SUB}/providers/Microsoft.Compute/virtualMachines?api-version=2025-11-01"
_QUERY = {
    "type": "ActualCost",
    "timeframe": "Custom",
    "timePeriod": {"from": "2026-01-01T00:00:00Z", "to": "2026-02-01T00:00:00Z"},
    "dataset": {
        "granularity": "Daily",
        "aggregation": {"CostInBillingCurrency": {"name": "Cost", "function": "Sum"}},
        "grouping": [{"type": "Dimension", "name": "ServiceName"}, {"type": "Dimension", "name": "ChargeType"}],
    },
}


def _get(path: str) -> Any:
    return lambda client, _app: client.get(path).json()


def _attached(path: str) -> Any:
    """The rows of the list the estate binds to a VM (the consumer reads the binding members)."""

    def read(client: Any, _app: Any) -> dict[str, Any]:
        rows = client.get(f"{_SUB}/providers/{path}").json()["value"]
        return {"value": [row for row in rows if row.get("managedBy") or row["properties"].get("ipConfiguration")]}

    return read


def _aks_by_id(client: Any, _app: Any) -> dict[str, Any]:
    cluster = client.get(f"{_SUB}/providers/Microsoft.ContainerService/managedClusters?api-version=2025-01-01").json()["value"][0]
    return client.get(f"{cluster['id']}?api-version=2025-09-01").json()  # type: ignore[no-any-return]


def _query(client: Any, _app: Any) -> dict[str, Any]:
    body = client.post(f"{_SUB}/providers/Microsoft.CostManagement/query?api-version=2024-08-01", json=_QUERY).json()
    properties = body["properties"]
    columns = [column["name"] for column in properties["columns"]]
    row = dict(zip(columns, properties["rows"][0], strict=True))
    # The reader aliases the cost and reads the YYYYMMDD integer UsageDate (reader.py:169,178).
    assert columns[0] == "CostInBillingCurrency" and isinstance(row["UsageDate"], int)
    assert len(str(row["UsageDate"])) == 8
    return {"columns": columns, **row, "nextLink": properties.get("nextLink")}


def _token(client: Any, _app: Any) -> dict[str, Any]:
    return client.post(  # type: ignore[no-any-return]
        "/tenant/oauth2/v2.0/token",
        data={"grant_type": "client_credentials", "client_id": "x", "client_secret": "y", "scope": "https://management.azure.com/.default"},
    ).json()


def _whatif(client: Any, _app: Any) -> dict[str, Any]:
    result = project_drift_views(client.app.state.estate).azure_what_if_results[0]
    parts = [segment for segment in result.id.split("/") if segment]
    path = (
        f"/subscriptions/{parts[1]}/resourceGroups/{parts[3]}"
        "/providers/Microsoft.Resources/deploymentStacksWhatIfResults?api-version=2025-07-01"
    )
    return client.get(path).json()  # type: ignore[no-any-return]


def _incidents(client: Any, _app: Any) -> dict[str, Any]:
    rules = client.get(f"{_SUB}/providers/Microsoft.Insights/metricAlerts?api-version=2018-03-01").json()["value"]
    rule = rules[0]
    group = rule["id"].split("/")[4]
    path = f"{_SUB}/resourceGroups/{group}/providers/microsoft.insights/alertrules/{rule['name']}/incidents?api-version=2016-03-01"
    return client.get(path).json()  # type: ignore[no-any-return]


def _fired_alerts(_client: Any, _app: Any) -> dict[str, Any]:
    """CloudPilot's request (``azure_collector.py:113``) against seed 1, whose estate holds runs still open at its observation instant."""
    from fastapi.testclient import TestClient

    from azure_sim.api.app import create_app
    from azure_sim.config import load_settings
    from azure_sim.projections import arm

    app = create_app(load_settings(env={}, SEED="1", PROFILE="small", API_PAGE_SIZE=10000))
    estate = app.state.estate
    with TestClient(app) as client:
        for label in sorted({r.parent_scope_id for r in estate.resources if r.identity.provider == "azure"}):
            sub = f"/subscriptions/{arm.subscription_id(estate, label)}"
            body = client.get(f"{sub}/providers/Microsoft.AlertsManagement/alerts?api-version=2019-03-01&monitorCondition=Fired&timeRange=1d&pageCount=250").json()
            if body["value"]:
                return body  # type: ignore[no-any-return]
    raise AssertionError("no Azure subscription of the seed-1 estate holds a fired alert")


def _activity_logs(client: Any, app: Any) -> dict[str, Any]:
    """The SDK's request (``azure_collector.py:508``): ``eventTimestamp ge '<since>'`` on the management event type."""
    from datetime import timedelta

    from tools.synthetic_clouds.model.signals import observation_instant

    since = (observation_instant(app.state.estate.sim_now) - timedelta(days=45)).strftime("%Y-%m-%dT%H:%M:%SZ")
    return client.get(  # type: ignore[no-any-return]
        f"{_SUB}/providers/Microsoft.Insights/eventtypes/management/values",
        params={"api-version": "2015-04-01", "$filter": f"eventTimestamp ge '{since}'"},
    ).json()


_AZ_COMMIT_MAPPER = "backend/app/services/providers/azure/commitment_mapper.py"
_ARM = ("id", "name", "location")
CASES: tuple[tuple[Contract, Any], ...] = (
    (Contract("azure-vms", "value", (*_ARM, "properties.hardwareProfile.vmSize"), pins=("hardware_profile", "vm_size")), _get(_VM)),
    (Contract("azure-disks", "value", (*_ARM, "properties.diskSizeGB", "sku.name", "properties.diskState", "managedBy"), pins=("disk_state", "disk_size_gb")), _attached("Microsoft.Compute/disks?api-version=2025-01-02")),
    (Contract("azure-public-ips", "value", (*_ARM, "properties.ipAddress", "properties.ipConfiguration.id"), pins=("public_ip_addresses", "ip_configuration", "ip_address")), _attached("Microsoft.Network/publicIPAddresses?api-version=2025-05-01")),
    (Contract("azure-storage", "value", (*_ARM, "sku.name"), pins=("sku",)), _get(f"{_SUB}/providers/Microsoft.Storage/storageAccounts?api-version=2025-06-01")),
    (Contract("azure-sql", "value", (*_ARM, "properties.state"), pins=("servers", "state")), _get(f"{_SUB}/providers/Microsoft.Sql/servers?api-version=2024-11-01-preview")),
    (Contract("azure-nsg", "value", (*_ARM, "properties.securityRules"), pins=("network_security_groups", "security_rules", "source_address_prefix", "destination_port_range", "destination_port_ranges", "direction", "access")), _get(f"{_SUB}/providers/Microsoft.Network/networkSecurityGroups?api-version=2025-05-01")),
    (Contract("azure-assessments", "value", ("id", "properties.status.code"), absent=("properties.displayName",), pins=("status", "display_name")), _get(f"{_SUB}/providers/Microsoft.Security/assessments?api-version=2021-06-01")),
    (Contract("azure-reservations", "value", ("id", "sku.name", "properties.reservedResourceType", "properties.quantity", "properties.term", "properties.effectiveDateTime", "properties.expiryDateTime", "properties.appliedScopeType", "properties.appliedScopeProperties.subscriptionId"), pins=("effectiveDateTime", "expiryDateTime", "appliedScopeType", "reservedResourceType", "quantity"), source=_AZ_COMMIT_MAPPER), _get("/providers/Microsoft.Capacity/reservations?api-version=2022-11-01")),
    (Contract("azure-drift-whatif", "value", ("id", "type"), pins=("deploymentStacksWhatIfResults",)), _whatif),
    (Contract("azure-resourcehealth-availability", "value", ("id", "properties.availabilityState"), absent=("properties.region",), pins=("availabilityState", "region")), _get(f"{_SUB}/providers/Microsoft.ResourceHealth/availabilityStatuses?api-version=2022-10-01&$expand=recommendedactions")),
    (Contract("azure-resourcehealth-events", "value", empty=True), _get(f"{_SUB}/providers/Microsoft.ResourceHealth/events?api-version=2022-10-01&$filter=properties/status eq 'Active'")),
    (
        Contract(
            "azure-alerts-management",
            "value",
            tuple(f"properties.essentials.{key}" for key in ("monitorCondition", "alertRule", "targetResource", "severity", "startDateTime", "description", "monitorService", "signalType", "alertState")),
            absent=("properties.essentials.targetResourceRegion",),
            pins=("monitorCondition", "alertRule", "targetResource", "targetResourceRegion", "startDateTime", "severity"),
        ),
        _fired_alerts,
    ),
    (
        Contract(
            "azure-activity-logs",
            "value",
            ("level", "operationName.localizedValue", "category.value", "resourceId", "eventTimestamp", "description", "status.value"),
            pins=("activity_logs", "operation_name", "localized_value", "event_timestamp", "resource_id", "description"),
        ),
        _activity_logs,
    ),
    (Contract("azure-metric-alerts", "value", (*_ARM, "properties.enabled", "properties.severity", "properties.scopes", "properties.description"), pins=("metric_alerts", "scopes", "severity")), _get(f"{_SUB}/providers/Microsoft.Insights/metricAlerts?api-version=2018-03-01")),
    (Contract("azure-alert-incidents", "value", pins=("alert_rule_incidents", "is_active")), _incidents),
    (Contract("azure-vms-health", "value", ("id", "name", "properties.instanceView", "properties.instanceView.statuses"), pins=("instance_view", "virtual_machines")), _get(_VM + "&statusOnly=true")),
    (Contract("azure-resources-failed", "", ("error",), absent=("value",), pins=("provisioningState eq 'Failed'",)), _get(f"{_SUB}/resources?$filter=provisioningState eq 'Failed'&api-version=2025-04-01")),
    (Contract("azure-advisor", "value", ("id", "properties.category", "properties.impactedField", "properties.resourceMetadata.resourceId"), absent=("properties.shortDescription", "properties.impact"), pins=("shortDescription", "recommendationStatus", "impactedField", "resourceMetadata", "category", "impact")), _get(f"{_SUB}/providers/Microsoft.Advisor/recommendations?api-version=2023-01-01")),
    (Contract("azure-aks-get-by-id", "", ("name", "properties.provisioningState"), absent=("properties.nodeProvisioningProfile",), pins=("provisioningState", "nodeProvisioningProfile", "get_by_id")), _aks_by_id),
    (Contract("azure-aks-list", "value", (*_ARM, "properties.fqdn"), pins=("managedClusters",)), _get(f"{_SUB}/providers/Microsoft.ContainerService/managedClusters?api-version=2025-01-01")),
    (Contract("azure-token", "", ("access_token", "expires_in"), pins=("management.azure.com/.default",)), _token),
    (Contract("cost-azure-query", "", ("CostInBillingCurrency", "UsageDate", "Currency", "ServiceName", "ChargeType", "nextLink"), pins=("CostInBillingCurrency", "UsageDate")), _query),
    (Contract("cost-azure-query-usage", "", ("CostInBillingCurrency", "UsageDate", "Currency", "ServiceName"), pins=("usagedate", "currency")), _query),
)


@pytest.mark.parametrize("case", CASES, ids=lambda case: case[0].row)
def test_azure_live_read_contract(api_client: Any, case: tuple[Contract, Any]) -> None:
    """PINNED FIXTURE: the azure-sim answer carries what CloudPilot reads (cited file:line in READS)."""
    client, app = api_client
    spec, build = case
    contract.check(spec, build(client, app))


@pytest.mark.parametrize("case", CASES, ids=lambda case: case[0].row)
def test_azure_live_read_pins_have_not_drifted(case: tuple[Contract, Any]) -> None:
    """DRIFT: every pinned token still occurs in the CloudPilot file cited by the row."""
    contract.check_pins(case[0])


def test_every_azure_live_row_has_a_contract() -> None:
    """The table cannot grow a covered/partial Azure row without a contract case."""
    declared = {case[0].row for case in CASES}
    # ``cost-azure-focus-mapper`` is proved in tools/synthetic_clouds/tests/test_cloudpilot_contract_cost_azure.py.
    assert contract.covered_or_partial("azure") <= declared | {"cost-azure-focus-mapper"}
    assert {"cost-azure-query", "cost-azure-query-usage"} <= declared
