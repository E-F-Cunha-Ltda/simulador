"""The EKS cluster published with a PRIVATE endpoint (SIM-AG-1).

**What the switch is.** The aws-sim publishes the endpoint access of every cluster in the
three members EKS documents (``resourcesVpcConfig``). The public scenario — the one the
simulator has always published — is ``endpointPublicAccess: true``,
``endpointPrivateAccess: false`` and the open CIDR set. The private scenario is the same
three members with the other values: no public access, the private access on, and no CIDR
set (there is no public endpoint to restrict).

**The switch is the operator's, and it is OFF by default.** The list of cluster names comes
from ``AWS_SIM_EKS_PRIVATE_CLUSTERS``; empty means every cluster keeps the public
endpoint it always published. The switch changes the SCENARIO of one cluster, never the
contract of the surface: the name, the ARN, the endpoint and the rest of the document are
the same ones the public scenario publishes.

**Why the scenario exists.** The outbound agent of ADR-K8S-01 exists for the cluster whose
API server has no route from CloudPilot. Without a private cluster there is no way to prove
that the product classifies it as ``private_no_route``, does NOT try to connect directly,
and reads it only through the agent. The HML scenario is the one the vps-02 front refuses
with 444 (the counter of the front's access log is the proof); the contract test
(``tests/contract_cloudpilot/test_agent_private_cluster.py``) proves the classification
against the real CloudPilot code.

**The frozen document.** The first test freezes the public document, byte for byte: the
switch must not change what the simulator published before it existed. The golden below was
read from the pristine tree (seed 42, ``small`` profile) — the estate that the
``api_client`` fixture of the suite builds.
"""

from __future__ import annotations

import json
from datetime import datetime
from typing import Any

import botocore.session
import pytest
from botocore.parsers import create_parser

from aws_sim import scope
from aws_sim.projections import eks as projection
from aws_sim.projections import sts

_MODEL = botocore.session.get_session().get_service_model("eks")
_PARSER = create_parser("rest-json")

#: The cluster of the frozen document: the first of the small estate, by name.
CLUSTER = "eks-cluster-0006"
ACCOUNT = "984252965878"

#: The document the simulator published BEFORE the switch existed (read from the pristine
#: tree). It is frozen here on purpose: a switch that changes the public scenario would
#: change the contract every other test and every consumer relies on.
FROZEN_PUBLIC_DOCUMENT: dict[str, Any] = {
    "accessConfig": {
        "authenticationMode": "API_AND_CONFIG_MAP",
        "bootstrapClusterCreatorAdminPermissions": True,
    },
    "arn": "arn:aws:eks:us-east-1:984252965878:cluster/eks-cluster-0006",
    "createdAt": 1767268800.0,
    "endpoint": "https://58d19ce4ad373f70.gr7.us-east-1.eks.amazonaws.com",
    "identity": {
        "oidc": {
            "issuer": "https://oidc.eks.us-east-1.amazonaws.com/id/58D19CE4AD373F7053205BC97A4714EE"
        }
    },
    "name": "eks-cluster-0006",
    "resourcesVpcConfig": {
        "endpointPrivateAccess": False,
        "endpointPublicAccess": True,
        "publicAccessCidrs": ["0.0.0.0/0"],
        "subnetIds": ["subnet-860b452c895e51d6a"],
        "vpcId": "vpc-860b452c895e51d6a",
    },
    "roleArn": "arn:aws:iam::984252965878:role/cluster-88be1052442a81d9b-cluster-role",
    "status": "ACTIVE",
    "tags": {
        "app": "app-984252965878",
        "cost_center": "cost_center-984252965878",
        "env": "env-984252965878",
        "owner": "owner-984252965878",
    },
    "version": "1.31",
}


def _parse(client, operation: str, path: str, headers: dict[str, str] | None = None):
    response = client.get(path, headers=headers or {})
    raw = {"status_code": response.status_code, "headers": dict(response.headers), "body": response.content}
    shape = _MODEL.operation_model(operation).output_shape
    if response.status_code != 200:
        return _PARSER._do_error_parse(raw, shape)
    return _PARSER.parse(raw, shape)


def _auth(account: str) -> dict[str, str]:
    """The SigV4 credential the emulator decodes the account from (the rule of emulators/aws-sim/aws_sim/tests/test_eks.py)."""
    return {
        "Authorization": (
            "AWS4-HMAC-SHA256 "
            f"Credential={sts.access_key_for_account(account)}/20260101/us-east-1/eks/aws4_request, "
            "SignedHeaders=host;x-amz-date, Signature=deadbeef"
        )
    }


def _clusters(app) -> list[Any]:
    return sorted(
        (r for r in scope.resources(app.state.estate) if r.resource_type == "eks_cluster"),
        key=lambda r: (r.resource_name, r.parent_scope_id),
    )


def _as_published(document: dict[str, Any]) -> dict[str, Any]:
    """The document in the form the wire carries it.

    botocore's own parser turns the timestamps into datetimes; the wire form is the epoch.
    The comparison is made on the published form, so the two sides are the same bytes.
    """
    published = dict(document)
    created = published.get("createdAt")
    if isinstance(created, datetime):
        published["createdAt"] = created.timestamp()
    return published


def _canonical(document: dict[str, Any]) -> str:
    """The document as bytes: the comparison that proves two documents are THE SAME one."""
    return json.dumps(_as_published(document), sort_keys=True, separators=(",", ":"))


@pytest.fixture(scope="module")
def public_client():
    """The simulator with the switch OFF: every cluster keeps the public endpoint."""
    from fastapi.testclient import TestClient

    from aws_sim.api.app import create_app
    from aws_sim.config import load_settings

    app = create_app(load_settings(env={}, SEED="42", PROFILE="small", CURRENCY="USD"))
    with TestClient(app) as client:
        yield client, app


