"""The EC2 projection: instances, volumes, VPCs, security groups, NAT gateways and EIPs.

One function per ``resource_type`` the estate carries, so every row here has an estate row
behind it and a type the estate has none of answers an empty list rather than a placeholder.

**The identifier rule is what holds this slice together.** The AWS id a row reports
(``InstanceId``, ``VolumeId``, ``GroupId``, …) is the resource's own AWS id
(``aws_sim.ids.resource_id`` — minted from the resource identity in the shape its
``resource_type`` uses), and ``aws_sim.arns`` builds that row's ARN from the very same
value (``instance/<id>``, ``security-group/<id>``). So the id read here, the ``ResourceARN``
the Resource Groups Tagging API reports for the same row, and the ARN a caller rebuilds from
region + account + id — which is exactly what ``security (modulo do consumidor)`` does
with ``arn:aws:ec2:<region>:<OwnerId>:security-group/<GroupId>`` — are one value. A caller
cannot end up holding two identities for one instance, and that is checkable, so the tests
check it.

**Why the id is not the name.** ``Resource.resource_name`` is a real FOCUS column and the
resource's display name, and the estate reuses it across scopes: 18 EC2 instances carry 11
distinct names in the small profile. An ``InstanceId`` is scope-free, so a projection that
answered the name would answer ONE id for three instances in three accounts — and the
CloudWatch shim, which dimensions a metric by that same value, would then resolve all three
to whichever series it matched first. So the name stays a display field (it is what
``GroupName`` carries for a security group, where AWS's own member IS a name) and every id
member carries the derived id. An id the caller names selects on that id, and a security
group — the one type whose two selection parameters are genuinely two different values —
is matched on either.

**Where a derived value is allowed, and where it is not.** The estate records a cost basis,
not a configuration: a region, an account, tags and a ``sku_id``. It carries no network
topology, no attachment and no rule. So:

* A field is emitted when it is an attribute **of this one object** with an AWS-native
  closed vocabulary, derived deterministically from the object's own uuid — instance type
  and volume type from the SKU, volume size and VPC CIDR from a small catalog, the AZ
  letter from the region, states from AWS's vocabulary. The key is the resource's own
  identity: a random or clock-derived choice would make two calls about the same resource
  disagree, and FinOps correlates those answers across a scan.
* A field that asserts a **relation to a resource the estate does not link** is omitted:
  ``AllocationId``/``PublicIp`` of a NAT gateway address,
  ``AssociationId`` and ``InstanceId`` on an address. Each would be an invented attachment.
* A relation the estate DOES carry is emitted, from the relation and not from a hash:
  ``VpcId``/``SubnetId`` on an instance and a NAT gateway come from the network segment of
  the resource's own network interface (``scope.segment_by_resource``), and ``VpcId`` and
  ``Description`` on a security group from the estate's ``AwsSecurityGroup``. A NAT
  gateway's ``NatGatewayAddresses`` carries the ``NetworkInterfaceId`` and ``PrivateIp`` of
  that same interface.
* ``IpPermissions``/``IpPermissionsEgress`` are omitted for that reason and one more: the
  estate models no rule, so the emulator cannot report an open port, and an **empty** ingress
  list would instead assert that the group has none. Omitting leaves the rules absent, which
  is what they are — and it is why an emulated security scan finds nothing to flag.
* ``LaunchTime``/``CreateTime`` come from the resource's earliest billed day
  (``scope.first_charge``), the only timestamp the estate asserts about a resource, and are
  omitted for a resource it has never billed rather than filled with the sim's clock.
* An id the caller names that this estate does not carry selects nothing, as in
  ``projections/elbv2.py``: the emulator answers about what it owns instead of inventing a
  row for something it does not.

A row is keyed by the model's **Python** member name, not by the tag it is written under:
the renderer asks the model for the tag (``State`` -> ``<instanceState>``, ``Tags`` ->
``<tagSet>``), so a row keyed by the wire name is a member the renderer skips and the caller
never sees. Two reads can therefore disagree about the same concept through no mistake —
``DescribeInstances`` has a member named ``State`` where ``DescribeInstanceStatus`` has one
named ``InstanceState``, and each row uses its own operation's name.

Three consequences of the model, stated because a reader will meet them:

* Every id this endpoint answers is unique across the whole estate rather than only inside
  one account, because it is derived from the resource's identity and not from its name
  (``aws_sim.ids``) — so ``InstanceIds=[x]`` comes back with exactly the one instance a real
  account would have produced, even though one endpoint serves every account. The ARN
  remains the value that carries the account as well, and :mod:`aws_sim.arns` builds it from
  that same id.
* A volume carries ``Attachments`` from the estate's ``DiskProfile`` (``model/attachment.py``): the
  instance of the SAME account and region (the estate places volumes WITH instances, since EBS
  only attaches inside an Availability Zone). Attached = ``in-use`` + one attachment; a profile
  with no instance = ``available``, which IS the claim that the volume is idle.
* ``DescribeRouteTables`` answers the estate's ``AwsRouteTable`` rows (``model/network.py``): the
  main table AWS creates with each VPC (local route, implicit main association) and one custom
  table per NAT gateway (local route + ``0.0.0.0/0`` -> that gateway, no subnet association). The
  estate models no internet, virtual private or transit gateway, so no route names one; a route
  table the estate does not carry is not invented. The ``VpcId`` of a table is the one
  ``DescribeNatGateways`` already answers (the segment's VPC id)."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from datetime import datetime
from typing import Any

from tools.synthetic_clouds.model.attachment import DiskProfile
from tools.synthetic_clouds.model.commitments import AwsReservation
from tools.synthetic_clouds.model.estate import CanonicalEstate
from tools.synthetic_clouds.model.network import (
    AwsRoute,
    AwsRouteTable,
    AwsSecurityGroup,
    NetworkInterface,
    NetworkSegment,
)
from tools.synthetic_clouds.model.resource import Resource
from tools.synthetic_clouds.render import _aws_read_api as read_api

from aws_sim import arns, ids, k8s_bundle, scope

INSTANCE = "ec2_instance"
VOLUME = "ebs_volume"
VPC = "vpc"
SECURITY_GROUP = "security_group"
NAT_GATEWAY = "nat_gateway"
ELASTIC_IP = "elastic_ip"

#: ``sku_id`` -> the instance type it names. A closed map: the SKU catalog is the
#: generator's, so an unmapped SKU is a code change upstream and a KeyError names it.
INSTANCE_TYPES_BY_SKU: dict[str, str] = {
    "aws-ec2-m5-large": "m5.large",
}

#: ``sku_id`` -> the volume type it names (``aws-ebs-gp3`` really does say ``gp3``).
VOLUME_TYPES_BY_SKU: dict[str, str] = {
    "aws-ebs-gp3": "gp3",
}

VOLUME_SIZES_GB: tuple[int, ...] = (20, 100, 500)
VPC_CIDRS: tuple[str, ...] = ("10.0.0.0/16", "10.1.0.0/16", "172.16.0.0/16", "192.168.0.0/16")
AZ_LETTERS: tuple[str, ...] = ("a", "b", "c")
CONNECTIVITY_TYPES: tuple[str, ...] = ("public", "private")

#: EC2's own state vocabulary. The estate is a running baseline, so these are the "live"
#: members of each set: a resource the estate bills for exists, and that is all it says.
VOLUME_STATE = "available"
#: ``VolumeState`` of a volume with an attachment, and ``VolumeAttachmentState`` of that attachment
#: (the enums of the DescribeVolumes reference).
VOLUME_IN_USE_STATE = "in-use"
VOLUME_ATTACHMENT_STATE = "attached"
VPC_STATE = "available"
NAT_GATEWAY_STATE = "available"
INSTANCE_TENANCY = "default"
ADDRESS_DOMAIN = "vpc"
ADDRESS_POOL = "203.0.113"  # RFC 5737 TEST-NET-3: a public address that is never routable
OPT_IN_NOT_REQUIRED = "opt-in-not-required"
STATUS_OK = "ok"
STATUS_REACHABILITY = "reachability"
STATUS_PASSED = "passed"

#: The attribute names ``DescribeVpcAttribute`` accepts, mapped to the member the model
#: returns each one in. AWS's three, read off the input shape rather than guessed.
VPC_ATTRIBUTES: dict[str, str] = {
    "enableDnsHostnames": "EnableDnsHostnames",
    "enableDnsSupport": "EnableDnsSupport",
    "enableNetworkAddressUsageMetrics": "EnableNetworkAddressUsageMetrics",
}


def _bucket(key: str, count: int) -> int:
    """A stable catalog index for ``key`` (a resource uuid or a uuid-derived key)."""
    return int(arns.stable_digest(key, 8), 16) % count


def _of_type(estate: CanonicalEstate, resource_type: str) -> tuple[Resource, ...]:
    """The estate's resources of one type, ordered by name."""
    return tuple(
        sorted(
            (r for r in scope.resources(estate) if r.resource_type == resource_type),
            key=lambda r: r.resource_name,
        ),
    )


