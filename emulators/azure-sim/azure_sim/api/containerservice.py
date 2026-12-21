"""Container Service resource plane: ``managedClusters`` and the resources list (Phase 6).

The read ``service_discovery.py (modulo do consumidor):393`` makes through
``ContainerServiceClient.managed_clusters.list()``.

**The api-version strings are read off the installed client, not guessed**: the backend
declares ``azure-mgmt-containerservice`` as a runtime dependency, and the client it
installs sends ``api-version=2026-09-01`` (measured on the product's own runtime image,
on the request the SDK builds). The stable versions the service shipped before stay in the
gate as tolerance, so an older client is not answered with a 400 that reads as "this
simulator does not serve the managed clusters". A wrong string here is not silent: the gate
answers the Azure 400 envelope and the caller's own per-provider ``except`` logs the
failure, so the tolerance set exists precisely so that an unverified guess cannot disable
AKS discovery on its own.

**The list the FinOps Kubernetes discovery reads is the ARM RESOURCES list, not the typed
one.** The discovery does not call ``managed_clusters.list()``: it calls the ARM resources
list and filters it by resource type --
``ResourceManagementClient.resources.list(filter="resourceType eq
'Microsoft.ContainerService/managedClusters'")`` builds

    GET /subscriptions/{subscriptionId}/resources
        ?$filter=resourceType eq 'Microsoft.ContainerService/managedClusters'
        &api-version=2025-04-01

and that is the request the discovery makes. The emulator had no route at that path, so
the request answered ``404`` and the discovery failed on it before a single row was read
(the deployed stack's simulator logged that path as ``404 Not Found`` and the backend
logged ``cluster_discovery_azure_error`` with ``(NotFound) Not Found``). This router now
serves it, with the estate's Azure Kubernetes Service clusters of the subscription the
caller asks under -- the rows the typed route already publishes, unchanged.

The surface is the official one: "Resources - List", Microsoft Learn, consulted
2026-10-27, https://learn.microsoft.com/en-us/rest/api/resources/resources/list --
``GET https://management.azure.com/subscriptions/{subscriptionId}/resources`` with the
optional ``$filter``/``$expand``/``$top`` query parameters, answered a
``ResourceListResult`` (``nextLink`` + ``value``). The ``$filter`` this surface reads is
the one the reference publishes for a resource type
(``$filter=resourceType eq 'Microsoft.Network/virtualNetworks'``).

**The filter is read, not ignored.** ARM's resources list accepts a family of filters; this
surface reads the one the discovery sends and refuses what it cannot apply. An ignored
filter is a wrong answer, and a wrong answer about a subscription's resources is a silence
that reads as "this account owns nothing" -- the failure this phase exists to remove.
"""

from __future__ import annotations

import base64
import re
from typing import Any, cast

from fastapi import APIRouter, Request

from azure_sim import k8s_bundle
from azure_sim.api.common import (
    CODE_INVALID_REQUEST,
    AzureApiError,
    get_estate,
    require_api_version,
    value_page,
)
from azure_sim.projections import arm
from azure_sim.projections.containerservice import project_managed_clusters
from azure_sim.projections.scope import resource_group_in_scope
from azure_sim.projections.scope import resources as scope_resources

router = APIRouter()

#: The api-version the installed client sends: ``azure-mgmt-containerservice`` 41.9.0's
#: ``_configuration.py:51`` (``api_version: str = kwargs.pop("api_version", "2026-09-01")``).
#: Measured on the product's own runtime image: the request the SDK builds carries
#: ``api-version=2026-09-01``. A gate that refuses it answers the Azure 400 envelope and
#: the product logs ``azure_aks_discovery_failed`` -- the AKS clusters of the account are
#: never discovered.
_CLIENT_API_VERSIONS: frozenset[str] = frozenset({"2026-09-01"})

#: The stable versions of the managedClusters list the service shipped before, kept as
#: tolerance so an older client is not answered with a 400 that reads as "this simulator
#: does not serve the managed clusters".
_MANAGED_CLUSTER_VERSIONS: frozenset[str] = (
    frozenset({"2024-09-01", "2025-01-01"}) | _CLIENT_API_VERSIONS
)

