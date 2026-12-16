"""Every resource name the simulator publishes must be one the cloud accepts (FR-D3 retired, 2026-12-16).

The naming rule of each resource type lives in `specs/<provider>/resource-naming.contract.json`;
a rule without an official source read on 2026-12-16 is `unverified` and the name follows the strictest
lowercase/hyphen shape. This test reads the contract, then checks every estate resource name and every
name the k8s-sim fixtures and the HML seed publish against it.
"""
from __future__ import annotations

import importlib.util
import json
import re
from functools import cache
from pathlib import Path
from typing import Any

import pytest

from tools.synthetic_clouds.generate.constants import PROVIDER_KEYS, PROVIDER_SERVICES
from tools.synthetic_clouds.tests.k8s_content_support import CLOUDS, content_for, estate_for

ROOT = Path(__file__).resolve().parents[3]
FIXTURES = ROOT / "emulators" / "k8s-sim" / "k8s_sim" / "fixtures"
CLUSTER_TYPE = {"aws": "eks_cluster", "azure": "aks_cluster", "gcp": "gke_cluster"}
OFFICIAL_HOSTS = (
    "docs.aws.amazon.com",
    "learn.microsoft.com",
    "docs.cloud.google.com",
    "cloud.google.com",
)


@cache
def _contract(provider: str) -> dict[str, Any]:
    return json.loads((ROOT / "specs" / provider / "resource-naming.contract.json").read_text(encoding="utf-8"))


def _valid(provider: str, resource_type: str, name: str) -> bool:
    rule = _contract(provider)["rules"][resource_type]
    pattern = re.compile(rule["pattern"])
    if re.fullmatch(pattern, name) is None:
        return False
    return not ("max_length" in rule and len(name) > rule["max_length"])


@pytest.mark.parametrize("provider", PROVIDER_KEYS)
def test_every_generated_resource_type_has_a_naming_rule_with_source(provider: str) -> None:
    doc = _contract(provider)
    assert doc["contract"] == "resource-naming" and doc["provider"] == provider
    types = {entry[0] for entry in PROVIDER_SERVICES[provider]}
    assert types <= set(doc["rules"]), sorted(types - set(doc["rules"]))
    for resource_type, rule in doc["rules"].items():
        assert rule["status"] in {"verified", "unverified"}, resource_type
        assert rule["pattern"], resource_type
        if rule["status"] == "verified":
            host = (rule["source_url"].split("/")[2]).lower()
            assert any(host == h or host.endswith("." + h) for h in OFFICIAL_HOSTS), resource_type
            assert len(rule["consulted_at"]) == 10 and rule["consulted_at"] >= "2026-12-16", resource_type
        else:
            assert rule["reason"] and len(rule["reason"]) > 20, resource_type


@pytest.mark.parametrize("cloud", CLOUDS)
def test_every_estate_resource_name_is_accepted_by_its_type_rule(cloud: str) -> None:
    estate = estate_for(cloud)
    rules = _contract(cloud)["rules"]
    bad = [
        (r.resource_type, r.resource_name)
        for r in estate.resources
        if r.resource_type in rules and not _valid(cloud, r.resource_type, r.resource_name)
    ]
    assert bad == []
    assert all(r.resource_type in rules for r in estate.resources if r.resource_type in {e[0] for e in PROVIDER_SERVICES[cloud]})


@pytest.mark.parametrize("cloud", CLOUDS)
def test_published_cluster_fixtures_carry_valid_cluster_names(cloud: str) -> None:
    cluster_type = CLUSTER_TYPE[cloud]
    published: list[tuple[str, str]] = []
    for fixture in (f"cluster_content.{cloud}.json", f"karpenter_metrics.{cloud}.json"):
        path = FIXTURES / fixture
        if path.is_file():
            published.append((fixture, json.loads(path.read_text(encoding="utf-8"))["cluster"]["name"]
                              if isinstance(json.loads(path.read_text(encoding="utf-8"))["cluster"], dict)
                              else json.loads(path.read_text(encoding="utf-8"))["cluster"]))
    published.append((f"generated content {cloud}", content_for(cloud).identity.name))
    assert published
    assert [(src, name) for src, name in published if not _valid(cloud, cluster_type, name)] == []


def test_the_hml_seed_publishes_valid_cluster_names() -> None:
    path = ROOT / "deploy" / "vps02" / "bin" / "seed_hml_accounts.py"
    spec = importlib.util.spec_from_file_location("seed_hml_accounts_under_test", path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    bad = []
    for cloud, entry in module.K8S_CLUSTERS.items():
        cluster_type = CLUSTER_TYPE[cloud]
        if not _valid(cloud, cluster_type, entry["name"]):
            bad.append((cloud, entry["name"]))
        if f"clusters/{entry['name']}" not in entry["cluster_id"] and not entry["cluster_id"].endswith("/" + entry["name"]):
            bad.append((cloud, entry["cluster_id"]))
    assert bad == []
