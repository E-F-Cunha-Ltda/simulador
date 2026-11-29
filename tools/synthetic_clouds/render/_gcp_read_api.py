"""GCP read-API projections shared by the renderers and the gcp-sim emulator (FEAT-003).

``compute.disks.aggregatedList`` and ``sqladmin.instances.list`` answer, in the emulator and in
the artifact, from the SAME functions here, so the file and the live answer cannot disagree
(the pattern ``_aws_read_api`` set for the AWS reads).

Only members the estate can source are emitted. ``Disk.sizeGb`` and ``Disk.users`` come from the
estate's ``DiskProfile`` (``model/attachment.py``): the capacity, and the instance the disk is
attached to -- which also fixes the disk's zone, because a disk attaches only inside its own zone.
A disk with no profile gets neither, and an absent ``users`` is the estate's silence, not a claim
that the disk is unattached; a profile with no instance gets ``sizeGb`` and no ``users``, which is
how the API itself lists a disk nobody uses. ``DatabaseInstance.databaseVersion`` and
``settings.tier`` come from the estate's ``SqlInstanceProfile`` (closed sets of documented values,
chosen by the hash of the instance uuid); the other ``settings`` members are ``unverified`` in the
spec and absent here.

Official pages consulted 2026-11-28 (documentation, not the discovery endpoints):
https://docs.cloud.google.com/compute/docs/reference/rest/v1/disks/aggregatedList,
https://docs.cloud.google.com/compute/docs/reference/rest/v1/disks and
https://docs.cloud.google.com/sql/docs/mysql/admin-api/rest/v1beta4/instances/list.
"""
from __future__ import annotations

import hashlib
from datetime import date
from typing import Any

from tools.synthetic_clouds.model.attachment import DiskProfile
from tools.synthetic_clouds.model.commitments import GcpRegionCommitment
from tools.synthetic_clouds.model.estate import CanonicalEstate
from tools.synthetic_clouds.model.resource import Resource
from tools.synthetic_clouds.model.service_config import SqlInstanceProfile

PROVIDER = "gcp"
DISK = "persistent_disk"
CLOUD_SQL = "cloud_sql"

#: Zone letters appended to the region (same derivation ``compute_instance`` uses).
ZONE_LETTERS: tuple[str, ...] = ("a", "b", "c")

#: ``sku_id`` -> the disk type it names. A closed map: the SKU catalog is the generator's, so
#: an unmapped SKU is a code change upstream and the ``KeyError`` names it.
DISK_TYPE_BY_SKU: dict[str, str] = {"gcp-pd-ssd": "pd-ssd"}

#: ``Disk.status`` enum member for a disk the estate bills (it exists and is usable). The page
#: lists CREATING, DELETING, FAILED, READY, RESTORING, UNAVAILABLE; the estate models no
#: intermediate state, the same reading ``compute_instance`` gets ``RUNNING``.
DISK_STATUS_READY = "READY"
#: ``DatabaseInstance.state`` enum member for a billed instance (``RUNNABLE``: running, or
#: stopped by its owner).
SQL_STATE_RUNNABLE = "RUNNABLE"

DISK_KIND = "compute#disk"
DISK_AGGREGATED_LIST_KIND = "compute#diskAggregatedList"
SQL_INSTANCE_KIND = "sql#instance"
SQL_INSTANCES_LIST_KIND = "sql#instancesList"


def resources_of(estate: CanonicalEstate, resource_type: str, project_id: str | None = None) -> tuple[Resource, ...]:
    """This provider's resources of one type, ordered by name, optionally of one project."""
    return tuple(
        sorted(
            (
                r
                for r in estate.resources
                if r.identity.provider == PROVIDER
                and r.resource_type == resource_type
                and (project_id is None or r.parent_scope_id == project_id)
            ),
            key=lambda r: r.resource_name,
        )
    )


