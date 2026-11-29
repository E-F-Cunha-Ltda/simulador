"""FEAT-003 / phase 3 block 1 reads: disks, Cloud SQL, static addresses and regional commitments from the estate.

Official pages consulted 2026-11-28 (see the specs ``compute-disks-aggregated-list`` and
``sqladmin-instances-list``). The disk/SQL answers come from ``render/_gcp_read_api.py`` -- the
module the renderers import -- so the roster checked here is the estate's own.
"""
from __future__ import annotations

import re

import pytest
from fastapi.testclient import TestClient

from gcp_sim import scope
from gcp_sim.estate import load_estate
from tools.synthetic_clouds.render import _gcp_read_api as read_api

_AUTH = {"Authorization": "Bearer synthetic-token"}


def _project_with(resource_type: str) -> str:
    estate = load_estate()
    owned = sorted({r.parent_scope_id for r in scope.resources_of_type(estate, resource_type)})
    assert owned, f"the small estate has no {resource_type}"
    return owned[0]


def test_aggregated_disks_serve_the_estates_persistent_disks(client: TestClient) -> None:
    estate = load_estate()
    project = _project_with("persistent_disk")
    resp = client.get(f"/compute/v1/projects/{project}/aggregated/disks", headers=_AUTH)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["kind"] == "compute#diskAggregatedList"
    disks = [d for scoped in body["items"].values() for d in scoped["disks"]]
    expected = sorted(r.resource_name for r in scope.resources_of_type(estate, "persistent_disk", project_id=project))
    assert sorted(d["name"] for d in disks) == expected
    for key, scoped in body["items"].items():
        assert key.startswith("zones/")
        zone = key.split("/", 1)[1]
        assert all(d["type"].startswith(f"zones/{zone}/diskTypes/") for d in scoped["disks"])
        assert scoped["disks"], "an empty zone must not be listed"


def test_aggregated_disks_carry_the_capacity_and_the_attached_instance(client: TestClient) -> None:
    """``sizeGb`` and ``users`` come from the estate's ``DiskProfile`` (``model/attachment.py``)."""
    estate = load_estate()
    project = _project_with("persistent_disk")
    body = client.get(f"/compute/v1/projects/{project}/aggregated/disks", headers=_AUTH).json()
    profiles = {p.resource_uuid: p for p in estate.disk_profiles}
    by_uuid = {r.identity.uuid: r for r in estate.resources}
    disks = {r.resource_name: r for r in scope.resources_of_type(estate, "persistent_disk", project_id=project)}
    attached = unattached = 0
    for key, scoped in body["items"].items():
        zone = key.split("/", 1)[1]
        for disk in scoped["disks"]:
            profile = profiles[disks[disk["name"]].identity.uuid]
            assert disk["sizeGb"] == str(profile.size_gb), "int64 is written as a string"
            if profile.instance_uuid is None:
                unattached += 1
                assert "users" not in disk, "the API omits users on a disk nobody uses"
                continue
            attached += 1
            instance = by_uuid[profile.instance_uuid]
            assert disk["users"] == [f"projects/{project}/zones/{zone}/instances/{instance.resource_name}"]
            # a disk attaches only inside its own zone, and the instance route says which one
            assert zone == read_api.zone_of(instance)
    assert attached and unattached, "the estate exercises both the attached and the unattached disk"
    for scoped in body["items"].values():
        for disk in scoped["disks"]:
            assert not {"selfLink", "id", "creationTimestamp"} & set(disk)
def test_unknown_project_selects_nothing(client: TestClient) -> None:
    body = client.get("/compute/v1/projects/no-such-project/aggregated/disks", headers=_AUTH).json()
    assert body["items"] == {}
    sql = client.get("/sql/v1beta4/projects/no-such-project/instances", headers=_AUTH).json()
    assert sql["items"] == []


def test_cloud_sql_instances_list_serves_the_estates_instances(client: TestClient) -> None:
    estate = load_estate()
    project = _project_with("cloud_sql")
    resp = client.get(f"/sql/v1beta4/projects/{project}/instances", headers=_AUTH)
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["kind"] == "sql#instancesList"
    by_name = {r.resource_name: r for r in scope.resources_of_type(estate, "cloud_sql", project_id=project)}
    profiles = {p.resource_uuid: p for p in estate.sql_profiles}
    assert sorted(i["name"] for i in body["items"]) == sorted(by_name)
    for item in body["items"]:
        assert item["kind"] == "sql#instance"
        assert item["project"] == project
        assert item["region"] == by_name[item["name"]].region_id
        assert item["state"] == "RUNNABLE"
        profile = profiles[by_name[item["name"]].identity.uuid]
        assert item["databaseVersion"] == profile.database_version
        assert item["settings"] == {"tier": profile.tier}
        assert "selfLink" not in item