#: The api-version CloudPilot pins for the managed cluster read through ``resources.get_by_id``
#: (``k8s_finops/providers/azure.py:76``); the provider api-version of the resource type.
_GET_BY_ID_VERSIONS: frozenset[str] = frozenset({"2025-09-01"})
#: The api-version of the ARM resources list (``Microsoft.Resources``). ``2025-04-01`` is
#: read off the installed client: it is the version the ``azure-mgmt-resource`` package
#: sends for ``resources.list``. ``2021-04-01`` is the version the operation is documented
#: with -- "Resources - List", Microsoft Learn, consulted 2026-10-27 --
#: https://learn.microsoft.com/en-us/rest/api/resources/resources/list -- which publishes
#: ``GET https://management.azure.com/subscriptions/{subscriptionId}/resources
#: ?$filter={$filter}&$expand={$expand}&$top={$top}&api-version=2021-04-01`` and answers a
#: ``ResourceListResult`` (``nextLink`` + ``value``), the envelope this route serves. It is
#: kept as tolerance because an older client must not be answered with a 400 that reads as
#: "this simulator does not serve the list".
_RESOURCES_VERSIONS: frozenset[str] = frozenset({"2025-04-01", "2021-04-01"})

#: The filter this surface reads: the resource type the caller asks for. ARM compares the
#: type case-insensitively, so the comparison is too.
_RESOURCE_TYPE_FILTER = re.compile(
    r"^\s*resourceType\s+eq\s+'(?P<resource_type>[^']+)'\s*$",
    re.IGNORECASE,
)


def _requested_resource_type(request: Request) -> str | None:
    """The resource type the ``$filter`` names, or ``None`` when it names none.

    A filter this surface cannot read is refused (a 400 ARM envelope) rather than
    ignored: the caller asked a question the emulator cannot answer, and answering with
    rows the filter would have narrowed is an answer about a set the caller never asked
    for.
    """
    raw = request.query_params.get("$filter")
    if raw is None or not raw.strip():
        return None
    match = _RESOURCE_TYPE_FILTER.match(raw)
    if match is None:
        raise AzureApiError(
            400,
            code=CODE_INVALID_REQUEST,
            message=(f"This simulator reads a resourceType filter only; got {raw!r}."),
        )
    return match.group("resource_type")


@router.get("/{scope:path}/providers/Microsoft.ContainerService/managedClusters")
async def managed_clusters(request: Request, scope: str = "") -> dict[str, Any]:
    """Return ``managed_clusters.list`` rows for the scope (``{value:[...]}``).

    The scope narrows the answer: the subscription it names decides which clusters are
    served, and so does the resource group it names. Every subscription of the estate
    reuses every cluster name, so an unnarrowed answer would hand the caller another
    subscription's rows under its own id.
    """
    require_api_version(request, _MANAGED_CLUSTER_VERSIONS)
    return value_page(
        request,
        project_managed_clusters(
            get_estate(request),
            arm.subscription_in_scope(scope),
            resource_group_in_scope(scope),
        ),
    )


@router.get("/{scope:path}/providers/Microsoft.ContainerService/managedClusters/{cluster_name}")
async def managed_cluster_by_id(request: Request, scope: str, cluster_name: str) -> dict[str, object]:
    """``Resources - Get By Id`` for one managed cluster: the row the list publishes for it.

    The consumer (``k8s_finops/addons/aks_nap.py:148``) calls
    ``resources.get_by_id(<cluster ARM id>, api_version="2025-09-01")``, which is
    ``GET {resourceId}?api-version=...`` (page consulted 2026-11-29:
    https://learn.microsoft.com/en-us/rest/api/resources/resources/get-by-id). The answer is the
    cluster's own row, identical to the one the list serves (``properties.fqdn``,
    ``provisioningState``). ``properties.nodeProvisioningProfile`` (the NAP mode the consumer
    reads) is NOT published: the estate models no node provisioning state, so it stays
    unverified rather than defaulting to ``Manual``. An id that names no cluster is the ARM
    ``ResourceNotFound`` 404.
    """
    require_api_version(request, _MANAGED_CLUSTER_VERSIONS | _GET_BY_ID_VERSIONS)
    rows = project_managed_clusters(
        get_estate(request),
        arm.subscription_in_scope(scope),
        resource_group_in_scope(scope),
    )
    for row in rows:
        if row["name"] == cluster_name:
            return row
    raise AzureApiError(
        404,
        code="ResourceNotFound",
        message=f"The Resource 'Microsoft.ContainerService/managedClusters/{cluster_name}' under "
        f"resource group was not found.",
    )


#: ``_AKS_USER_CREDENTIAL_API_VERSION`` of CloudPilot (``k8s_finops/providers/azure.py:79``).
_CREDENTIAL_VERSIONS: frozenset[str] = frozenset({"2025-04-01"})