def _selection(values: Iterable[str] | None) -> frozenset[str] | None:
    """The ids a read is narrowed to, or ``None`` for "every row".

    ``None`` means the caller sent no selector at all. A selector that carried no usable
    member means the same thing, because the ec2 serializer omits a list it has no elements
    for — so an empty selector is an absent one, not a request for nothing.
    """
    if values is None:
        return None
    wanted = frozenset(value.strip() for value in values if value.strip())
    return wanted or None


def _kept(selection: frozenset[str] | None, *values: str) -> bool:
    """Whether the caller asked for a row that identifies itself by any of ``values``.

    Every read narrows on the resource's own AWS id (``aws_sim.ids``), which is unique
    across the estate, and one value is enough for all of them but
    ``DescribeSecurityGroups``: ``GroupIds`` and ``GroupNames`` are two parameters naming
    the same group two ways, and ``api/ec2.py`` merges them into one selector, so a group
    is matched on its id AND on its name. ``DescribeRegions`` passes a region id, which is
    not a resource at all.
    """
    return selection is None or any(value in selection for value in values)


def _availability_zone(resource: Resource) -> str:
    """The zone the resource sits in: its own region plus a letter.

    The estate records a region and nothing finer, so the letter is derived from the
    resource uuid and is stable across calls — which a random letter would not be.
    """
    return f"{resource.region_id}{AZ_LETTERS[_bucket(f'{resource.identity.uuid}:az', len(AZ_LETTERS))]}"