def project_ids(estate: CanonicalEstate, resource_type: str) -> tuple[str, ...]:
    """The projects that own at least one resource of ``resource_type``, sorted."""
    return tuple(sorted({r.parent_scope_id for r in resources_of(estate, resource_type)}))


def zone_of(resource: Resource) -> str:
    """The zone: the resource's region plus a letter derived from its uuid (stable, in-region)."""
    digest = hashlib.sha256(f"{resource.identity.uuid}:zone".encode()).hexdigest()
    return f"{resource.region_id}-{ZONE_LETTERS[int(digest[:8], 16) % len(ZONE_LETTERS)]}"


def disk_zone(resource: Resource, instance: Resource | None) -> str:
    """The zone of a disk: its instance's when attached (a disk attaches inside its own zone)."""
    return zone_of(instance if instance is not None else resource)


def disk_row(
    resource: Resource,
    profile: DiskProfile | None = None,
    instance: Resource | None = None,
) -> dict[str, Any]:
    """One ``Disk`` of an estate ``persistent_disk``.

    ``sizeGb`` is the int64-as-string the discovery format writes, ``users`` the documented
    ``projects/<project>/zones/<zone>/instances/<instance>`` link of the attached instance.
    """
    zone = disk_zone(resource, instance)
    row: dict[str, Any] = {
        "kind": DISK_KIND,
        "name": resource.resource_name,
        "type": f"zones/{zone}/diskTypes/{DISK_TYPE_BY_SKU[resource.sku_id]}",
        "status": DISK_STATUS_READY,
        "labels": dict(resource.tags),
    }
    if profile is not None and profile.size_gb is not None:
        row["sizeGb"] = str(profile.size_gb)
    if instance is not None:
        row["users"] = [f"projects/{instance.parent_scope_id}/zones/{zone}/instances/{instance.resource_name}"]
    return row


def aggregated_disks(estate: CanonicalEstate, project_id: str) -> dict[str, Any]:
    """``disks.aggregatedList`` of one project: ``items`` keyed ``zones/<zone>``, empty zones absent."""
    items: dict[str, dict[str, list[dict[str, Any]]]] = {}
    profiles = {profile.resource_uuid: profile for profile in estate.disk_profiles}
    compute = {r.identity.uuid: r for r in resources_of(estate, "compute_instance")}
    for resource in resources_of(estate, DISK, project_id):
        profile = profiles.get(resource.identity.uuid)
        instance = compute.get(profile.instance_uuid) if profile is not None and profile.instance_uuid else None
        zone = disk_zone(resource, instance)
        items.setdefault(f"zones/{zone}", {"disks": []})["disks"].append(disk_row(resource, profile, instance))
    return {
        "kind": DISK_AGGREGATED_LIST_KIND,
        "items": dict(sorted(items.items())),
        "nextPageToken": "",
    }


def sql_instance_row(resource: Resource, profile: SqlInstanceProfile | None = None) -> dict[str, Any]:
    """One ``DatabaseInstance`` of an estate ``cloud_sql``.

    ``databaseVersion`` and ``settings.tier`` come from the estate's ``SqlInstanceProfile``
    (``model/service_config.py``); an instance with no profile states neither.
    """
    row: dict[str, Any] = {
        "kind": SQL_INSTANCE_KIND,
        "name": resource.resource_name,
        "project": resource.parent_scope_id,
        "region": resource.region_id,
        "state": SQL_STATE_RUNNABLE,
    }
    if profile is not None:
        row["databaseVersion"] = profile.database_version
        row["settings"] = {"tier": profile.tier}
    return row


def sql_instances_list(estate: CanonicalEstate, project_id: str) -> dict[str, Any]:
    """``instances.list`` of one project (``InstancesListResponse``)."""
    profiles = {profile.resource_uuid: profile for profile in estate.sql_profiles}
    return {
        "kind": SQL_INSTANCES_LIST_KIND,
        "items": [
            sql_instance_row(r, profiles.get(r.identity.uuid)) for r in resources_of(estate, CLOUD_SQL, project_id)
        ],
    }

