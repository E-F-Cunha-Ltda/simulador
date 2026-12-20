"""The AKS cluster published with a PRIVATE endpoint (SIM-AG-1b).

**What the switch is.** The azure-sim publishes, for every managed cluster, the two
properties the ARM reference publishes for it: ``provisioningState`` and ``fqdn``
("The FQDN of the master pool"). The private scenario adds the members AKS documents
for a cluster whose control plane is private:

* ``properties.apiServerAccessProfile.enablePrivateCluster`` — "Whether to create the
  cluster as a private cluster or not";
* ``properties.apiServerAccessProfile.enablePrivateClusterPublicFQDN`` — "Whether to
  create additional public FQDN for private cluster or not" (false: no additional public
  FQDN);
* ``properties.privateFQDN`` — "The FQDN of private cluster".

Source (consulted 2026-12-20): "Managed Clusters - Get",
https://learn.microsoft.com/en-us/rest/api/aks/managed-clusters/get?view=rest-aks-2025-09-01
— the member is published there as ``privateFQDN``, and that is the name this file
publishes. The private DNS zone the private FQDN lives under
(``privatelink.<region>.azmk8s.io``) is published by "Private AKS clusters",
https://learn.microsoft.com/en-us/azure/aks/private-clusters (consulted 2026-12-20).

**The switch is the operator's, and it is OFF by default.** The list of cluster names
comes from ``AZURE_SIM_AKS_PRIVATE_CLUSTERS``; empty means every cluster keeps the
public document it always published. The switch changes the SCENARIO of one cluster,
never the contract of the surface: the name, the id, the tags and ``properties.fqdn``
are the ones the public scenario publishes.

**Why the scenario exists.** The outbound agent of ADR-K8S-01 exists for the cluster whose
API server has no route from CloudPilot. Without a private cluster there is no way to
prove, in Azure, that the product classifies it as ``private_no_route``, does NOT try to
connect directly, and reads it only through the agent. The HML scenario is the one the
vps-02 front refuses with 444 (the counter of the front's access log is the proof); the
classification itself is proved by the contract test, which needs the AG-1b of the
CloudPilot (not merged yet — the classification test is the SIM-AG-2).

**The frozen document.** The first test freezes the public row, byte for byte: the switch
must not change what the simulator published before it existed. The golden below was read
from the pristine tree (seed 42, ``small`` profile, subscription ``sub-01``) — the
estate the ``api_client` fixture of the suite builds.
"""

from __future__ import annotations

import json
from typing import Any

import pytest
from tools.synthetic_clouds.model.identity import azure_subscription_guid

#: The cluster of the frozen row: the first of the small estate, in the subscription the
#: ARM resources list of the suite reads.
CLUSTER = "aks-cluster-0007"
SCOPE_LABEL = "sub-01"

#: The api-version the ARM resources list is read with.
_RESOURCES_VERSION = "2025-04-01"

#: The resource type the discovery filters the resources list on.
_AKS_TYPE = "Microsoft.ContainerService/managedClusters"

#: The row the simulator published BEFORE the switch existed (read from the pristine tree).
#: It is frozen here on purpose: a switch that changes the public scenario would change
#: the contract every other test and every consumer relies on.
FROZEN_PUBLIC_ROW: dict[str, Any] = {
    "id": (
        "/subscriptions/fef63761-a087-5236-a17a-296605a8e248/resourceGroups/sub-01/providers/"
        "Microsoft.ContainerService/managedClusters/aks-cluster-0007"
    ),
    "location": "westeurope",
    "name": "aks-cluster-0007",
    "properties": {
        "fqdn": "aks-cluster-0007-3ae0497a3a.westeurope.azmk8s.io",
        "provisioningState": "Succeeded",
    },
    "tags": {
        "app": "app-sub-01",
        "cost_center": "cost_center-sub-01",
        "env": "env-sub-01",
        "owner": "owner-sub-01",
    },
    "type": "Microsoft.ContainerService/managedClusters",
}


def _canonical(document: Any) -> str:
    """The document as bytes: the comparison that proves two documents are THE SAME one."""
    return json.dumps(document, sort_keys=True, separators=(",", ":"))


def _guid(app) -> str:
    """The GUID the estate mints for the subscription the suite reads."""
    return azure_subscription_guid(app.state.estate.seed, SCOPE_LABEL)


def _rows(client, subscription_id: str) -> list[dict[str, Any]]:
    """The ARM resources list of one subscription, as the discovery reads it."""
    resp = client.get(
        f"/subscriptions/{subscription_id}/resources",
        params={"$filter": f"resourceType eq '{_AKS_TYPE}'", "api-version": _RESOURCES_VERSION},
    )
    assert resp.status_code == 200, resp.text
    return list(json.loads(resp.text)["value"])


def _row(client, app, name: str) -> dict[str, Any]:
    """One cluster's row, by name."""
    rows = [row for row in _rows(client, _guid(app)) if row["name"] == name]
    assert rows, f"the estate carries no cluster named {name}"
    return rows[0]


