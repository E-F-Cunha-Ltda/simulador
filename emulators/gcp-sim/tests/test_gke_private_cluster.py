"""The GKE cluster published with a PRIVATE endpoint (SIM-AG-1b).

**What the switch is.** The gcp-sim publishes, for every cluster, the five members the
Kubernetes Engine reference publishes for the ones the estate answers for: ``name``,
``selfLink``, ``endpoint``, ``location`` and ``masterAuth.clusterCaCertificate``.
The private scenario adds the member the reference publishes for the control plane
endpoints, ``controlPlaneEndpointsConfig``:

* ``ipEndpointsConfig.enabled`` — "Controls whether to allow direct IP access";
* ``ipEndpointsConfig.enablePublicEndpoint`` — "Controls whether the control plane
  allows access through a public IP";
* ``ipEndpointsConfig.privateEndpoint`` — "Output only. The internal IP address of this
  cluster's control plane. Only populated if enabled";
* ``dnsEndpointConfig.endpoint`` — "Output only. The cluster's DNS endpoint
  configuration. A DNS format address ... Ex: uid.us-central1.gke.goog";
* ``dnsEndpointConfig.allowExternalTraffic`` — "Controls whether user traffic is allowed
  over this endpoint".

Source (consulted 2026-12-20): "Cluster" (v1),
https://docs.cloud.google.com/kubernetes-engine/docs/reference/rest/v1/projects.locations.clusters

**The deprecated mirror is NOT published.** ``privateClusterConfig.enablePrivateEndpoint``
is deprecated ("Use ControlPlaneEndpointsConfig.IPEndpointsConfig.enable_public_endpoint
instead"), and the same page says of ``enablePublicEndpoint`: "It is invalid to specify
both PrivateClusterConfig.enablePrivateEndpoint and this field at the same time". The two
cannot be published together, so the current member is published and the deprecated one
is not.

**The switch is the operator's, and it is OFF by default.** The list of cluster names
comes from ``GCP_SIM_GKE_PRIVATE_CLUSTERS``; empty means every cluster keeps the public
document it always published. A second list, ``GCP_SIM_GKE_DNS_ONLY_CLUSTERS``, names the
clusters published with the public IP endpoint OFF **and** the DNS endpoint open: the
cluster HAS a route (through the DNS endpoint), and the product must not call it private.
The switch changes the SCENARIO of one cluster, never the contract of the surface.

**Why the scenario exists.** The outbound agent of ADR-K8S-01 exists for the cluster whose
API server has no route from CloudPilot. Without a private cluster there is no way to
prove, in GCP, that the product classifies it as ``private_no_route``, does NOT try to
connect directly, and reads it only through the agent. The HML scenario is the one the
vps-02 front refuses with 444 (the counter of the front's access log is the proof); the
classification itself is proved by the contract test, which needs the AG-1b of the
CloudPilot (not merged yet — the classification test is the SIM-AG-2).

**The frozen document.** The first test freezes the public row, byte for byte: the switch
must not change what the simulator published before it existed. The golden below was read
from the pristine tree (seed 123, ``small`` profile, project ``contoso-prod-01``) — the
estate the ``client` fixture of the suite builds.
"""

from __future__ import annotations

import json
from typing import Any

import pytest
from fastapi.testclient import TestClient

#: The cluster of the frozen row: the one the HML seeds, in the first project.
CLUSTER = "gke-cluster-0077"
PROJECT = "contoso-prod-01"

_AUTH = {"Authorization": "Bearer synthetic-token"}

