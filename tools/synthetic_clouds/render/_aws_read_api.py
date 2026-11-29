"""Shared projections for the AWS read-API surfaces closed by FEAT-002.

One place derives every record these surfaces publish from the canonical estate, and both
the renderers (``aws_read_api``) and the aws-sim emulator import it. The emulator answers a
live call with the SAME record the artifact carries, so the two cannot drift.

Nothing here is invented. A member the model cannot supply is absent from the record and is
listed as ``unverified`` in the surface spec (see ``specs/aws/<surface>.schema.json``).

Derivations that ARE made, each stated where it happens:

* ``CreateDate`` / ``PasswordLastUsed``: the model stores ISO dates (``YYYY-MM-DD``); the API
  type is an ISO 8601 date-time, so the date is written as midnight UTC. A representation,
  not a new fact.
* EKS node group / add-on ``status``: ``ACTIVE``, because the cluster they hang from is
  ``ACTIVE`` in the same estate (``aws_sim.projections.eks.STATUS_ACTIVE``).
* Savings Plan ``state``: ``active`` while the simulated clock is inside the commitment
  period, ``queued`` before it, ``retired`` after it (values from the ``state`` enum).
"""
from __future__ import annotations

from datetime import date
from typing import Any

from tools.synthetic_clouds.model.commitments import AwsReservation, Commitment
from tools.synthetic_clouds.model.estate import CanonicalEstate
from tools.synthetic_clouds.model.iam import AwsIamUser
from tools.synthetic_clouds.model.identity import aws_resource_id
from tools.synthetic_clouds.model.network import NetworkSegment
from tools.synthetic_clouds.model.resource import Resource
from tools.synthetic_clouds.model.service_config import EksNodegroupProfile
from tools.synthetic_clouds.model.storage import AwsBucketPosture

PROVIDER = "aws"
EKS_CLUSTER_TYPE = "eks_cluster"
EKS_STATUS_ACTIVE = "ACTIVE"
#: The Kubernetes version every estate cluster runs. 1.31 is the oldest version the three managed
#: add-on pages still list, which is what makes an add-on version publishable for it.
EKS_KUBERNETES_VERSION = "1.31"
#: Latest add-on version each add-on page publishes for ``EKS_KUBERNETES_VERSION`` (pages consulted
#: 2026-11-28, "latest version of the Amazon EKS add-on type for each Kubernetes version"):
#: https://docs.aws.amazon.com/eks/latest/userguide/managing-vpc-cni.html,
#: https://docs.aws.amazon.com/eks/latest/userguide/managing-kube-proxy.html and
#: https://docs.aws.amazon.com/eks/latest/userguide/managing-coredns.html
EKS_ADDON_VERSIONS: dict[str, str] = {
    "vpc-cni": "v1.23.2-eksbuild.12",
    "kube-proxy": "v1.31.14-eksbuild.76",
    "coredns": "v1.11.4-eksbuild.104",
}
#: ``capacityType`` of a node group the estate prices on demand (no Spot pricing is modelled).
EKS_CAPACITY_TYPE = "ON_DEMAND"
#: The managed add-ons AWS installs on every EKS cluster (same fact as the emulator's list).
EKS_DEFAULT_ADDONS: tuple[str, ...] = ("vpc-cni", "kube-proxy", "coredns")
NODE_GROUP_SUFFIX = "ng"
#: ``currency`` enum of the SavingsPlan type.
SAVINGS_PLAN_CURRENCIES: frozenset[str] = frozenset({"CNY", "USD", "EUR"})
STATE_ACTIVE = "active"
STATE_QUEUED = "queued"
STATE_RETIRED = "retired"
#: S3 reports ``null`` for buckets in this Region.
S3_NULL_LOCATION_REGION = "us-east-1"


def iso_datetime(day: str | date) -> str:
    """A model date as the ISO 8601 date-time the API types use (midnight UTC)."""
    text = day.isoformat() if isinstance(day, date) else str(day)
    return f"{text[:10]}T00:00:00Z"


# --- IAM ---------------------------------------------------------------------


