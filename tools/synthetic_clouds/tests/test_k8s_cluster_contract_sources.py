"""The cluster-content contract: every emitted field cites an official source or is not emitted."""
from __future__ import annotations

import dataclasses
import json
from pathlib import Path
from typing import Any

import pytest

from tools.synthetic_clouds.fidelity.sources import is_official_url
from tools.synthetic_clouds.model import kubernetes as m
from tools.synthetic_clouds.tests.k8s_content_support import CLOUDS, content_for

ROOT = Path(__file__).resolve().parents[3]
CONTRACT_DIR = ROOT / "specs" / "k8s-cluster"
#: The upstream projects whose documentation defines the labels the content emits. Not in
#: ``OFFICIAL_DOMAINS`` (cloud-provider hosts only); accepted HERE, for this contract, as the
#: normative documentation of the Kubernetes and Karpenter APIs themselves.
PROJECT_DOCS = ("kubernetes.io", "karpenter.sh")
STATUSES = {"verified", "observed", "customer-defined", "internal", "unverified"}
#: Surfaces the generator gate counted when this task started (baseline.json).
SURFACES_AT_BASELINE = 60


def _load(cloud: str) -> dict[str, Any]:
    loaded: dict[str, Any] = json.loads((CONTRACT_DIR / f"cluster-content.{cloud}.contract.json").read_text(encoding="utf-8"))
    return loaded


def _host_ok(url: str) -> bool:
    from urllib.parse import urlparse

    host = (urlparse(url).hostname or "").lower()
    return is_official_url(url) or any(host == d or host.endswith("." + d) for d in PROJECT_DOCS)


def _check_entry(name: str, entry: dict[str, Any]) -> None:
    status = entry["status"]
    assert status in STATUSES, name
    if status == "verified":
        assert _host_ok(entry["source_url"]), (name, entry["source_url"])
        assert entry["read_date"] >= "2026-12-04" and len(entry["read_date"]) == 10, name
        for ref in entry.get("reference_urls", []):
            assert ref.startswith("https://"), name
    elif status == "observed":
        assert entry["evidence"] and entry["evidence_date"] == "2026-12-03", name
        assert entry["official_url_missing_reason"], name
    else:
        assert entry["reason"], name


def _emitted_label_keys(cloud: str) -> set[str]:
    content = content_for(cloud)
    keys: set[str] = set()
    for coll in (content.nodes, content.nodeclaims, content.workloads, content.pods, content.namespaces, content.nodepools):
        for obj in coll:
            for attr in ("labels", "pod_labels"):
                keys |= {k for k, _ in getattr(obj, attr, ())}
    return keys


@pytest.mark.parametrize("cloud", CLOUDS)
def test_every_label_and_field_has_a_valid_source_entry(cloud: str) -> None:
    doc = _load(cloud)
    assert doc["cloud"] == cloud
    for table in ("labels", "fields", "not_emitted"):
        for name, entry in doc[table].items():
            _check_entry(f"{table}:{name}", entry)


@pytest.mark.parametrize("cloud", CLOUDS)
def test_no_label_outside_the_contract_is_emitted_and_unverified_ones_are_absent(cloud: str) -> None:
    doc = _load(cloud)
    emitted = _emitted_label_keys(cloud)
    assert emitted <= set(doc["labels"]), sorted(emitted - set(doc["labels"]))
    assert all(doc["labels"][k]["status"] != "unverified" for k in emitted)
    for key, entry in doc["not_emitted"].items():
        assert entry["status"] == "unverified"
        assert key not in emitted
    assert not any(k.startswith("karpenter.azure.com/sku-") for k in emitted)


def test_every_model_field_is_declared_in_every_contract() -> None:
    declared = {f"{name}.{f.name}"
                for name in dir(m) if dataclasses.is_dataclass(getattr(m, name))
                for f in dataclasses.fields(getattr(m, name))}
    for cloud in CLOUDS:
        fields = _load(cloud)["fields"]
        assert declared <= set(fields), sorted(declared - set(fields))
        assert all(fields[k]["status"] != "unverified" for k in declared)


def test_the_eks_cluster_tag_is_documented_for_aws() -> None:
    entry = _load("aws")["fields"]["ClusterIdentity.cost_tag"]
    assert entry["status"] == "verified"
    assert entry["source_url"] == "https://docs.aws.amazon.com/eks/latest/userguide/eks-using-tags.html"


def test_the_export_surfaces_did_not_move() -> None:
    schemas = sorted((ROOT / "specs").glob("*/*.schema.json"))
    assert len(schemas) == SURFACES_AT_BASELINE
    assert not list(CONTRACT_DIR.glob("*.schema.json"))
    assert len(list(CONTRACT_DIR.glob("*.contract.json"))) == 3