@pytest.fixture(scope="module")
def private_client():
    """The same simulator with the switch ON for ONE cluster."""
    from fastapi.testclient import TestClient

    from aws_sim.api.app import create_app
    from aws_sim.config import load_settings

    app = create_app(
        load_settings(
            env={},
            SEED="42",
            PROFILE="small",
            CURRENCY="USD",
            AWS_SIM_EKS_PRIVATE_CLUSTERS=CLUSTER,
        )
    )
    with TestClient(app) as client:
        yield client, app


def test_without_the_flag_the_document_is_the_frozen_one(public_client) -> None:
    """The switch OFF: the document is the one the simulator published before it existed."""
    client, _app = public_client

    document = _parse(client, "DescribeCluster", f"/clusters/{CLUSTER}", _auth(ACCOUNT))["cluster"]

    assert _canonical(document) == _canonical(FROZEN_PUBLIC_DOCUMENT), (
        "the switch OFF must not change the published document"
    )
    assert document["resourcesVpcConfig"] == {
        "endpointPrivateAccess": False,
        "endpointPublicAccess": True,
        "publicAccessCidrs": ["0.0.0.0/0"],
        "subnetIds": ["subnet-860b452c895e51d6a"],
        "vpcId": "vpc-860b452c895e51d6a",
    }


def test_the_listed_cluster_is_published_private(private_client) -> None:
    """The switch ON: the cluster answers ``private_no_route`` to the product.

    The three members are the ones EKS documents; only the values change. The rest of the
    document — the name, the ARN, the endpoint — is the public one: the scenario changes the
    ACCESS of the endpoint, never the identity of the cluster.
    """
    client, _app = private_client

    document = _parse(client, "DescribeCluster", f"/clusters/{CLUSTER}", _auth(ACCOUNT))["cluster"]

    assert document["resourcesVpcConfig"]["endpointPublicAccess"] is False
    assert document["resourcesVpcConfig"]["endpointPrivateAccess"] is True
    assert document["resourcesVpcConfig"]["publicAccessCidrs"] == []
    # The network of the cluster is still published: the endpoint is private, not absent.
    assert document["resourcesVpcConfig"]["vpcId"] == "vpc-860b452c895e51d6a"
    assert document["resourcesVpcConfig"]["subnetIds"] == ["subnet-860b452c895e51d6a"]
    # Everything else is the public document.
    public = dict(FROZEN_PUBLIC_DOCUMENT)
    public["resourcesVpcConfig"] = document["resourcesVpcConfig"]
    assert _canonical(document) == _canonical(public), "the switch changed more than the access"


def test_the_endpoint_of_a_private_cluster_is_the_same_hostname(private_client, public_client) -> None:
    """The hostname does not change: the front keeps serving the name (it refuses it)."""
    _private, private_app = private_client
    _public, public_app = public_client

    private_document = projection.cluster_document(
        private_app.state.estate,
        next(
            r
            for r in _clusters(private_app)
            if r.resource_name == CLUSTER and r.parent_scope_id == ACCOUNT
        ),
        (CLUSTER,),
    )
    public_document = projection.cluster_document(
        public_app.state.estate,
        next(r for r in _clusters(public_app) if r.resource_name == CLUSTER and r.parent_scope_id == ACCOUNT),
    )

    assert private_document["endpoint"] == public_document["endpoint"]
    assert private_document["endpoint"].endswith(".gr7.us-east-1.eks.amazonaws.com")


def test_a_name_that_matches_no_cluster_changes_nothing(public_client) -> None:
    """A name of a cluster that does not exist is ignored: no document changes."""
    _client, app = public_client

    for resource in _clusters(app):
        public = projection.cluster_document(app.state.estate, resource)
        unchanged = projection.cluster_document(app.state.estate, resource, ("eks-cluster-9999",))
        assert _canonical(unchanged) == _canonical(public)


def test_only_the_listed_cluster_changes(public_client) -> None:
    """The list of names is the switch: every OTHER cluster keeps the public document.

    **The switch follows the NAME**, and the estate reuses a name across the three accounts
    (the generator names each resource once per scope): a listed name therefore turns
    private the cluster of that name in every account — one per account, as the name
    addresses inside an account. The clusters of the OTHER names are untouched, byte for
    byte. The HML has one cluster per cloud, so there the list names exactly one cluster.
    """
    _client, app = public_client

    changed = 0
    for resource in _clusters(app):
        public = projection.cluster_document(app.state.estate, resource)
        private = projection.cluster_document(app.state.estate, resource, (CLUSTER,))
        if resource.resource_name == CLUSTER:
            assert private["resourcesVpcConfig"]["endpointPublicAccess"] is False
            changed += 1
        else:
            assert _canonical(private) == _canonical(public), (
                f"{resource.resource_name} changed without being listed"
            )
    assert changed == 3, "the estate reuses the name in the three accounts: one cluster per account changes"


def test_the_switch_is_a_list_of_names() -> None:
    """The env input is a comma-separated list: empty means none, blanks are dropped."""
    from aws_sim.config import load_settings

    assert load_settings(env={}).eks_private_clusters == ()
    assert load_settings(env={"AWS_SIM_EKS_PRIVATE_CLUSTERS": ""}).eks_private_clusters == ()
    assert load_settings(env={"AWS_SIM_EKS_PRIVATE_CLUSTERS": "  "}).eks_private_clusters == ()
    assert load_settings(env={"AWS_SIM_EKS_PRIVATE_CLUSTERS": "a"}).eks_private_clusters == ("a",)
    assert load_settings(env={"AWS_SIM_EKS_PRIVATE_CLUSTERS": " a , b ,, a "}).eks_private_clusters == ("a", "b")
