"""The RDS projection: ``DescribeDBInstances`` over the estate's RDS resources.

The estate records a **cost basis**, not a database configuration: ``sku_id`` names the
instance family and size (``aws-rds-db-m5-lg``) and nothing else describes the instance.
So the instance class is READ out of the SKU, and the attributes the model cannot carry
at all — engine, engine version, storage size, multi-AZ — are picked from small
AWS-native catalogs keyed on the resource's own uuid. The key is the point: a random or
clock-derived choice would make two calls for the same instance disagree, and FinOps
correlates those answers across a scan (and against the tagging API's ARNs).

What is deliberately **not** emitted:

* ``InstanceCreateTime`` comes from the resource's earliest billed day, the only
  timestamp the estate asserts about a resource, and is omitted for a resource the
  estate has never billed rather than filled with the sim's clock.
* ``VpcSecurityGroups`` / ``DBSubnetGroup`` are omitted: the estate models no VPC
  topology, and attaching "the account's security groups" to an instance would be a
  claim the model does not make.
* ``Filters`` is not applied — the emulator refuses it in ``api/rds.py`` instead, because
  a filter answered with unfiltered rows is worse than a refusal.

An identifier is the resource's own **derived AWS id** (``aws_sim.ids.resource_id`` — see
that module for why a scope-free id cannot be the name), so it is unique across the estate
even though one endpoint serves every account, and ``DBInstanceArn`` is built from that same
value: the id ``DescribeDBInstances`` answers, the ``DBInstanceIdentifier`` dimension the
CloudWatch shim keys this instance's CPU series by, and the ``ResourceARN`` the tagging API
reports are one value. The estate's ``resource_name`` stays what it is — the resource's
display name, projected as FOCUS ``ResourceName`` and not as an identifier.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from tools.synthetic_clouds.model.commitments import AwsReservation
from tools.synthetic_clouds.model.estate import CanonicalEstate
from tools.synthetic_clouds.model.resource import Resource
from tools.synthetic_clouds.model.signals import observation_instant
from tools.synthetic_clouds.model.telemetry import RDS_ENGINES, dbi_resource_id, rds_engine_of
from tools.synthetic_clouds.render import _aws_read_api as read_api

from aws_sim import arns, ids, scope

RESOURCE_TYPE = "rds_instance"

STATUS_AVAILABLE = "available"
STORAGE_TYPE = "gp3"

#: ``sku_id`` -> the instance class it names. A closed map: the SKU catalog is the
#: generator's, so an unmapped SKU is a code change upstream, and a KeyError names it.
CLASSES_BY_SKU: dict[str, str] = {
    "aws-rds-db-m5-lg": "db.m5.large",
}

#: engine, engine version, listening port (the catalog lives in the model so the telemetry agrees).
ENGINES: tuple[tuple[str, str, int], ...] = RDS_ENGINES

ALLOCATED_STORAGE_GB: tuple[int, ...] = (20, 100, 200)
#: ``PerformanceInsightsRetentionPeriod`` valid values: 7, month*31 (1-23 months) or 731; 7 is the default.
PI_RETENTION_DAYS = 7
#: ``DatabaseInsightsMode`` valid values: ``standard | advanced``.
DATABASE_INSIGHTS_MODE = "standard"


def _bucket(key: str, count: int) -> int:
    """A stable catalog index for ``key`` (a resource uuid or a uuid-derived key)."""
    return int(arns.stable_digest(key, 8), 16) % count


def engine_of(resource: Resource) -> tuple[str, str, int]:
    """(engine, engine version, port) of an estate RDS resource: a stable pick from :data:`ENGINES`."""
    return rds_engine_of(resource.identity.uuid)


def multi_az_of(resource: Resource) -> bool:
    """Whether the estate RDS resource is a Multi-AZ deployment (a stable pick of its uuid)."""
    return _bucket(f"{resource.identity.uuid}:multiaz", 2) == 0


def _instance(resource: Resource, created: datetime | None) -> dict[str, Any]:
    """One ``DBInstances`` entry for an estate RDS resource."""
    uuid = resource.identity.uuid
    identifier = ids.resource_id(resource)
    engine, engine_version, port = engine_of(resource)
    endpoint_host = f"{identifier}.{resource.region_id}.rds.amazonaws.com"
    row: dict[str, Any] = {
        "DBInstanceIdentifier": identifier,
        "DBInstanceArn": arns.resource_arn(resource),
        "DBInstanceClass": CLASSES_BY_SKU[resource.sku_id],
        "Engine": engine,
        "EngineVersion": engine_version,
        "DBInstanceStatus": STATUS_AVAILABLE,
        "AvailabilityZone": f"{resource.region_id}a",
        "Endpoint": {"Address": endpoint_host, "Port": port},
        "AllocatedStorage": ALLOCATED_STORAGE_GB[_bucket(f"{uuid}:storage", len(ALLOCATED_STORAGE_GB))],
        "StorageType": STORAGE_TYPE,
        "StorageEncrypted": True,
        "MultiAZ": multi_az_of(resource),
        "PubliclyAccessible": False,
        "DeletionProtection": False,
        # Phase 3 / Block 4: Performance Insights is enabled on every estate instance (standard Database Insights
        # mode, the default 7 days of retention); Enhanced Monitoring is off. Page consulted 2026-11-29:
        # https://docs.aws.amazon.com/AmazonRDS/latest/APIReference/API_DBInstance.html
        "DbiResourceId": dbi_resource_id(uuid),
        "PerformanceInsightsEnabled": True,
        "PerformanceInsightsRetentionPeriod": PI_RETENTION_DAYS,
        "DatabaseInsightsMode": DATABASE_INSIGHTS_MODE,
        "MonitoringInterval": 0,
        "TagList": [{"Key": key, "Value": value} for key, value in resource.tags],
    }
    if created is not None:
        row["InstanceCreateTime"] = created
    return row


def instances(estate: CanonicalEstate) -> tuple[dict[str, Any], ...]:
    """Every RDS instance the estate carries, ordered by identifier."""
    first_charge = scope.first_charge(estate)
    rows = [
        _instance(resource, first_charge.get(resource.identity.uuid))
        for resource in scope.resources(estate)
        if resource.resource_type == RESOURCE_TYPE
    ]
    return tuple(sorted(rows, key=lambda row: row["DBInstanceIdentifier"]))


def find(estate: CanonicalEstate, identifier: str) -> dict[str, Any] | None:
    """Resolve one instance by its identifier, or ``None``."""
    return next((row for row in instances(estate) if row["DBInstanceIdentifier"] == identifier), None)

#: ``ReservedDBInstance.ProductDescription`` of a reservation, by the engine of the covered instance.
#: The RDS page documents the member as free text and shows ``mysql`` in its sample response; the
#: PostgreSQL and Aurora spellings follow the engine identifiers ``CreateDBInstance`` documents and
#: are ``unverified`` as a closed vocabulary (the page publishes none).
PRODUCT_DESCRIPTION_BY_ENGINE: dict[str, str] = {
    "postgres": "postgresql",
    "mysql": "mysql",
    "aurora-postgresql": "aurora-postgresql",
}
RECURRING_CHARGE_FREQUENCY = "Hourly"
RESERVED_STATE_ACTIVE = "active"
CURRENCY_USD = "USD"


def _reserved_db_instance(
    reservation: AwsReservation, resource: Resource, state: str, currency: str
) -> dict[str, Any]:
    """One ``ReservedDBInstances`` entry: the reservation of ONE estate RDS instance (No Upfront)."""
    engine, _version, _port = engine_of(resource)
    row: dict[str, Any] = {
        "ReservedDBInstanceId": reservation.reservation_uuid,
        "DBInstanceClass": CLASSES_BY_SKU[reservation.sku_id],
        "StartTime": reservation.start,
        "Duration": reservation.duration_seconds,
        "FixedPrice": 0.0,
        "UsagePrice": 0.0,
        "DBInstanceCount": reservation.count,
        "ProductDescription": PRODUCT_DESCRIPTION_BY_ENGINE[engine],
        "OfferingType": reservation.offering_type,
        "MultiAZ": multi_az_of(resource),
        "State": state,
        "RecurringCharges": [
            {
                "RecurringChargeAmount": float(reservation.hourly_recurring_amount),
                "RecurringChargeFrequency": RECURRING_CHARGE_FREQUENCY,
            }
        ],
    }
    if currency == CURRENCY_USD:
        row["CurrencyCode"] = CURRENCY_USD
    return row


def reserved_db_instances(estate: CanonicalEstate, reservation_id: str | None = None) -> tuple[dict[str, Any], ...]:
    """``DescribeReservedDBInstances`` -- the estate's RDS Reserved Instances, ordered by id.

    Official pages consulted 2026-11-28: ``API_ReservedDBInstance`` (the members above; ``State`` is
    a free string and ``OfferingType`` is ``Partial Upfront | All Upfront | No Upfront`` per
    ``API_DescribeReservedDBInstances``, whose sample response shows ``State`` ``active``) and
    ``API_RecurringCharge`` (``RecurringChargeAmount``, ``RecurringChargeFrequency``). The members
    ``ReservedDBInstancesOfferingId``, ``ReservedDBInstanceArn`` and ``LeaseId`` are not emitted: the
    estate holds no offering catalogue or lease, and the ARN's reservation segment is not published.
    """
    by_uuid = {resource.identity.uuid: resource for resource in scope.resources(estate)}
    today = estate.sim_now
    rows = []
    for reservation in read_api.aws_reservations(estate):
        if reservation.service != "rds" or (reservation_id and reservation.reservation_uuid != reservation_id):
            continue
        resource = by_uuid[reservation.resource_uuids[0]]
        state = RESERVED_STATE_ACTIVE if read_api.reservation_state(reservation, today) == "active" else "retired"
        rows.append(_reserved_db_instance(reservation, resource, state, estate.currency))
    return tuple(sorted(rows, key=lambda row: row["ReservedDBInstanceId"]))

# --- DescribeDBClusters / DescribeEvents (Phase 3, Block 4) -------------------------------------------------------

#: ``DescribeEvents`` ``SourceType`` / ``Event.SourceType`` valid values (API_DescribeEvents / API_Event, 2026-11-29).
EVENT_SOURCE_TYPES: frozenset[str] = frozenset(
    {
        "db-instance",
        "db-parameter-group",
        "db-security-group",
        "db-snapshot",
        "db-cluster",
        "db-cluster-snapshot",
        "custom-engine-version",
        "db-proxy",
        "blue-green-deployment",
        "db-shard-group",
        "zero-etl",
    }
)
#: ``DescribeEvents`` returns events "for the past 14 days"; ``Duration`` defaults to 60 minutes.
EVENT_RETENTION = timedelta(days=14)
EVENT_DEFAULT_DURATION_MINUTES = 60
#: The one event the estate has a time for: RDS-EVENT-0005, category ``creation``, message "DB instance created."
#: (https://docs.aws.amazon.com/AmazonRDS/latest/UserGuide/USER_Events.Messages.html, 2026-11-29), dated at the
#: instance's creation time (its earliest billed day).
CREATION_EVENT_MESSAGE = "DB instance created."
CREATION_EVENT_CATEGORIES = ["creation"]


def clusters(estate: CanonicalEstate) -> tuple[dict[str, Any], ...]:
    """``DescribeDBClusters``: the estate models no DB cluster (every instance is standalone), so none is listed.

    An Aurora-engine instance therefore carries no ``DBClusterIdentifier`` either; the estate does not invent a cluster
    to give it one.
    """
    return ()


def events(
    estate: CanonicalEstate,
    *,
    source_type: str | None,
    source_identifier: str | None,
    start: datetime | None,
    end: datetime | None,
    duration_minutes: int | None,
) -> tuple[dict[str, Any], ...]:
    """The ``Events`` of ``DescribeEvents``, newest last, for the window the request names.

    The window is ``[StartTime, EndTime]`` when both are given, else the last ``Duration`` minutes (default 60) up to
    ``EndTime`` or the estate's observation instant, and never older than the 14-day retention before that instant.
    """
    now = observation_instant(estate.sim_now)
    window_end = end or now
    window_start = start or window_end - timedelta(minutes=duration_minutes or EVENT_DEFAULT_DURATION_MINUTES)
    window_start = max(window_start, now - EVENT_RETENTION)
    if source_type not in (None, "db-instance"):
        return ()
    rows = []
    for row in instances(estate):
        created = row.get("InstanceCreateTime")
        if created is None or not (window_start <= created <= window_end):
            continue
        if source_identifier and row["DBInstanceIdentifier"] != source_identifier:
            continue
        rows.append(
            {
                "SourceIdentifier": row["DBInstanceIdentifier"],
                "SourceType": "db-instance",
                "Message": CREATION_EVENT_MESSAGE,
                "EventCategories": list(CREATION_EVENT_CATEGORIES),
                "Date": created,
                "SourceArn": row["DBInstanceArn"],
            }
        )
    return tuple(sorted(rows, key=lambda r: (r["Date"], r["SourceIdentifier"])))
