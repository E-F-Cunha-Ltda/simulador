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

from tools.synthetic_clouds.model.commitments import Commitment
from tools.synthetic_clouds.model.estate import CanonicalEstate
from tools.synthetic_clouds.model.iam import AwsIamUser
from tools.synthetic_clouds.model.identity import aws_resource_id
from tools.synthetic_clouds.model.network import NetworkSegment
from tools.synthetic_clouds.model.resource import Resource
from tools.synthetic_clouds.model.storage import AwsBucketPosture

PROVIDER = "aws"
EKS_CLUSTER_TYPE = "eks_cluster"
EKS_STATUS_ACTIVE = "ACTIVE"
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


def nodegroup_record(cluster: Resource, segment: NetworkSegment | None = None) -> dict[str, Any]:
    """The ``Nodegroup`` members ``DescribeNodegroup`` returns for the cluster's node group.

    ``subnets`` is the subnet of the cluster's own network segment: the node group the emulator
    derives hangs off that cluster, so it runs where the cluster's interface sits. Without a
    segment the member is absent.
    """
    record: dict[str, Any] = {
        "clusterName": cluster.resource_name,
        "nodegroupName": nodegroup_name(cluster),
        "status": EKS_STATUS_ACTIVE,
    }
    if segment is not None:
        record["subnets"] = [segment.subnet_id]
    return record


def addon_record(cluster: Resource, addon: str) -> dict[str, Any]:
    """The ``Addon`` members ``DescribeAddon`` returns for one managed add-on."""
    return {"addonName": addon, "clusterName": cluster.resource_name, "status": EKS_STATUS_ACTIVE}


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


def aws_reservations(estate: CanonicalEstate) -> tuple[Commitment, ...]:
    """The AWS reservations (EC2/RDS Reserved Instances) of the estate.

    The estate models none today (measured: only ``savings_plan`` commitments exist for AWS).
    ``DescribeReservedInstances`` / ``DescribeReservedDBInstances`` therefore answer an empty
    set, which is the truthful answer; a caller that finds a reservation here must add the
    projection (and its spec) instead of letting the empty answer become a lie.
    """
    return tuple(c for c in estate.commitments if c.identity.provider == PROVIDER and c.kind == "reservation")


# --- S3 ----------------------------------------------------------------------


def bucket_postures(estate: CanonicalEstate) -> tuple[AwsBucketPosture, ...]:
    """The estate's bucket postures, ordered by account then name."""
    return tuple(sorted(estate.aws_bucket_postures, key=lambda b: (b.account_id, b.bucket_name)))


def location_constraint(region_id: str) -> str | None:
    """The ``LocationConstraint`` for a bucket Region: ``None`` for ``us-east-1`` (per the page)."""
    return None if region_id == S3_NULL_LOCATION_REGION else region_id
