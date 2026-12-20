r"""Contract of the outbound agent of CloudPilot (AG-2) against the real backend and the three KWOK clusters.

The agent is the REAL one (the repository of the AG-2): it runs with --once --dry-run against each local KWOK
cluster, so it collects everything and sends NOTHING. The payload it prints is then confronted with:

* the schema of the CloudPilot (the contract v2, app.schemas.k8s_agent), imported from the real backend like the
  other contract tests do;
* the seed's own view of the cluster (live-<cloud>.json, written by the generator with the seeder's code: the
  bundle's pods plus the add-ons, the phase of each pod and the usage the seeder annotated at the tick instant);
* the expected tables of the bundle (the nodes, the requests and the usage by namespace), never a value typed by
  hand;
* the objects of Karpenter of each cloud (EKS, AKS and GKE carry their own NodeClass);
* the allowlist of the labels and the absence of any secret in the payload;
* the fact that the agent only READS the cluster (the verbs of the ClusterRole of its chart).

The marker of this file is the environment variable K8S_CONTRACT=1 (the conftest of the directory skips every item
of the folder without it) and the CloudPilot interpreter:

    $env:K8S_CONTRACT='1'; $env:PYTHONDONTWRITEBYTECODE='1'
    D:\Projetos\cloudpilot-deploy\backend\.venv\Scripts\python.exe -m pytest tests\contract_cloudpilot -p no:cacheprovider -q

The contract v2 of the agent (the AG-1b of the CloudPilot, the PR #613) is not in every checkout of the product:
without it, the items that need it are SKIPPED with the reason, never silently passed.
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
#: The cloud of the product that each cluster of the harness stands for (the bundle's own "cloud").
CLOUD_OF = {"eks": "aws", "aks": "azure", "gke": "gcp"}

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
#: The kinds of the payload v2.
KINDS = ("nodes", "pods", "usage_nodes", "usage_pods", "namespaces", "karpenter", "vpa", "addons", "compute_classes")
#: The NodePool of the lab of the local harness (the HML never seeds it).
LAB_POOL = "kwok-lab"

#: The DEFECT of the AG-2 agent, measured on 2026-12-20 in the three KWOK clusters of the local harness:
#: cloudpilot_cluster_agent/collectors.py::_collect_usage reads the usage of a measurement at its TOP level,
#: where the NodeMetrics carries it and the PodMetrics does not (the usage of a pod lives in
#: containers[].usage). The effect measured: usage_pods reaches the product with the usage of NO pod
#: (every item comes with cpu_usage_m null), while usage_nodes is right. The marker is strict: when the agent is
#: corrected, the test stops being an expected failure and this marker has to go.
KNOWN_DEFECT_POD_USAGE = (
    "DEFECT of the AG-2 agent: the usage of a pod is read at the top level of the PodMetrics, where it is not "
    "(it lives in containers[].usage) -> usage_pods is empty (measured on 2026-12-20 in the three KWOK clusters)"
)


def bundle_of(cloud: str) -> dict[str, Any]:
    """The bundle of the cluster, as the seeder wrote it (the expected values live inside it)."""
    return json.loads((STATE / cloud / "bundle" / "bundle.json").read_text(encoding="utf-8"))


def require_contract_v2() -> Any:
    """The contract v2 of the product (the AG-1b), or a skip that says why it is not there."""
    try:
        from app.schemas import k8s_agent
    except ImportError as error:  # pragma: no cover - depends on the checkout of the product
        pytest.skip(f"the contract of the agent (app.schemas.k8s_agent) is not in this checkout: {error}")
    if getattr(k8s_agent, "SCHEMA_VERSION", 1) < 2:
        pytest.skip("the contract v2 of the agent is not in this checkout of the CloudPilot (it is in the PR #613)")
    return k8s_agent


def require_pool_resolver() -> Any:
    """The pool resolver of the product, or a skip that says why it is not there."""
    try:
        from app.services.k8s_finops.addons.nodes.pool_resolver import resolve_node_pool
    except ImportError as error:  # pragma: no cover - depends on the checkout of the product
        pytest.skip(f"the pool resolver of the product is not in this checkout: {error}")
    return resolve_node_pool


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


@pytest.mark.parametrize("cloud", CLOUDS)
def test_the_agent_collects_every_kind_of_the_contract(payloads: dict[str, list[dict[str, Any]]], cloud: str) -> None:
    """The agent collects the nine kinds of the v2, and sends nothing (the dry-run)."""
    kinds = [item["kind"] for item in payloads[cloud]]
    assert sorted(kinds) == sorted(KINDS), kinds
    for item in payloads[cloud]:
        assert item["schema_version"] == 2, item["kind"]


@pytest.mark.parametrize("cloud", CLOUDS)
def test_every_payload_validates_against_the_schema_of_the_cloudpilot(payloads: dict[str, list[dict[str, Any]]], cloud: str) -> None:
    """The payload of the agent is a payload the real backend accepts (the contract v2)."""
    k8s_agent = require_contract_v2()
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
    resolve_node_pool = require_pool_resolver()
    nodes = cluster_nodes(cloud)
    for item in envelope(payloads, cloud, "nodes")["data"]["items"]:
        labels = nodes[item["name"]]["labels"]
        pool, source = resolve_node_pool(labels)
        assert item["pool_source"] == source, (item["name"], item["pool_source"], source)
        assert item["pool"] == pool, (item["name"], item["pool"], pool)


@pytest.mark.parametrize("cloud", CLOUDS)
def test_the_pods_of_the_agent_are_the_pods_of_the_seed(payloads: dict[str, list[dict[str, Any]]], cloud: str) -> None:
    """The pods of the payload are the pods of the seed: the bundle's ones plus the add-ons of the harness.

    The comparison is with the seeder's OWN view (live-<cloud>.json): the bundle does not carry the add-ons
    (the goldilocks, the vpa-recommender and the karpenter of the harness), and the agent reads them from the
    cluster like any other pod.
    """
    expected = _expected.agent_live_pod_keys(CLOUD_OF[cloud])
    got = {(item["namespace"], item["name"]) for item in envelope(payloads, cloud, "pods")["data"]["items"]}
    assert got == expected, (sorted(got - expected), sorted(expected - got))


@pytest.mark.parametrize("cloud", CLOUDS)
def test_the_namespaces_of_the_agent_are_the_namespaces_of_the_seed(payloads: dict[str, list[dict[str, Any]]], cloud: str) -> None:
    """The namespaces of the payload are the namespaces of the bundle plus the ones of the add-ons."""
    expected = _expected.agent_namespace_names(bundle_of(cloud)) | _expected.agent_live_namespaces(CLOUD_OF[cloud])
    got = {item["name"] for item in envelope(payloads, cloud, "namespaces")["data"]["items"]}
    assert got == expected, (sorted(got - expected), sorted(expected - got))


@pytest.mark.parametrize("cloud", CLOUDS)
def test_the_requests_of_the_pods_match_the_bundle(payloads: dict[str, list[dict[str, Any]]], cloud: str) -> None:
    """The requests of the pods are the requests the bundle declares, namespace by namespace.

    Only the pods of the bundle count: the add-ons of the harness (the karpenter, the vpa-recommender, the
    goldilocks) are not in the expected table of the bundle.
    """
    expected = bundle_of(cloud)["expected"]["by_namespace"]
    bundle_pods = _expected.agent_pod_keys(bundle_of(cloud))
    got: dict[str, list[float]] = defaultdict(lambda: [0.0, 0.0])
    for pod in envelope(payloads, cloud, "pods")["data"]["items"]:
        if (pod["namespace"], pod["name"]) not in bundle_pods:
            continue
        for container in pod["containers"]:
            got[pod["namespace"]][0] += float(container.get("cpu_request_m") or 0)
            got[pod["namespace"]][1] += float(container.get("memory_request_b") or 0) // (1024 * 1024)
    for namespace, row in expected.items():
        assert got[namespace][0] == row["cpu_request_m"], (namespace, got[namespace][0], row["cpu_request_m"])
        assert got[namespace][1] == row["memory_request_mi"], (namespace, got[namespace][1], row["memory_request_mi"])


@pytest.mark.parametrize("cloud", CLOUDS)
def test_the_usage_of_the_nodes_is_read(payloads: dict[str, list[dict[str, Any]]], cloud: str) -> None:
    """The usage of the nodes is read: the NodeMetrics carry it at the top level."""
    usage = envelope(payloads, cloud, "usage_nodes")["data"]
    assert usage["available"] is True, "the cluster has a metrics API: the absence is never a zero"
    assert usage["items"], cloud
    assert sum(float(item.get("cpu_usage_m") or 0) for item in usage["items"]) > 0, cloud


@pytest.mark.xfail(reason=KNOWN_DEFECT_POD_USAGE, strict=True)
@pytest.mark.parametrize("cloud", CLOUDS)
def test_the_usage_of_the_pods_is_the_usage_of_the_seed(payloads: dict[str, list[dict[str, Any]]], cloud: str) -> None:
    """The usage of the pods is the usage the seeder annotated at the tick instant.

    The expected value is the seeder's own: a completed (Job) pod has no live usage (the metrics API reports
    the running containers only), so it is the pods WITH usage of live-<cloud>.json that are compared.
    """
    expected = _expected.agent_live_usage(CLOUD_OF[cloud])
    bundle_pods = _expected.agent_pod_keys(bundle_of(cloud))
    got: dict[str, list[float]] = defaultdict(lambda: [0.0, 0.0])
    for item in envelope(payloads, cloud, "usage_pods")["data"]["items"]:
        if (item["namespace"], item["name"]) not in bundle_pods:
            continue
        got[item["namespace"]][0] += float(item.get("cpu_usage_m") or 0)
        got[item["namespace"]][1] += float(item.get("memory_usage_b") or 0) // (1024 * 1024)
    for namespace, (cpu, memory) in expected.items():
        tolerance = _expected.agent_usage_tolerance(len(_expected.agent_live_pods(CLOUD_OF[cloud])), cpu)
        assert abs(got[namespace][0] - cpu) <= tolerance, (namespace, got[namespace][0], cpu, tolerance)
        assert abs(got[namespace][1] - memory) <= 1, (namespace, got[namespace][1], memory)


@pytest.mark.parametrize("cloud", CLOUDS)
def test_the_karpenter_objects_of_each_cloud(payloads: dict[str, list[dict[str, Any]]], cloud: str) -> None:
    """Each cloud carries its own NodeClass, and the objects of the bundle are the objects the agent reads."""
    kind, api_group, provider = NODE_CLASS[cloud]
    bundle = bundle_of(cloud)
    items = envelope(payloads, cloud, "karpenter")["data"]["items"]
    got = {(item["kind"], item["name"]) for item in items}
    expected = {
        ("NodePool", pool["name"]) for pool in (bundle["content"]["nodepools"] or [])
    } | {
        ("NodeClaim", claim["name"]) for claim in (bundle["content"]["nodeclaims"] or [])
    } | {
        (nodeclass["kind"], nodeclass["name"]) for nodeclass in (bundle["content"]["nodeclasses"] or [])
    }
    assert expected <= got, (sorted(expected - got), sorted(got))
    # the only object the agent may see and the bundle does not carry is the pool of the lab of the harness
    assert got - expected <= {("NodePool", LAB_POOL)}, sorted(got - expected)
    classes = [item for item in items if item["kind"] == kind]
    assert classes, sorted(got)
    assert all(item["api_group"] == api_group for item in classes), classes
    assert all(item["provider"] == provider for item in classes), classes


@pytest.mark.parametrize("cloud", CLOUDS)
def test_the_compute_classes_are_the_objects_of_the_bundle(payloads: dict[str, list[dict[str, Any]]], cloud: str) -> None:
    """The ComputeClass is the count of the OBJECTS, never the count of the CRDs."""
    items = envelope(payloads, cloud, "compute_classes")["data"]["items"]
    expected = _expected.agent_compute_class_names(bundle_of(cloud))
    assert {item["name"] for item in items} == expected, (sorted(expected), sorted(item["name"] for item in items))


@pytest.mark.parametrize("cloud", CLOUDS)
def test_no_label_outside_the_allowlist_and_no_secret(payloads: dict[str, list[dict[str, Any]]], cloud: str) -> None:
    """Only the labels of the governance allowlist leave the cluster, and no secret does."""
    k8s_agent = require_contract_v2()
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

#: The subject of the signature of the image of the agent (the keyless signature of the release workflow).
AGENT_SIGNATURE_SUBJECT = (
    "https://github.com/efcunha/cloudpilot-cluster-agent/.github/workflows/release.yml@refs/tags/v0.1.2"
)


def test_the_signature_of_the_image_is_verified_with_its_identity() -> None:
    """The cosign verify of the deploy carries the identity of the certificate: keyless without it fails.

    The image of the agent is signed in keyless mode by the release workflow of its repository. The cosign of
    keyless mode REQUIRES the identity of the certificate and the issuer of the OIDC token: the release
    v0.1.1 of the agent failed exactly here ("--certificate-identity or --certificate-identity-regexp is
    required for verification in keyless mode"), and the signature itself was never the problem.
    """
    script = ROOT / "deploy" / "vps02" / "scripts" / "deploy.ps1"
    text = script.read_text(encoding="utf-8")
    lines = [line.strip() for line in text.splitlines() if "cosign verify" in line]
    assert lines, "the deploy does not verify the signature of the image of the agent"
    for line in lines:
        assert "--certificate-identity-regexp" in line or "--certificate-identity" in line, line
        assert "--certificate-oidc-issuer" in line, line
        assert "token.actions.githubusercontent.com" in line, line
        found = re.search(r"--certificate-identity-regexp\s+'([^']+)'", line)
        assert found, line
        assert re.match(found.group(1), AGENT_SIGNATURE_SUBJECT), found.group(1)