@pytest.fixture()
def public(api_client, monkeypatch: pytest.MonkeyPatch) -> Any:
    """The simulator with the switch OFF: every cluster keeps the public document."""
    monkeypatch.delenv("AZURE_SIM_AKS_PRIVATE_CLUSTERS", raising=False)
    return api_client


@pytest.fixture()
def private(api_client, monkeypatch: pytest.MonkeyPatch) -> Any:
    """The same simulator with the switch ON for ONE cluster."""
    monkeypatch.setenv("AZURE_SIM_AKS_PRIVATE_CLUSTERS", CLUSTER)
    return api_client


def test_without_the_switch_the_row_is_the_frozen_one(public) -> None:
    """The switch OFF: the row is the one the simulator published before it existed."""
    client, app = public

    row = _row(client, app, CLUSTER)

    assert _canonical(row) == _canonical(FROZEN_PUBLIC_ROW), (
        "the switch OFF must not change the published row"
    )
    # The private members are ABSENT, not empty: an empty member asserts a fact about the
    # cluster (a cluster with no private endpoint), whereas an absent member is silence.
    assert "privateFQDN" not in row["properties"]
    assert "apiServerAccessProfile" not in row["properties"]


def test_the_listed_cluster_is_published_private(private) -> None:
    """The switch ON: the cluster carries the members AKS documents for a private one."""
    client, app = private

    row = _row(client, app, CLUSTER)
    properties = row["properties"]

    assert properties["apiServerAccessProfile"] == {
        "enablePrivateCluster": True,
        "enablePrivateClusterPublicFQDN": False,
    }
    # The public FQDN is still published: the reference does not say that it disappears
    # in a cluster without a public FQDN, and what the page does not publish stays out.
    assert properties["fqdn"] == FROZEN_PUBLIC_ROW["properties"]["fqdn"]
    # Everything else is the public row.
    public_row = dict(FROZEN_PUBLIC_ROW)
    public_row["properties"] = properties
    assert _canonical(row) == _canonical(public_row), "the switch changed more than the access"


def test_the_private_fqdn_is_the_cluster_label_under_the_private_zone(private) -> None:
    """The private FQDN lives under the private zone AKS publishes, with the cluster's label.

    The zone is ``privatelink.<region>.azmk8s.io`` ("Private AKS clusters",
    https://learn.microsoft.com/en-us/azure/aks/private-clusters, consulted 2026-12-20)
    and the label is the one the cluster's own FQDN already carries.
    """
    client, app = private

    properties = _row(client, app, CLUSTER)["properties"]
    label, _, public_zone = properties["fqdn"].partition(".")

    assert properties["privateFQDN"] == f"{label}.privatelink.{public_zone}"
    assert properties["privateFQDN"].endswith(".privatelink.westeurope.azmk8s.io")


def test_a_name_that_matches_no_cluster_changes_nothing(public) -> None:
    """A name of a cluster that does not exist is ignored: no row changes."""
    client, app = public

    before = _canonical(_rows(client, _guid(app)))
    from azure_sim.config import aks_private_clusters

    assert aks_private_clusters({"AZURE_SIM_AKS_PRIVATE_CLUSTERS": "aks-cluster-9999"}) == ("aks-cluster-9999",)
    assert _canonical(_rows(client, _guid(app))) == before


def test_only_the_listed_cluster_changes(public, monkeypatch: pytest.MonkeyPatch) -> None:
    """The list of names is the switch: every OTHER cluster keeps the public row.

    The switch follows the NAME, and the estate reuses a name across the subscriptions
    (the generator names each resource once per scope): a listed name therefore turns
    private the cluster of that name in every subscription — one per subscription, as the
    name addresses inside one.
    """
    client, app = public

    changed = 0
    for row in _rows(client, _guid(app)):
        if row["name"] == CLUSTER:
            continue
        properties = row["properties"]
        assert "apiServerAccessProfile" not in properties, (
            f"{row['name']} changed without being listed"
        )
        assert "privateFQDN" not in properties

    monkeypatch.setenv("AZURE_SIM_AKS_PRIVATE_CLUSTERS", CLUSTER)
    for row in _rows(client, _guid(app)):
        if row["name"] == CLUSTER:
            assert row["properties"]["apiServerAccessProfile"]["enablePrivateCluster"] is True
            changed += 1
        else:
            assert "apiServerAccessProfile" not in row["properties"], (
                f"{row['name']} changed without being listed"
            )
    assert changed == 1, "the estate reuses the name in the three subscriptions: one cluster per scope changes"


def test_the_switch_is_a_list_of_names() -> None:
    """The env input is a comma-separated list: empty means none, blanks are dropped."""
    from azure_sim.config import aks_private_clusters

    assert aks_private_clusters({}) == ()
    assert aks_private_clusters({"AZURE_SIM_AKS_PRIVATE_CLUSTERS": ""}) == ()
    assert aks_private_clusters({"AZURE_SIM_AKS_PRIVATE_CLUSTERS": "  "}) == ()
    assert aks_private_clusters({"AZURE_SIM_AKS_PRIVATE_CLUSTERS": "a"}) == ("a",)
    assert aks_private_clusters({"AZURE_SIM_AKS_PRIVATE_CLUSTERS": " a , b ,, a "}) == ("a", "b")