def _tag_set(resource: Resource) -> list[dict[str, str]]:
    """The resource's own tag pairs, in the wire shape every EC2 row carries them in."""
    return [{"Key": key, "Value": value} for key, value in resource.tags]


def _instance_state() -> dict[str, Any]:
    """``InstanceState`` for a running instance. Fresh each call, so no two rows alias."""
    return {"Code": 16, "Name": "running"}


def _status_summary() -> dict[str, Any]:
    """A passing ``InstanceStatusSummary``. Fresh each call, so no two rows alias."""
    return {"Status": STATUS_OK, "Details": [{"Name": STATUS_REACHABILITY, "Status": STATUS_PASSED}]}


def _attribute_value() -> dict[str, bool]:
    """``AttributeBooleanValue`` for a VPC attribute the estate does not carry.

    The sim's estate is a healthy, configured baseline — RDS reports ``StorageEncrypted``,
    ELBv2 reports an active state — and FinOps own VPC collector reads a missing
    attribute as ``True``. So ``True`` here is that stated baseline rather than a value
    derived from anything.
    """
    return {"Value": True}


def _private_ip(key: str) -> str:
    """A deterministic RFC 1918 address for ``key``, out of the 10/8 block EC2 hands out.

    The estate records no address, so one is derived from the resource uuid: the same
    instance reports the same address on every call, which a random address could not
    promise and FinOps would read as a different host on each scan.
    """
    digest = arns.stable_digest(f"{key}:private-ip", 6)
    # 1..254 per octet, because .0 and .255 are not host addresses.
    octets = [int(digest[index:index + 2], 16) % 254 + 1 for index in (0, 2, 4)]
    return "10." + ".".join(str(octet) for octet in octets)


def _public_ip(key: str) -> str:
    """A deterministic public-looking address for ``key``, out of TEST-NET-3.

    RFC 5737 reserves ``203.0.113.0/24`` for documentation, so the address can never be
    confused with a real allocation — which matters more here than realism would, because
    an emulator handing out an address that belongs to somebody is a worse lie than one
    that is obviously synthetic.
    """
    return f"{ADDRESS_POOL}.{_bucket(f'{key}:public-ip', 254) + 1}"


def _instance(
    resource: Resource, launched: datetime | None, segment: NetworkSegment | None = None
) -> dict[str, Any]:
    """One ``Instances`` entry for an estate EC2 instance.

    The member is ``State`` and not ``InstanceState``: the model names the member ``State``
    and only renames it to ``instanceState`` on the wire, and a row is keyed by the member
    name the renderer looks up, not by the tag it writes. ``DescribeInstanceStatus`` has a
    member genuinely called ``InstanceState``, so the two reads differ here by the model.
    """
    row: dict[str, Any] = {
        "InstanceId": ids.resource_id(resource),
        "InstanceType": INSTANCE_TYPES_BY_SKU[resource.sku_id],
        "State": _instance_state(),
        "Placement": {"AvailabilityZone": _availability_zone(resource)},
        "PrivateIpAddress": _private_ip(resource.identity.uuid),
        "Tags": _tag_set(resource),
    }
    if segment is not None:
        row["VpcId"] = segment.segment_id
        row["SubnetId"] = segment.subnet_id
    if launched is not None:
        row["LaunchTime"] = launched
    return row


