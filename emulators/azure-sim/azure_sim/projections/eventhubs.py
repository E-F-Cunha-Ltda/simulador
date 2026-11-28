"""Event Hubs namespaces and their event hubs — the export's ``EventHub`` destination.

Official documentation consulted on **2026-11-27**:

* "Namespaces - List" (api-version ``2024-01-01``) —
  <https://learn.microsoft.com/en-us/rest/api/eventhub/namespaces/list?view=rest-eventhub-2024-01-01>
* "Event Hubs - List By Namespace" (api-version ``2024-01-01``) —
  <https://learn.microsoft.com/en-us/rest/api/eventhub/event-hubs/list-by-namespace?view=rest-eventhub-2024-01-01>

WHAT THE NAMESPACE IS
---------------------
The estate models **no Event Hubs namespace**: its resource catalogue
(``generate/constants.py``) has no event-hub type, and ``model/estate.py`` carries no
Event Hubs object. What the estate DOES carry is the Azure subscription list, and the
continuous export is configured **per subscription** (the Automations - Get reference
declares one export configuration per scope, with one action per destination).

So the emulator derives ONE namespace per Azure subscription — the subscription list is
the estate's own — and names it after the export it belongs to. The name is the
emulator's own naming convention (deterministic, derived from the estate's scope label),
in the same spirit as the estate's own resource names (``log_analytics-0005``); it is not
a claim about the provider. What the namespace IS is the documented ``EventHub``
destination of the continuous export.

The management API publishes **no read operation for the events** — they are read from the
runtime endpoint, over AMQP — so this module publishes no "list events" operation: serving
one would be inventing an endpoint the provider does not have. The records the hub
carries are the estate's, and they are observable through the other two destinations
(the workspace's tables and the Logic App), which is where Azure keeps them too.

WHAT IS NOT PUBLISHED, AND WHY
------------------------------
* ``sku`` — the estate carries no tier for a namespace.
* ``serviceBusEndpoint`` / ``metricId`` — service-computed values; the first is also a
  hostname on Microsoft's own domain, and this repository does not serve or name a real
  provider domain (see ``projections/graph.py``'s ``contoso.example`` convention).
* ``provisioningState`` is ``Succeeded`` because the estate bills a resource only while it
  is owned, so "present in the estate" IS "provisioned" — the same reading
  ``projections/arm.py::PROVISIONING_SUCCEEDED`` gives the resource-plane rows.
* ``status`` is ``Active``: the export streams to it, and ``Active`` is the documented
  ``EntityStatus`` of a working hub.
* On the event hub itself: ``partitionCount`` / ``partitionIds`` /
  ``messageRetentionInDays`` / ``createdAt`` / ``updatedAt`` — the estate models no
  partitioning, no retention and no creation instants for the export's hub, and the
  documentation publishes no default the emulator could cite, so they are ABSENT rather
  than filled with a plausible number.
"""

from __future__ import annotations

from typing import Any

from tools.synthetic_clouds.model.estate import CanonicalEstate

from azure_sim.projections import continuous_export, scope

#: The ARM type of an Event Hubs namespace.
NAMESPACE_TYPE = "Microsoft.EventHub/Namespaces"

#: The ARM type of an event hub inside a namespace.
EVENT_HUB_TYPE = "Microsoft.EventHub/Namespaces/EventHubs"

#: The documented ``EntityStatus`` of a hub the export streams to.
STATUS_ACTIVE = "Active"

#: The documented provisioning state of a resource the estate carries.
PROVISIONING_SUCCEEDED = "Succeeded"


def _namespace_arm_id(destination: continuous_export.ExportDestination) -> str:
    """The ARM id of the export's Event Hubs namespace.

    The shape is the one every ARM row in this package carries
    (``/subscriptions/<sub>/resourceGroups/<rg>/providers/<ns>/<type>/<name>``), and the
    resource group is the estate's scope label (``projections/arm.py``).
    """
    return (
        f"/subscriptions/{destination.subscription_id}"
        f"/resourceGroups/{destination.scope_id}"
        f"/providers/Microsoft.EventHub/namespaces/{destination.namespace_name}"
    )


def _event_hub_arm_id(namespace_id: str, event_hub_name: str) -> str:
    """The ARM id of one event hub inside ``namespace_id``."""
    return f"{namespace_id}/eventhubs/{event_hub_name}"


def project_namespaces(estate: CanonicalEstate) -> list[dict[str, Any]]:
    """The Event Hubs namespaces the estate's subscriptions export to, ordered by id."""
    rows: list[dict[str, Any]] = []
    for destination in continuous_export.destinations(estate):
        rows.append(
            {
                "id": _namespace_arm_id(destination),
                "name": destination.namespace_name,
                "type": NAMESPACE_TYPE,
                "location": destination.region,
                "tags": {},
                "properties": {
                    "provisioningState": PROVISIONING_SUCCEEDED,
                    "status": STATUS_ACTIVE,
                },
            }
        )
    return sorted(rows, key=lambda row: str(row["id"]))


def find_namespace(estate: CanonicalEstate, name: str) -> dict[str, Any] | None:
    """The namespace ``name`` is, or ``None`` when the estate has none by that name."""
    for row in project_namespaces(estate):
        if str(row["name"]) == name:
            return row
    return None


def project_event_hubs(estate: CanonicalEstate, namespace: dict[str, Any]) -> list[dict[str, Any]]:
    """The event hubs of one namespace: the stream the continuous export writes to."""
    namespace_id = str(namespace["id"])
    scope_id = scope.resource_group_in_scope(namespace_id) or ""
    destination = continuous_export.destination_for(estate, scope_id)
    if destination is None:  # pragma: no cover - the namespaces are built from them
        return []
    return [
        {
            "id": _event_hub_arm_id(namespace_id, destination.event_hub_name),
            "name": destination.event_hub_name,
            "type": EVENT_HUB_TYPE,
            "location": destination.region,
            "properties": {"status": STATUS_ACTIVE},
        }
    ]


def find_event_hub(
    estate: CanonicalEstate,
    namespace: dict[str, Any],
    event_hub_name: str,
) -> dict[str, Any] | None:
    """The event hub ``event_hub_name`` of ``namespace``, or ``None``."""
    for row in project_event_hubs(estate, namespace):
        if str(row["name"]) == event_hub_name:
            return row
    return None
