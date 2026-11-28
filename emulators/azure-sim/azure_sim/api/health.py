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
``InstanceProfile.state``, see ``projections/resourcehealth.py``). ``events`` and ``alerts`` stay
empty, and that is the point rather than an omission: the
canonical estate models no service-health event and no fired alert: no scenario emits an alert
instance. ``{"value": []}`` is a valid answer of the published contract. An
``availabilityState: "Available"`` on every resource would be a health report about a
condition nothing in the estate records, and an alert row would be a fired alert nobody fired.
The surface is ``partial`` in the CloudPilot coverage matrix for exactly that reason: the
envelope is served, the values are not, and extending the model with health/alert state is a
decision for a later step.

The ``value`` list is the only member emitted; ``nextLink`` is omitted rather than ``null``
because there is no next page, and the pages show it only as the template of a paged answer.
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Request

from azure_sim.api.common import get_estate, require_api_version
from azure_sim.projections import resourcehealth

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


@router.get("/subscriptions/{subscription_id}/providers/Microsoft.AlertsManagement/alerts")
async def alerts(request: Request, subscription_id: str) -> dict[str, Any]:
    """``alerts.getAll``: no fired alert instance in the estate."""
    require_api_version(request, _ALERTS_MANAGEMENT_VERSIONS)
    return {"value": []}