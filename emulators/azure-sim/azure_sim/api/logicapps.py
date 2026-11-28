"""Logic Apps router: the workflows the continuous export calls.

Official documentation consulted on **2026-11-27**:

* "Workflows - List By Resource Group" (api-version ``2019-05-01``) —
  <https://learn.microsoft.com/en-us/rest/api/logic/workflows/list-by-resource-group?view=rest-logic-2019-05-01>

This is one of the three destinations the Defender for Cloud continuous export writes into
(``specs/azure/defender-for-cloud-continuous-export.schema.json`` declares the native
destination as ``log-analytics+event-hub+logic-apps``): the export calls the Logic App's
trigger URI (``Microsoft.Security/automations`` → ``properties.actions[].uri``, "The Logic
App trigger URI endpoint") for every exported record.

The estate models no Logic App workflow, so the emulator derives one per Azure
subscription — the subscription list is the estate's own. See
``projections/logicapps.py``'s module docstring for what that means and what is therefore
not published.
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
from azure_sim.projections import arm, logicapps
from azure_sim.projections.scope import resource_group_in_scope, subscription_label

router = APIRouter()

#: The api-version of the "Workflows - List By Resource Group" operation, as the
#: published page states it.
_WORKFLOW_VERSIONS: frozenset[str] = frozenset({"2019-05-01"})


def _in_subscription(estate: Any, scope: str, rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Narrow ``rows`` to the subscription the request scope names.

    The published operation is resource-group-scoped and the subscription-scoped one
    ("Workflows - List By Subscription") is the same list narrowed; a scope that names
    neither leaves the answer whole.
    """
    subscription = arm.subscription_in_scope(scope)
    if subscription is None:
        return rows
    label = subscription_label(estate, subscription)
    if label is None:
        return []
    return [row for row in rows if resource_group_in_scope(str(row["id"])) == label]


@router.get("/{scope:path}/providers/Microsoft.Logic/workflows")
async def list_workflows(request: Request, scope: str = "") -> dict[str, Any]:
    """Return the Logic App workflows the estate's subscriptions export to."""
    require_api_version(request, _WORKFLOW_VERSIONS)
    estate = get_estate(request)
    rows = _in_subscription(estate, scope, logicapps.project_workflows(estate))
    return value_page(request, rows)


@router.get("/{scope:path}/providers/Microsoft.Logic/workflows/{workflow_name}")
async def get_workflow(
    request: Request,
    workflow_name: str,
    scope: str = "",
) -> dict[str, Any]:
    """Return one Logic App workflow, or the ARM 404 for one the estate does not have."""
    require_api_version(request, _WORKFLOW_VERSIONS)
    estate = get_estate(request)
    workflow = logicapps.find_workflow(estate, workflow_name)
    if workflow is None:
        raise AzureApiError(
            404,
            code=CODE_NOT_FOUND,
            message=f"The workflow '{workflow_name}' could not be found.",
        )
    return workflow
