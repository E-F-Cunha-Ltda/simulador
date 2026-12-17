"""The ELBv2 projection: ``DescribeLoadBalancers`` and ``DescribeTags``.

Both operations read the same estate rows (``resource_type == "application_lb"``), which
is what makes the two coherent: the ``LoadBalancerArn`` from ``DescribeLoadBalancers`` is
the ``ResourceArn`` from ``DescribeTags`` for the same balancer by construction, so a
caller that correlates them (FinOps ALB collector does) sees one balancer and not
two.

Derivations worth stating:

* ``Scheme`` has no counterpart in the model, so it is picked from AWS's own vocabulary
  (``internet-facing`` / ``internal``) keyed on the resource uuid — stable across calls,
  and varied enough that an exposure check has both cases to look at.
* ``LoadBalancerName`` is the resource's derived AWS id (``aws_sim.ids``), the same value
  the ARN and ``DescribeTags`` carry: the estate reuses a ``resource_name`` across scopes,
  and an ELBv2 name is scope-free, so a row named after the resource would give two
  balancers in two accounts one identity. The name is what ``DescribeTags`` is asked about
  here (by ARN) and what a caller filters on, so it has to be unique.
* ``AvailabilityZones`` names the balancer's own region plus an AZ letter: the estate
  records a region per resource and nothing about subnets, so a ``SubnetId`` would be an
  identifier no estate row backs.
* ``VpcId`` is the ``vpc-...`` of the network segment of the balancer's own network
  interface (``scope.segment_by_resource``): the estate's relation, not a pick among the
  account's VPCs. ``SubnetId`` stays out of ``AvailabilityZones``: the balancer spans one or
  two zones and the segment names one subnet, so naming it per zone would assert a zone
  placement the estate does not carry.
* ``CreatedTime`` is the resource's earliest billed day (``scope.first_charge``), the only
  timestamp the estate carries, and is omitted when the estate has never billed it.
* ``DescribeTargetGroups`` / ``DescribeTargetHealth`` (Phase 2 / Block 3). The estate has no
  target group entity, so one is DERIVED per balancer from relations the estate does carry:
  the balancer forwards to the EC2 instances that share its VPC (same account, same region,
  same ``segment_id``; ``REGION_ALIGNED_WITH`` places the balancer in the region of the
  instances so the relation can exist). The group is named ``tg-<digest of the balancer id>``
  and its ARN follows the documented ``targetgroup/<name>/<id>`` shape. ``TargetType`` is
  ``instance`` because the targets are instances. ``Protocol``, ``Port`` and the health-check
  members are NOT emitted: every one is ``Required: No`` in ``TargetGroup`` and the estate has
  no value for them (page consulted 2026-11-29:
  https://docs.aws.amazon.com/elasticloadbalancing/latest/APIReference/API_TargetGroup.html).
  Target health follows the instance state the estate carries: ``running`` -> ``healthy`` (no
  ``Reason``, as ``TargetHealth`` says for ``healthy``) and ``stopped`` -> ``unused`` with
  ``Reason`` ``Target.InvalidState`` (documented as "The target is in the stopped or terminated
  state"; page consulted 2026-11-29:
  https://docs.aws.amazon.com/elasticloadbalancing/latest/APIReference/API_TargetHealth.html).
  No health check is modeled, so ``running`` -> ``healthy`` is the one inference; ``Description``
  and ``Target.Port`` stay unverified.
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import datetime
from typing import Any

from tools.synthetic_clouds.model.estate import CanonicalEstate
from tools.synthetic_clouds.model.network import NetworkSegment
from tools.synthetic_clouds.model.resource import Resource

from aws_sim import arns, ids, scope

RESOURCE_TYPE = "application_lb"

LOAD_BALANCER_TYPE = "application"
STATE_ACTIVE = "active"
SCHEMES: tuple[str, ...] = ("internet-facing", "internal")
AZ_LETTERS: tuple[str, ...] = ("a", "b")
IP_ADDRESS_TYPE = "ipv4"


def _bucket(key: str, count: int) -> int:
    """A stable catalog index for ``key`` (a resource uuid or a uuid-derived key)."""
    return int(arns.stable_digest(key, 8), 16) % count


def _balancer(
    resource: Resource, created: datetime | None, segment: NetworkSegment | None = None
) -> dict[str, Any]:
    """One ``LoadBalancers`` entry for an estate load balancer."""
    uuid = resource.identity.uuid
    name = ids.resource_id(resource)
    row: dict[str, Any] = {
        "LoadBalancerArn": arns.resource_arn(resource),
        "LoadBalancerName": name,
        "DNSName": f"{name}.{resource.region_id}.elb.amazonaws.com",
        "Scheme": SCHEMES[_bucket(f"{uuid}:scheme", len(SCHEMES))],
        "Type": LOAD_BALANCER_TYPE,
        "State": {"Code": STATE_ACTIVE},
        "IpAddressType": IP_ADDRESS_TYPE,
        "AvailabilityZones": [
            {"ZoneName": f"{resource.region_id}{AZ_LETTERS[index]}"}
            for index in range(_bucket(f"{uuid}:azs", len(AZ_LETTERS)) + 1)
        ],
    }
    if segment is not None:
        row["VpcId"] = segment.segment_id
    if created is not None:
        row["CreatedTime"] = created
    return row


def _load_balancer_resources(estate: CanonicalEstate) -> tuple[Resource, ...]:
    return tuple(r for r in scope.resources(estate) if r.resource_type == RESOURCE_TYPE)


def load_balancers(estate: CanonicalEstate) -> tuple[dict[str, Any], ...]:
    """Every load balancer the estate carries, ordered by name."""
    first_charge = scope.first_charge(estate)
    segments = scope.segment_by_resource(estate)
    rows = [
        _balancer(resource, first_charge.get(resource.identity.uuid), segments.get(resource.identity.uuid))
        for resource in _load_balancer_resources(estate)
    ]
    return tuple(sorted(rows, key=lambda row: row["LoadBalancerName"]))


def find(estate: CanonicalEstate, name_or_arn: str) -> dict[str, Any] | None:
    """Resolve one balancer by name or ARN, the two ways a client may name it."""
    return next(
        (
            row
            for row in load_balancers(estate)
            if name_or_arn in (row["LoadBalancerName"], row["LoadBalancerArn"])
        ),
        None,
    )


def tag_descriptions(
    estate: CanonicalEstate,
    resource_arns: Iterable[str] | None = None,
) -> tuple[dict[str, Any], ...]:
    """One ``TagDescriptions`` entry per balancer, from the resource's own tag pairs.

    An ARN that is not one of this estate's balancers yields no entry: the caller asked
    about a balancer this account does not own, and an empty tag set would claim it
    exists and is untagged.
    """
    # A balancer CloudFormation created carries the three aws:cloudformation:* tags in every API that returns its
    # tags, so DescribeTags answers the same set the Resource Groups Tagging API does (one source for both).
    from aws_sim.projections.resourcegroupstaggingapi import cloudformation_management_tags, tag_pairs

    management = cloudformation_management_tags(estate)
    wanted = None if resource_arns is None else {value.strip() for value in resource_arns if value.strip()}
    descriptions: list[dict[str, Any]] = []
    for resource in sorted(_load_balancer_resources(estate), key=lambda r: r.resource_name):
        arn = arns.resource_arn(resource)
        if wanted is not None and arn not in wanted:
            continue
        descriptions.append(
            {
                "ResourceArn": arn,
                "Tags": tag_pairs(resource, management.get(resource.identity.uuid, ())),
            },
        )
    return tuple(descriptions)


TARGET_TYPE = "instance"
INSTANCE_TYPE = "ec2_instance"
STATE_HEALTHY = "healthy"
STATE_UNUSED = "unused"
REASON_INVALID_STATE = "Target.InvalidState"


def _target_group_name(balancer: Resource) -> str:
    """`tg-` + 12 hex of the balancer id: 15 characters, inside the 32 the service allows."""
    return f"tg-{arns.stable_digest(ids.resource_id(balancer), 12)}"


def _target_group_arn(balancer: Resource, name: str) -> str:
    return arns.arn(
        "elasticloadbalancing",
        balancer.region_id,
        balancer.parent_scope_id,
        f"targetgroup/{name}/{arns.stable_digest(name)}",
    )


def _targets_of(
    estate: CanonicalEstate, balancer: Resource, segments: dict[str, NetworkSegment]
) -> tuple[Resource, ...]:
    """The EC2 instances in the balancer's VPC (same account, region and `segment_id`)."""
    own = segments.get(balancer.identity.uuid)
    if own is None:
        return ()
    return tuple(
        sorted(
            (
                r
                for r in scope.resources(estate)
                if r.resource_type == INSTANCE_TYPE
                and r.parent_scope_id == balancer.parent_scope_id
                and r.region_id == balancer.region_id
                and (seg := segments.get(r.identity.uuid)) is not None
                and seg.segment_id == own.segment_id
            ),
            key=ids.resource_id,
        ),
    )


