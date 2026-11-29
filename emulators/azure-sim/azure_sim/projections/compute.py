"""Azure Compute resource plane: ``virtualMachines`` and ``disks`` (Phase 6).

``virtual_machines.list_all`` is consumed today: ``resources.py (modulo do consumidor):49`` reads ``vm.id``, ``vm.name`` and ``vm.location`` and, for the VM size,
``vm.hardware_profile.vm_size``. ``vmSize`` is therefore nested under
``properties.hardwareProfile`` — that is where ``VirtualMachine._attribute_map`` looks for
it, and a row that put it anywhere else would read as a VM with no size, not as an error.
The estate carries no NIC, no OS image, no admin login and no data disk
(``model/resource.py`` holds identity, scope, region, tags and a SKU), so none of those
are emitted: an empty ``networkProfile`` would assert a VM attached to nothing, which is a
claim about the VM rather than about the estate.

``properties.diskState`` and ``managedBy`` come from the estate's ``DiskProfile``
(``model/attachment.py``): the estate places a managed disk in the region of the VMs of its
subscription, so a disk is ``Attached`` to one of them (``managedBy`` = the VM's ARM id) or,
for a profile with no VM, ``Unattached``.

``disks`` has no consumer yet; it is served because ``managed_disk`` resources exist in the
estate (28 VMs to 27 disks in the small profile) and a subscription-scoped
``Microsoft.Compute/disks`` that 404'd would read as "this subscription has no disks".

Both rows are the resource's identity plus a **closed** map from the estate's ``sku_id``
to the ARM vocabulary it names (``azure-vm-d2s-v5`` -> ``Standard_D2s_v5``,
``azure-disk-p10`` -> ``P10``). Closed on purpose: an unmapped SKU is a generator change
upstream and must raise here rather than let a plausible-looking size reach a caller —
the rule ``aws_sim/projections/ec2.py:82`` applies to instance types. The disk capacity is
part of that same map because in Azure the SKU name IS the size band (P10 = 128 GiB in the
published Premium SSD catalogue), so it is read off the estate's own SKU rather than
invented.
"""

from __future__ import annotations

from tools.synthetic_clouds.model.estate import CanonicalEstate
from tools.synthetic_clouds.model.resource import Resource

from azure_sim.projections import arm, scope

#: The estate's ``resource_type`` values (``generate/constants.py:49``). The ARM types they
#: are served as live in ``projections/arm.py``, which is also where the id built from them
#: comes from — one table, so the row and the id cannot name two different types.
VIRTUAL_MACHINE = "virtual_machine"
MANAGED_DISK = "managed_disk"

#: ``sku_id`` -> ARM VM size. One entry per SKU the Azure catalogue carries today.
VM_SIZES: dict[str, str] = {
    "azure-vm-d2s-v5": "Standard_D2s_v5",
}

#: ``sku_id`` -> (ARM sku name, sku tier, capacity in GiB), the capacity being the one the
#: SKU name itself fixes in Azure's Premium SSD catalogue.
DISK_SKUS: dict[str, tuple[str, str, int]] = {
    "azure-disk-p10": ("Premium_LRS", "Premium", 128),
}


def _instance_view(state: str) -> dict[str, object]:
    """``VirtualMachineInstanceView`` with the two statuses the VM states page documents.

    Official pages consulted 2026-11-28:
    https://learn.microsoft.com/en-us/azure/virtual-machines/states-billing (the
    ``ProvisioningState/<state>`` and ``PowerState/<state>`` status codes, ``level: Info``) and
    https://learn.microsoft.com/en-us/rest/api/compute/virtual-machines/list-all
    (``InstanceViewStatus``: ``code``, ``displayStatus``, ``level``, ``message``, ``time``).
    ``displayStatus`` stays out: the page shows the label for ``running`` only, and a label per
    state the estate can be in would be wording nobody published.
    """
    return {
        "statuses": [
            {"code": "ProvisioningState/succeeded", "level": "Info"},
            {"code": f"PowerState/{state}", "level": "Info"},
        ]
    }


def project_virtual_machines(estate: CanonicalEstate, *, status_only: bool = False) -> list[dict[str, object]]:
    """Return ``virtualMachines.list_all`` rows: this provider's VMs, ordered by name.

    ``properties.instanceView`` is emitted only for ``statusOnly=true``: the states page says
    that parameter is how ``List All`` returns the power state, and without it the model view
    carries no instance view. The power state is the instance profile's own
    (``model/compute.py``: canonical ``running``/``stopped``), so the row cannot disagree with
    the VM the other surfaces describe.
    """
    states = {profile.resource_uuid: profile.state for profile in estate.instance_profiles}
    rows: list[dict[str, object]] = []
    for resource in scope.of_type(estate, VIRTUAL_MACHINE):
        properties: dict[str, object] = {
            "hardwareProfile": {"vmSize": VM_SIZES[resource.sku_id]},
            "provisioningState": arm.PROVISIONING_SUCCEEDED,
        }
        state = states.get(resource.identity.uuid)
        if status_only and state is not None:
            properties["instanceView"] = _instance_view(state)
        rows.append(arm.arm_row(estate, resource, arm_type=arm.VIRTUAL_MACHINE_TYPE, properties=properties))
    return rows


#: ``DiskState`` values of the disks REST reference (``Attached`` / ``Unattached``).
DISK_ATTACHED = "Attached"
DISK_UNATTACHED = "Unattached"


def _disk_row(
    estate: CanonicalEstate, resource: Resource, vm_ids: dict[str, str], attached_to: dict[str, str | None]
) -> dict[str, object]:
    """One ``disks`` row for an estate managed disk.

    ``properties.diskState`` and the top-level ``managedBy`` (the ARM id of the owning VM) come
    from the estate's ``DiskProfile``: ``Attached`` + ``managedBy`` for a disk bound to a VM of
    its own subscription and region, ``Unattached`` (no ``managedBy``) for a profile with no VM.
    A disk with no profile states neither.
    """
    sku_name, tier, size_gb = DISK_SKUS[resource.sku_id]
    properties: dict[str, object] = {
        "diskSizeGB": size_gb,
        "provisioningState": arm.PROVISIONING_SUCCEEDED,
    }
    top_level: dict[str, object] = {"sku": {"name": sku_name, "tier": tier}}
    uuid = resource.identity.uuid
    if uuid in attached_to:
        vm_uuid = attached_to[uuid]
        if vm_uuid is None:
            properties["diskState"] = DISK_UNATTACHED
        else:
            properties["diskState"] = DISK_ATTACHED
            top_level["managedBy"] = vm_ids[vm_uuid]
    return arm.arm_row(estate, resource, arm_type=arm.DISK_TYPE, properties=properties, top_level=top_level)


def project_disks(estate: CanonicalEstate) -> list[dict[str, object]]:
    """Return ``disks`` rows: this provider's managed disks, ordered by name."""
    attached_to = {
        profile.resource_uuid: profile.instance_uuid
        for profile in estate.disk_profiles
        if profile.provider == "azure"
    }
    vm_ids = {
        vm.identity.uuid: arm.resource_id(estate, vm, arm_type=arm.VIRTUAL_MACHINE_TYPE)
        for vm in scope.of_type(estate, VIRTUAL_MACHINE)
    }
    return [_disk_row(estate, resource, vm_ids, attached_to) for resource in scope.of_type(estate, MANAGED_DISK)]