def _reservation(resource: Resource, instance: dict[str, Any]) -> dict[str, Any]:
    """One ``Reservations`` entry: the account that owns the instance, and the instance."""
    return {
        "ReservationId": f"r-{arns.stable_digest(resource.identity.uuid, 17)}",
        "OwnerId": resource.parent_scope_id,
        "Instances": [instance],
    }


def _volume(
    resource: Resource,
    created: datetime | None,
    profile: DiskProfile | None = None,
    instance: Resource | None = None,
) -> dict[str, Any]:
    """One ``Volumes`` entry for an estate EBS volume.

    With a ``DiskProfile`` the size is the estate's and the attachment is its relation: an
    attached volume is ``in-use`` and carries ``Attachments[]`` (``InstanceId``, ``State``,
    ``VolumeId``, the members the API reference documents), an unattached one is ``available``
    with no attachment. Without a profile the volume keeps the catalog size and ``available``
    and says nothing about attachment. ``Device`` and ``AttachTime`` stay out: the estate has
    neither.
    """
    volume_id = ids.resource_id(resource)
    size = VOLUME_SIZES_GB[_bucket(f"{resource.identity.uuid}:size", len(VOLUME_SIZES_GB))]
    if profile is not None and profile.size_gb is not None:
        size = profile.size_gb
    row: dict[str, Any] = {
        "VolumeId": volume_id,
        "VolumeType": VOLUME_TYPES_BY_SKU[resource.sku_id],
        "Size": size,
        "State": VOLUME_STATE,
        "AvailabilityZone": _availability_zone(resource),
        "Encrypted": True,
        "Tags": _tag_set(resource),
    }
    if instance is not None:
        row["State"] = VOLUME_IN_USE_STATE
        row["Attachments"] = [
            {
                "InstanceId": ids.resource_id(instance),
                "State": VOLUME_ATTACHMENT_STATE,
                "VolumeId": volume_id,
            }
        ]
    if created is not None:
        row["CreateTime"] = created
    return row


def _vpc(resource: Resource) -> dict[str, Any]:
    """One ``Vpcs`` entry for an estate VPC."""
    return {
        "VpcId": ids.resource_id(resource),
        "CidrBlock": VPC_CIDRS[_bucket(f"{resource.identity.uuid}:cidr", len(VPC_CIDRS))],
        "State": VPC_STATE,
        "IsDefault": False,
        "InstanceTenancy": INSTANCE_TENANCY,
        "OwnerId": resource.parent_scope_id,
        "Tags": _tag_set(resource),
    }


def _security_group(resource: Resource, group: AwsSecurityGroup | None = None) -> dict[str, Any]:
    """One ``SecurityGroups`` entry for an estate security group.

    ``GroupId`` is the derived AWS id and ``GroupName`` the estate's own name, because those
    are two different members in AWS: an id AWS assigned, and the name the owner chose. A
    group is selected by either (see :func:`_kept`), so a caller holding one of them still
    reaches the row.
    """
    row: dict[str, Any] = {
        "GroupId": ids.resource_id(resource),
        "GroupName": resource.resource_name if group is None else group.group_name,
        "SecurityGroupArn": arns.resource_arn(resource),
        "OwnerId": resource.parent_scope_id,
        "Tags": _tag_set(resource),
    }
    if group is not None:
        row["Description"] = group.group_description
        row["VpcId"] = group.vpc_id
    return row


def _nat_gateway(
    resource: Resource,
    created: datetime | None,
    segment: NetworkSegment | None = None,
    interface: NetworkInterface | None = None,
) -> dict[str, Any]:
    """One ``NatGateways`` entry for an estate NAT gateway."""
    row: dict[str, Any] = {
        "NatGatewayId": ids.resource_id(resource),
        "State": NAT_GATEWAY_STATE,
        "ConnectivityType": CONNECTIVITY_TYPES[
            _bucket(f"{resource.identity.uuid}:connectivity", len(CONNECTIVITY_TYPES))
        ],
        "Tags": _tag_set(resource),
    }
    if segment is not None:
        row["VpcId"] = segment.segment_id
        row["SubnetId"] = segment.subnet_id
    if interface is not None:
        row["NatGatewayAddresses"] = [
            {"NetworkInterfaceId": interface.interface_id, "PrivateIp": interface.private_ip}
        ]
    if created is not None:
        row["CreateTime"] = created
    return row