# --- Compute addresses and regional commitments (phase 3, block 1) --------------------------
#
# ``addresses.aggregatedList`` and ``regionCommitments.aggregatedList`` answer, in the emulator,
# from the functions below. Official pages consulted 2026-11-28 (documentation, not discovery):
# https://docs.cloud.google.com/compute/docs/reference/rest/v1/addresses (``Address``: ``address``,
# ``status`` RESERVING | RESERVED | IN_USE, ``users[]``, ``addressType`` INTERNAL | EXTERNAL,
# ``ipVersion`` IPV4 | IPV6, ``region`` and ``selfLink`` URLs) and
# https://docs.cloud.google.com/compute/docs/reference/rest/v1/regionCommitments (``Commitment``:
# ``status`` NOT_YET_ACTIVE | ACTIVE | EXPIRED, ``plan`` TWELVE_MONTH | THIRTY_SIX_MONTH,
# ``category`` MACHINE | LICENSE, ``type`` the machine series, ``resources[]`` with ``type`` VCPU |
# MEMORY | LOCAL_SSD | ACCELERATOR and ``amount`` an int64 string; memory is in MB).
#
# Not emitted (the estate does not say): ``id``, ``creationTimestamp``, ``networkTier`` and
# ``labels`` of an address; ``id``, ``creationTimestamp``, ``reservations[]`` and ``autoRenew`` of a
# commitment. Global addresses stay empty: the estate has no load balancer or other global
# address holder, and the status of a private-services-access range is not documented.
COMPUTE_API = "https://www.googleapis.com/compute/v1"
ADDRESS_KIND = "compute#address"
ADDRESS_AGGREGATED_LIST_KIND = "compute#addressAggregatedList"
ADDRESS_LIST_KIND = "compute#addressList"
COMMITMENT_KIND = "compute#commitment"
COMMITMENT_AGGREGATED_LIST_KIND = "compute#commitmentAggregatedList"
ADDRESS_STATUS_IN_USE = "IN_USE"
ADDRESS_TYPE_EXTERNAL = "EXTERNAL"
IP_VERSION_V4 = "IPV4"
COMMITMENT_CATEGORY_MACHINE = "MACHINE"
COMMITMENT_STATUS_NOT_YET_ACTIVE = "NOT_YET_ACTIVE"
COMMITMENT_STATUS_ACTIVE = "ACTIVE"
COMMITMENT_STATUS_EXPIRED = "EXPIRED"


def _rfc1035(value: str) -> str:
    """``value`` as an RFC1035 resource name (``[a-z]([-a-z0-9]*[a-z0-9])?``): lowercase, dashed."""
    slug = "".join(ch if ch.isalnum() and ch.isascii() else "-" for ch in value.lower()).strip("-")
    return slug if slug[:1].isalpha() else f"r-{slug}"


def address_name(instance: Resource) -> str:
    """The name of the static address an instance holds: its own name, as RFC1035, plus ``-ip``."""
    return f"{_rfc1035(instance.resource_name)}-ip"


def address_row(instance: Resource, address: str) -> dict[str, Any]:
    """One regional external ``Address`` held (``IN_USE``) by an estate instance."""
    name = address_name(instance)
    region_url = f"{COMPUTE_API}/projects/{instance.parent_scope_id}/regions/{instance.region_id}"
    zone = zone_of(instance)
    return {
        "kind": ADDRESS_KIND,
        "name": name,
        "address": address,
        "addressType": ADDRESS_TYPE_EXTERNAL,
        "ipVersion": IP_VERSION_V4,
        "status": ADDRESS_STATUS_IN_USE,
        "region": region_url,
        "selfLink": f"{region_url}/addresses/{name}",
        "users": [
            f"{COMPUTE_API}/projects/{instance.parent_scope_id}/zones/{zone}/instances/{instance.resource_name}"
        ],
    }


