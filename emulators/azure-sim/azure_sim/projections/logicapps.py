"""Logic Apps workflows — the continuous export's ``LogicApp`` destination.

Official documentation consulted on **2026-11-27**:

* "Workflows - List By Resource Group" (api-version ``2019-05-01``) —
  <https://learn.microsoft.com/en-us/rest/api/logic/workflows/list-by-resource-group?view=rest-logic-2019-05-01>

WHAT THE WORKFLOW IS
--------------------
The estate models **no Logic App workflow**: its resource catalogue
(``generate/constants.py``) has no logic-app type, and ``model/estate.py`` carries no
Logic Apps object. The continuous export is configured **per subscription** (the
Automations - Get reference declares one export configuration per scope, with one action
per destination), so the emulator derives ONE workflow per Azure subscription — the
subscription list is the estate's own — and names it after the export it belongs to. The
name is the emulator's own naming convention (deterministic, derived from the estate's
scope label), in the same spirit as the estate's own resource names; it is not a claim
about the provider. What the workflow IS is the documented ``LogicApp`` destination of
the continuous export.

WHAT IS NOT PUBLISHED, AND WHY
------------------------------
* ``definition`` — the estate models no Logic App definition. The definition's FORM is
  published (the sample response carries ``$schema``, ``contentVersion``, ``parameters``,
  ``triggers``, ``actions`` and ``outputs``), so those keys are emitted, with no trigger
  and no action content: the export's HTTP call endpoint is a property of the export
  configuration (``Microsoft.Security/automations`` → ``properties.actions[].uri``), which
  the estate does not model, and inventing a trigger shape would be inventing a contract.
* ``createdTime`` / ``changedTime`` — the estate carries no creation instant for a
  workflow.
* ``integrationAccount``, ``endpointsConfiguration``, ``accessEndpoint``, ``sku``,
  ``parameters``, ``accessControl``, ``version`` — service-side configuration the estate
  does not carry.
* ``provisioningState`` is ``Succeeded`` and ``state`` is ``Enabled``: the export streams
  to it (``Enabled`` is the documented ``WorkflowState``), and the estate bills a resource
  only while it is owned, so "present in the estate" IS "provisioned" — the same reading
  ``projections/arm.py::PROVISIONING_SUCCEEDED`` gives the resource-plane rows.
"""

from __future__ import annotations

from typing import Any

from tools.synthetic_clouds.model.estate import CanonicalEstate

from azure_sim.projections import continuous_export

#: The ARM type of a Logic App workflow.
WORKFLOW_TYPE = "Microsoft.Logic/workflows"

#: The documented provisioning state of a resource the estate carries.
PROVISIONING_SUCCEEDED = "Succeeded"

#: The documented ``WorkflowState`` of a workflow the export streams to.
STATE_ENABLED = "Enabled"

#: The schema identifier the published sample response carries. It is a CONSTANT of the
#: definition format (a schema URI, not an endpoint this repository serves).
DEFINITION_SCHEMA = (
    "https://schema.management.azure.com/providers/Microsoft.Logic/schemas/"
    "2016-06-01/workflowdefinition.json#"
)

#: The content version the published sample response carries.
DEFINITION_CONTENT_VERSION = "1.0.0.0"


def _workflow_arm_id(destination: continuous_export.ExportDestination) -> str:
    """The ARM id of the export's Logic App workflow.

    The shape is the one every ARM row in this package carries
    (``/subscriptions/<sub>/resourceGroups/<rg>/providers/<ns>/<type>/<name>``), and the
    resource group is the estate's scope label (``projections/arm.py``).
    """
    return (
        f"/subscriptions/{destination.subscription_id}"
        f"/resourceGroups/{destination.scope_id}"
        f"/providers/Microsoft.Logic/workflows/{destination.workflow_name}"
    )


def _definition() -> dict[str, Any]:
    """The workflow definition's published FORM, with no trigger and no action content."""
    return {
        "$schema": DEFINITION_SCHEMA,
        "contentVersion": DEFINITION_CONTENT_VERSION,
        "parameters": {},
        "triggers": {},
        "actions": {},
        "outputs": {},
    }


def project_workflows(estate: CanonicalEstate) -> list[dict[str, Any]]:
    """The Logic App workflows the estate's subscriptions export to, ordered by id."""
    rows: list[dict[str, Any]] = []
    for destination in continuous_export.destinations(estate):
        rows.append(
            {
                "id": _workflow_arm_id(destination),
                "name": destination.workflow_name,
                "type": WORKFLOW_TYPE,
                "location": destination.region,
                "tags": {},
                "properties": {
                    "provisioningState": PROVISIONING_SUCCEEDED,
                    "state": STATE_ENABLED,
                    "definition": _definition(),
                },
            }
        )
    return sorted(rows, key=lambda row: str(row["id"]))


def find_workflow(estate: CanonicalEstate, name: str) -> dict[str, Any] | None:
    """The workflow ``name`` is, or ``None`` when the estate has none by that name."""
    for row in project_workflows(estate):
        if str(row["name"]) == name:
            return row
    return None
