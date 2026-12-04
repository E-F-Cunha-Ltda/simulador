"""FEAT-004: the GKE cluster seeded into kwok, as ``clusters.get``/``list`` answer it."""

from __future__ import annotations

import base64
import json
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from gcp_sim import k8s_bundle, scope
from gcp_sim.estate import load_estate
from gcp_sim.projections import container

_AUTH = {"Authorization": "Bearer synthetic-token"}
CA_PEM = "-----BEGIN CERTIFICATE-----\nTEST-CA\n-----END CERTIFICATE-----\n"


def _first_cluster():
    estate = load_estate()
    for resource in scope.resources_of_type(estate, container.CLUSTER):
        return resource
    raise AssertionError("the estate has no gke_cluster")


@pytest.fixture()
def seeded(fixtures_dir: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[tuple[TestClient, object, str]]:
    resource = _first_cluster()
    project = resource.parent_scope_id
    bundle = {
        "content": {
            "identity": {
                "cloud": "gcp",
                "name": resource.resource_name,
                "native_scope": project,
                "region": resource.region_id,
                "kubernetes_version": "1.36.4-gke.2377000",
            },
            "nodepools": [{"name": "default", "limits": [["cpu", "16"], ["memory", "64Gi"]]}],
            "nodes": [
                {"origin": "managed-pool", "pool": "default-pool", "instance_type": "e2-standard-2"},
                {"origin": "karpenter", "pool": "default", "instance_type": "e2-standard-2"},
            ],
        }
    }
    (tmp_path / "bundle.json").write_text(json.dumps(bundle), encoding="utf-8")
    (tmp_path / "ca.pem").write_text(CA_PEM, encoding="utf-8")
    monkeypatch.setenv("GCP_SIM_FIXTURES_DIR", str(fixtures_dir))
    monkeypatch.setenv("GCP_SIM_K8S_BUNDLE", str(tmp_path / "bundle.json"))
    monkeypatch.setenv("GCP_SIM_K8S_FRONT_CA_FILE", str(tmp_path / "ca.pem"))
    from gcp_sim.app import create_app

    with TestClient(create_app()) as client:
        yield client, resource, project
    k8s_bundle.configure(None)


def _get(client: TestClient, resource, project: str) -> dict:
    path = f"/container/v1/projects/{project}/locations/{resource.region_id}/clusters/{resource.resource_name}"
    response = client.get(path, headers=_AUTH)
    assert response.status_code == 200, response.text
    return response.json()


def test_seeded_cluster_carries_the_nap_fields(seeded) -> None:
    client, resource, project = seeded
    document = _get(client, resource, project)
    autoscaling = document["autoscaling"]
    assert autoscaling["enableNodeAutoprovisioning"] is True
    limits = {item["resourceType"]: item["maximum"] for item in autoscaling["resourceLimits"]}
    assert limits == {"cpu": "16", "memory": "64"}
    pools = {pool["name"]: pool for pool in document["nodePools"]}
    assert set(pools) == {"default-pool", "nap-default"}
    assert pools["nap-default"]["autoprovisioned"] is True and "autoprovisioned" not in pools["default-pool"]
    assert document["currentMasterVersion"] == "1.36.4-gke.2377000"


def test_self_link_is_the_full_url_with_locations_for_a_regional_cluster(seeded) -> None:
    client, resource, project = seeded
    document = _get(client, resource, project)
    assert document["selfLink"] == (
        f"https://container.googleapis.com/v1/projects/{project}/locations/{resource.region_id}"
        f"/clusters/{resource.resource_name}"
    )


def test_zonal_cluster_self_link_uses_zones() -> None:
    cluster = k8s_bundle.SeededCluster("c", "p", "us-central1-a", "1.36.4", None, None, (), "")
    assert cluster.self_link == "https://container.googleapis.com/v1/projects/p/zones/us-central1-a/clusters/c"


def test_ca_is_the_front_ca_and_the_endpoint_stays_the_derived_host(seeded) -> None:
    client, resource, project = seeded
    document = _get(client, resource, project)
    assert base64.b64decode(document["masterAuth"]["clusterCaCertificate"]).decode() == CA_PEM
    assert document["endpoint"] == f"https://{resource.identity.uuid}.container.googleapis.com"


def test_list_serves_the_same_seeded_row(seeded) -> None:
    client, resource, project = seeded
    rows = client.get(f"/container/v1/projects/{project}/locations/-/clusters", headers=_AUTH).json()["clusters"]
    mine = next(r for r in rows if r["name"] == resource.resource_name)
    assert mine == _get(client, resource, project)
    others = [r for r in rows if r["name"] != resource.resource_name]
    for row in others:
        assert set(row) == {"name", "selfLink", "endpoint", "location", "masterAuth"}
        assert "autoscaling" not in row


def test_inert_without_a_bundle(client: TestClient) -> None:
    k8s_bundle.configure(None)
    resource = _first_cluster()
    path = f"/container/v1/projects/{resource.parent_scope_id}/locations/-/clusters"
    rows = client.get(path, headers=_AUTH).json()["clusters"]
    assert rows and all(set(r) == {"name", "selfLink", "endpoint", "location", "masterAuth"} for r in rows)


def test_a_bad_bundle_path_is_refused() -> None:
    """``create_app`` turns this ValueError into a fatal exit (as it does for missing fixtures)."""
    with pytest.raises(ValueError, match="GCP_SIM_K8S_BUNDLE"):
        k8s_bundle.configure_from_env({"GCP_SIM_K8S_BUNDLE": "/nonexistent/bundle.json"})
    assert k8s_bundle.active() is None