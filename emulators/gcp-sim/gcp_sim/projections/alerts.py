"""Cloud Monitoring ``projects.alerts.list``: the runs of the estate's CPU series above the threshold (Phase 3, Block 3).

An ``Alert`` is "the representation of a violation of an alert policy" (read-only). Pages consulted 2026-11-29:
https://docs.cloud.google.com/monitoring/api/ref_v3/rest/v3/projects.alerts (Alert, State, MonitoredResourceMetadata,
Metric, PolicySnapshot) and https://docs.cloud.google.com/monitoring/api/ref_v3/rest/v3/projects.alerts/list (``pageSize``
default 50 / maximum 1000, ``pageToken``, ``orderBy`` ``openTime`` / ``closeTime`` default ``openTime desc``,
``nextPageToken``, ``totalSize``).

One alert per run (``model/signals.py``) of the ``cpu_utilization`` series of a ``compute_instance`` or ``cloud_sql``
resource: ``state`` ``OPEN`` while the run covers the estate's observation instant, ``CLOSED`` (with ``closeTime``) once a
healthy point followed it. Members emitted: ``name``, ``state``, ``openTime``, ``closeTime``, ``resource`` (the monitored
resource type and the labels the monitored-resource list defines for it) and ``metric`` (the metric type; ``instance_name``
for a Compute Engine instance).

NOT emitted (unverified, blocking limitation for the CloudPilot read): ``policy`` (PolicySnapshot name / displayName /
severity: the estate holds no threshold alert policy, and the ``monitoring_alert_policies`` fixture describes
metric-absence policies that did not generate these alerts), ``metadata`` (no system labels), ``log`` and the
``instance_id`` label of ``gce_instance`` (the estate mints a uuid, not Compute Engine's numeric id). CloudPilot therefore
falls back to the alert ``name`` and ``INFO`` severity (``cloud_health/gcp_collector.py:50-109``).

``filter`` is documented only as "a match on any fields belonging to the alert"; the grammar is not published, so only the
exact forms ``state=OPEN`` / ``state="OPEN"`` (and ``CLOSED``) are served and any other filter is refused (unverified).
"""

from __future__ import annotations

import hashlib
from datetime import datetime

from tools.synthetic_clouds.model.estate import CanonicalEstate
from tools.synthetic_clouds.model.resource import Resource
from tools.synthetic_clouds.model.signals import Signal, is_open_at, observation_instant, started_by
from tools.synthetic_clouds.render import _gcp_read_api as read_api

from gcp_sim import scope

STATES: frozenset[str] = frozenset({"STATE_UNSPECIFIED", "OPEN", "CLOSED"})
PAGE_SIZE_DEFAULT = 50
PAGE_SIZE_MAX = 1000
ORDER_FIELDS: frozenset[str] = frozenset({"openTime", "closeTime"})
#: ``resource_type`` -> (monitored resource type, metric type) for the ``cpu_utilization`` series.
CPU_SOURCES: dict[str, tuple[str, str]] = {
    "compute_instance": ("gce_instance", "compute.googleapis.com/instance/cpu/utilization"),
    "cloud_sql": ("cloudsql_database", "cloudsql.googleapis.com/database/cpu/utilization"),
}
_CPU_METRIC = "cpu_utilization"


def _rfc3339(value: datetime) -> str:
    return value.strftime("%Y-%m-%dT%H:%M:%SZ")


def _alert_id(signal: Signal) -> str:
    digest = hashlib.sha256(f"{signal.resource_uuid}|{signal.metric_name}|{signal.first_crossing.isoformat()}".encode())
    return digest.hexdigest()[:16]


def _monitored_resource(resource: Resource) -> dict[str, object]:
    resource_type, _ = CPU_SOURCES[resource.resource_type]
    project = resource.parent_scope_id
    if resource_type == "gce_instance":
        return {"type": resource_type, "labels": {"project_id": project, "zone": read_api.zone_of(resource)}}
    return {
        "type": resource_type,
        "labels": {"project_id": project, "database_id": f"{project}:{resource.resource_name}", "region": resource.region_id},
    }


def _metric(resource: Resource) -> dict[str, object]:
    _, metric_type = CPU_SOURCES[resource.resource_type]
    metric: dict[str, object] = {"type": metric_type}
    if resource.resource_type == "compute_instance":
        metric["labels"] = {"instance_name": resource.resource_name}
    return metric


def alerts(estate: CanonicalEstate, project_id: str) -> list[dict[str, object]]:
    """The alerts of one project that started by the observation instant (unordered)."""
    now = observation_instant(estate.sim_now)
    index = {r.identity.uuid: r for r in scope.resources(estate) if r.parent_scope_id == project_id}
    rows: list[dict[str, object]] = []
    for signal in estate.signals:
        resource = index.get(signal.resource_uuid)
        if (
            resource is None
            or resource.resource_type not in CPU_SOURCES
            or signal.metric_name != _CPU_METRIC
            or not started_by(signal, now)
        ):
            continue
        row: dict[str, object] = {
            "name": f"projects/{project_id}/alerts/{_alert_id(signal)}",
            "state": "OPEN" if is_open_at(signal, now) else "CLOSED",
            "openTime": _rfc3339(signal.first_crossing),
            "resource": _monitored_resource(resource),
            "metric": _metric(resource),
        }
        if signal.resolved_at is not None and not is_open_at(signal, now):
            row["closeTime"] = _rfc3339(signal.resolved_at)
        rows.append(row)
    return rows


def parse_order_by(text: str | None) -> list[tuple[str, bool]]:
    """``orderBy``: comma separated ``openTime`` / ``closeTime`` with an optional ``desc``; default ``openTime desc``."""
    if not text or not text.strip():
        return [("openTime", True)]
    order: list[tuple[str, bool]] = []
    for part in text.split(","):
        tokens = part.split()
        if not tokens or len(tokens) > 2 or tokens[0] not in ORDER_FIELDS or (len(tokens) == 2 and tokens[1] != "desc"):
            raise ValueError(f"orderBy supports openTime and closeTime with an optional desc, got {part.strip()!r}.")
        order.append((tokens[0], len(tokens) == 2))
    return order


def parse_filter(text: str | None) -> str | None:
    """The state the ``filter`` selects, ``None`` for no filter; any other grammar is refused."""
    if not text or not text.strip():
        return None
    compact = text.strip().replace(" ", "").replace('"', "")
    if compact in {"state=OPEN", "state=CLOSED"}:
        return compact.split("=", 1)[1]
    raise ValueError("Only the filters state=OPEN and state=CLOSED are supported by this simulator.")


def ordered(rows: list[dict[str, object]], order: list[tuple[str, bool]]) -> list[dict[str, object]]:
    """Sort by the requested fields (stable, name as the final tie-break); an absent ``closeTime`` sorts first."""
    result = sorted(rows, key=lambda row: str(row["name"]))
    for field, descending in reversed(order):
        result.sort(key=lambda row, f=field: str(row.get(f, "")), reverse=descending)  # type: ignore[misc]
    return result