#: Documented enum sets (``Address`` and ``Commitment`` REST pages, consulted 2026-11-28). The estate
#: emits a subset, never a member outside them.
_ADDRESS_STATUSES = {"RESERVING", "RESERVED", "IN_USE"}
_ADDRESS_TYPES = {"INTERNAL", "EXTERNAL"}
_IP_VERSIONS = {"IPV4", "IPV6"}
_COMMITMENT_STATUSES = {"NOT_YET_ACTIVE", "ACTIVE", "EXPIRED"}
_COMMITMENT_PLANS = {"TWELVE_MONTH", "THIRTY_SIX_MONTH"}
_COMMITMENT_CATEGORIES = {"MACHINE", "LICENSE"}
_COMMITMENT_RESOURCE_TYPES = {"VCPU", "MEMORY", "LOCAL_SSD", "ACCELERATOR"}
_COMMITMENT_TYPES = {
    "ACCELERATOR_OPTIMIZED", "ACCELERATOR_OPTIMIZED_A3", "ACCELERATOR_OPTIMIZED_A3_MEGA", "COMPUTE_OPTIMIZED",
    "COMPUTE_OPTIMIZED_C2D", "COMPUTE_OPTIMIZED_C3", "COMPUTE_OPTIMIZED_C3D", "COMPUTE_OPTIMIZED_H3",
    "GENERAL_PURPOSE", "GENERAL_PURPOSE_C4", "GENERAL_PURPOSE_E2", "GENERAL_PURPOSE_N2", "GENERAL_PURPOSE_N2D",
    "GENERAL_PURPOSE_N4", "GENERAL_PURPOSE_T2D", "GRAPHICS_OPTIMIZED", "GRAPHICS_OPTIMIZED_G4",
    "GRAPHICS_OPTIMIZED_G4_VGPU", "MEMORY_OPTIMIZED", "MEMORY_OPTIMIZED_M3", "MEMORY_OPTIMIZED_X4",
    "STORAGE_OPTIMIZED_Z3", "STORAGE_OPTIMIZED_Z4DS", "STORAGE_OPTIMIZED_Z4DH", "STORAGE_OPTIMIZED_Z4D4T",
    "STORAGE_OPTIMIZED_Z4M",
}  # fmt: skip
_RFC1035 = re.compile(r"^[a-z]([-a-z0-9]*[a-z0-9])?$")


def _aggregated_rows(client: TestClient, path: str, key: str) -> list[tuple[str, str, dict]]:
    """``(project, scope key, row)`` for every project of the estate."""
    out: list[tuple[str, str, dict]] = []
    for project in client.get("/v1/projects", headers=_AUTH).json()["projects"]:
        body = client.get(path.format(p=project["projectId"]), headers=_AUTH).json()
        for scope_key, entry in body["items"].items():
            out.extend((project["projectId"], scope_key, row) for row in entry[key])
    return out


