"""Resource Health ``availabilityStatuses``: the VMs the estate holds, valued from their power state.

Phase 2 / Block 3. The ``availabilityStatuses`` list publishes one ``current`` status per
resource (``availabilityStatus``: ``id``, ``name``, ``type``, ``location``, ``properties``;
page consulted 2026-11-29:
https://learn.microsoft.com/en-us/rest/api/resourcehealth/availability-statuses/list-by-subscription-id?view=rest-resourcehealth-2022-10-01).

**Only virtual machines are valued, and only from the one health-like fact the estate holds:**
``InstanceProfile.state`` (``running`` / ``stopped``).

* ``running`` -> ``properties.availabilityState = "Available"``.
* ``stopped`` -> ``"Unavailable"`` with ``properties.healthEventCause = "UserInitiated"``: the
  page lists ``UserInitiated`` as an example of where a health impacting event was originated
  and the estate's stop is a deliberate state, never a platform fault.

Everything else the page defines (``summary``, ``title``, ``detailedStatus``, ``reasonType``,
``occuredTime``, ``reportedTime``, ``recommendedActions``, ``serviceImpactingEvents``) is free
text or a timestamp the estate does not carry, so it stays out (unverified). A resource type
other than a VM has no state in the estate and gets no row: a row "Available" for it would be a
health report about a condition nothing records. The ``$filter`` / ``$expand`` query parameters
are accepted and ignored: nothing here has a recommended action to expand, and the rows are
already the current status.

The row id is ``<resourceId>/providers/Microsoft.ResourceHealth/availabilityStatuses/current``
(the ``name`` the page documents as ``current``).
"""

from __future__ import annotations

from tools.synthetic_clouds.model.compute import STATE_RUNNING
from tools.synthetic_clouds.model.estate import CanonicalEstate

from azure_sim.projections import arm, scope

VIRTUAL_MACHINE = "virtual_machine"
TYPE = "Microsoft.ResourceHealth/AvailabilityStatuses"
STATE_AVAILABLE = "Available"
STATE_UNAVAILABLE = "Unavailable"
CAUSE_USER_INITIATED = "UserInitiated"


def availability_statuses(estate: CanonicalEstate, subscription_id: str) -> list[dict[str, object]]:
    """The ``current`` status of each VM of the subscription, ordered by resource id."""
    label = scope.subscription_label(estate, subscription_id)
    if label is None:
        return []
    states = {p.resource_uuid: p.state for p in estate.instance_profiles if p.provider == "azure"}
    rows: list[dict[str, object]] = []
    for resource in scope.of_type(estate, VIRTUAL_MACHINE):
        state = states.get(resource.identity.uuid)
        resource_id = arm.resource_id_for(estate, resource)
        if resource.parent_scope_id != label or state is None or resource_id is None:
            continue
        properties: dict[str, object] = {
            "availabilityState": STATE_AVAILABLE if state == STATE_RUNNING else STATE_UNAVAILABLE,
        }
        if state != STATE_RUNNING:
            properties["healthEventCause"] = CAUSE_USER_INITIATED
        rows.append(
            {
                "id": f"{resource_id}/providers/Microsoft.ResourceHealth/availabilityStatuses/current",
                "name": "current",
                "type": TYPE,
                "location": resource.region_id,
                "properties": properties,
            },
        )
    return sorted(rows, key=lambda row: str(row["id"]))