def _address(resource: Resource) -> dict[str, Any]:
    """One ``Addresses`` entry for an estate elastic IP."""
    return {
        "AllocationId": ids.resource_id(resource),
        "PublicIp": _public_ip(resource.identity.uuid),
        "Domain": ADDRESS_DOMAIN,
        "Tags": _tag_set(resource),
    }


#: ``DescribeInstances`` filters served (plus ``tag:<key>``): what the EKS node collectors send.
INSTANCE_FILTERS: frozenset[str] = frozenset({"tag-key", "instance-state-name", "instance-type"})


def _instance_matches(instance: dict[str, Any], filters: Mapping[str, frozenset[str]]) -> bool:
    """Whether one ``Instances`` row satisfies every filter (values of one filter are OR-ed)."""
    tags = {tag["Key"]: tag["Value"] for tag in instance.get("Tags", ())}
    for name, wanted in filters.items():
        if name == "tag-key":
            ok = bool(wanted & tags.keys())
        elif name.startswith("tag:"):
            ok = tags.get(name[len("tag:"):]) in wanted
        elif name == "instance-state-name":
            ok = instance.get("State", {}).get("Name") in wanted
        else:
            ok = instance.get("InstanceType") in wanted
        if not ok:
            return False
    return True


def reservations(
    estate: CanonicalEstate,
    instance_ids: Iterable[str] | None = None,
    filters: Mapping[str, frozenset[str]] | None = None,
) -> tuple[dict[str, Any], ...]:
    """One ``Reservations`` entry per instance the estate carries, ordered by instance id.

    The estate models no reservation, so one is synthesized **per instance** rather than
    per account. A reservation groups the instances launched together, and one entry per
    account would assert exactly that; one instance per reservation asserts nothing beyond
    the instance, which the estate does vouch for.

    The nodes of the cluster seeded into kwok (``aws_sim.k8s_bundle``) are appended with the
    tags EKS puts on the instances of a cluster; their ids are the providerIDs of the seeded
    Kubernetes nodes. ``filters`` narrows the rows the way ``DescribeInstances`` does.
    """
    launched = scope.first_charge(estate)
    segments = scope.segment_by_resource(estate)
    selection = _selection(instance_ids)
    rows = [
        _reservation(
            resource,
            _instance(resource, launched.get(resource.identity.uuid), segments.get(resource.identity.uuid)),
        )
        for resource in _of_type(estate, INSTANCE)
        if _kept(selection, ids.resource_id(resource))
    ]
    rows.extend(_seeded_reservations(selection))
    if filters:
        rows = [r for r in rows if _instance_matches(r["Instances"][0], filters)]
    return tuple(rows)


def _seeded_reservations(selection: frozenset[str] | None) -> list[dict[str, Any]]:
    """The reservations of the seeded cluster's nodes (empty when no bundle is configured)."""
    cluster = k8s_bundle.active()
    if cluster is None:
        return []
    rows: list[dict[str, Any]] = []
    for node in cluster.nodes:
        if not _kept(selection, node.instance_id):
            continue
        instance: dict[str, Any] = {
            "InstanceId": node.instance_id,
            "InstanceType": node.instance_type,
            "State": _instance_state(),
            "Placement": {"AvailabilityZone": node.zone},
            "PrivateIpAddress": node.private_ip,
            "PrivateDnsName": node.private_dns_name,
            "Architecture": node.arch,
            "Tags": cluster.instance_tags(node),
        }
        if node.launched is not None:
            instance["LaunchTime"] = node.launched
        rows.append(
            {
                "ReservationId": f"r-{arns.stable_digest(node.instance_id, 17)}",
                "OwnerId": cluster.account,
                "Instances": [instance],
            }
        )
    return rows

def instance_statuses(
    estate: CanonicalEstate,
    instance_ids: Iterable[str] | None = None,
) -> tuple[dict[str, Any], ...]:
    """One ``InstanceStatuses`` entry per instance, from the same rows as ``reservations``.

    Both operations walk the estate's ``ec2_instance`` resources, so an instance cannot be
    running for ``DescribeInstances`` and missing from ``DescribeInstanceStatus``. The check
    passes: the sim's estate is a healthy baseline, which is what ``ok`` means here.
    """
    selection = _selection(instance_ids)
    return tuple(
        {
            "InstanceId": ids.resource_id(resource),
            "AvailabilityZone": _availability_zone(resource),
            "InstanceState": _instance_state(),
            "InstanceStatus": _status_summary(),
            "SystemStatus": _status_summary(),
        }
        for resource in _of_type(estate, INSTANCE)
        if _kept(selection, ids.resource_id(resource))
    )