#: The row the simulator published BEFORE the switch existed (read from the pristine tree).
#: It is frozen here on purpose: a switch that changes the public scenario would change
#: the contract every other test and every consumer relies on.
FROZEN_PUBLIC_ROW: dict[str, Any] = {
    "endpoint": "7d60cd54-8c70-5ec0-b90f-5a716f946b3f.container.googleapis.com",
    "location": "southamerica-east1",
    "masterAuth": {"clusterCaCertificate": "LS0tLS1CRUdJTiBDRVJUSUZJQ0FURS0tLS0tCk1JSUJsRENDQVVhZ0F3SUJBZ0lSQUlDVXluR2Iyc0pKd1VSZ29mWU1lMzB3QlFZREsyVndNRmt4R1RBWEJnTlYKQkFvTUVITjViblJvWlhScFl5MWpiRzkxWkhNeFBEQTZCZ05WQkFNTU0yZHJaUzFqYkhWemRHVnlMV05oTFRkawpOakJqWkRVMExUaGpOekF0TldWak1DMWlPVEJtTFRWaE56RTJaamswTm1JelpqQWVGdzB5TmpBeE1ERXdNREF3Ck1EQmFGdzB6TmpBeE1ERXdNREF3TURCYU1Ga3hHVEFYQmdOVkJBb01FSE41Ym5Sb1pYUnBZeTFqYkc5MVpITXgKUERBNkJnTlZCQU1NTTJkclpTMWpiSFZ6ZEdWeUxXTmhMVGRrTmpCalpEVTBMVGhqTnpBdE5XVmpNQzFpT1RCbQpMVFZoTnpFMlpqazBObUl6WmpBcU1BVUdBeXRsY0FNaEFNOU1hUElEMTZhakJvMDdrYkh1NXZSQk9CUXNSOVZNCmo0VDBWSGZpVXlFd295TXdJVEFQQmdOVkhSTUJBZjhFQlRBREFRSC9NQTRHQTFVZER3RUIvd1FFQXdJQmhqQUYKQmdNclpYQURRUUFuUlNjSU93MEFzemlTcVFZMSszaFVKZTI4Z3VOQWIyMXFZSUZ1dzEvYUdZbG9HQU1pQjAxNQpOOVMvVjd3VndTRkdFSmQvM045YmEwaXhpK2l0V29JTAotLS0tLUVORCBDRVJUSUZJQ0FURS0tLS0tCg=="},
    "name": "gke-cluster-0077",
    "selfLink": "projects/contoso-prod-01/locations/southamerica-east1/clusters/gke-cluster-0077",
}


def _canonical(document: Any) -> str:
    """The document as bytes: the comparison that proves two documents are THE SAME one."""
    return json.dumps(document, sort_keys=True, separators=(",", ":"))


def _projects(client: TestClient) -> list[str]:
    """Every project the emulator serves."""
    resp = client.get("/v1/projects", headers=_AUTH)
    assert resp.status_code == 200, resp.text
    return [str(project["projectId"]) for project in json.loads(resp.text)["projects"]]


def _rows(client: TestClient, project: str) -> list[dict[str, Any]]:
    """The clusters of one project, as the list publishes them."""
    resp = client.get(f"/container/v1/projects/{project}/locations/-/clusters", headers=_AUTH)
    assert resp.status_code == 200, resp.text
    return list(json.loads(resp.text)["clusters"])


def _row(client: TestClient, project: str, name: str) -> dict[str, Any]:
    """One cluster's row, by name."""
    rows = [row for row in _rows(client, project) if row["name"] == name]
    assert rows, f"the estate carries no cluster named {name} in {project}"
    return rows[0]