def iam_users(estate: CanonicalEstate) -> tuple[tuple[str, AwsIamUser], ...]:
    """Every IAM user as ``(account_id, user)``, ordered by account then name."""
    rows = [(posture.account_id, user) for posture in estate.aws_identity_postures for user in posture.users]
    return tuple(sorted(rows, key=lambda row: (row[0], row[1].user_name)))


def list_user_record(user: AwsIamUser) -> dict[str, Any]:
    """The ``User`` members ``ListUsers`` returns (``UserId`` has no source: see the spec)."""
    record: dict[str, Any] = {
        "Arn": user.arn,
        "CreateDate": iso_datetime(user.user_creation_time),
        "Path": user.path,
        "UserName": user.user_name,
    }
    if user.password_last_used:
        record["PasswordLastUsed"] = iso_datetime(user.password_last_used)
    return record


def login_profile_record(user: AwsIamUser) -> dict[str, Any] | None:
    """The ``LoginProfile`` of a user, or ``None`` (the API answers ``NoSuchEntity``)."""
    if not user.password_enabled:
        return None
    return {"UserName": user.user_name}


def mfa_device_records(user: AwsIamUser) -> list[dict[str, Any]]:
    """The ``MFADevices`` of a user: one device when ``mfa_active``, else none."""
    return [{"UserName": user.user_name}] if user.mfa_active else []


# --- EKS ---------------------------------------------------------------------


def eks_clusters(estate: CanonicalEstate) -> tuple[Resource, ...]:
    """The estate's EKS clusters, ordered by account then name."""
    found = (
        r for r in estate.resources if r.resource_type == EKS_CLUSTER_TYPE and r.identity.provider == PROVIDER
    )
    return tuple(sorted(found, key=lambda r: (r.parent_scope_id, r.resource_name)))


def nodegroup_name(cluster: Resource) -> str:
    """The derived node group name (``<cluster id>-ng``), as the emulator lists it."""
    return f"{aws_resource_id(cluster.resource_type, cluster.identity.uuid)}-{NODE_GROUP_SUFFIX}"


def segments_by_resource(estate: CanonicalEstate) -> dict[str, NetworkSegment]:
    """Map ``resource_uuid`` -> the AWS network segment (VPC + subnet) of the resource's interface.

    The estate's own relation: a resource that carries a network interface sits in that
    interface's segment, whose ``segment_id``/``subnet_id`` are the ``vpc-...``/``subnet-...``
    pair every AWS surface publishes. A resource with no interface maps to nothing.
    """
    segments = {s.segment_uuid: s for s in estate.network_segments if s.provider == PROVIDER}
    return {
        interface.resource_uuid: segments[interface.segment_uuid]
        for interface in estate.network_interfaces
        if interface.segment_uuid in segments
    }


def nodegroup_record(
    cluster: Resource,
    segment: NetworkSegment | None = None,
    profile: EksNodegroupProfile | None = None,
) -> dict[str, Any]:
    """The ``Nodegroup`` members ``DescribeNodegroup`` returns for the cluster's node group.

    ``subnets`` is the subnet of the cluster's own network segment: the node group the emulator
    derives hangs off that cluster, so it runs where the cluster's interface sits. Without a
    segment the member is absent.

    With an ``EksNodegroupProfile`` (the EC2 instances of the cluster's account and region):
    ``instanceTypes`` are their distinct types, ``scalingConfig`` is the fixed size they make
    (``minSize = maxSize = desiredSize``: the estate models no autoscaling), ``capacityType`` is
    ``ON_DEMAND`` (the estate models no Spot pricing) and ``nodeRole`` is the IAM role ARN derived
    from the cluster id the same way the cluster's ``roleArn`` is. ``diskSize`` and ``amiType``
    stay out (see the spec's ``unverified``).
    """
    record: dict[str, Any] = {
        "clusterName": cluster.resource_name,
        "nodegroupName": nodegroup_name(cluster),
        "status": EKS_STATUS_ACTIVE,
    }
    if segment is not None:
        record["subnets"] = [segment.subnet_id]
    if profile is not None:
        record["instanceTypes"] = list(profile.instance_types)
        record["scalingConfig"] = {"minSize": profile.size, "maxSize": profile.size, "desiredSize": profile.size}
        record["capacityType"] = EKS_CAPACITY_TYPE
        record["nodeRole"] = (
            f"arn:aws:iam::{cluster.parent_scope_id}:role/"
            f"{aws_resource_id(cluster.resource_type, cluster.identity.uuid)}-node-role"
        )
    return record


