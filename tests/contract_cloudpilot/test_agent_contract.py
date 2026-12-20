r"""Contract of the outbound agent of CloudPilot (AG-2) against the real backend and the three KWOK clusters.

The agent is the REAL one (the repository of the AG-2): it runs with --once --dry-run against
each local KWOK cluster, so it collects everything and sends NOTHING. The payload it prints is
then confronted with:

* the schema of the CloudPilot (the contract v2, app.schemas.k8s_agent), imported from the real
  backend like the other contract tests do;
* the expected tables of the bundle (the nodes, the pods, the namespaces, the requests and the
  usage), never a value typed by hand;
* the objects of Karpenter of each cloud (EKS, AKS and GKE carry their own NodeClass);
* the allowlist of the labels and the absence of any secret in the payload;
* the fact that the agent only READS the cluster (the verbs of the ClusterRole of its chart).

The marker of this file is the environment variable K8S_CONTRACT=1 (the conftest of the directory
skips every item of the folder without it) and the CloudPilot interpreter:

    $env:K8S_CONTRACT='1'; $env:PYTHONDONTWRITEBYTECODE='1'
    D:\Projetos\cloudpilot-deploy\backend\.venv\Scripts\python.exe -m pytest tests\contract_cloudpilot -p no:cacheprovider -q
"""

from __future__ import annotations

import json
import os
import re
import subprocess
from collections import defaultdict
from pathlib import Path
from typing import Any

import pytest

from . import _expected

#: The three clusters of the local harness (deploy/k8s-kwok/cluster.ps1).
CLOUDS = ("eks", "aks", "gke")
#: The port of the apiserver of each cluster of the local harness (deploy/k8s-kwok/cluster.ps1).
PORTS = {"eks": 16443, "aks": 16444, "gke": 16445}

ROOT = Path(__file__).resolve().parents[2]
STATE = ROOT / "deploy" / "k8s-kwok" / ".state"
#: The repository of the agent: the code that runs in the HML, not a copy of it.
AGENT_REPO = Path(os.environ.get("CLOUDPILOT_AGENT_REPO", r"D:\Projetos\cloudpilot-cluster-agent"))
AGENT_PYTHON = Path(os.environ.get("CLOUDPILOT_AGENT_PYTHON", str(AGENT_REPO / ".venv" / "Scripts" / "python.exe")))
#: The NodeClass of each cloud and the group that publishes it (the chart of the agent reads them).
NODE_CLASS = {
    "eks": ("EC2NodeClass", "karpenter.k8s.aws", "aws"),
    "aks": ("AKSNodeClass", "karpenter.azure.com", "azure"),
    "gke": ("GCENodeClass", "karpenter.k8s.gcp", "gcp"),
}


def bundle_of(cloud: str) -> dict[str, Any]:
    """The bundle of the cluster, as the seeder wrote it (the expected values live inside it)."""
    return json.loads((STATE / cloud / "bundle" / "bundle.json").read_text(encoding="utf-8"))


def run_agent(cloud: str) -> list[dict[str, Any]]:
    """The payload of the REAL agent, once, in dry-run: it sends nothing to anything."""
    state = STATE / cloud
    credential = state / "dry-run.credential"
    credential.write_text("dry-run-credential", encoding="utf-8")
    env = {**os.environ, "PYTHONPATH": str(AGENT_REPO)}
    done = subprocess.run(  # noqa: S603 - fixed argv
        [
            str(AGENT_PYTHON), "-m", "cloudpilot_cluster_agent",
            "--once", "--dry-run",
            "--apiserver-url", f"https://127.0.0.1:{PORTS[cloud]}",
            "--token-file", str(state / "token"),
            "--ca-file", str(state / "ca.crt"),
            "--cloudpilot-url", "https://agent-ingest.synthetic-clouds.test",
            "--credential-file", str(credential),
            "--cluster-id", str(bundle_of(cloud)["content"]["identity"]["cluster_id"]),
            "--interval", "120",
        ],
        capture_output=True, text=True, timeout=300, check=False, cwd=str(AGENT_REPO), env=env,
    )
    assert done.returncode == 0, f"the agent failed: {done.stderr[-2000:]}"
    return json.loads(done.stdout)


@pytest.fixture(scope="session")
def payloads() -> dict[str, list[dict[str, Any]]]:
    """The payload of the agent, per cloud (one collection each, nothing sent)."""
    return {cloud: run_agent(cloud) for cloud in CLOUDS}


def envelope(payloads: dict[str, list[dict[str, Any]]], cloud: str, kind: str) -> dict[str, Any]:
    """The envelope of one kind, as the agent printed it."""
    for item in payloads[cloud]:
        if item["kind"] == kind:
            return item
    raise AssertionError(f"the agent did not collect the kind {kind} of the cluster {cloud}")


