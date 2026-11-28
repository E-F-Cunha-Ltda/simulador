"""Log Analytics router: workspaces, their exported tables, and the Logs query.

Official documentation consulted on **2026-11-27**:

* "Workspaces - List" (api-version ``2022-10-01``) —
  <https://learn.microsoft.com/en-us/rest/api/loganalytics/workspaces/list?view=rest-loganalytics-2022-10-01>
* "Tables - List By Workspace" (api-version ``2022-10-01``) —
  <https://learn.microsoft.com/en-us/rest/api/loganalytics/tables/list-by-workspace?view=rest-loganalytics-2022-10-01>
* "Azure Monitor Logs query API overview" —
  <https://learn.microsoft.com/en-us/azure/azure-monitor/logs/api/overview>

These are two of the three destinations the Defender for Cloud continuous export writes
into (``specs/azure/defender-for-cloud-continuous-export.schema.json`` declares the
native destination as ``log-analytics+event-hub+logic-apps``): the workspace receives the
exported records as the ``SecurityAlert`` and ``SecurityRecommendation`` tables, and the
records are the estate's own Defender assessments and alerts.

THE QUERY ENDPOINT HAS NO ``api-version``
------------------------------------------
The Logs query endpoint is ``POST https://api.loganalytics.azure.com/v1/workspaces/
{workspaceId}/query`` and, as the published overview says in as many words, *"This
endpoint doesn't use an `api-version` query parameter. The `v1` version is part of the URL
path."* So this router does NOT gate it on an api-version: gating it would reject the
documented call.

The query itself is not a KQL engine — see ``projections/loganalytics.py``'s module
docstring for exactly what it does and does not do.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Request

from azure_sim.api.common import (
    CODE_INVALID_REQUEST,
    CODE_NOT_FOUND,
    AzureApiError,
    get_estate,
    require_api_version,
)
from azure_sim.projections import arm, loganalytics
from azure_sim.projections.scope import resource_group_in_scope, subscription_label

router = APIRouter()

#: The api-version of the "Workspaces - List" and "Tables - List By Workspace"
#: operations, as the two published pages state it.
_WORKSPACE_VERSIONS: frozenset[str] = frozenset({"2022-10-01"})


def _in_subscription(estate: Any, scope: str, rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Narrow ``rows`` to the subscription the request scope names.

    The published "Workspaces - List" operation is subscription-scoped ("Gets the
    workspaces in a subscription"), so a scope that names a subscription narrows the
    answer to it. A scope that names none leaves the answer whole.
    """
    subscription = arm.subscription_in_scope(scope)
    if subscription is None:
        return rows
    label = subscription_label(estate, subscription)
    if label is None:
        return []
    return [row for row in rows if resource_group_in_scope(str(row["id"])) == label]


@router.get("/{scope:path}/providers/Microsoft.OperationalInsights/workspaces")
async def list_workspaces(request: Request, scope: str = "") -> dict[str, Any]:
    """Return the Log Analytics workspaces the estate carries.

    The published response is ``{"value": [...]}`` — the ``WorkspaceListResult`` definition
    carries a ``value`` and NO ``nextLink`` — so no paging link is emitted here.
    """
    require_api_version(request, _WORKSPACE_VERSIONS)
    estate = get_estate(request)
    rows = _in_subscription(estate, scope, loganalytics.project_workspaces(estate))
    return {"value": rows}


@router.get(
    "/{scope:path}/providers/Microsoft.OperationalInsights/workspaces/{workspace_name}/tables"
)
async def list_tables(
    request: Request,
    workspace_name: str,
    scope: str = "",
) -> dict[str, Any]:
    """Return the tables of one Log Analytics workspace: the two the export writes into.

    The published response is ``{"value": [...]}`` — the ``TablesListResult`` definition
    carries a ``value`` and NO ``nextLink``.
    """
    require_api_version(request, _WORKSPACE_VERSIONS)
    estate = get_estate(request)
    workspace = loganalytics.find_workspace(estate, workspace_name)
    if workspace is None:
        raise AzureApiError(
            404,
            code=CODE_NOT_FOUND,
            message=f"The workspace '{workspace_name}' could not be found.",
        )
    rows = _in_subscription(estate, scope, loganalytics.project_tables(estate, workspace))
    return {"value": rows}


@router.post("/v1/workspaces/{workspace_id}/query")
async def query(request: Request, workspace_id: str, body: dict[str, Any] | None = None) -> dict[str, Any]:
    """Run one query against the exported tables of a workspace.

    The path carries the workspace's GUID ("workspaceId — the Log Analytics workspace's
    GUID"), which is the workspace's ``customerId`` — the same GUID the "Workspaces - List"
    operation publishes, so a caller that read the workspace can address the query with
    what it read.

    The body carries ``query`` (required) and, optionally, ``timespan`` and ``workspaces``.
    The cross-workspace ``workspaces`` parameter is accepted and ignored: this emulator
    answers one workspace per request, and a query against another workspace is that
    workspace's own request.
    """
    estate = get_estate(request)
    workspace = loganalytics.find_workspace_by_customer_id(estate, workspace_id)
    if workspace is None:
        raise AzureApiError(
            404,
            code=CODE_NOT_FOUND,
            message=f"The workspace '{workspace_id}' could not be found.",
        )
    payload = body if isinstance(body, dict) else {}
    text = payload.get("query")
    if not isinstance(text, str) or not text.strip():
        raise AzureApiError(
            400,
            code=CODE_INVALID_REQUEST,
            message="The query parameter is required.",
        )
    timespan = payload.get("timespan")
    if not isinstance(timespan, str):
        timespan = request.query_params.get("timespan")
    return loganalytics.run_query(estate, workspace, text, timespan)