def volumes(
    estate: CanonicalEstate,
    volume_ids: Iterable[str] | None = None,
) -> tuple[dict[str, Any], ...]:
    """Every EBS volume the estate carries, ordered by volume id."""
    created = scope.first_charge(estate)
    profiles = {profile.resource_uuid: profile for profile in estate.disk_profiles}
    by_uuid = {resource.identity.uuid: resource for resource in estate.resources}
    selection = _selection(volume_ids)

    def _instance_of(resource: Resource) -> Resource | None:
        profile = profiles.get(resource.identity.uuid)
        return None if profile is None or profile.instance_uuid is None else by_uuid[profile.instance_uuid]

    return tuple(
        _volume(
            resource,
            created.get(resource.identity.uuid),
            profiles.get(resource.identity.uuid),
            _instance_of(resource),
        )
        for resource in _of_type(estate, VOLUME)
        if _kept(selection, ids.resource_id(resource))
    )


def vpcs(estate: CanonicalEstate, vpc_ids: Iterable[str] | None = None) -> tuple[dict[str, Any], ...]:
    """Every VPC the estate carries, ordered by VPC id."""
    selection = _selection(vpc_ids)
    return tuple(
        _vpc(resource)
        for resource in _of_type(estate, VPC)
        if _kept(selection, ids.resource_id(resource))
    )


def security_groups(
    estate: CanonicalEstate,
    group_names: Iterable[str] | None = None,
) -> tuple[dict[str, Any], ...]:
    """Every security group the estate carries, ordered by group id.

    ``DescribeSecurityGroups`` selects by id or by name, and both work here because a row
    carries both members: its ``GroupId`` is the derived AWS id and its ``GroupName`` the
    estate's own name. The two are genuinely different values — a name is reused across
    scopes, an id is not — so the group a caller names is the one it gets.
    """
    selection = _selection(group_names)
    groups = {group.resource_uuid: group for group in estate.aws_security_groups}
    rows = (
        _security_group(resource, groups.get(resource.identity.uuid))
        for resource in _of_type(estate, SECURITY_GROUP)
    )
    return tuple(row for row in rows if _kept(selection, row["GroupId"], row["GroupName"]))


def nat_gateways(
    estate: CanonicalEstate,
    nat_gateway_ids: Iterable[str] | None = None,
) -> tuple[dict[str, Any], ...]:
    """Every NAT gateway the estate carries, ordered by gateway id."""
    created = scope.first_charge(estate)
    segments = scope.segment_by_resource(estate)
    interfaces = {interface.resource_uuid: interface for interface in estate.network_interfaces}
    selection = _selection(nat_gateway_ids)
    return tuple(
        _nat_gateway(
            resource,
            created.get(resource.identity.uuid),
            segments.get(resource.identity.uuid),
            interfaces.get(resource.identity.uuid),
        )
        for resource in _of_type(estate, NAT_GATEWAY)
        if _kept(selection, ids.resource_id(resource))
    )


def addresses(
    estate: CanonicalEstate,
    allocation_ids: Iterable[str] | None = None,
) -> tuple[dict[str, Any], ...]:
    """Every elastic IP the estate carries, ordered by allocation id."""
    selection = _selection(allocation_ids)
    return tuple(
        _address(resource)
        for resource in _of_type(estate, ELASTIC_IP)
        if _kept(selection, ids.resource_id(resource))
    )


#: ``DescribeRouteTables`` filter names this projection evaluates (the EC2 page's names, consulted
#: 2026-11-28). A filter outside this set is refused by the caller rather than ignored.
ROUTE_TABLE_FILTERS: frozenset[str] = frozenset(
    {"route.nat-gateway-id", "route.gateway-id", "vpc-id", "route-table-id", "owner-id", "association.main"}
)
#: ``RouteTableAssociationState.state`` the estate asserts (the table is in use from the start).
ROUTE_TABLE_ASSOCIATION_STATE = "associated"


def _route(route: AwsRoute, nat_ids: dict[str, str]) -> dict[str, Any]:
    """One ``Routes`` entry: destination, exactly one target, ``Origin`` and ``State``."""
    row: dict[str, Any] = {"DestinationCidrBlock": route.destination_cidr_block}
    if route.gateway_id is not None:
        row["GatewayId"] = route.gateway_id
    if route.nat_gateway_uuid is not None:
        row["NatGatewayId"] = nat_ids[route.nat_gateway_uuid]
    row["Origin"] = route.origin
    row["State"] = route.state
    return row


