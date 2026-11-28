"""Event Hubs router: namespaces and their event hubs.

Official documentation consulted on **2026-11-27**:

* "Namespaces - List" (api-version ``2024-01-01``) —
  <https://learn.microsoft.com/en-us/rest/api/eventhub/namespaces/list?view=rest-eventhub-2024-01-01>
* "Event Hubs - List By Namespace" (api-version ``2024-01-01``) —
  <https://learn.microsoft.com/en-us/rest/api/eventhub/event-hubs/list-by-namespace?view=rest-eventhub-2024-01-01>

This is one of the three destinations the Defender for Cloud continuous export writes into
(``specs/azure/defender-for-cloud-continuous-export.schema.json`` declares the native
destination as ``log-analytics+event-hub+logic-apps``): the export streams the estate's
assessments and alerts to the export's Event Hub.

THE PATH SEGMENT IS LOWERCASE
-----------------------------
The published path spells the collection ``eventhubs`` — all lowercase — and FastAPI
matches paths case-sensitively, so that spelling is load-bearing: ``eventHubs`` would 404
the real client. (The ARM *type* is ``Microsoft.EventHub/Namespaces/EventHubs``, which is a
different thing: a property of the row, not of the URL.)

The management API publishes no read operation for the events themselves, so this router
publishes none either — see ``projections/eventhubs.py``'s module docstring.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Request

from azure_sim.api.common import (
    CODE_NOT_FOUND,
    AzureApiError,
    get_estate,
    require_api_version,
    value_page,
)
from azure_sim.projections import arm, eventhubs
from azure_sim.projections.scope import resource_group_in_scope, subscription_label

router = APIRouter()

#: The api-version of the "Namespaces - List" and "Event Hubs - List By Namespace"
#: operations, as the two published pages state it.
_EVENT_HUB_VERSIONS: frozenset[str] = frozenset({"2024-01-01"})


def _in_subscription(estate: Any, scope: str, rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Narrow ``rows`` to the subscription the request scope names.

    The published "Namespaces - List" operation is subscription-scoped ("Lists all the
    available Namespaces within a subscription, irrespective of the resource groups"), so
    a scope that names a subscription narrows the answer to it.
    """
    subscription = arm.subscription_in_scope(scope)
    if subscription is None:
        return rows
    label = subscription_label(estate, subscription)
    if label is None:
        return []
    return [row for row in rows if resource_group_in_scope(str(row["id"])) == label]


@router.get("/{scope:path}/providers/Microsoft.EventHub/namespaces")
async def list_namespaces(request: Request, scope: str = "") -> dict[str, Any]:
    """Return the Event Hubs namespaces the estate's subscriptions export to."""
    require_api_version(request, _EVENT_HUB_VERSIONS)
    estate = get_estate(request)
    rows = _in_subscription(estate, scope, eventhubs.project_namespaces(estate))
    return value_page(request, rows)


@router.get("/{scope:path}/providers/Microsoft.EventHub/namespaces/{namespace_name}")
async def get_namespace(
    request: Request,
    namespace_name: str,
    scope: str = "",
) -> dict[str, Any]:
    """Return one Event Hubs namespace, or the ARM 404 for one the estate does not have."""
    require_api_version(request, _EVENT_HUB_VERSIONS)
    estate = get_estate(request)
    namespace = eventhubs.find_namespace(estate, namespace_name)
    if namespace is None:
        raise AzureApiError(
            404,
            code=CODE_NOT_FOUND,
            message=f"The namespace '{namespace_name}' could not be found.",
        )
    return namespace


@router.get("/{scope:path}/providers/Microsoft.EventHub/namespaces/{namespace_name}/eventhubs")
async def list_event_hubs(
    request: Request,
    namespace_name: str,
    scope: str = "",
) -> dict[str, Any]:
    """Return the event hubs of one namespace: the stream the export writes to."""
    require_api_version(request, _EVENT_HUB_VERSIONS)
    estate = get_estate(request)
    namespace = eventhubs.find_namespace(estate, namespace_name)
    if namespace is None:
        raise AzureApiError(
            404,
            code=CODE_NOT_FOUND,
            message=f"The namespace '{namespace_name}' could not be found.",
        )
    rows = eventhubs.project_event_hubs(estate, namespace)
    return value_page(request, rows)


@router.get(
    "/{scope:path}/providers/Microsoft.EventHub/namespaces/{namespace_name}/eventhubs/{event_hub_name}"
)
async def get_event_hub(
    request: Request,
    namespace_name: str,
    event_hub_name: str,
    scope: str = "",
) -> dict[str, Any]:
    """Return one event hub of one namespace, or the ARM 404 for one that does not exist."""
    require_api_version(request, _EVENT_HUB_VERSIONS)
    estate = get_estate(request)
    namespace = eventhubs.find_namespace(estate, namespace_name)
    if namespace is None:
        raise AzureApiError(
            404,
            code=CODE_NOT_FOUND,
            message=f"The namespace '{namespace_name}' could not be found.",
        )
    event_hub = eventhubs.find_event_hub(estate, namespace, event_hub_name)
    if event_hub is None:
        raise AzureApiError(
            404,
            code=CODE_NOT_FOUND,
            message=f"The event hub '{event_hub_name}' could not be found.",
        )
    return event_hub