def cluster_nodes(cloud: str) -> dict[str, dict[str, Any]]:
    """The nodes of the local cluster, with their labels (the reader of the product is not needed)."""
    import kubernetes.client

    configuration = kubernetes.client.Configuration()
    configuration.host = f"https://127.0.0.1:{PORTS[cloud]}"
    token = (STATE / cloud / "token").read_text(encoding="utf-8").strip()
    configuration.api_key = {"authorization": f"Bearer {token}"}
    configuration.verify_ssl = True
    configuration.ssl_ca_cert = str(STATE / cloud / "ca.crt")
    with kubernetes.client.ApiClient(configuration) as client:
        nodes = kubernetes.client.CoreV1Api(client).list_node()
    return {
        item.metadata.name: {"labels": dict(item.metadata.labels or {}), "provider_id": item.spec.provider_id}
        for item in nodes.items
    }



def test_every_payload_validates_against_the_schema_of_the_cloudpilot(payloads: dict[str, list[dict[str, Any]]]) -> None:
    """The payload of the agent is a payload the real backend accepts (the contract v2)."""
    from app.schemas import k8s_agent

    assert k8s_agent.SCHEMA_VERSION >= 2, (
        "the contract v2 of the AG-1b is not in this checkout of the CloudPilot"
    )
    for cloud in CLOUDS:
        assert payloads[cloud], f"the agent collected nothing in the cluster {cloud}"
        for item in payloads[cloud]:
            model = k8s_agent.PAYLOAD_MODELS[item["kind"]]
            model.model_validate(item)


@pytest.mark.parametrize("cloud", CLOUDS)
def test_the_nodes_of_the_agent_are_the_nodes_of_the_bundle(payloads: dict[str, list[dict[str, Any]]], cloud: str) -> None:
    """The nodes of the payload are the nodes of the bundle (the lab of the harness is apart)."""
    expected = set(_expected.agent_node_names(bundle_of(cloud)))
    items = envelope(payloads, cloud, "nodes")["data"]["items"]
    got = {item["name"]: item for item in items}
    lab = {name for name, item in got.items() if (item.get("provider_id") or "").startswith("kwok://")}
    assert set(got) - lab == expected, (sorted(set(got) - lab), sorted(expected))
    # the lab of the local harness (the HML never seeds it)
    assert all(got[name].get("pool") == "kwok-lab" for name in lab), lab


@pytest.mark.parametrize("cloud", CLOUDS)
def test_the_pool_source_of_every_node_is_the_one_of_the_pool_resolver(payloads: dict[str, list[dict[str, Any]]], cloud: str) -> None:
    """The origin the agent writes is the origin the pool resolver of the product gives."""
    from app.services.k8s_finops.addons.nodes.pool_resolver import resolve_node_pool

    nodes = cluster_nodes(cloud)
    for item in envelope(payloads, cloud, "nodes")["data"]["items"]:
        labels = nodes[item["name"]]["labels"]
        pool, source = resolve_node_pool(labels)
        assert item["pool_source"] == source, (item["name"], item["pool_source"], source)
        assert item["pool"] == pool, (item["name"], item["pool"], pool)


@pytest.mark.parametrize("cloud", CLOUDS)
def test_the_pods_and_the_namespaces_are_the_ones_of_the_bundle(payloads: dict[str, list[dict[str, Any]]], cloud: str) -> None:
    """The pods and the namespaces of the payload are the ones of the bundle."""
    bundle = bundle_of(cloud)
    expected_pods = _expected.agent_pod_keys(bundle)
    got_pods = {(item["namespace"], item["name"]) for item in envelope(payloads, cloud, "pods")["data"]["items"]}
    assert expected_pods <= got_pods, sorted(expected_pods - got_pods)
    # the only pods that may be extra are the ones the cronjob controller created after the seed
    cronjob_namespaces = _expected.agent_cronjob_namespaces(bundle)
    assert all(namespace in cronjob_namespaces for namespace, _ in got_pods - expected_pods)
    expected_namespaces = _expected.agent_namespace_names(bundle)
    got_namespaces = {item["name"] for item in envelope(payloads, cloud, "namespaces")["data"]["items"]}
    assert expected_namespaces <= got_namespaces, sorted(expected_namespaces - got_namespaces)


@pytest.mark.parametrize("cloud", CLOUDS)
def test_the_requests_of_the_pods_match_the_bundle(payloads: dict[str, list[dict[str, Any]]], cloud: str) -> None:
    """The requests of the pods are the requests the bundle declares, namespace by namespace."""
    expected = bundle_of(cloud)["expected"]["by_namespace"]
    got: dict[str, list[float]] = defaultdict(lambda: [0.0, 0.0])
    for pod in envelope(payloads, cloud, "pods")["data"]["items"]:
        for container in pod["containers"]:
            got[pod["namespace"]][0] += float(container.get("cpu_request_m") or 0)
            got[pod["namespace"]][1] += float(container.get("memory_request_b") or 0) // (1024 * 1024)
    for namespace, row in expected.items():
        assert got[namespace][0] == row["cpu_request_m"], (namespace, got[namespace][0], row["cpu_request_m"])
        assert got[namespace][1] == row["memory_request_mi"], (namespace, got[namespace][1], row["memory_request_mi"])


