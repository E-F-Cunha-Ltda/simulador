"""FEAT-003: the Karpenter objects the seeder writes (decision D2: fidelity objects + the ``kwok-lab`` pool) and the
Service ``karpenter`` whose pod the metrics shim answers for (decision D1). Runs against the fake apiserver of
``test_k8s_seed_apiserver``."""
from __future__ import annotations

import json
from typing import Any

import pytest

from tools.synthetic_clouds.k8s_content.bundle import build_bundle
from tools.synthetic_clouds.k8s_seed import karpenter as k
from tools.synthetic_clouds.k8s_seed import manifests as m
from tools.synthetic_clouds.k8s_seed.client import KubeClient
from tools.synthetic_clouds.k8s_seed.seed import Seeder, crd_files
from tools.synthetic_clouds.tests.test_k8s_seed_apiserver import AS_OF, FakeApi, api  # noqa: F401  (api: fixture)

CLOUDS = ("aws", "azure", "gcp")
NODECLASS_PLURAL = {"aws": "ec2nodeclasses", "azure": "aksnodeclasses", "gcp": "gcenodeclasses"}


@pytest.fixture(scope="module", params=CLOUDS)
def bundle(request: pytest.FixtureRequest) -> dict[str, Any]:
    out: dict[str, Any] = json.loads(json.dumps(build_bundle(request.param, AS_OF)))
    return out


def _seed(url: str, bundle: dict[str, Any], **kw: Any) -> Any:
    return Seeder(KubeClient(url, "test-token", None), bundle, workers=4, karpenter=True, **kw).run()


def test_fidelity_objects_carry_status_and_the_cloud_nodeclass(api: tuple[FakeApi, str], bundle: dict[str, Any]) -> None:  # noqa: F811
    fake, url = api
    _seed(url, bundle)
    cloud = bundle["cloud"]
    pool = fake.objects[("nodepools", "", "default")]
    spec_ref = pool["spec"]["template"]["spec"]["nodeClassRef"]
    assert spec_ref["kind"] == k.NODECLASS_KIND[cloud] and spec_ref["name"] == "default"
    assert {c["type"] for c in pool["status"]["conditions"]} >= {"Ready", "NodeClassReady"}
    assert pool["status"]["nodes"] == 1 and "cpu" in pool["status"]["resources"]
    assert (NODECLASS_PLURAL[cloud], "", "default") in fake.objects
    claim = next(o for (p, _, _), o in fake.objects.items() if p == "nodeclaims")
    assert claim["status"]["providerID"] and claim["status"]["nodeName"] in {n["name"] for n in bundle["content"]["nodes"]}
    assert claim["metadata"]["ownerReferences"][0]["uid"] == pool["metadata"]["uid"]  # the REAL uid, not the bundle's
    assert any(c["type"] == "Ready" and c["status"] == "True" for c in claim["status"]["conditions"])


def test_nodeclass_specs_satisfy_the_required_fields_of_the_served_crd(bundle: dict[str, Any]) -> None:
    cloud = bundle["cloud"]
    item = k.nodeclass_item(cloud, bundle["content"]["nodeclasses"][0], bundle["content"]["identity"]["name"])
    spec = item.obj["spec"]
    if cloud == "aws":
        assert spec["amiSelectorTerms"] and spec["subnetSelectorTerms"] and spec["securityGroupSelectorTerms"] and spec["role"]
        assert "amiFamily" not in spec  # the CRD refuses it next to an alias
    elif cloud == "azure":
        assert spec["imageFamily"] == "Ubuntu" and isinstance(spec["osDiskSizeGB"], int)
    else:
        assert spec["imageSelectorTerms"][0] == {"family": "ContainerOptimizedOS", "channel": "cluster"}
        assert spec["disks"][0]["boot"] is True


def test_lab_pool_uses_the_kwok_nodeclass_and_is_switchable(api: tuple[FakeApi, str], bundle: dict[str, Any]) -> None:  # noqa: F811
    fake, url = api
    _seed(url, bundle)
    lab = fake.objects[("nodepools", "", k.LAB_POOL)]
    assert lab["spec"]["template"]["spec"]["nodeClassRef"]["kind"] == "KWOKNodeClass"
    assert lab["spec"]["limits"] == {"cpu": "4"}
    assert lab["spec"]["disruption"]["consolidationPolicy"] == "WhenEmptyOrUnderutilized"
    reqs = {r["key"]: r["values"] for r in lab["spec"]["template"]["spec"]["requirements"]}
    assert reqs["karpenter.sh/capacity-type"] == ["on-demand"]
    assert ("kwoknodeclasses", "", k.LAB_CLASS) in fake.objects


