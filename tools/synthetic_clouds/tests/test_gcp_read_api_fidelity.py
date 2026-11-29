"""Golden fidelity: the GCP read-API surfaces closed by FEAT-003.

Each rendered artifact is confronted with its spec (``check`` per named set) and with the facts
the estate carries. The specs are cited literally, as ``report.golden_gaps`` requires:

* compute-disks-aggregated-list.schema.json
* sqladmin-instances-list.schema.json
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from tools.synthetic_clouds.fidelity import matrix
from tools.synthetic_clouds.fidelity.checker import check, check_values
from tools.synthetic_clouds.fidelity.spec import load_spec
from tools.synthetic_clouds.generate.estate_builder import build_estate
from tools.synthetic_clouds.model.estate import CanonicalEstate
from tools.synthetic_clouds.render import _gcp_read_api as api
from tools.synthetic_clouds.render import gcp_read_api as mod
from tools.synthetic_clouds.render.base import RenderError, registered_names

_SPECS = Path(__file__).resolve().parents[3] / "specs" / "gcp"

#: (slug, renderer class, resource type, top-level set, item set)
CASES = (
    ("compute-disks-aggregated-list", mod.GcpComputeDisksAggregatedListRenderer, api.DISK, "aggregated-list", "disk"),
    ("sqladmin-instances-list", mod.GcpSqladminInstancesListRenderer, api.CLOUD_SQL, "instances-list", "database-instance"),
)


@pytest.fixture(scope="module")
def estate() -> CanonicalEstate:
    return build_estate(seed=123, profile="small", currency="USD")


@pytest.fixture(scope="module")
def delivered(estate: CanonicalEstate, tmp_path_factory: pytest.TempPathFactory) -> Path:
    out = tmp_path_factory.mktemp("gcp_read_api")
    for _slug, renderer, *_ in CASES:
        renderer().render(estate, out)
    return out


def _documents(delivered: Path, renderer: Any) -> dict[str, dict[str, Any]]:
    """project -> document, read back from the files the renderer wrote."""
    root = delivered / renderer.name
    found = {}
    for path in sorted(root.rglob("*.json")):
        if path.name == "_provenance.json":
            continue
        # disks: projects/<p>/aggregated/disks.json; sql: sql/v1beta4/projects/<p>/instances.json
        project = path.parent.name if renderer.name.endswith("instances_list") else path.parts[-3]
        found[project] = json.loads(path.read_text(encoding="utf-8"))
    return found


def _items(slug: str, document: dict[str, Any]) -> list[dict[str, Any]]:
    if slug == "compute-disks-aggregated-list":
        return [d for scoped in document["items"].values() for d in scoped["disks"]]
    return list(document["items"])


@pytest.mark.parametrize(("slug", "renderer", "rtype", "top", "item"), CASES)
def test_surface_is_registered_and_artifact_matches_spec(
    slug: str, renderer: Any, rtype: str, top: str, item: str, delivered: Path
) -> None:
    coverage = matrix.coverage_for(f"gcp/{slug}")
    assert coverage is not None
    assert coverage.renderer == renderer.name
    assert renderer.name in registered_names()
    spec = load_spec(_SPECS / f"{slug}.schema.json")
    documents = _documents(delivered, renderer)
    assert documents, "the small estate has resources of this type"
    for project, document in documents.items():
        assert check(spec, list(document), scope=top) == (), project
        for record in _items(slug, document):
            assert check(spec, list(record), scope=item) == (), (project, record)
            assert check_values(spec, [k for k, v in record.items() if v not in (None, "", {}, [])], scope=item) == ()


@pytest.mark.parametrize(("slug", "renderer", "rtype", "top", "item"), CASES)
def test_artifact_carries_exactly_the_estates_resources(
    slug: str, renderer: Any, rtype: str, top: str, item: str, delivered: Path, estate: CanonicalEstate
) -> None:
    documents = _documents(delivered, renderer)
    assert sorted(documents) == list(api.project_ids(estate, rtype))
    for project, document in documents.items():
        expected = sorted(r.resource_name for r in api.resources_of(estate, rtype, project))
        assert sorted(r["name"] for r in _items(slug, document)) == expected


def test_disk_zone_scope_matches_the_type_url_and_stays_in_region(delivered: Path, estate: CanonicalEstate) -> None:
    by_name = {r.resource_name: r for r in api.resources_of(estate, api.DISK)}
    for document in _documents(delivered, mod.GcpComputeDisksAggregatedListRenderer).values():
        for key, scoped in document["items"].items():
            zone = key.split("/", 1)[1]
            assert scoped["disks"], "an empty zone must not be listed"
            for disk in scoped["disks"]:
                assert disk["type"] == f"zones/{zone}/diskTypes/pd-ssd"
                assert zone.startswith(by_name[disk["name"]].region_id)
                assert disk["status"] == "READY"


def test_disk_capacity_and_users_come_from_the_disk_profile(delivered: Path, estate: CanonicalEstate) -> None:
    """``sizeGb`` and ``users`` are the estate's ``DiskProfile``; an attached disk sits in its instance's zone."""
    by_name = {(r.parent_scope_id, r.resource_name): r for r in api.resources_of(estate, api.DISK)}
    profiles = {p.resource_uuid: p for p in estate.disk_profiles}
    instances = {r.identity.uuid: r for r in api.resources_of(estate, "compute_instance")}
    attached = unattached = 0
    for project, document in _documents(delivered, mod.GcpComputeDisksAggregatedListRenderer).items():
        for key, scoped in document["items"].items():
            zone = key.split("/", 1)[1]
            for disk in scoped["disks"]:
                profile = profiles[by_name[(project, disk["name"])].identity.uuid]
                assert disk["sizeGb"] == str(profile.size_gb)
                if profile.instance_uuid is None:
                    unattached += 1
                    assert "users" not in disk
                    continue
                attached += 1
                instance = instances[profile.instance_uuid]
                assert disk["users"] == [f"projects/{project}/zones/{zone}/instances/{instance.resource_name}"]
                assert zone == api.zone_of(instance)
    assert attached and unattached


def test_members_the_estate_lacks_are_absent(delivered: Path) -> None:
    for document in _documents(delivered, mod.GcpComputeDisksAggregatedListRenderer).values():
        for disk in _items("compute-disks-aggregated-list", document):
            assert not {"selfLink", "id", "zone", "creationTimestamp"} & set(disk)
    for document in _documents(delivered, mod.GcpSqladminInstancesListRenderer).values():
        for inst in _items("sqladmin-instances-list", document):
            assert "selfLink" not in inst


def test_cloud_sql_engine_and_tier_come_from_the_estate_profile(delivered: Path, estate: CanonicalEstate) -> None:
    profiles = {p.resource_uuid: p for p in estate.sql_profiles}
    names = {
        (r.parent_scope_id, r.resource_name): profiles[r.identity.uuid]
        for r in estate.resources
        if r.resource_type == api.CLOUD_SQL
    }
    assert names
    seen = set()
    for project, document in _documents(delivered, mod.GcpSqladminInstancesListRenderer).items():
        for inst in _items("sqladmin-instances-list", document):
            profile = names[(project, inst["name"])]
            assert inst["databaseVersion"] == profile.database_version
            assert inst["settings"] == {"tier": profile.tier}
            seen.add(inst["databaseVersion"])
    assert seen <= {"MYSQL_5_7", "MYSQL_8_0", "MYSQL_8_4"} and len(seen) >= 2, "documented enum values, more than one"


def test_a_member_outside_the_spec_fails_closed() -> None:
    spec = load_spec(_SPECS / "sqladmin-instances-list.schema.json")
    with pytest.raises(RenderError):
        mod._require_projection(spec, "database-instance", {"name": "x", "selfLink": "u"}, frozenset({"name"}), "t")
    with pytest.raises(RenderError, match="sem fonte"):
        mod._require_projection(spec, "database-instance", {"name": "x", "databaseVersion": "MYSQL_8_0"}, frozenset({"name"}), "t")
    with pytest.raises(RenderError):
        mod._require_projection(spec, "database-instance", {"name": "x", "region": "r"}, frozenset({"name"}), "t")
