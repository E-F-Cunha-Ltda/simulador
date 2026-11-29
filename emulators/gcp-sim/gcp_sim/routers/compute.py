"""Compute Engine instance routes (Phase 6).

``GET /compute/v1/projects/{project}/aggregated/instances`` (``instances.aggregatedList``)
and ``GET /compute/v1/projects/{project}/zones/{zone}/instances`` (``instances.list``) --
one row per ``compute_instance`` resource of the estate. FinOps GCP inventory reads
the aggregated form (``resources.py (modulo do consumidor)``) and builds each row's
``resource_id`` from the zone and the instance name, so both routes here come from one row
factory and cannot disagree about an instance.

**The zone is derived, and that is the point.** The estate records a region and nothing
finer, so the zone is the resource's own ``region_id`` plus a letter chosen
deterministically from its uuid -- the derivation ``emulators/aws-sim/aws_sim/projections/ec2.py``
already uses for an availability zone. Two properties matter and both are tested: the
letter is stable across calls (a random one would make two calls about one instance
disagree, and FinOps correlates those answers across a scan), and it stays inside the
region (``us-central1-a`` starts with ``us-central1``), which is exactly the prefix
comparison that inventory client filters on.

``machineType`` is the SKU the estate bills the instance under, in the path form the same
client splits on (``zones/<zone>/machineTypes/<type>``). The map is closed: the SKU
catalog is the generator's, so an unmapped SKU is a code change upstream and the
``KeyError`` names it rather than serving a blank machine type.

``status`` is ``RUNNING`` -- the estate is a billing baseline, so a resource it bills for
exists and runs. That is the same claim the AWS sim makes for a billed instance, not a
value read off the estate.

Nothing else is emitted, and each omission is the estate's silence: no ``id`` (the estate
mints a uuid, not GCP's numeric id), no ``creationTimestamp`` (the estate asserts no
creation time, and the sim's clock would be a fabricated one), no ``networkInterfaces``,
``disks`` or ``serviceAccounts`` (the estate models no network, attachment or identity
relation, so any of those would be an invented relation, not a missing field).

The aggregated map carries one entry per zone an instance actually sits in, keyed
``zones/<zone>`` -- the key shape ``compute_v1``'s aggregated-list iterator yields. A zone
the estate places nothing in is **not** listed: ``{"instances": []}`` under it would assert
that the project has that zone and nothing running in it, which the estate never says.

A zone or project this estate does not carry selects nothing (empty ``items``) rather than
404, matching the sibling sims: the emulator answers about what it owns instead of
inventing a row for something it does not.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Query, Request
from tools.synthetic_clouds.model.estate import CanonicalEstate
from tools.synthetic_clouds.model.network import (
    GCP_FIREWALL_KIND,
    GCP_FIREWALL_LIST_KIND,
    GcpFirewallEntry,
    GcpFirewallRule,
)
from tools.synthetic_clouds.model.resource import Resource
from tools.synthetic_clouds.render import _gcp_read_api as read_api

from gcp_sim import scope
from gcp_sim.deps import clamp_page_size, require_bearer
from gcp_sim.routers import estate

router = APIRouter(tags=["compute"])

INSTANCE = "compute_instance"

#: ``sku_id`` -> the machine type it names. A closed map: the SKU catalog is the
#: generator's, so an unmapped SKU is a code change upstream and a KeyError names it.
MACHINE_TYPES_BY_SKU: dict[str, str] = {
    "gcp-ce-e2-standard-2": "e2-standard-2",
}

#: Zone letters appended to the region. GCP names zones ``<region>-<letter>``, so a
#: derived zone stays inside its region -- which is what the inventory client filters on.
ZONE_LETTERS: tuple[str, ...] = ("a", "b", "c")

#: Compute's own state vocabulary, restricted to the member a billed resource is in.
INSTANCE_STATE_RUNNING = "RUNNING"


def _zone(resource: Resource) -> str:
    """The zone the instance sits in: its region plus a letter derived from its uuid.

    Stable for a given resource and inside its region; see the module docstring for why
    both properties are load-bearing.
    """
    return read_api.zone_of(resource)


def _instance(resource: Resource) -> dict[str, Any]:
    """One ``instances`` entry for an estate instance. Fresh each call, so no aliasing."""
    zone = _zone(resource)
    return {
        "name": resource.resource_name,
        "zone": zone,
        "machineType": f"zones/{zone}/machineTypes/{MACHINE_TYPES_BY_SKU[resource.sku_id]}",
        "status": INSTANCE_STATE_RUNNING,
        "labels": dict(resource.tags),
    }


def _instances(estate_: CanonicalEstate, project_id: str) -> tuple[dict[str, Any], ...]:
    """This project's instance rows, ordered by name."""
    return tuple(
        _instance(resource) for resource in scope.resources_of_type(estate_, INSTANCE, project_id=project_id)
    )