@router.post("/{scope:path}/providers/Microsoft.ContainerService/managedClusters/{cluster_name}/listClusterUserCredential")
async def list_cluster_user_credential(request: Request, scope: str, cluster_name: str) -> dict[str, object]:
    """``Managed Clusters - List Cluster User Credentials``: ``{kubeconfigs:[{name, value}]}``.

    ``value`` is the base64 of a kubeconfig whose ``server`` is the cluster's AKS FQDN (the host the TLS front
    answers on, port 443), ``certificate-authority-data`` the CA of that front and the user ``token`` the
    static bearer token the front swaps in. Shape read off the captured response of 2026-12-03 (the
    ``kubeconfigs[].name`` is ``clusterUser``). Served for the cluster seeded into kwok only: another cluster
    has no apiserver behind the front, so it answers the ARM ``ResourceNotFound`` rather than a kubeconfig
    that points nowhere.
    """
    require_api_version(request, _CREDENTIAL_VERSIONS)
    rows = project_managed_clusters(
        get_estate(request), arm.subscription_in_scope(scope), resource_group_in_scope(scope)
    )
    for row in rows:
        if row["name"] != cluster_name:
            continue
        seeded = k8s_bundle.active()
        if seeded is None or seeded.name != cluster_name or not seeded.front_ca_pem or not seeded.token:
            break
        fqdn = str(cast(dict[str, object], row["properties"])["fqdn"])
        kubeconfig = seeded.kubeconfig(f"https://{fqdn}:443")
        return {"kubeconfigs": [{"name": "clusterUser", "value": base64.b64encode(kubeconfig.encode()).decode()}]}
    raise AzureApiError(
        404,
        code="ResourceNotFound",
        message=f"The Resource 'Microsoft.ContainerService/managedClusters/{cluster_name}' under "
        f"resource group was not found or has no kubeconfig served.",
    )


RESOURCE_GROUP_TYPE = "Microsoft.Resources/resourceGroups"


@router.get("/subscriptions/{subscription_id}/resourcegroups")
@router.get("/subscriptions/{subscription_id}/resourceGroups")
async def subscription_resource_groups(request: Request, subscription_id: str) -> dict[str, Any]:
    """Resource Groups - List (``GET /subscriptions/{subscriptionId}/resourcegroups``).

    Page consulted 2026-12-04: https://learn.microsoft.com/en-us/rest/api/resources/resource-groups/list
    (``ResourceGroupListResult`` ``{value:[ResourceGroup]}``; ``ResourceGroup`` id/name/type/location/properties
    with ``properties.provisioningState``). The SDK spells the segment lower-case (``resourcegroups``).

    CloudPilot's AKS provider ``test_connection`` (``providers/azure.py``) reads the first group of this list to
    prove the credential and the subscription; without the route it failed with ``(NotFound) Not Found``
    (measured by the FEAT-006 contract, 2026-12-04).

    The groups are the estate's own: a resource's group is its ``parent_scope_id`` (``arm.provider_path``), and
    a group belongs to the subscription the same scope mints. ``location`` is the region of the group's first
    resource by name: the estate models no location of its own for a resource group, and ARM requires the
    member; the value is a projection of where the group's resources are, not a new fact. ``managedBy`` and
    ``tags`` are not published (not modelled).
    """
    require_api_version(request, _RESOURCES_VERSIONS)
    estate = get_estate(request)
    groups: dict[str, tuple[str, str]] = {}  # group -> (subscription guid, location)
    for resource in sorted(scope_resources(estate), key=lambda r: r.resource_name):
        group = resource.parent_scope_id
        if not group or group in groups:
            continue
        guid = arm.subscription_id(estate, group)
        if subscription_id.casefold() not in (guid.casefold(), group.casefold()):
            continue
        groups[group] = (guid, resource.region_id)
    rows = [
        {
            "id": f"/subscriptions/{guid}/resourceGroups/{group}",
            "name": group,
            "type": RESOURCE_GROUP_TYPE,
            "location": location,
            "properties": {"provisioningState": arm.PROVISIONING_SUCCEEDED},
        }
        for group, (guid, location) in sorted(groups.items())
    ]
    return value_page(request, rows)


@router.get("/subscriptions/{subscription_id}/resources")
async def subscription_resources(request: Request, subscription_id: str) -> dict[str, Any]:
    """Return the ARM resources list the Kubernetes discovery reads (``{value:[...]}``).

    The subscription is named in either spelling -- the GUID the served ids carry or the
    estate's own scope label -- and a subscription the estate does not carry answers no
    row, which is what the list surfaces do for a scope they do not have.
    """
    require_api_version(request, _RESOURCES_VERSIONS)
    resource_type = _requested_resource_type(request)
    if resource_type is not None and resource_type.casefold() != arm.MANAGED_CLUSTER_TYPE.casefold():
        raise AzureApiError(
            400,
            code=CODE_INVALID_REQUEST,
            message=(
                f"This surface serves {arm.MANAGED_CLUSTER_TYPE} only; the emulator "
                "publishes the other providers' resources through their own typed list "
                f"routes. Got {resource_type!r}."
            ),
        )
    return value_page(
        request,
        project_managed_clusters(get_estate(request), subscription_id),
    )
