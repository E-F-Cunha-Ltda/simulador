"""K8S-FINAL - ARM resource ids for the Azure billing exports.

The FOCUS and Actual/Amortized exports must carry the resource id Azure publishes
(the ARM id), not the estate's internal ``ResourceIdentity.uuid``.  The mapping
mirrors ``emulators/azure-sim/azure_sim/projections/arm.py`` (``ARM_TYPES``,
``_CHILD_SEGMENTS`` and ``resource_id_for``): the same estate resource resolves to
the same ARM id in the export and in the Cost Management / ARM projections.

``tools`` cannot import ``azure_sim`` (``azure_sim`` imports ``tools``), so the
table lives here and the renderers use it.
"""
from __future__ import annotations

from tools.synthetic_clouds.model.identity import azure_subscription_guid
from tools.synthetic_clouds.model.resource import Resource

#: estate resource_type -> the ARM type its resource plane serves (arm.py::ARM_TYPES).
ARM_TYPES: dict[str, str] = {
    "virtual_machine": "Microsoft.Compute/virtualMachines",
    "managed_disk": "Microsoft.Compute/disks",
    "aks_cluster": "Microsoft.ContainerService/managedClusters",
    "sql_database": "Microsoft.Sql/servers/databases",
    "storage_account": "Microsoft.Storage/storageAccounts",
    "network_security_group": "Microsoft.Network/networkSecurityGroups",
    "app_service": "Microsoft.Web/sites",
}

#: child resources: the segments appended after the provider namespace (arm.py::_CHILD_SEGMENTS).
_CHILD_SEGMENTS: dict[str, str] = {
    "sql_database": "servers/{name}/databases/{name}",
}


def arm_resource_id(resource: Resource, *, seed: int) -> str | None:
    """The ARM id of ``resource`` - or ``None`` for a type with no ARM path.

    Same shape as ``azure_sim.projections.arm.resource_id_for``: the subscription
    GUID comes from ``azure_subscription_guid(seed, parent_scope_id)`` and the
    resource group is the resource's ``parent_scope_id``.
    """
    arm_type = ARM_TYPES.get(resource.resource_type)
    if arm_type is None:
        return None
    subscription = azure_subscription_guid(seed, resource.parent_scope_id)
    base = f"/subscriptions/{subscription}/resourceGroups/{resource.parent_scope_id}/providers"
    child = _CHILD_SEGMENTS.get(resource.resource_type)
    if child is not None:
        return f"{base}/{arm_type.split('/')[0]}/{child.format(name=resource.resource_name)}"
    return f"{base}/{arm_type}/{resource.resource_name}"