@router.get("/compute/v1/projects/{project}/aggregated/instances")
async def aggregated_list_instances(
    project: str,
    request: Request,
    maxResults: int | None = Query(default=None),  # noqa: N803 - GCP query param casing
) -> dict[str, Any]:
    """Compute Engine ``instances.aggregatedList`` for one project (regional grouping)."""
    require_bearer(request)
    clamp_page_size(maxResults)
    items: dict[str, dict[str, list[dict[str, Any]]]] = {}
    for row in _instances(estate(request), project):
        items.setdefault(f"zones/{row['zone']}", {"instances": []})["instances"].append(row)
    return {"items": dict(sorted(items.items())), "nextPageToken": ""}


@router.get("/compute/v1/projects/{project}/zones/{zone}/instances")
async def list_instances(
    project: str,
    zone: str,
    request: Request,
    maxResults: int | None = Query(default=None),  # noqa: N803 - GCP query param casing
) -> dict[str, Any]:
    """Compute Engine ``instances.list`` for one zone of one project."""
    require_bearer(request)
    clamp_page_size(maxResults)
    return {
        "items": [row for row in _instances(estate(request), project) if row["zone"] == zone],
        "nextPageToken": "",
    }


# ── firewalls ────────────────────────────────────────────────────────────────
#
# ``GET /compute/v1/projects/{project}/global/firewalls`` (``firewalls.list``) --
# the posture the estate already models (``GcpFirewallRule``), projected per
# project. The CloudPilot security check reads this list to report a rule that
# exposes a critical port to anywhere.
#
# The rows below are the shape ``tools/synthetic_clouds/render/compute_firewalls.py``
# publishes for the same surface, member for member -- the renderer and this route
# describe ONE published contract, so they cannot disagree about a rule. The
# members the model carries no value for (``id``, ``selfLink``,
# ``creationTimestamp``, the four targeting containers) are published empty,
# which is the renderer's own rule: a documented member that never reaches the
# artifact is as unfaithful as one that carries a value nothing in the model
# supports.


def _firewall_entry(entry: GcpFirewallEntry) -> dict[str, Any]:
    """One ``allowed[]``/``denied[]`` tuple, in the published form.

    ``ports`` keeps the PUBLISHED form: a list of strings, each one an integer
    or a range (``["22"]``, ``["12345-12349"]``), and EMPTY when the rule applies
    to any port.
    """
    return {"IPProtocol": entry.ip_protocol, "ports": list(entry.ports)}


def _firewall(rule: GcpFirewallRule) -> dict[str, Any]:
    """The documented ``Firewall`` of one estate rule."""
    return {
        "allowed": [_firewall_entry(entry) for entry in rule.allowed],
        "creationTimestamp": None,
        "denied": [_firewall_entry(entry) for entry in rule.denied],
        "description": rule.description,
        "destinationRanges": list(rule.destination_ranges),
        "direction": rule.direction,
        "disabled": rule.disabled,
        "id": None,
        "kind": GCP_FIREWALL_KIND,
        "logConfig": {"enable": rule.log_enabled, "metadata": rule.log_metadata},
        "name": rule.rule_name,
        "network": rule.network_url,
        "params": {},
        "priority": rule.priority,
        "selfLink": None,
        "sourceRanges": list(rule.source_ranges),
        "sourceServiceAccounts": list(rule.source_service_accounts),
        "sourceTags": list(rule.source_tags),
        "targetServiceAccounts": list(rule.target_service_accounts),
        "targetTags": list(rule.target_tags),
    }