def test_aggregated_addresses_are_the_static_ips_of_the_estates_instances(client: TestClient) -> None:
    estate = load_estate()
    profiles = {p.resource_uuid: p for p in estate.instance_profiles}
    expected = {
        (r.parent_scope_id, profiles[r.identity.uuid].public_ip)
        for r in scope.resources_of_type(estate, "compute_instance")
        if r.identity.uuid in profiles and profiles[r.identity.uuid].public_ip
    }
    rows = _aggregated_rows(client, "/compute/v1/projects/{p}/aggregated/addresses", "addresses")
    assert expected and {(project, row["address"]) for project, _key, row in rows} == expected
    names = set()
    for project, key, row in rows:
        assert key.startswith("regions/") and row["region"].endswith(f"/projects/{project}/{key}")
        assert row["kind"] == "compute#address"
        assert row["status"] in _ADDRESS_STATUSES and row["status"] == "IN_USE"
        assert row["addressType"] in _ADDRESS_TYPES and row["ipVersion"] in _IP_VERSIONS
        assert _RFC1035.match(row["name"]) and (project, row["name"]) not in names
        names.add((project, row["name"]))
        assert row["selfLink"].endswith(f"/projects/{project}/{key}/addresses/{row['name']}")
        # an IN_USE address names the instance that holds it, in the instance's own zone
        assert len(row["users"]) == 1 and row["users"][0].split("/projects/")[1].startswith(f"{project}/zones/")
        assert set(row) <= {
            "kind", "name", "address", "addressType", "ipVersion", "status", "region", "selfLink", "users",
        }  # fmt: skip
    instance_urls = {
        (project, f"zones/{zone}/instances/{name}")
        for project, zone, name in (
            (project, row["zone"], row["name"])
            for project in {p for p, _a in expected}
            for entry in client.get(f"/compute/v1/projects/{project}/aggregated/instances", headers=_AUTH)
            .json()["items"]
            .values()
            for row in entry["instances"]
        )
    }
    held = {(project, row["users"][0].split(f"/projects/{project}/")[1]) for project, _k, row in rows}
    assert held <= instance_urls


def test_global_addresses_are_empty_because_the_estate_has_no_holder(client: TestClient) -> None:
    project = _project_with("persistent_disk")
    resp = client.get(f"/compute/v1/projects/{project}/global/addresses", headers=_AUTH)
    assert resp.status_code == 200
    assert resp.json() == {"kind": "compute#addressList", "items": [], "nextPageToken": ""}


def test_aggregated_commitments_are_the_estates_regional_commitments(client: TestClient) -> None:
    estate = load_estate()
    rows = _aggregated_rows(client, "/compute/v1/projects/{p}/aggregated/commitments", "commitments")
    assert rows and len(rows) == len(estate.gcp_region_commitments)
    for project, key, row in rows:
        assert key.startswith("regions/") and row["region"].endswith(f"/projects/{project}/{key}")
        assert row["kind"] == "compute#commitment" and _RFC1035.match(row["name"])
        assert row["status"] in _COMMITMENT_STATUSES
        assert row["plan"] in _COMMITMENT_PLANS and row["category"] in _COMMITMENT_CATEGORIES
        assert row["type"] in _COMMITMENT_TYPES
        assert {resource["type"] for resource in row["resources"]} <= _COMMITMENT_RESOURCE_TYPES
        amounts = {resource["type"]: resource["amount"] for resource in row["resources"]}
        assert all(isinstance(amount, str) and amount.isdigit() for amount in amounts.values())
        assert int(amounts["MEMORY"]) % 256 == 0 and int(amounts["MEMORY"]) <= 6656 * int(amounts["VCPU"])
        assert row["startTimestamp"] < row["endTimestamp"]
        assert set(row) <= {
            "kind", "name", "region", "selfLink", "status", "plan", "startTimestamp", "endTimestamp",
            "category", "type", "resources",
        }  # fmt: skip
    # the spend-based CUDs of the estate are not turned into regional commitments
    assert all(c.kind == "cud" for c in estate.commitments if c.identity.provider == "gcp")


def test_the_commitment_sizes_the_projects_own_instances(client: TestClient) -> None:
    estate = load_estate()
    rows = _aggregated_rows(client, "/compute/v1/projects/{p}/aggregated/commitments", "commitments")
    served = {(project, key.removeprefix("regions/"), row["type"]): row for project, key, row in rows}
    for commitment in estate.gcp_region_commitments:
        row = served[(commitment.scope_id, commitment.region_id, commitment.machine_series)]
        amounts = {resource["type"]: int(resource["amount"]) for resource in row["resources"]}
        assert amounts == {"VCPU": commitment.vcpus, "MEMORY": commitment.memory_mb}
        assert commitment.vcpus == 2 * len(commitment.resource_uuids)  # e2-standard-2: 2 vCPUs per instance


@pytest.mark.parametrize(
    "path",
    [
        "/compute/v1/projects/p/aggregated/disks",
        "/compute/v1/projects/p/aggregated/addresses",
        "/compute/v1/projects/p/global/addresses",
        "/compute/v1/projects/p/aggregated/commitments",
        "/sql/v1beta4/projects/p/instances",
    ],
)
def test_the_routes_require_a_bearer_token(client: TestClient, path: str) -> None:
    assert client.get(path).status_code == 401
