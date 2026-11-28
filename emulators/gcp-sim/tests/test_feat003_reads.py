"""FEAT-003 reads: disks and Cloud SQL from the estate, addresses/commitments as empty envelopes.

Official pages consulted 2026-11-28 (see the specs ``compute-disks-aggregated-list`` and
``sqladmin-instances-list``). The disk/SQL answers come from ``render/_gcp_read_api.py`` -- the
module the renderers import -- so the roster checked here is the estate's own.
"""
from __future__ import annotations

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


@pytest.mark.parametrize(
    ("path", "expected"),
    [
        ("/compute/v1/projects/{p}/aggregated/addresses", {"kind": "compute#addressAggregatedList", "items": {}, "nextPageToken": ""}),
        ("/compute/v1/projects/{p}/global/addresses", {"kind": "compute#addressList", "items": [], "nextPageToken": ""}),
        ("/compute/v1/projects/{p}/aggregated/commitments", {"kind": "compute#commitmentAggregatedList", "items": {}, "nextPageToken": ""}),
    ],
)
def test_reads_without_an_estate_source_answer_the_empty_envelope(client: TestClient, path: str, expected: dict) -> None:
    project = _project_with("persistent_disk")
    resp = client.get(path.format(p=project), headers=_AUTH)
    assert resp.status_code == 200
    assert resp.json() == expected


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