@pytest.mark.parametrize("cloud", CLOUDS)
def test_the_usage_of_the_agent_is_the_usage_of_the_bundle(payloads: dict[str, list[dict[str, Any]]], cloud: str) -> None:
    """The usage the agent reads is the usage_at(t) of the bundle, with the tolerance of the seed."""
    expected = bundle_of(cloud)["expected"]["by_namespace"]
    usage = envelope(payloads, cloud, "usage_pods")["data"]
    assert usage["available"] is True, "the cluster has a metrics API: the absence is never a zero"
    got: dict[str, list[float]] = defaultdict(lambda: [0.0, 0.0])
    for item in usage["items"]:
        got[item["namespace"]][0] += float(item.get("cpu_usage_m") or 0)
        got[item["namespace"]][1] += float(item.get("memory_usage_b") or 0) // (1024 * 1024)
    for namespace, row in expected.items():
        tolerance = _expected.agent_usage_tolerance(int(row["pods"]), float(row["cpu_usage_m"]))
        assert abs(got[namespace][0] - row["cpu_usage_m"]) <= tolerance, (
            namespace, got[namespace][0], row["cpu_usage_m"], tolerance)
        assert abs(got[namespace][1] - row["memory_usage_mi"]) <= 1, (
            namespace, got[namespace][1], row["memory_usage_mi"])



@pytest.mark.parametrize("cloud", CLOUDS)
def test_the_karpenter_objects_of_each_cloud(payloads: dict[str, list[dict[str, Any]]], cloud: str) -> None:
    """Each cloud carries its own NodeClass, and the AKS (managed NAP) has no NodeClaim."""
    kind, api_group, provider = NODE_CLASS[cloud]
    items = envelope(payloads, cloud, "karpenter")["data"]["items"]
    kinds = {item["kind"] for item in items}
    assert "NodePool" in kinds, kinds
    assert kind in kinds, kinds
    classes = [item for item in items if item["kind"] == kind]
    assert all(item["api_group"] == api_group for item in classes), classes
    assert all(item["provider"] == provider for item in classes), classes
    if cloud == "aks":
        # AKS is a managed NAP: there is no karpenter Service/Pod, so the controller creates no NodeClaim
        assert "NodeClaim" not in kinds, kinds


@pytest.mark.parametrize("cloud", CLOUDS)
def test_the_compute_classes_are_the_objects_of_the_bundle(payloads: dict[str, list[dict[str, Any]]], cloud: str) -> None:
    """The ComputeClass is the count of the OBJECTS, never the count of the CRDs."""
    items = envelope(payloads, cloud, "compute_classes")["data"]["items"]
    expected = _expected.agent_compute_class_names(bundle_of(cloud))
    assert {item["name"] for item in items} == expected, (sorted(expected), sorted(item["name"] for item in items))


@pytest.mark.parametrize("cloud", CLOUDS)
def test_no_label_outside_the_allowlist_and_no_secret(payloads: dict[str, list[dict[str, Any]]], cloud: str) -> None:
    """Only the labels of the governance allowlist leave the cluster, and no secret does."""
    from app.schemas import k8s_agent

    check = getattr(k8s_agent, "is_governance_label", None)
    assert check is not None, "the contract of the CloudPilot does not declare the allowlist of the labels"
    for pod in envelope(payloads, cloud, "pods")["data"]["items"]:
        for key in pod["labels"]:
            assert check(key), (pod["name"], key)
    # no secret of the cluster leaves with the payload
    forbidden = re.compile(r"Bearer |BEGIN |cpat_|api[_-]?key", re.IGNORECASE)
    for item in payloads[cloud]:
        assert not forbidden.search(json.dumps(item)), item["kind"]


def test_the_agent_only_reads_the_cluster() -> None:
    """The ClusterRole of the chart of the agent grants get, list and watch: nothing else."""
    chart = AGENT_REPO / "charts" / "cloudpilot-cluster-agent" / "templates" / "clusterrole.yaml"
    if not chart.is_file():
        pytest.skip(f"the chart of the agent is not there: {chart}")
    text = chart.read_text(encoding="utf-8")
    verbs = set()
    for group in re.findall(r"verbs: \[(.*?)\]", text, re.S):
        verbs.update(re.findall(r"\"([a-z]+)\"", group))
    assert verbs, "the chart of the agent does not declare any verb"
    assert verbs == {"get", "list", "watch"}, sorted(verbs)
