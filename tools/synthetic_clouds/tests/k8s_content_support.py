"""Shared fixtures: the HML estates (seed 123) and the three selected clusters' content."""
from __future__ import annotations

from functools import cache

from tools.synthetic_clouds.generate.estate_builder import build_estate
from tools.synthetic_clouds.generate.k8s_content import HML_ACCOUNTS, build_cluster_content, select_cluster
from tools.synthetic_clouds.k8s_content.bundle import HML_PROFILE, HML_SEED
from tools.synthetic_clouds.model.kubernetes import ClusterContent

AS_OF = "2026-02-10T12:00:00Z"
CLOUDS = ("aws", "azure", "gcp")


@cache
def estate_for(cloud: str):  # type: ignore[no-untyped-def]
    return build_estate(HML_SEED, HML_PROFILE[cloud], "USD")


@cache
def content_for(cloud: str, as_of: str = AS_OF) -> ClusterContent:
    estate = estate_for(cloud)
    cluster = select_cluster(estate, HML_ACCOUNTS[cloud], cloud)
    return build_cluster_content(estate, cluster, seed=HML_SEED, as_of=as_of, cloud=cloud)
