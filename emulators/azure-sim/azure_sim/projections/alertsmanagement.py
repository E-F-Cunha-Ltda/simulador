"""Azure Monitor Alerts Management ``alerts`` and the shared run list of Azure signals (Phase 3, Block 3).

``GET {scope}/providers/Microsoft.AlertsManagement/alerts`` (api-version 2019-03-01) lists alert INSTANCES. Page
consulted 2026-11-29:
https://learn.microsoft.com/en-us/rest/api/alerts-management/alerts/alerts/get-all?view=rest-alerts-management-alerts-2019-03-01
(machine contract, read for the enums: ``Microsoft.AlertsManagement/AlertsManagement/stable/2019-03-01/AlertsManagement.json``
of Azure/azure-rest-api-specs).

**One instance per run of a signal** (``model/signals.py``): the metric alert rule that
``projections/alerts.py`` already serves (``alert-<8 hex>`` on a VM or SQL database) fired when the metric
crossed the threshold, so an instance exists exactly where the series has a run above it. A run still covering the
estate's observation instant is ``monitorCondition: Fired``; one that a healthy point followed is ``Resolved``
with ``monitorConditionResolvedDateTime``.

Members emitted (all defined in ``essentials``): ``severity`` (``Sev2``, the rule's ``severity: 2``),
``signalType`` ``Metric``, ``alertState`` ``New``, ``monitorCondition``, ``monitorService`` ``Platform``,
``targetResource``, ``targetResourceName``, ``targetResourceGroup``, ``targetResourceType`` (the last segment of the
ARM type, as the page's example shows ``components``), ``alertRule`` (the rule's ARM id), ``startDateTime``,
``lastModifiedDateTime``, ``monitorConditionResolvedDateTime``, ``lastModifiedUserName`` (``System``, the value the
page documents for monitor-service updates) and ``description``. NOT emitted (unverified): ``targetResourceRegion``
(CloudPilot reads it; the 2019-03-01 ``essentials`` does not define it), ``sourceCreatedId``, ``smartGroupId``,
``smartGroupingReason``, ``actionStatus``, and the ``context`` / ``egressConfig`` bags (``includeContext`` is accepted
and ignored). The page does not say which timestamp ``timeRange`` selects on; it is applied to
``lastModifiedDateTime``, the page's default sort field (unverified).
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta

from tools.synthetic_clouds.model.estate import CanonicalEstate
from tools.synthetic_clouds.model.resource import Resource
from tools.synthetic_clouds.model.signals import Signal, is_open_at, observation_instant, started_by

from azure_sim.projections import alerts, arm, scope

SEVERITIES: frozenset[str] = frozenset({"Sev0", "Sev1", "Sev2", "Sev3", "Sev4"})
SIGNAL_TYPES: frozenset[str] = frozenset({"Metric", "Log", "Unknown"})
ALERT_STATES: frozenset[str] = frozenset({"New", "Acknowledged", "Closed"})
MONITOR_CONDITIONS: frozenset[str] = frozenset({"Fired", "Resolved"})
MONITOR_SERVICES: frozenset[str] = frozenset(
    {
        "Application Insights", "ActivityLog Administrative", "ActivityLog Security", "ActivityLog Recommendation",
        "ActivityLog Policy", "ActivityLog Autoscale", "Log Analytics", "Nagios", "Platform", "SCOM",
        "ServiceHealth", "SmartDetector", "VM Insights", "Zabbix", "Resource Health",
    }
)  # fmt: skip
TIME_RANGES: dict[str, timedelta] = {
    "1h": timedelta(hours=1),
    "1d": timedelta(days=1),
    "7d": timedelta(days=7),
    "30d": timedelta(days=30),
}
SORT_FIELDS: frozenset[str] = frozenset(
    {
        "name", "severity", "alertState", "monitorCondition", "targetResource", "targetResourceName",
        "targetResourceGroup", "targetResourceType", "startDateTime", "lastModifiedDateTime",
    }
)  # fmt: skip
ESSENTIALS_MEMBERS: frozenset[str] = frozenset(
    {
        "severity", "signalType", "alertState", "monitorCondition", "targetResource", "targetResourceName",
        "targetResourceGroup", "targetResourceType", "monitorService", "alertRule", "sourceCreatedId",
        "smartGroupId", "smartGroupingReason", "startDateTime", "lastModifiedDateTime",
        "monitorConditionResolvedDateTime", "lastModifiedUserName", "actionStatus", "description",
    }
)  # fmt: skip
PAGE_COUNT_MIN, PAGE_COUNT_MAX, PAGE_COUNT_DEFAULT = 1, 250, 25

SEVERITY = "Sev2"  # the metric alert rules of ``projections/alerts.py`` carry ``severity: 2``
MONITOR_SERVICE = "Platform"
_NAMESPACE = uuid.UUID("5f1c2f0e-3b1d-4c47-9a55-6a0f3a1d7e21")  # fixed: instance ids are a pure function of the run


@dataclass(frozen=True, slots=True)
class Run:
    """One run of a signal on an Azure resource that the resource plane serves under an ARM id."""

    resource: Resource
    resource_id: str
    signal: Signal
    rule_id: str
    rule_name: str


def runs_for_subscription(estate: CanonicalEstate, subscription_id: str) -> list[Run]:
    """The runs of the subscription's resources that started by the estate's observation instant, oldest first."""
    label = scope.subscription_label(estate, subscription_id)
    if label is None:
        return []
    now = observation_instant(estate.sim_now)
    index = scope.resource_index(estate)
    runs: list[Run] = []
    for signal in estate.signals:
        resource = index.get(signal.resource_uuid)
        if resource is None or resource.parent_scope_id != label or not started_by(signal, now):
            continue
        resource_id = arm.resource_id_for(estate, resource)
        if resource_id is None:
            continue
        runs.append(
            Run(resource, resource_id, signal, alerts.rule_arm_id(estate, resource), alerts.rule_name_for(resource.identity.uuid))
        )
    runs.sort(key=lambda run: (run.signal.first_crossing, run.resource_id))
    return runs


def instance_guid(run: Run) -> str:
    """The deterministic GUID of the alert instance (and of the activity-log event) of one run."""
    return str(uuid.uuid5(_NAMESPACE, f"{run.signal.resource_uuid}|{run.signal.metric_name}|{run.signal.first_crossing.isoformat()}"))


def _iso(value: datetime) -> str:
    return value.strftime("%Y-%m-%dT%H:%M:%SZ")


def _essentials(run: Run, now: datetime) -> dict[str, object]:
    resource = run.resource
    arm_type = arm.ARM_TYPES[resource.resource_type]
    resolved = None if is_open_at(run.signal, now) else run.signal.resolved_at
    essentials: dict[str, object] = {
        "severity": SEVERITY,
        "signalType": "Metric",
        "alertState": "New",
        "monitorCondition": "Fired" if resolved is None else "Resolved",
        "targetResource": run.resource_id,
        "targetResourceName": resource.resource_name,
        "targetResourceGroup": resource.parent_scope_id,
        "targetResourceType": arm_type.rsplit("/", 1)[-1],
        "monitorService": MONITOR_SERVICE,
        "alertRule": run.rule_id,
        "startDateTime": _iso(run.signal.first_crossing),
        "lastModifiedDateTime": _iso(resolved or run.signal.first_crossing),
        "lastModifiedUserName": "System",
        "description": f"Synthetic metric alert on {run.signal.metric_name} for {resource.resource_name}",
    }
    if resolved is not None:
        essentials["monitorConditionResolvedDateTime"] = _iso(resolved)
    return essentials


def alert_instances(
    estate: CanonicalEstate,
    subscription_id: str,
    *,
    window: tuple[datetime, datetime],
    filters: dict[str, str],
    select: frozenset[str] | None,
    sort_by: str,
    descending: bool,
) -> list[dict[str, object]]:
    """The alert instances of one subscription, filtered, projected and sorted as the page documents."""
    now = observation_instant(estate.sim_now)
    start, end = window
    rows: list[dict[str, object]] = []
    for run in runs_for_subscription(estate, subscription_id):
        essentials = _essentials(run, now)
        modified = datetime.fromisoformat(str(essentials["lastModifiedDateTime"]).replace("Z", "+00:00"))
        if not start <= modified <= end:
            continue
        if any(str(essentials.get(key)) != value for key, value in filters.items()):
            continue
        if select is not None:
            essentials = {key: value for key, value in essentials.items() if key in select}
        name = run.rule_name
        rows.append(
            {
                "id": f"{run.resource_id}/providers/Microsoft.AlertsManagement/alerts/{instance_guid(run)}",
                "type": "Microsoft.AlertsManagement/alerts",
                "name": name,
                "properties": {"essentials": essentials},
                "_sort": essentials.get(sort_by) if sort_by != "name" else name,
            }
        )
    rows.sort(key=lambda row: (str(row["_sort"]), str(row["id"])), reverse=descending)
    for row in rows:
        del row["_sort"]
    return rows

