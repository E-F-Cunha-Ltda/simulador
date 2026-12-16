"""SIM-K8S-F1 item 3: the HML seeds the clusters without the ``kwok-lab`` pool.

The lab pool (NodePool ``kwok-lab`` + ``KWOKNodeClass`` ``default``) is a LOCAL harness feature: the governed-write
contract tests (tests/contract_cloudpilot) run against deploy/k8s-kwok and patch both pools. HML is what CloudPilot
reads, and no surface read by the product may return a NodePool/NodeClass ``KWOK*``, a NodeClaim/Node with
``providerID kwok://`` or a node of the lab. The decision is therefore to not seed the lab on vps-02
(``--no-lab``) and to prune the lab objects a previous seed left behind (``--prune``); the seeder default stays on
for the local harness.
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import pytest

from tools.synthetic_clouds.k8s_content.bundle import build_bundle
from tools.synthetic_clouds.k8s_seed import karpenter as k
from tools.synthetic_clouds.k8s_seed.client import KubeClient
from tools.synthetic_clouds.k8s_seed.seed import Seeder
from tools.synthetic_clouds.tests.test_k8s_seed_apiserver import AS_OF, FakeApi, api  # noqa: F401  (api: fixture)

ROOT = Path(__file__).resolve().parents[3]
SEED_SCRIPT = ROOT / "deploy" / "vps02" / "bin" / "k8s-seed.sh"


@pytest.fixture(scope="module")
def bundle() -> dict[str, Any]:
    return json.loads(json.dumps(build_bundle("aws", AS_OF)))


def test_the_hml_seed_script_never_seeds_the_lab_and_prunes_stale_objects() -> None:
    text = SEED_SCRIPT.read_text(encoding="utf-8")
    calls = [ln.strip() for ln in text.splitlines() if re.search(r"^\s*seed \S+ \S+ .*--karpenter\b", ln)]
    assert calls, "k8s-seed.sh must seed the Karpenter objects"
    without_lab = [c for c in calls if "--no-lab" not in c]
    assert not without_lab, f"kwok-lab would be seeded in HML: {without_lab}"
    without_prune = [c for c in calls if "--prune" not in c]
    assert not without_prune, f"stale lab objects would survive a deploy: {without_prune}"


def test_a_lab_seed_then_a_pruned_no_lab_seed_removes_the_lab_objects(api: tuple[FakeApi, str], bundle: dict[str, Any]) -> None:  # noqa: F811
    fake, url = api
    client = KubeClient(url, "test-token", None)
    Seeder(client, bundle, workers=4, karpenter=True).run()
    assert ("nodepools", "", k.LAB_POOL) in fake.objects
    assert ("kwoknodeclasses", "", k.LAB_CLASS) in fake.objects
    report = Seeder(client, bundle, workers=4, karpenter=True, lab=False).run(prune=True)
    assert ("nodepools", "", k.LAB_POOL) not in fake.objects
    assert not [key for key in fake.objects if key[0] == "kwoknodeclasses"]
    assert ("nodepools", "", "default") in fake.objects  # the fidelity pool stays
    assert report.deleted["NodePool"] >= 1 and report.deleted["KWOKNodeClass"] == 1

@pytest.mark.parametrize("cloud", ("eks", "gke"))
def test_the_hml_shim_does_not_scrape_the_lab_controller(cloud: str) -> None:
    unit = ROOT / "deploy" / "vps02" / "quadlet" / f"k8s-{cloud}-shim.container"
    assert "KARPENTER_SCRAPE_URL" not in unit.read_text(encoding="utf-8"), unit.name
