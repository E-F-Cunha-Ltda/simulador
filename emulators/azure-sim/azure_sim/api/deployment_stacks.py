"""Deployment Stacks what-if results (``management.azure.com``).

Official path: ``GET /subscriptions/{subscriptionId}/resourceGroups/{resourceGroupName}/
providers/Microsoft.Resources/deploymentStacksWhatIfResults/{deploymentStacksWhatIfResultName}
?api-version=2025-07-01``.

The result is projected by
:func:`tools.synthetic_clouds.model.drift.project_drift_views` from the frozen estate: the
C11 inputs (declared tags in the IaC snapshot vs. the inventory, plus ``managed_by_iac``)
are the only source. ``modify`` carries a ``delta[]`` per tag; ``detach`` is the provider
vocabulary for an Azure resource that exists but is no longer managed by the stack.

The CloudPilot reader (and the Azure console) also needs the resource-group list, the
subscription-wide list used for stack discovery, and the what-if lifecycle:
``GET result`` -> ``exportTemplate`` of its deployment stack -> ``PUT result`` to
recompute -> ``GET result`` until ``provisioningState == succeeded`` -> ``POST whatIf``
for the detailed view. The estate is frozen, so the recomputation is deterministic and
the state is always ``succeeded``; a PUT only validates the target exists and returns
the same projected changes. The template exported for the stack contains the declared
resources the what-if ``after`` state names (no apiVersion is invented: the canonical
model does not carry one).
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
from tools.synthetic_clouds.model.drift import (
    AzureWhatIfResult,
    azure_what_if_document,
    project_drift_views,
)

router = APIRouter()

#: The version the REST reference for deploymentStacksWhatIfResults publishes.
_WHAT_IF_VERSIONS: frozenset[str] = frozenset({"2025-07-01"})

#: Name of the Deployment Stack the projected what-if belongs to. The estate has no
#: Deployment Stack entity; the result's own parent is the stack this name addresses.
_STACK_NAME = "synthetic-drift-stack"
_STACK_SCHEMA = "https://schema.management.azure.com/schemas/2019-04-01/deploymentTemplate.json#"


def _items(request: Request) -> tuple[AzureWhatIfResult, ...]:
    return project_drift_views(get_estate(request)).azure_what_if_results


def _deployment_stack_id(result_id: str) -> str:
    prefix = result_id.split("/providers/Microsoft.Resources/deploymentStacksWhatIfResults/", 1)[
        0
    ]
    return f"{prefix}/providers/Microsoft.Resources/deploymentStacks/{_STACK_NAME}"


def _api_document(result: AzureWhatIfResult) -> dict[str, Any]:
    """The projected result plus the lifecycle fields the persisted ARM document carries."""
    document = azure_what_if_document(result)
    properties = dict(document.get("properties") or {})
    properties.update(
        {
            "provisioningState": "succeeded",
            "deploymentStackResourceId": _deployment_stack_id(result.id),
            "retentionInterval": "P1D",
        }
    )
    document["properties"] = properties
    return document


def _documents(request: Request) -> list[dict[str, Any]]:
    return [_api_document(item) for item in _items(request)]


def _not_found(message: str) -> AzureApiError:
    return AzureApiError(404, code=CODE_NOT_FOUND, message=message)


def _result_id(subscription_id: str, resource_group: str, name: str) -> str:
    return (
        f"/subscriptions/{subscription_id}/resourceGroups/{resource_group}"
        f"/providers/Microsoft.Resources/deploymentStacksWhatIfResults/{name}"
    )


def _declared_template(result: AzureWhatIfResult) -> dict[str, Any]:
    """The stack's declared configuration as an ARM template.

    Only resources with an ``after`` state (declared by the stack) belong to its
    template; ``detach`` rows exist in Azure but not in the stack. The estate has no
    ARM apiVersion, so it is absent rather than invented.
    """
    resources: list[dict[str, Any]] = []
    for change in result.resource_changes:
        after = change.after
        if not isinstance(after, dict):
            continue
        resources.append(
            {
                "type": change.type,
                "name": change.id.rsplit("/", 1)[-1],
                "location": after.get("location") or result.location,
                "tags": dict(after.get("tags") or {}),
            }
        )
    return {
        "$schema": _STACK_SCHEMA,
        "contentVersion": "1.0.0.0",
        "resources": resources,
    }


@router.get(
    "/subscriptions/{subscription_id}/resourceGroups/{resource_group}"
    "/providers/Microsoft.Resources/deploymentStacksWhatIfResults"
)
async def list_what_if_results(
    subscription_id: str, resource_group: str, request: Request
) -> dict[str, Any]:
    """List the what-if results of one resource group."""
    require_api_version(request, _WHAT_IF_VERSIONS)
    prefix = (
        f"/subscriptions/{subscription_id}/resourceGroups/{resource_group}"
        "/providers/Microsoft.Resources/deploymentStacksWhatIfResults/"
    )
    rows = [row for row in _documents(request) if str(row["id"]).startswith(prefix)]
    return value_page(request, rows)


@router.get(
    "/subscriptions/{subscription_id}/providers"
    "/Microsoft.Resources/deploymentStacksWhatIfResults"
)
async def list_subscription_what_if_results(
    subscription_id: str, request: Request
) -> dict[str, Any]:
    """List the what-if results of one subscription (stack discovery)."""
    require_api_version(request, _WHAT_IF_VERSIONS)
    prefix = f"/subscriptions/{subscription_id}/"
    rows = [row for row in _documents(request) if str(row["id"]).startswith(prefix)]
    return value_page(request, rows)


@router.get(
    "/subscriptions/{subscription_id}/resourceGroups/{resource_group}"
    "/providers/Microsoft.Resources/deploymentStacksWhatIfResults/{name}"
)
async def get_what_if_result(
    subscription_id: str, resource_group: str, name: str, request: Request
) -> dict[str, Any]:
    """Get one what-if result by the name in its ARM id."""
    require_api_version(request, _WHAT_IF_VERSIONS)
    expected = _result_id(subscription_id, resource_group, name)
    for row in _documents(request):
        if row["id"] == expected:
            return row
    raise _not_found(f"deploymentStacksWhatIfResults not found: {expected}")


@router.put(
    "/subscriptions/{subscription_id}/resourceGroups/{resource_group}"
    "/providers/Microsoft.Resources/deploymentStacksWhatIfResults/{name}"
)
async def put_what_if_result(
    subscription_id: str, resource_group: str, name: str, request: Request
) -> dict[str, Any]:
    """Recompute the what-if: the frozen estate makes the fresh recompute deterministic."""
    require_api_version(request, _WHAT_IF_VERSIONS)
    expected = _result_id(subscription_id, resource_group, name)
    for row in _documents(request):
        if row["id"] == expected:
            return row
    raise _not_found(f"deploymentStacksWhatIfResults not found: {expected}")


@router.post(
    "/subscriptions/{subscription_id}/resourceGroups/{resource_group}"
    "/providers/Microsoft.Resources/deploymentStacksWhatIfResults/{name}/whatIf"
)
async def what_if_result_detail(
    subscription_id: str, resource_group: str, name: str, request: Request
) -> dict[str, Any]:
    """Detailed view of the what-if: the projected document already carries the delta."""
    require_api_version(request, _WHAT_IF_VERSIONS)
    expected = _result_id(subscription_id, resource_group, name)
    for row in _documents(request):
        if row["id"] == expected:
            return row
    raise _not_found(f"deploymentStacksWhatIfResults not found: {expected}")


@router.post(
    "/subscriptions/{subscription_id}/resourceGroups/{resource_group}"
    "/providers/Microsoft.Resources/deploymentStacks/{name}/exportTemplate"
)
async def export_deployment_stack_template(
    subscription_id: str, resource_group: str, name: str, request: Request
) -> dict[str, Any]:
    """Export the template of the synthetic Deployment Stack (the what-if target)."""
    require_api_version(request, _WHAT_IF_VERSIONS)
    if name != _STACK_NAME:
        raise _not_found(f"deploymentStacks not found: {name}")
    prefix = (
        f"/subscriptions/{subscription_id}/resourceGroups/{resource_group}"
        "/providers/Microsoft.Resources/deploymentStacksWhatIfResults/"
    )
    for result in _items(request):
        if str(result.id).startswith(prefix):
            return {"template": _declared_template(result)}
    raise _not_found(f"deploymentStacks not found: {name}")
