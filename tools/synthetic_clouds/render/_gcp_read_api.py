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
from typing import Any

from tools.synthetic_clouds.model.attachment import DiskProfile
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