def target_groups(estate: CanonicalEstate) -> tuple[dict[str, Any], ...]:
    """One derived target group per balancer that has instance targets, ordered by name."""
    segments = scope.segment_by_resource(estate)
    rows: list[dict[str, Any]] = []
    for balancer in _load_balancer_resources(estate):
        if not _targets_of(estate, balancer, segments):
            continue
        name = _target_group_name(balancer)
        rows.append(
            {
                "TargetGroupArn": _target_group_arn(balancer, name),
                "TargetGroupName": name,
                "VpcId": segments[balancer.identity.uuid].segment_id,
                "TargetType": TARGET_TYPE,
                "LoadBalancerArns": [str(arns.resource_arn(balancer))],
            },
        )
    return tuple(sorted(rows, key=lambda row: row["TargetGroupName"]))


def target_health(
    estate: CanonicalEstate, target_group_arn: str, targets: Iterable[str] | None = None
) -> tuple[dict[str, Any], ...] | None:
    """`TargetHealthDescriptions` of one target group, or `None` when it is not one of ours.

    `None` is the caller's cue for `TargetGroupNotFound`: an empty list would claim a group
    that exists and has no targets.
    """
    profiles = {p.resource_uuid: p for p in estate.instance_profiles if p.provider == scope.PROVIDER}
    segments = scope.segment_by_resource(estate)
    wanted = None if targets is None else {value.strip() for value in targets if value.strip()}
    for balancer in _load_balancer_resources(estate):
        name = _target_group_name(balancer)
        if _target_group_arn(balancer, name) != target_group_arn:
            continue
        rows: list[dict[str, Any]] = []
        for instance in _targets_of(estate, balancer, segments):
            instance_id = ids.resource_id(instance)
            if wanted is not None and instance_id not in wanted:
                continue
            profile = profiles.get(instance.identity.uuid)
            if profile is None:
                continue
            health: dict[str, Any] = (
                {"State": STATE_HEALTHY}
                if profile.state == "running"
                else {"State": STATE_UNUSED, "Reason": REASON_INVALID_STATE}
            )
            rows.append({"Target": {"Id": instance_id}, "TargetHealth": health})
        return tuple(rows)
    return None