"""Resource Health and Alerts Management reads: the documented envelope, with no rows.

Three reads of the CloudPilot Azure health collector (``cloud_health/azure_collector.py``):

* ``GET /subscriptions/{id}/providers/Microsoft.ResourceHealth/availabilityStatuses``
  (api-version 2022-10-01) -> ``availabilityStatusListResult`` ``{value, nextLink}``;
* ``GET /subscriptions/{id}/providers/Microsoft.ResourceHealth/events`` (2022-10-01) ->
  ``events`` ``{value, nextLink}``;
* ``GET /subscriptions/{id}/providers/Microsoft.AlertsManagement/alerts`` (2019-03-01) ->
  ``alertsList`` ``{nextLink, value}``.

Official pages consulted 2026-11-28:
https://learn.microsoft.com/en-us/rest/api/resourcehealth/availability-statuses/list-by-subscription-id?view=rest-resourcehealth-2022-10-01,
https://learn.microsoft.com/en-us/rest/api/resourcehealth/events/list-by-subscription-id?view=rest-resourcehealth-2022-10-01,
https://learn.microsoft.com/en-us/rest/api/alerts-management/alerts/alerts/get-all?view=rest-alerts-management-alerts-2019-03-01.

**Phase 2 / Block 3: ``availabilityStatuses`` is valued for virtual machines only** (from
``InstanceProfile.state``, see ``projections/resourcehealth.py``). ``events`` stays empty, and that
is the point rather than an omission: it lists provider-side Service Health incidents, the estate holds
none, and a CPU crossing of the customer's own VM is not one (``eventType`` is ``ServiceIssue``,
``PlannedMaintenance``, ``HealthAdvisory``, ``RCA``, ``EmergingIssues`` or ``SecurityAdvisory``).
``{"value": []}`` is a valid answer of the published contract (unverified, blocking limitation: no estate
fact maps onto those event types).

**Phase 3 / Block 3: ``alerts`` is valued** from the estate's metric signals, one alert instance per run of a
series above the threshold (``projections/alertsmanagement.py``), and filtered by the documented parameters.
"""
from __future__ import annotations

from datetime import datetime
from typing import Any

from fastapi import APIRouter, Request
from tools.synthetic_clouds.model.signals import observation_instant

from azure_sim.api.common import CODE_INVALID_REQUEST, AzureApiError, get_estate, require_api_version
from azure_sim.api.paging import page_rows_and_link
from azure_sim.projections import alertsmanagement, resourcehealth

router = APIRouter()

#: The one api-version each consumer call sends (``azure_collector.py``) and the page documents.
_RESOURCE_HEALTH_VERSIONS: frozenset[str] = frozenset({"2022-10-01"})
_ALERTS_MANAGEMENT_VERSIONS: frozenset[str] = frozenset({"2019-03-01"})


@router.get("/subscriptions/{subscription_id}/providers/Microsoft.ResourceHealth/availabilityStatuses")
async def availability_statuses(request: Request, subscription_id: str) -> dict[str, Any]:
    """``availabilityStatuses.listBySubscriptionId``: the VMs, valued from their power state.

    Phase 2 / Block 3: see ``projections/resourcehealth.py``. Resource types the estate holds no
    state for stay out of the list rather than being reported ``Available``.
    """
    require_api_version(request, _RESOURCE_HEALTH_VERSIONS)
    return {"value": resourcehealth.availability_statuses(get_estate(request), subscription_id)}


@router.get("/subscriptions/{subscription_id}/providers/Microsoft.ResourceHealth/events")
async def health_events(request: Request, subscription_id: str) -> dict[str, Any]:
    """``events.listBySubscriptionId``: no service-health event in the estate."""
    require_api_version(request, _RESOURCE_HEALTH_VERSIONS)
    return {"value": []}


_ALERT_FILTERS: dict[str, frozenset[str]] = {
    "severity": alertsmanagement.SEVERITIES,
    "alertState": alertsmanagement.ALERT_STATES,
    "monitorCondition": alertsmanagement.MONITOR_CONDITIONS,
    "monitorService": alertsmanagement.MONITOR_SERVICES,
}
_ALERT_FREE_FILTERS = ("targetResource", "targetResourceType", "targetResourceGroup", "alertRule")