def test_no_lab_flag_skips_the_lab_pool(api: tuple[FakeApi, str], bundle: dict[str, Any]) -> None:  # noqa: F811
    fake, url = api
    _seed(url, bundle, lab=False)
    assert ("nodepools", "", k.LAB_POOL) not in fake.objects and not any(p == "kwoknodeclasses" for p, _, _ in fake.objects)
    assert ("nodepools", "", "default") in fake.objects


def test_service_exists_on_eks_and_gke_never_on_aks(api: tuple[FakeApi, str], bundle: dict[str, Any]) -> None:  # noqa: F811
    fake, url = api
    _seed(url, bundle)
    cloud = bundle["cloud"]
    services = {(ns, n) for (p, ns, n) in fake.objects if p == "services"}
    if cloud == "azure":
        assert not any(n == "karpenter" for _, n in services) and k.service_object(cloud) is None
        assert not any(p == "deployments" and n == "karpenter" for p, _, n in fake.objects)
        return
    ns = k.SERVICE_NAMESPACE[cloud]
    svc = fake.objects[("services", ns, "karpenter")]
    port = svc["spec"]["ports"][0]
    assert port["name"] == "http-metrics" and port["port"] == 8080 and port["targetPort"] == "http-metrics"
    deploy = fake.objects[("deployments", ns, "karpenter")]
    ports = deploy["spec"]["template"]["spec"]["containers"][0]["ports"]
    assert ports == [{"name": "http-metrics", "containerPort": 8080, "protocol": "TCP"}]


def test_karpenter_events_follow_the_claim(api: tuple[FakeApi, str], bundle: dict[str, Any]) -> None:  # noqa: F811
    fake, url = api
    _seed(url, bundle)
    claim_uid = next(o for (p, _, _), o in fake.objects.items() if p == "nodeclaims")["metadata"]["uid"]
    events = [o for (p, _, _), o in fake.objects.items() if p == "events" and o["involvedObject"]["kind"] == "NodeClaim"]
    assert len(events) == 3 and {e["involvedObject"]["uid"] for e in events} == {claim_uid}


def test_second_run_reports_zero_changes(api: tuple[FakeApi, str], bundle: dict[str, Any]) -> None:  # noqa: F811
    _, url = api
    _seed(url, bundle)
    assert _seed(url, bundle).changes == 0


def test_pod_ip_is_written_to_the_status_subresource_of_the_karpenter_pod(api: tuple[FakeApi, str], bundle: dict[str, Any]) -> None:  # noqa: F811
    fake, url = api
    cloud = bundle["cloud"]
    client = KubeClient(url, "test-token", None)
    _seed(url, bundle)
    if cloud == "azure":
        assert k.set_karpenter_pod_ip(client, bundle, "172.19.0.9") is None
        return
    name = k.set_karpenter_pod_ip(client, bundle, "172.19.0.9")
    assert name is not None
    pod = fake.objects[("pods", k.SERVICE_NAMESPACE[cloud], name)]
    assert pod["status"] == {"podIP": "172.19.0.9", "podIPs": [{"ip": "172.19.0.9"}]}
    patched = [b for path, b, _ in fake.bodies if path.startswith(f"/api/v1/namespaces/{k.SERVICE_NAMESPACE[cloud]}/pods/{name}/status")]
    assert patched and "spec" not in patched[-1]


def test_crd_sets_add_runtime_and_lab_only_on_demand(bundle: dict[str, Any]) -> None:
    cloud = bundle["cloud"]
    plain = {p.name for p in crd_files(cloud)}
    run = {p.name for p in crd_files(cloud, karpenter=True)}
    lab = {p.name for p in crd_files(cloud, karpenter=True, lab=True)}
    assert "nodeoverlays.karpenter.sh.json" not in plain and "nodeoverlays.karpenter.sh.json" in run
    assert "kwoknodeclasses.karpenter.kwok.sh.json" not in run and "kwoknodeclasses.karpenter.kwok.sh.json" in lab


def test_karpenter_kinds_are_registered_and_prunable() -> None:
    for kind in ("NodePool", "NodeClaim", "EC2NodeClass", "AKSNodeClass", "GCENodeClass", "KWOKNodeClass"):
        assert kind in m.R and kind in m.PRUNABLE
    assert m.R["NodePool"].path(name="x") == "/apis/karpenter.sh/v1/nodepools/x"