def nodegroup_profiles(estate: CanonicalEstate) -> dict[str, EksNodegroupProfile]:
    """Map the cluster ``resource_uuid`` -> its node group profile."""
    return {profile.resource_uuid: profile for profile in estate.eks_nodegroup_profiles}


def addon_record(cluster: Resource, addon: str) -> dict[str, Any]:
    """The ``Addon`` members ``DescribeAddon`` returns for one managed add-on.

    ``addonVersion`` is the latest version the add-on's own documentation page lists for the
    cluster's Kubernetes version (``EKS_ADDON_VERSIONS``). ``serviceAccountRoleArn`` is absent:
    the estate binds no role to an add-on service account.
    """
    return {
        "addonName": addon,
        "clusterName": cluster.resource_name,
        "status": EKS_STATUS_ACTIVE,
        "addonVersion": EKS_ADDON_VERSIONS[addon],
    }


# --- Savings Plans -----------------------------------------------------------


def aws_savings_plans(estate: CanonicalEstate) -> tuple[Commitment, ...]:
    """The AWS Savings Plans of the estate, ordered by account."""
    found = (c for c in estate.commitments if c.identity.provider == PROVIDER and c.kind == "savings_plan")
    return tuple(sorted(found, key=lambda c: c.scope_id))


def savings_plan_state(commitment: Commitment, today: date) -> str:
    """The ``state`` enum value the commitment period implies at ``today``."""
    if today < commitment.period_start:
        return STATE_QUEUED
    if today > commitment.period_end:
        return STATE_RETIRED
    return STATE_ACTIVE


def savings_plan_record(commitment: Commitment, today: date, currency: str) -> dict[str, Any]:
    """The ``SavingsPlan`` members ``DescribeSavingsPlans`` returns for one plan."""
    record: dict[str, Any] = {
        "savingsPlanId": commitment.identity.uuid,
        "savingsPlanArn": f"arn:aws:savingsplans::{commitment.scope_id}:savingsplan/{commitment.identity.uuid}",
        "state": savings_plan_state(commitment, today),
    }
    if commitment.plan_type is not None:
        record["savingsPlanType"] = commitment.plan_type
    if currency in SAVINGS_PLAN_CURRENCIES:
        record["currency"] = currency
    return record


#: ``ReservedInstances.state`` values the estate asserts (the EC2 page: ``payment-pending | active |
#: payment-failed | retired | queued | queued-deleted``): a term that has begun and not ended is
#: ``active``, one that ended is ``retired`` and one that has not begun is ``queued``.
RESERVATION_STATE_ACTIVE = "active"
RESERVATION_STATE_RETIRED = "retired"
RESERVATION_STATE_QUEUED = "queued"


def aws_reservations(estate: CanonicalEstate) -> tuple[AwsReservation, ...]:
    """The AWS Reserved Instances (EC2 and RDS) of the estate, ordered by id.

    The source of ``DescribeReservedInstances`` and ``DescribeReservedDBInstances``: each carries the
    ``Commitment(kind="reservation")`` its ``RIFee`` billing lines name.
    """
    return tuple(sorted(estate.aws_reservations, key=lambda r: r.reservation_uuid))


def reservation_state(reservation: AwsReservation, today: date) -> str:
    """The state the term implies on ``today``."""
    if today < reservation.start.date():
        return RESERVATION_STATE_QUEUED
    if today >= reservation.end.date():
        return RESERVATION_STATE_RETIRED
    return RESERVATION_STATE_ACTIVE

# --- S3 ----------------------------------------------------------------------


def bucket_postures(estate: CanonicalEstate) -> tuple[AwsBucketPosture, ...]:
    """The estate's bucket postures, ordered by account then name."""
    return tuple(sorted(estate.aws_bucket_postures, key=lambda b: (b.account_id, b.bucket_name)))


def location_constraint(region_id: str) -> str | None:
    """The ``LocationConstraint`` for a bucket Region: ``None`` for ``us-east-1`` (per the page)."""
    return None if region_id == S3_NULL_LOCATION_REGION else region_id
