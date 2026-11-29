"""Azure Network resource plane: ``networkSecurityGroups`` and ``publicIPAddresses``.

``network_security_groups.list_all`` is consumed by a security scan:
``security.py (modulo do consumidor):107`` walks each group's ``security_rules`` looking for
inbound ``Allow`` rules from ``*`` or ``0.0.0.0/0`` on a critical port, and reports a CRITICAL
finding per match.

The estate carries those groups: every Azure ``NetworkSegment`` has a
``NetworkSecurityGroup`` with the rules declared in ``const.NSG_SECURITY_RULES`` (one permissive
inbound rule among them, so the scan has something to find and the other segments show the
clean verdict). The projector serves them with the members of the documented
``SecurityRule`` object and nothing else; the values are those of the exported artefact
(``render/azure_nsg_rules.rule_values``). A scope the estate has no segment for answers an
empty page rather than a fabricated group, for the reason ``security.py:59`` gives: a
subscription with nothing observed must stay distinguishable from one scanned clean.
"""
from __future__ import annotations

from tools.synthetic_clouds.model.estate import CanonicalEstate
from tools.synthetic_clouds.render import azure_nsg_rules as nsg_rules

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


_RULE_PREFIX = "properties.securityRules[]."


def _rule_row(rule_values: dict[str, object]) -> dict[str, object]:
    """One ``SecurityRule`` as ARM publishes it: ``id``/``name`` beside ``properties``.

    The values come from :func:`tools.synthetic_clouds.render.azure_nsg_rules.rule_values`, the
    function the exported artefact is built from, so the live answer and the artefact cannot
    disagree about a rule. A member the rule does not use (the singular port form when the
    plural one is set, an empty plural list) is OMITTED: ARM answers only the members a rule
    carries, and emitting ``null`` for the other form would claim a value it does not have.
    """
    row: dict[str, object] = {}
    properties: dict[str, object] = {"provisioningState": arm.PROVISIONING_SUCCEEDED}
    for key, value in rule_values.items():
        member = key.removeprefix(_RULE_PREFIX)
        if value is None or value == []:
            continue
        if member in ("id", "name"):
            row[member] = value
        else:
            properties[member.removeprefix("properties.")] = value
    row["properties"] = properties
    return row


def project_network_security_groups(estate: CanonicalEstate, subscription: str | None = None) -> list[dict[str, object]]:
    """``networkSecurityGroups.list_all`` rows: the estate's NSGs and their rules.

    Each ``NetworkSegment`` of an Azure scope carries one :class:`NetworkSecurityGroup` with
    its :class:`SecurityRule` tuple (``generate/estate_builder.py::_segment``, rules declared in
    ``const.NSG_SECURITY_RULES``); this serves them in the ``NetworkSecurityGroup`` ARM shape:
    ``id``, ``name``, ``type``, ``location`` and ``properties.securityRules[]`` with the members
    :class:`SecurityRule` models. The rules are in priority order (the order Azure evaluates them).
    ``subscription`` is the GUID in the request scope; ``None`` serves every subscription, and a
    scope label is accepted as well because ``azure_subscription_guid`` is a function of it.

    Official pages consulted 2026-11-28 (api 2025-05-01 / 2026-03-01):
    https://learn.microsoft.com/en-us/rest/api/virtualnetwork/network-security-groups/list-all
    https://learn.microsoft.com/en-us/rest/api/virtualnetwork/security-rules/get
    (``SecurityRule.properties``: ``access`` Allow|Deny, ``direction`` Inbound|Outbound,
    ``priority`` 100..4096, ``protocol`` ``*``|Ah|Esp|Icmp|Tcp|Udp, the address prefixes and the
    singular/plural port ranges, ``provisioningState``).
    """
    wanted = subscription.lower() if subscription else None
    rows: list[dict[str, object]] = []
    for segment in sorted(
        (item for item in estate.network_segments if item.provider == "azure" and item.network_security_group),
        key=lambda item: (item.scope_id, item.region_id, item.segment_uuid),
    ):
        nsg = segment.network_security_group
        if nsg is None:
            continue
        if wanted is not None and wanted not in {nsg.subscription_id.lower(), segment.scope_id.lower()}:
            continue
        arm_id = nsg.arm_id()
        rows.append(
            {
                "id": arm_id,
                "name": nsg.name,
                "type": arm.NETWORK_SECURITY_GROUP_TYPE,
                "location": segment.region_id,
                "properties": {
                    "provisioningState": arm.PROVISIONING_SUCCEEDED,
                    "securityRules": [_rule_row(nsg_rules.rule_values(rule, arm_id)) for rule in nsg.rules],
                },
            }
        )
    return rows