def _route_table(table: AwsRouteTable, nat_ids: dict[str, str]) -> dict[str, Any]:
    """One ``RouteTables`` entry for an estate route table."""
    row: dict[str, Any] = {
        "RouteTableId": table.route_table_id,
        "VpcId": table.vpc_id,
        "OwnerId": table.scope_id,
        "Routes": [_route(route, nat_ids) for route in table.routes],
        "Associations": [],
    }
    if table.association_id is not None:
        row["Associations"].append(
            {
                "Main": table.is_main,
                "RouteTableAssociationId": table.association_id,
                "RouteTableId": table.route_table_id,
                "AssociationState": {"State": ROUTE_TABLE_ASSOCIATION_STATE},
            }
        )
    return row


def _route_table_matches(row: dict[str, Any], filters: Mapping[str, frozenset[str]]) -> bool:
    """Whether a row satisfies every filter (AND across names, OR across a name's values)."""
    for name, values in filters.items():
        if name == "route.nat-gateway-id":
            found = {route["NatGatewayId"] for route in row["Routes"] if "NatGatewayId" in route}
        elif name == "route.gateway-id":
            found = {route["GatewayId"] for route in row["Routes"] if "GatewayId" in route}
        elif name == "vpc-id":
            found = {row["VpcId"]}
        elif name == "route-table-id":
            found = {row["RouteTableId"]}
        elif name == "owner-id":
            found = {row["OwnerId"]}
        else:  # association.main -- "Route tables that do not have an association ID are not returned"
            found = {str(item["Main"]).lower() for item in row["Associations"]}
        if not found & values:
            return False
    return True


def route_tables(
    estate: CanonicalEstate,
    route_table_ids: Iterable[str] | None = None,
    filters: Mapping[str, frozenset[str]] | None = None,
) -> tuple[dict[str, Any], ...]:
    """Every route table of the estate's AWS VPCs, ordered by route table id.

    Official pages consulted 2026-11-28 (EC2 API reference): ``API_DescribeRouteTables`` (the
    filter names and the sample response, whose local route carries ``gatewayId`` ``local`` and
    origin ``CreateRouteTable``), ``API_RouteTable``, ``API_Route`` (``origin``
    ``CreateRouteTable | CreateRoute | EnableVgwRoutePropagation``, ``state``
    ``active | blackhole``) and ``API_RouteTableAssociation`` / ``API_RouteTableAssociationState``
    (``associationState.state`` ``associating | associated | disassociating | disassociated |
    failed``). ``filters`` maps a filter name to its accepted values.
    """
    nat_ids = {
        resource.identity.uuid: ids.resource_id(resource) for resource in _of_type(estate, NAT_GATEWAY)
    }
    selection = _selection(route_table_ids)
    rows = (
        _route_table(table, nat_ids)
        for table in estate.aws_route_tables
        if _kept(selection, table.route_table_id)
    )
    return tuple(
        sorted(
            (row for row in rows if _route_table_matches(row, filters or {})),
            key=lambda row: row["RouteTableId"],
        )
    )

def regions(
    estate: CanonicalEstate,
    region_names: Iterable[str] | None = None,
) -> tuple[dict[str, Any], ...]:
    """One ``Regions`` entry per region the estate's AWS resources live in.

    The distinct ``region_id`` values of the estate's own resources, not a static AWS
    catalog: a hard-coded list would report regions this estate has nothing in, and
    FinOps scans whatever ``DescribeRegions`` tells it exists.
    """
    selection = _selection(region_names)
    return tuple(
        {
            "RegionName": region_id,
            "Endpoint": f"ec2.{region_id}.amazonaws.com",
            "OptInStatus": OPT_IN_NOT_REQUIRED,
        }
        for region_id in sorted({resource.region_id for resource in scope.resources(estate)})
        if _kept(selection, region_id)
    )


def vpc_attribute(estate: CanonicalEstate, vpc_id: str, attribute: str) -> dict[str, Any] | None:
    """``{VpcId, <Attribute>: {"Value": True}}`` for one of the estate's VPCs.

    ``attribute`` must be one of :data:`VPC_ATTRIBUTES`; the caller validates it first, so an
    unrecognized name fails there with AWS's own code instead of leaking a ``KeyError``.
    ``None`` means the estate has no such VPC, which is a different error again — a caller
    that confused the two would report a missing VPC as a bad attribute name. The id is the
    same one ``DescribeVpcs`` reports, so a caller can ask about the VPC it was just served.
    """
    member = VPC_ATTRIBUTES[attribute]
    for resource in _of_type(estate, VPC):
        if ids.resource_id(resource) == vpc_id:
            return {"VpcId": vpc_id, member: _attribute_value()}
    return None


