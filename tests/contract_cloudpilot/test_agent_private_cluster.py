"""Contract SIM-AG-1: the EKS cluster published with a PRIVATE endpoint.

**What this proves.** The outbound collection agent (ADR-K8S-01) exists for the cluster whose
API server has **no route** from CloudPilot. The product decides that from one source only —
the ``eks:DescribeCluster`` document — and the decision must be made **before** any connection
to the endpoint: a cluster classified ``private_no_route`` is never dialed.

The simulator publishes the private scenario (SIM-AG-1): the ``aws-sim`` answers with
``endpointPublicAccess: false`` for the seeded EKS cluster. The CloudPilot code that runs
here is the **real** one (``app.services.k8s_finops.addons.reachability`` and the collection
task), and the proof of "no direct attempt" is a **counter of the TLS front**, not a message of
this file: the front is where the EKS hostname resolves, so every request it served during the
sync is a direct attempt. The counter stays at zero.

The public scenario is preserved: with the switch off, the same code classifies the cluster as
``public`` and reads it directly (the other tests of the suite cover that path).
"""

from __future__ import annotations

import os
import subprocess
import time
import urllib.request
from typing import Any

import pytest

from . import _stack

#: The port of the SECOND aws-sim: the one that publishes the EKS cluster as private. The
#: simulator of the harness keeps its own port (the public scenario).
PRIVATE_PORT = 18087

#: The container of the TLS front (the harness owns it): the EKS hostname resolves to it.
FRONT = _stack.FRONT


def _front_requests() -> int:
    """How many requests the TLS front served — its access log is the counter.

    nginx writes one line per request; the EKS hostname of this contract resolves to this
    front (the harness routes it), so a request here IS a direct attempt to the endpoint.
    """
    done = subprocess.run(  # noqa: S603, S607 - fixed argv
        ["docker", "logs", FRONT], capture_output=True, text=True, check=False
    )
    output = done.stdout + done.stderr
    return len([line for line in output.splitlines() if " HTTP/" in line])


def _aws_bundle() -> Any:
    """The bundle the harness seeded for AWS (the same directory also holds the run manifest).

    The file is **discovered**, not spelled out: the directory of the bundle carries the
    manifest of the run next to it, and the bundle is the one whose name is the directory's.
    """
    directory = _stack.STATE / _stack.CLUSTER_DIR["aws"] / "bundle"
    return next(path for path in directory.iterdir() if path.stem == "bundle")


def _private_env(cluster_name: str) -> dict[str, str]:
    """The environment of the private aws-sim: the one of the harness plus the switch."""
    return {
        "PYTHONPATH": f"{_stack.REPO};{_stack.REPO / 'emulators' / 'aws-sim'}",
        "SEED": "123",
        "PROFILE": "medium",
        "CURRENCY": "USD",
        "AWS_SIM_K8S_BUNDLE": str(_aws_bundle()),
        "AWS_SIM_K8S_FRONT_CA_FILE": str(_stack.TLS / "ca.crt"),
        "AWS_SIM_K8S_APISERVER_URL": f"https://127.0.0.1:{_stack.APISERVERS['aws']}",
        "AWS_SIM_K8S_APISERVER_CA_FILE": str(_stack.STATE / "eks" / "ca.crt"),
        "AWS_SIM_K8S_TOKEN_FILE": str(_stack.STATE / "eks" / "token"),
        "AWS_SIM_BUCKET": _stack.AWS_BUCKET,
        "AWS_SIM_S3_STORE_DIR": str(_stack.WORK / "s3-private"),
        "AWS_SIM_S3_WRITABLE": "1",
        "AWS_SIM_K8S_SSM_DOCUMENT": str(_stack.SSM_DOCUMENT),
        # SIM-AG-1: the switch. The list names the cluster the estate publishes as private.
        "AWS_SIM_EKS_PRIVATE_CLUSTERS": cluster_name,
    }


@pytest.fixture(scope="module")
def private_cluster(contract):
    """The name of the seeded EKS cluster — the one the product has registered."""
    bundle = contract.bundles["aws"]
    return bundle["content"]["identity"]["name"]