def aggregated_addresses(estate: CanonicalEstate, project_id: str) -> dict[str, Any]:
    """``addresses.aggregatedList`` of one project: ``items`` keyed ``regions/<region>``.

    One static external address per instance of the project whose ``InstanceProfile`` carries a
    public IP (the address IS that IP); an instance with none has no address resource, and a region
    with no address is absent from ``items``.
    """
    profiles = {profile.resource_uuid: profile for profile in estate.instance_profiles}
    items: dict[str, dict[str, list[dict[str, Any]]]] = {}
    for instance in resources_of(estate, "compute_instance", project_id):
        profile = profiles.get(instance.identity.uuid)
        if profile is None or profile.public_ip is None:
            continue
        items.setdefault(f"regions/{instance.region_id}", {"addresses": []})["addresses"].append(
            address_row(instance, profile.public_ip)
        )
    for entry in items.values():
        entry["addresses"].sort(key=lambda row: row["name"])
    return {"kind": ADDRESS_AGGREGATED_LIST_KIND, "items": dict(sorted(items.items())), "nextPageToken": ""}


def global_addresses(estate: CanonicalEstate, project_id: str) -> dict[str, Any]:
    """``globalAddresses.list`` of one project: empty, the estate has no global address holder."""
    return {"kind": ADDRESS_LIST_KIND, "items": [], "nextPageToken": ""}


def commitment_status(commitment: GcpRegionCommitment, today: date) -> str:
    """The ``Commitment.status`` the term implies on ``today``."""
    if today < commitment.start:
        return COMMITMENT_STATUS_NOT_YET_ACTIVE
    if today >= commitment.end:
        return COMMITMENT_STATUS_EXPIRED
    return COMMITMENT_STATUS_ACTIVE


def commitment_name(commitment: GcpRegionCommitment) -> str:
    """The commitment's RFC1035 name: region, series and a 4-hex suffix of its id (unique per project)."""
    return _rfc1035(f"commitment-{commitment.region_id}-{commitment.machine_series}-{commitment.commitment_uuid[:4]}")


def commitment_row(commitment: GcpRegionCommitment, today: date) -> dict[str, Any]:
    """One regional resource-based ``Commitment`` sizing the project's instances of one series."""
    name = commitment_name(commitment)
    region_url = f"{COMPUTE_API}/projects/{commitment.scope_id}/regions/{commitment.region_id}"
    return {
        "kind": COMMITMENT_KIND,
        "name": name,
        "region": region_url,
        "selfLink": f"{region_url}/commitments/{name}",
        "status": commitment_status(commitment, today),
        "plan": commitment.plan,
        "startTimestamp": f"{commitment.start.isoformat()}T00:00:00.000Z",
        "endTimestamp": f"{commitment.end.isoformat()}T00:00:00.000Z",
        "category": COMMITMENT_CATEGORY_MACHINE,
        "type": commitment.machine_series,
        "resources": [
            {"type": "VCPU", "amount": str(commitment.vcpus)},
            {"type": "MEMORY", "amount": str(commitment.memory_mb)},
        ],
    }


def aggregated_commitments(estate: CanonicalEstate, project_id: str) -> dict[str, Any]:
    """``regionCommitments.aggregatedList`` of one project: ``items`` keyed ``regions/<region>``."""
    items: dict[str, dict[str, list[dict[str, Any]]]] = {}
    for commitment in sorted(estate.gcp_region_commitments, key=lambda c: (c.region_id, commitment_name(c))):
        if commitment.scope_id != project_id:
            continue
        items.setdefault(f"regions/{commitment.region_id}", {"commitments": []})["commitments"].append(
            commitment_row(commitment, estate.sim_now)
        )
    return {"kind": COMMITMENT_AGGREGATED_LIST_KIND, "items": dict(sorted(items.items())), "nextPageToken": ""}
