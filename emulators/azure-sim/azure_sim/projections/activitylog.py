"""Azure Activity Log ``eventtypes/management/values`` (Phase 3, Block 3): ``Alert`` category events.

``GET /subscriptions/{id}/providers/Microsoft.Insights/eventtypes/management/values`` (api-version 2015-04-01) lists the
``EventData`` of the subscription. Pages consulted 2026-11-29:
https://learn.microsoft.com/en-us/rest/api/monitor/activity-logs/list?view=rest-monitor-2015-04-01 (``$filter`` patterns,
``$select`` names, ``EventData``, ``EventLevel``) and https://learn.microsoft.com/en-us/azure/azure-monitor/platform/activity-log-schema
(the ``Alert`` category: "the record of all activations of classic Azure alerts", with a published sample).

**What the estate can say.** The only activity-log fact derivable from the estate is the one its own metric alert rules
produce, so every event is of the ``Alert`` category and is projected from a RESOLVED run (``model/signals.py``): the
sample on the schema page is the *Resolved* record (``operationName`` ``Microsoft.Insights/AlertRules/Resolved/Action``,
``status`` ``Resolved``, ``level`` ``Informational``, ``properties`` ``RuleUri``/``RuleName``/``Threshold``/
``WindowSizeInMinutes``/``Aggregation``/``Operator``/``MetricName``/``MetricUnit``). The page publishes no operation name for
an activation, so runs still open emit no event (unverified), and no ``Administrative`` / ``Policy`` / ``ServiceHealth`` /
``ResourceHealth`` event is emitted: the estate holds no deployment, policy change or platform incident with a time.
``caller``, ``authorization``, ``claims``, ``httpRequest`` and ``subStatus`` are not emitted (no actor exists in the estate).
CloudPilot (``cloud_health/azure_collector.py:498``) keeps only levels Critical, Error and Warning, so these
``Informational`` records are served but do not reach its screen.

``$filter`` accepts exactly the patterns the page lists ("No other syntax is allowed"); a window with no event answers
``{"value": []}``.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timedelta

from tools.synthetic_clouds.model.estate import CanonicalEstate
from tools.synthetic_clouds.model.signals import is_open_at, observation_instant

from azure_sim.projections import alertsmanagement, arm, scope

LEVELS: frozenset[str] = frozenset({"Critical", "Error", "Warning", "Informational", "Verbose"})
SELECT_NAMES: frozenset[str] = frozenset(
    {
        "authorization", "claims", "correlationId", "description", "eventDataId", "eventName", "eventTimestamp",
        "httpRequest", "level", "operationId", "operationName", "properties", "resourceGroupName",
        "resourceProviderName", "resourceId", "status", "submissionTimestamp", "subStatus", "subscriptionId",
    }
)  # fmt: skip
CATEGORY_ALERT = "Alert"
OPERATION_RESOLVED = "Microsoft.Insights/AlertRules/Resolved/Action"
STATUS_RESOLVED = "Resolved"
LEVEL_RESOLVED = "Informational"
WINDOW_MINUTES = "60"  # the estate's series are hourly
_CLAUSE = re.compile(
    r"^(?P<field>eventTimestamp|resourceGroupName|resourceUri|resourceProvider|correlationId)\s+"
    r"(?P<op>ge|le|eq)\s+'(?P<value>[^']*)'$"
)


class FilterError(ValueError):
    """The ``$filter`` is not one of the documented patterns."""


@dataclass(frozen=True, slots=True)
class Filter:
    start: datetime
    end: datetime
    resource_group: str | None = None
    resource_uri: str | None = None
    resource_provider: str | None = None
    correlation_id: str | None = None


def parse_filter(text: str | None, default_end: datetime) -> Filter:
    """Parse ``$filter``: required, with at least the start of the window (``eventTimestamp ge '...'``)."""
    if not text or not text.strip():
        raise FilterError("The $filter argument is required and needs at least the start date/time.")
    start: datetime | None = None
    end = default_end
    fields: dict[str, str] = {}
    for clause in re.split(r"\s+and\s+", text.strip()):
        match = _CLAUSE.match(clause.strip())
        if match is None:
            raise FilterError(f"Unsupported $filter syntax: {clause.strip()!r}.")
        field, op, value = match.group("field", "op", "value")
        if field == "eventTimestamp":
            try:
                stamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
            except ValueError as exc:
                raise FilterError(f"eventTimestamp {value!r} is not an ISO 8601 date-time.") from exc
            if stamp.tzinfo is None:
                stamp = stamp.replace(tzinfo=default_end.tzinfo)
            if op == "ge":
                start = stamp
            elif op == "le":
                end = stamp
            else:
                raise FilterError("eventTimestamp supports only ge and le.")
        elif op != "eq":
            raise FilterError(f"{field} supports only eq.")
        else:
            fields[field] = value
    if start is None:
        raise FilterError("The $filter needs at least the start date/time (eventTimestamp ge ...).")
    return Filter(
        start, end, fields.get("resourceGroupName"), fields.get("resourceUri"), fields.get("resourceProvider"),
        fields.get("correlationId"),
    )  # fmt: skip


def parse_select(text: str | None) -> frozenset[str] | None:
    """``$select``: a comma separated list of the documented property names."""
    if not text:
        return None
    names = frozenset(part.strip() for part in text.split(",") if part.strip())
    unknown = names - SELECT_NAMES
    if unknown:
        raise FilterError(f"Unsupported $select property: {sorted(unknown)[0]!r}.")
    return names


def _localizable(value: str) -> dict[str, str]:
    return {"value": value, "localizedValue": value}


#: .NET ticks (100 ns) between 0001-01-01 and the Unix epoch; the `ticks` segment of an event id counts from 0001.
_TICKS_PER_SECOND = 10_000_000
_TICKS_AT_UNIX_EPOCH = 621_355_968_000_000_000


def _ticks(value: datetime) -> int:
    return int(value.timestamp() * _TICKS_PER_SECOND) + _TICKS_AT_UNIX_EPOCH


def _iso(value: datetime) -> str:
    return value.strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def events(
    estate: CanonicalEstate, subscription_id: str, flt: Filter, select: frozenset[str] | None
) -> list[dict[str, object]]:
    """The ``Alert`` events of the subscription inside the window, newest first."""
    now = observation_instant(estate.sim_now)
    label = scope.subscription_label(estate, subscription_id)
    if label is None:
        return []
    guid = arm.subscription_id(estate, label)
    rows: list[tuple[datetime, str, dict[str, object]]] = []
    for run in alertsmanagement.runs_for_subscription(estate, subscription_id):
        resolved = run.signal.resolved_at
        if resolved is None or is_open_at(run.signal, now) or not flt.start <= resolved <= flt.end:
            continue
        provider = run.resource_id.split("/providers/", 1)[1].split("/", 1)[0]
        event_id = alertsmanagement.instance_guid(run)
        incident = f"{run.rule_id}/incidents/{event_id}"
        if flt.resource_group and run.resource.parent_scope_id.lower() != flt.resource_group.lower():
            continue
        if flt.resource_uri and run.resource_id.lower() != flt.resource_uri.lower():
            continue
        if flt.resource_provider and provider.lower() != flt.resource_provider.lower():
            continue
        if flt.correlation_id and incident.lower() != flt.correlation_id.lower():
            continue
        arm_type = arm.ARM_TYPES[run.resource.resource_type]
        description = (
            f"'{run.signal.metric_name} GreaterThan {run.signal.threshold:g} ([Percent]) in the last "
            f"{WINDOW_MINUTES} minutes' has been resolved for {run.resource.resource_name}"
        )
        row: dict[str, object] = {
            "correlationId": incident,
            "description": description,
            "eventDataId": event_id,
            "eventName": _localizable(CATEGORY_ALERT),
            "category": _localizable(CATEGORY_ALERT),
            "id": f"{run.resource_id}/events/{event_id}/ticks/{_ticks(resolved)}",
            "level": LEVEL_RESOLVED,
            "resourceGroupName": run.resource.parent_scope_id,
            "resourceProviderName": _localizable(provider),
            "resourceId": run.resource_id,
            "resourceType": _localizable(arm_type),
            "operationId": incident,
            "operationName": _localizable(OPERATION_RESOLVED),
            "properties": {
                "RuleUri": run.rule_id,
                "RuleName": run.rule_name,
                "Threshold": f"{run.signal.threshold:g}",
                "WindowSizeInMinutes": WINDOW_MINUTES,
                "Aggregation": "Average",
                "Operator": "GreaterThan",
                "MetricName": run.signal.metric_name,
                "MetricUnit": "Percent",
            },
            "status": _localizable(STATUS_RESOLVED),
            "eventTimestamp": _iso(resolved),
            "submissionTimestamp": _iso(resolved + timedelta(minutes=1)),
            "subscriptionId": guid,
        }
        if select is not None:
            row = {key: value for key, value in row.items() if key in select}
        rows.append((resolved, event_id, row))
    rows.sort(key=lambda item: (item[0], item[1]), reverse=True)
    return [row for _, _, row in rows]