def _bad_request(message: str) -> AzureApiError:
    return AzureApiError(400, code=CODE_INVALID_REQUEST, message=message)


def _alert_window(request: Request, now: datetime) -> tuple[datetime, datetime]:
    """``timeRange`` (default ``1d``) or ``customTimeRange`` (``<start>/<end>``), never both."""
    params = request.query_params
    time_range, custom = params.get("timeRange"), params.get("customTimeRange")
    if time_range and custom:
        raise _bad_request("Either timeRange or customTimeRange could be used but not both.")
    if custom:
        try:
            start_text, end_text = custom.split("/")
            start = datetime.fromisoformat(start_text.replace("Z", "+00:00"))
            end = datetime.fromisoformat(end_text.replace("Z", "+00:00"))
        except ValueError as exc:
            raise _bad_request("customTimeRange must be <start-time>/<end-time> in ISO-8601 format.") from exc
        return start, end
    span = alertsmanagement.TIME_RANGES.get(time_range or "1d")
    if span is None:
        raise _bad_request(f"timeRange must be one of {sorted(alertsmanagement.TIME_RANGES)}.")
    return now - span, now


@router.get("/subscriptions/{subscription_id}/providers/Microsoft.AlertsManagement/alerts")
async def alerts(request: Request, subscription_id: str) -> dict[str, Any]:
    """``alerts.getAll``: the alert instances of the estate's metric alert rules (``projections/alertsmanagement.py``).

    Filters, ``pageCount`` (1..250, default 25), ``sortBy``/``sortOrder`` and ``select`` follow the 2019-03-01 page; the
    continuation is the ``ctoken`` of ``nextLink``. A window the estate has no alert in answers ``{"value": []}``.
    """
    require_api_version(request, _ALERTS_MANAGEMENT_VERSIONS)
    estate = get_estate(request)
    params = request.query_params
    filters: dict[str, str] = {}
    for key, allowed in _ALERT_FILTERS.items():
        if params.get(key):
            if params[key] not in allowed:
                raise _bad_request(f"{key} must be one of {sorted(allowed)}.")
            filters[key] = params[key]
    for key in _ALERT_FREE_FILTERS:
        if params.get(key):
            filters[key] = params[key]
    sort_by = params.get("sortBy") or "lastModifiedDateTime"
    if sort_by not in alertsmanagement.SORT_FIELDS:
        raise _bad_request(f"sortBy must be one of {sorted(alertsmanagement.SORT_FIELDS)}.")
    order = params.get("sortOrder") or ("desc" if sort_by.endswith("DateTime") else "asc")
    if order not in {"asc", "desc"}:
        raise _bad_request("sortOrder must be asc or desc.")
    select_text = params.get("select")
    select = frozenset(part.strip() for part in select_text.split(",") if part.strip()) if select_text else None
    if select is not None and not select <= alertsmanagement.ESSENTIALS_MEMBERS:
        raise _bad_request("select names a field that is not part of essentials.")
    try:
        page_count = int(params.get("pageCount") or alertsmanagement.PAGE_COUNT_DEFAULT)
    except ValueError as exc:
        raise _bad_request("pageCount must be an integer.") from exc
    if not alertsmanagement.PAGE_COUNT_MIN <= page_count <= alertsmanagement.PAGE_COUNT_MAX:
        raise _bad_request("pageCount must be between 1 and 250.")
    rows = alertsmanagement.alert_instances(
        estate,
        subscription_id,
        window=_alert_window(request, observation_instant(estate.sim_now)),
        filters=filters,
        select=select,
        sort_by=sort_by,
        descending=order == "desc",
    )
    page, next_link = page_rows_and_link(
        list(rows), page_size=page_count, request_url=str(request.url), token_field="ctoken"  # noqa: S106
    )
    body: dict[str, Any] = {"value": page}
    if next_link is not None:
        body["nextLink"] = next_link
    return body