"""Azure Network resource plane: ``networkSecurityGroups`` — of which this estate has none.

``network_security_groups.list_all`` is consumed by a security scan:
``security.py (modulo do consumidor):107`` walks each group's
``security_rules`` looking for inbound ``Allow`` rules from ``*`` or ``0.0.0.0/0`` on a
critical port, and reports a CRITICAL finding per match. The answer here is therefore an
**empty list**, and that is the point of this module rather than an omission.

The canonical estate carries no network-security-group resource at all: the nine Azure
``resource_type`` values are defined at ``generate/constants.py:49`` and include no NSG
(``public_ip`` is the only networking entry, and a public IP is not a rule set). Both
directions of invention are wrong, and each is worth naming:

* a group with a permissive rule would hand FinOps a CRITICAL finding about a posture
  nothing in the estate records — a security report about fabricated configuration;
* a group with an empty rule list would report the subscription as scanned-and-clean,
  which is the same falsehood with the sign flipped, and ``security.py:59`` explains why
  that is worse than a failure: a subscription whose scan returns nothing must stay
  distinguishable from a subscription that was actually observed.

Absence is the answer, so the read returns no rows and the scan finds nothing to report.
"""

from __future__ import annotations

from tools.synthetic_clouds.model.estate import CanonicalEstate

from azure_sim.projections import arm, scope

#: The estate's ``resource_type`` of a public IP (``generate/constants.py``).
PUBLIC_IP = "public_ip"


def project_public_ip_addresses(estate: CanonicalEstate) -> list[dict[str, object]]:
    """``publicIPAddresses.list_all`` rows: the estate's ``public_ip`` resources with a profile.

    ``properties.ipAddress`` is the profile's address. ``properties.ipConfiguration.id`` is the
    ARM id of the ip configuration of the NIC of the VM the profile binds the address to, and
    it is emitted ONLY for a bound address: the consumer reads an absent ``ipConfiguration`` as
    "allocated and unattached", which is exactly what a profile with no VM asserts
    (``model/attachment.py``). A public IP with no profile (no VM in its region) gets no row
    claim either way, so it is not served. ``ipConfigurations/ipconfig1`` is the name Azure
    gives the first configuration of a NIC; the estate models one NIC per VM, so it is the one.
    ``publicIPAllocationMethod`` stays out: the estate does not say static or dynamic.

    Official pages consulted 2026-11-28 (api 2025-05-01 / 2026-03-01):
    https://learn.microsoft.com/en-us/rest/api/virtualnetwork/public-ip-addresses/list-all
    (``PublicIPAddress``: ``properties.ipAddress``, ``properties.ipConfiguration`` -- an
    ``IPConfiguration`` whose ``id`` is the resource id -- and ``properties.provisioningState``).
    """
    profiles = {profile.resource_uuid: profile for profile in estate.public_ip_profiles}
    nics = {interface.resource_uuid: interface.interface_id for interface in estate.network_interfaces}
    rows: list[dict[str, object]] = []
    for resource in scope.of_type(estate, PUBLIC_IP):
        profile = profiles.get(resource.identity.uuid)
        if profile is None:
            continue
        properties: dict[str, object] = {
            "ipAddress": profile.address,
            "provisioningState": arm.PROVISIONING_SUCCEEDED,
        }
        nic = nics.get(profile.instance_uuid) if profile.instance_uuid else None
        if nic is not None:
            properties["ipConfiguration"] = {"id": f"{nic}/ipConfigurations/ipconfig1"}
        rows.append(arm.arm_row(estate, resource, arm_type=arm.PUBLIC_IP_TYPE, properties=properties))
    return rows


def project_network_security_groups(estate: CanonicalEstate) -> list[dict[str, object]]:
    """Always empty: the estate models no network security group (see module docstring)."""
    return []