#: ``ReservedInstances.productDescription`` the estate's instances run under (a documented value:
#: ``Linux/UNIX | Linux/UNIX (Amazon VPC) | Windows | Windows (Amazon VPC)``).
RESERVED_INSTANCES_PRODUCT = "Linux/UNIX"
#: ``ReservedInstances.scope`` (``Availability Zone | Region``). A reservation whose covered instances all
#: share one zone is zonal and carries that ``availabilityZone``; the others are regional and carry none.
RESERVED_INSTANCES_SCOPE_REGION = "Region"
RESERVED_INSTANCES_SCOPE_ZONE = "Availability Zone"
RECURRING_CHARGE_FREQUENCY = "Hourly"
CURRENCY_USD = "USD"


def _zone_of_reservation(reservation: AwsReservation, by_uuid: Mapping[str, Resource]) -> str | None:
    """The zone of a zonal reservation, or ``None`` for a regional one.

    A zonal Reserved Instance reserves capacity in ONE Availability Zone, so the estate's
    reservation is zonal exactly when every instance it covers sits in the same zone; one that
    spans zones can only be regional. Read off the covered instances, not drawn.
    """
    zones = {_availability_zone(by_uuid[uuid]) for uuid in reservation.resource_uuids}
    return next(iter(zones)) if len(zones) == 1 else None

def _reserved_instances(
    reservation: AwsReservation, state: str, currency: str, zone: str | None
) -> dict[str, Any]:
    """One ``ReservedInstances`` entry for an estate EC2 reservation (a ``No Upfront`` offering)."""
    row: dict[str, Any] = {
        "ReservedInstancesId": reservation.reservation_uuid,
        "InstanceType": INSTANCE_TYPES_BY_SKU[reservation.sku_id],
        "InstanceCount": reservation.count,
        "Start": reservation.start,
        "End": reservation.end,
        "Duration": reservation.duration_seconds,
        "FixedPrice": 0.0,
        "UsagePrice": 0.0,
        "InstanceTenancy": INSTANCE_TENANCY,
        "OfferingClass": reservation.offering_class,
        "OfferingType": reservation.offering_type,
        "ProductDescription": RESERVED_INSTANCES_PRODUCT,
        "RecurringCharges": [
            {"Amount": float(reservation.hourly_recurring_amount), "Frequency": RECURRING_CHARGE_FREQUENCY}
        ],
        "Scope": RESERVED_INSTANCES_SCOPE_REGION if zone is None else RESERVED_INSTANCES_SCOPE_ZONE,
        "State": state,
    }
    if zone is not None:
        row["AvailabilityZone"] = zone
    if currency == CURRENCY_USD:
        row["CurrencyCode"] = CURRENCY_USD
    return row


def reserved_instances(estate: CanonicalEstate, reservation_ids: Iterable[str] | None = None) -> tuple[dict[str, Any], ...]:
    """``DescribeReservedInstances`` -- the estate's EC2 Reserved Instances, ordered by id.

    Official page consulted 2026-11-28: ``API_ReservedInstances`` (every member above; ``state``
    ``payment-pending | active | payment-failed | retired | queued | queued-deleted``,
    ``offeringClass`` ``standard | convertible``, ``offeringType`` ``Heavy Utilization | Medium
    Utilization | Light Utilization | No Upfront | Partial Upfront | All Upfront``, ``scope``
    ``Availability Zone | Region``, ``currencyCode`` ``USD``). ``CurrencyCode`` is omitted for an
    estate generated in another currency (AWS supports USD only), and ``AvailabilityZone`` for a
    regional reservation (a zonal one carries the zone of the first instance it covers). The prices are the estate's contracted hourly price for the covered
    instance type, in ``RecurringCharges`` (``FixedPrice`` and ``UsagePrice`` are 0.0 for a
    ``No Upfront`` offering).
    """
    selection = _selection(reservation_ids)
    today = estate.sim_now
    by_uuid = {resource.identity.uuid: resource for resource in _of_type(estate, INSTANCE)}

    return tuple(
        sorted(
            (
                _reserved_instances(
                    reservation,
                    read_api.reservation_state(reservation, today),
                    estate.currency,
                    _zone_of_reservation(reservation, by_uuid),
                )
                for reservation in read_api.aws_reservations(estate)
                if reservation.service == "ec2" and _kept(selection, reservation.reservation_uuid)
            ),
            key=lambda row: row["ReservedInstancesId"],
        )
    )