@pytest.fixture()
def public(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    """The simulator with the switch OFF: every cluster keeps the public document."""
    monkeypatch.delenv("GCP_SIM_GKE_PRIVATE_CLUSTERS", raising=False)
    monkeypatch.delenv("GCP_SIM_GKE_DNS_ONLY_CLUSTERS", raising=False)
    return client


@pytest.fixture()
def private(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    """The same simulator with the switch ON for ONE cluster."""
    monkeypatch.setenv("GCP_SIM_GKE_PRIVATE_CLUSTERS", CLUSTER)
    return client


def test_without_the_switch_the_row_is_the_frozen_one(public) -> None:
    """The switch OFF: the row is the one the simulator published before it existed."""
    row = _row(public, PROJECT, CLUSTER)

    assert _canonical(row) == _canonical(FROZEN_PUBLIC_ROW), (
        "the switch OFF must not change the published row"
    )
    # The member is ABSENT, not empty: an empty member asserts a fact about the cluster
    # (a cluster without control plane endpoints), whereas an absent member is silence.
    assert "controlPlaneEndpointsConfig" not in row


def test_the_listed_cluster_is_published_private(private) -> None:
    """The switch ON: the cluster carries the members the reference publishes."""
    row = _row(private, PROJECT, CLUSTER)
    endpoints = row["controlPlaneEndpointsConfig"]

    assert endpoints["ipEndpointsConfig"]["enabled"] is True
    assert endpoints["ipEndpointsConfig"]["enablePublicEndpoint"] is False
    # The deprecated mirror is not published: the reference says the two cannot be
    # specified at the same time.
    assert "privateClusterConfig" not in row
    # Everything else is the public row: the scenario changes the ACCESS of the control
    # plane, never the identity of the cluster.
    public_row = dict(FROZEN_PUBLIC_ROW)
    public_row["controlPlaneEndpointsConfig"] = endpoints
    assert _canonical(row) == _canonical(public_row), "the switch changed more than the access"


def test_the_private_endpoint_is_an_rfc1918_address(private) -> None:
    """The internal address of the control plane is a private address, derived per cluster."""
    row = _row(private, PROJECT, CLUSTER)

    address = row["controlPlaneEndpointsConfig"]["ipEndpointsConfig"]["privateEndpoint"]
    octets = address.split(".")
    assert len(octets) == 4
    assert octets[0] == "10", "the internal address is an RFC 1918 address"
    assert all(0 <= int(octet) <= 255 for octet in octets)
    # The address is derived from the cluster's own identity: two clusters of two projects
    # do not share one.
    others = [
        _row(private, project, CLUSTER)["controlPlaneEndpointsConfig"]["ipEndpointsConfig"][
            "privateEndpoint"
        ]
        for project in _projects(private)
        if project != PROJECT
    ]
    assert address not in others


def test_the_dns_endpoint_has_the_documented_shape(private) -> None:
    """The DNS endpoint is the address the reference publishes: ``uid.<location>.gke.goog``."""
    row = _row(private, PROJECT, CLUSTER)

    dns = row["controlPlaneEndpointsConfig"]["dnsEndpointConfig"]
    assert dns["endpoint"] == f"uid.{row['location']}.gke.goog"
    assert dns["allowExternalTraffic"] is False, "a private cluster allows no traffic over the DNS endpoint"


def test_the_dns_only_variant_keeps_a_route(client, monkeypatch: pytest.MonkeyPatch) -> None:
    """The second list: the public IP is off and the DNS endpoint is OPEN — the cluster has a route.

    This is the variant that keeps the product honest: a cluster without a public IP is
    not automatically a cluster without a route, and the classification must say so.
    """
    monkeypatch.delenv("GCP_SIM_GKE_PRIVATE_CLUSTERS", raising=False)
    monkeypatch.setenv("GCP_SIM_GKE_DNS_ONLY_CLUSTERS", CLUSTER)

    endpoints = _row(client, PROJECT, CLUSTER)["controlPlaneEndpointsConfig"]

    assert endpoints["ipEndpointsConfig"]["enablePublicEndpoint"] is False
    assert endpoints["ipEndpointsConfig"]["enabled"] is True
    assert endpoints["dnsEndpointConfig"]["allowExternalTraffic"] is True
    assert endpoints["dnsEndpointConfig"]["endpoint"] == "uid.southamerica-east1.gke.goog"


def test_a_name_that_matches_no_cluster_changes_nothing(public) -> None:
    """A name of a cluster that does not exist is ignored: no row changes."""
    before = _canonical(_rows(public, PROJECT))
    from gcp_sim.config import gke_private_clusters

    assert gke_private_clusters({"GCP_SIM_GKE_PRIVATE_CLUSTERS": "gke-cluster-9999"}) == (
        "gke-cluster-9999",
    )
    assert _canonical(_rows(public, PROJECT)) == before


def test_only_the_listed_cluster_changes(public, monkeypatch: pytest.MonkeyPatch) -> None:
    """The list of names is the switch: every OTHER cluster keeps the public row.

    The switch follows the NAME, and the estate reuses a name across the projects (the
    generator names each resource once per scope): a listed name therefore turns private
    the cluster of that name in every project — one per project, as the name addresses
    inside one.
    """
    for project in _projects(public):
        for row in _rows(public, project):
            if row["name"] == CLUSTER:
                continue
            assert "controlPlaneEndpointsConfig" not in row, (
                f"{project}/{row['name']} changed without being listed"
            )

    monkeypatch.setenv("GCP_SIM_GKE_PRIVATE_CLUSTERS", CLUSTER)
    changed = 0
    for project in _projects(public):
        for row in _rows(public, project):
            if row["name"] == CLUSTER:
                assert row["controlPlaneEndpointsConfig"]["ipEndpointsConfig"][
                    "enablePublicEndpoint"
                ] is False
                changed += 1
            else:
                assert "controlPlaneEndpointsConfig" not in row, (
                    f"{project}/{row['name']} changed without being listed"
                )
    assert changed == 3, "the estate reuses the name in the three projects: one cluster per project changes"


def test_the_switch_is_a_list_of_names() -> None:
    """The env input is a comma-separated list: empty means none, blanks are dropped."""
    from gcp_sim.config import gke_dns_only_clusters, gke_private_clusters

    assert gke_private_clusters({}) == ()
    assert gke_private_clusters({"GCP_SIM_GKE_PRIVATE_CLUSTERS": ""}) == ()
    assert gke_private_clusters({"GCP_SIM_GKE_PRIVATE_CLUSTERS": "  "}) == ()
    assert gke_private_clusters({"GCP_SIM_GKE_PRIVATE_CLUSTERS": "a"}) == ("a",)
    assert gke_private_clusters({"GCP_SIM_GKE_PRIVATE_CLUSTERS": " a , b ,, a "}) == ("a", "b")

    assert gke_dns_only_clusters({}) == ()
    assert gke_dns_only_clusters({"GCP_SIM_GKE_DNS_ONLY_CLUSTERS": " a , b ,, a "}) == ("a", "b")