def _firewalls(estate_: CanonicalEstate, project_id: str) -> tuple[dict[str, Any], ...]:
    """This project's firewall rules, ordered by name.

    The order is the provider's: the list page says the results come back in
    alphabetical order by default.
    """
    rules = [rule for rule in estate_.gcp_firewall_rules if rule.scope_id == project_id]
    return tuple(_firewall(rule) for rule in sorted(rules, key=lambda rule: rule.rule_name))


@router.get("/compute/v1/projects/{project}/global/firewalls")
async def list_firewalls(
    project: str,
    request: Request,
    maxResults: int | None = Query(default=None),  # noqa: N803 - GCP query param casing
) -> dict[str, Any]:
    """Compute Engine ``firewalls.list`` for one project."""
    require_bearer(request)
    clamp_page_size(maxResults)
    return {
        "id": None,
        "items": list(_firewalls(estate(request), project)),
        "kind": GCP_FIREWALL_LIST_KIND,
        "nextPageToken": None,
        "selfLink": None,
        "warning": {},
    }


# ── disks, addresses, regionCommitments (FEAT-003) ───────────────────────────────────
#
# ``GET /compute/v1/projects/{project}/aggregated/disks`` -- ``disks.aggregatedList``, one
# ``persistent_disk`` of the estate per row, from the module the ``gcp/compute-disks-aggregated-list``
# renderer imports (``render/_gcp_read_api.py``), so the artifact and this answer agree.
# Official pages consulted 2026-11-28:
# https://docs.cloud.google.com/compute/docs/reference/rest/v1/disks/aggregatedList
#
# The three reads below answer from ``render/_gcp_read_api.py`` (the module the disk read uses):
#
# * ``addresses.aggregatedList`` -- one regional external ``Address`` per instance whose
#   ``InstanceProfile`` carries a public IP (``IN_USE``, ``users[]`` naming the instance);
# * ``globalAddresses.list`` -- empty: the estate has no global address holder (no load
#   balancer), and the status of a private-services-access range is not documented, so none is
#   asserted;
# * ``regionCommitments.aggregatedList`` -- the estate's ``GcpRegionCommitment`` rows: the
#   resource-based commitments (vCPU and memory of a machine series in a region). The estate's
#   spend-based CUDs are NOT turned into commitments: they arrive through the billing export.
#
# Official pages consulted 2026-11-28:
# https://docs.cloud.google.com/compute/docs/reference/rest/v1/addresses,
# https://docs.cloud.google.com/compute/docs/reference/rest/v1/globalAddresses and
# https://docs.cloud.google.com/compute/docs/reference/rest/v1/regionCommitments.
@router.get("/compute/v1/projects/{project}/aggregated/disks")
async def aggregated_list_disks(
    project: str,
    request: Request,
    maxResults: int | None = Query(default=None),  # noqa: N803 - GCP query param casing
) -> dict[str, Any]:
    """Compute Engine ``disks.aggregatedList`` for one project (zone grouping)."""
    require_bearer(request)
    clamp_page_size(maxResults)
    return read_api.aggregated_disks(estate(request), project)


@router.get("/compute/v1/projects/{project}/aggregated/addresses")
async def aggregated_list_addresses(
    project: str,
    request: Request,
    maxResults: int | None = Query(default=None),  # noqa: N803 - GCP query param casing
) -> dict[str, Any]:
    """``addresses.aggregatedList``: the static external addresses the estate's instances hold."""
    require_bearer(request)
    clamp_page_size(maxResults)
    return read_api.aggregated_addresses(estate(request), project)


@router.get("/compute/v1/projects/{project}/global/addresses")
async def list_global_addresses(
    project: str,
    request: Request,
    maxResults: int | None = Query(default=None),  # noqa: N803 - GCP query param casing
) -> dict[str, Any]:
    """``globalAddresses.list``: empty, the estate has no global address holder."""
    require_bearer(request)
    clamp_page_size(maxResults)
    return read_api.global_addresses(estate(request), project)


@router.get("/compute/v1/projects/{project}/aggregated/commitments")
async def aggregated_list_region_commitments(
    project: str,
    request: Request,
    maxResults: int | None = Query(default=None),  # noqa: N803 - GCP query param casing
) -> dict[str, Any]:
    """``regionCommitments.aggregatedList``: the estate's resource-based commitments."""
    require_bearer(request)
    clamp_page_size(maxResults)
    return read_api.aggregated_commitments(estate(request), project)