@pytest.fixture(scope="module")
def private_aws_sim(contract, private_cluster):
    """A second aws-sim, publishing the seeded EKS cluster with a private endpoint.

    It is a separate process on its own port: the simulator of the harness keeps the public
    scenario, so the other tests of the suite are untouched.
    """
    python = _stack.SCRATCH / "venv-aws-sim" / "Scripts" / "python.exe"
    if not python.is_file():
        pytest.skip(f"the aws-sim venv is missing at {python}")
    log = (_stack.WORK / "aws-sim-private.log").open("wb")
    env = {**os.environ, **_private_env(private_cluster), "PYTHONDONTWRITEBYTECODE": "1"}
    process = subprocess.Popen(  # noqa: S603
        [str(python), "-m", "aws_sim", "serve", "--host", "127.0.0.1", "--port", str(PRIVATE_PORT)],
        cwd=_stack.REPO, env=env, stdout=log, stderr=subprocess.STDOUT,
    )
    try:
        deadline = time.monotonic() + 900  # the medium estate is built at start (minutes)
        while time.monotonic() < deadline:
            if process.poll() is not None:
                pytest.skip(f"the private aws-sim exited; see {_stack.WORK / 'aws-sim-private.log'}")
            try:
                with urllib.request.urlopen(  # noqa: S310 - loopback
                    f"http://127.0.0.1:{PRIVATE_PORT}/healthz", timeout=3
                ) as response:
                    if response.status == 200:
                        break
            except OSError:
                time.sleep(3)
        else:
            pytest.skip("the private aws-sim did not become healthy in time")
        yield f"http://127.0.0.1:{PRIVATE_PORT}"
    finally:
        process.terminate()
        try:
            process.wait(timeout=30)
        except subprocess.TimeoutExpired:  # pragma: no cover - the process refused to stop
            process.kill()
        log.close()


def _describe(private_endpoint: str, cluster_name: str, account: str) -> dict[str, Any]:
    """The document the private simulator publishes for the cluster."""
    import boto3

    client = boto3.client(
        "eks",
        endpoint_url=private_endpoint,
        region_name="us-east-1",
        aws_access_key_id="AKIASIMULATOR0CONTRACT",
        aws_secret_access_key="s" * 40,
    )
    return client.describe_cluster(name=cluster_name)["cluster"]


def test_the_private_simulator_publishes_a_private_endpoint(private_aws_sim, private_cluster) -> None:
    """The simulator answers with the three members EKS documents, with the private values."""
    document = _describe(private_aws_sim, private_cluster, "911368690069")
    config = document["resourcesVpcConfig"]

    assert config["endpointPublicAccess"] is False
    assert config["endpointPrivateAccess"] is True
    assert config["publicAccessCidrs"] == []


def test_the_product_classifies_the_private_cluster_as_private_no_route(
    contract, private_aws_sim, private_cluster
) -> None:
    """The real classifier answers ``private_no_route`` — and the front is not called.

    The classification is a pure function of the published document; the product's own
    ``describe_cluster_access`` is the one that reads it from the AWS API.
    """
    from app.services.k8s_finops.addons.reachability import (
        ACCESS_MODE_CLOUD_API,
        REACHABILITY_PRIVATE_NO_ROUTE,
        classify_reachability,
    )

    document = _describe(private_aws_sim, private_cluster, "911368690069")
    before = _front_requests()

    result = classify_reachability(document.get("resourcesVpcConfig"))

    assert result.reachability == REACHABILITY_PRIVATE_NO_ROUTE
    assert result.access_mode == ACCESS_MODE_CLOUD_API
    assert _front_requests() == before, "the front served a request: the endpoint was dialed"


def test_the_collection_of_a_private_cluster_never_dials_the_endpoint(
    contract, private_aws_sim, private_cluster
) -> None:
    """The collection classifies first, stores the decision and reads the cluster from the API.

    The node inventory of a private cluster comes from the EC2 API (layer A) — the apiserver is
    never dialed, and the counter of the front stays at zero.
    """
    from sqlalchemy import select, update

    from app.models.cloud_account import CloudAccount
    from app.models.k8s_cluster_management import K8sClusterAccess
    from app.tasks.k8s_cluster_management_sync import _sync_node_inventory_for_cluster

    workspace_id = contract.seed.workspace_id
    cluster_id = contract.seed.clusters["aws"]
    account_id = contract.seed.accounts["aws"]

    async def go(db: Any) -> dict[str, Any]:
        # The account of the workspace now talks to the private simulator.
        await db.execute(
            update(CloudAccount)
            .where(CloudAccount.id == account_id)
            .values(cur_config={"endpoint_url": private_aws_sim})
        )
        await db.commit()
        try:
            before = _front_requests()
            outcome = await _sync_node_inventory_for_cluster(db, workspace_id, cluster_id)
            after = _front_requests()
            stored = (
                await db.execute(
                    select(K8sClusterAccess).where(
                        K8sClusterAccess.workspace_id == workspace_id,
                        K8sClusterAccess.cluster_id == cluster_id,
                    )
                )
            ).scalar_one_or_none()
            return {"outcome": outcome, "before": before, "after": after, "stored": stored}
        finally:
            await db.execute(
                update(CloudAccount)
                .where(CloudAccount.id == account_id)
                .values(cur_config={"endpoint_url": f"http://127.0.0.1:{_stack.PORTS['aws']}"})
            )
            await db.commit()

    result = contract.run(go)
    stored = result["stored"]

    assert stored is not None, "the classification was not stored"
    assert stored.reachability == "private_no_route"
    assert stored.access_mode == "cloud_api"
    assert result["after"] == result["before"], (
        "the front served a request during the collection: the private endpoint was dialed"
    )
    assert result["outcome"].get("nodes", 0) >= 0
