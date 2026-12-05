"""Golden test: the instance-types file of each cloud has the shape of the Go ``InstanceTypeOptions`` of the
Karpenter KWOK provider v1.15.1 (``kwok/cloudprovider/helpers.go``) and is deterministic."""
from __future__ import annotations

import json
from functools import cache
from typing import Any

import pytest

from tools.synthetic_clouds.k8s_content.bundle import HML_PROFILE, HML_SEED, build_bundle
from tools.synthetic_clouds.k8s_content.karpenter_types import build_instance_types, render

AS_OF = "2026-02-10T12:00:00Z"
GO_KEYS = {"name", "architecture", "operatingSystems", "resources", "offerings"}
OFFERING_KEYS = {"Price", "Available", "Requirements"}


@cache
def _bundle(cloud: str) -> dict[str, Any]:
    return build_bundle(cloud, AS_OF, seed=HML_SEED, profile=HML_PROFILE[cloud])


@pytest.mark.parametrize("cloud", ["aws", "azure", "gcp"])
def test_file_has_the_go_struct_shape(cloud: str) -> None:
    types = json.loads(render(_bundle(cloud)))
    assert types
    for t in types:
        assert set(t) == GO_KEYS
        assert t["architecture"] == "amd64" and t["operatingSystems"] == ["linux"]
        assert {"cpu", "memory", "pods"} <= set(t["resources"])
        for off in t["offerings"]:
            assert set(off) == OFFERING_KEYS and off["Available"] is True and off["Price"] > 0
            keys = {r["key"]: r for r in off["Requirements"]}
            assert keys["karpenter.sh/capacity-type"]["values"] == ["on-demand"]  # no spot: no price source
            assert len(keys["topology.kubernetes.io/zone"]["values"]) == 1
            assert all(r["operator"] == "In" and len(r["values"]) == 1 for r in off["Requirements"])


@pytest.mark.parametrize("cloud", ["aws", "azure", "gcp"])
def test_zones_are_the_regions_and_price_is_the_estates(cloud: str) -> None:
    bundle = _bundle(cloud)
    region = bundle["content"]["identity"]["region"]
    for t in build_instance_types(bundle):
        zones = {o["Requirements"][1]["values"][0] for o in t["offerings"]}
        assert zones and all(z.startswith(region) for z in zones)
        assert {o["Price"] for o in t["offerings"]} == {float(bundle["content"]["unit_price_usd_per_node_hour"])}


def test_provider_labels_ride_on_the_offerings() -> None:
    aws = build_instance_types(_bundle("aws"))[0]["offerings"][0]["Requirements"]
    assert {"karpenter.k8s.aws/instance-family", "karpenter.k8s.aws/instance-size"} <= {r["key"] for r in aws}
    azure = build_instance_types(_bundle("azure"))[0]["offerings"][0]["Requirements"]
    assert not any(r["key"].startswith("karpenter.azure.com/sku-") for r in azure)  # unverified, not emitted


@pytest.mark.parametrize("cloud", ["aws", "azure", "gcp"])
def test_render_is_deterministic(cloud: str) -> None:
    assert render(_bundle(cloud)) == render(_bundle(cloud))
