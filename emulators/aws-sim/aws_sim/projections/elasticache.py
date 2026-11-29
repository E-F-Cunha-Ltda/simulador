"""The ElastiCache projection: ``DescribeCacheClusters`` over the estate's ``elasticache_cluster`` resources.

Official shape (pages consulted 2026-11-28):
https://docs.aws.amazon.com/AmazonElastiCache/latest/APIReference/API_CacheCluster.html,
https://docs.aws.amazon.com/AmazonElastiCache/latest/APIReference/API_CacheNode.html and
https://docs.aws.amazon.com/AmazonElastiCache/latest/APIReference/API_DescribeCacheClusters.html.

Members emitted, all documented: ``CacheClusterId``, ``ARN``, ``CacheNodeType``, ``Engine``
(``redis`` or ``memcached``), ``EngineVersion``, ``CacheClusterStatus``, ``NumCacheNodes``,
``PreferredAvailabilityZone``, ``CacheClusterCreateTime``, ``ReplicationGroupId`` (a Redis member
only) and, when ``ShowCacheNodeInfo`` is true, ``CacheNodes[]`` with ``CacheNodeId`` (``0001``..),
``CacheNodeStatus``, ``CacheNodeCreateTime`` and ``CustomerAvailabilityZone``.

Deliberately NOT emitted (``unverified`` / no estate source): ``Endpoint`` / ``ConfigurationEndpoint``
(the regional abbreviation of the host name, e.g. ``usw2`` in the page's example, is not
documented as a mapping), ``CacheSubnetGroupName``, ``SecurityGroups``, snapshot and maintenance
windows, encryption flags and log delivery: the estate models none of them.
``CacheClusterCreateTime`` comes from the earliest billed day (the only timestamp the estate asserts)
and is omitted for a cluster never billed. ``Valkey`` is not emitted: the ``Engine`` description
lists only ``memcached`` and ``redis``.
"""
from __future__ import annotations

from datetime import datetime
from typing import Any

from tools.synthetic_clouds.model.aws_services import AwsCacheClusterProfile
from tools.synthetic_clouds.model.estate import CanonicalEstate
from tools.synthetic_clouds.model.resource import Resource

from aws_sim import arns, scope
from aws_sim.request_scope import RequestScope

RESOURCE_TYPE = "elasticache_cluster"


def _row(
    profile: AwsCacheClusterProfile, resource: Resource, created: datetime | None, *, show_nodes: bool
) -> dict[str, Any]:
    zone = f"{resource.region_id}a"
    row: dict[str, Any] = {
        "CacheClusterId": profile.cache_cluster_id,
        "ARN": arns.resource_arn(resource),
        "CacheNodeType": profile.cache_node_type,
        "Engine": profile.engine,
        "EngineVersion": profile.engine_version,
        "CacheClusterStatus": profile.cache_cluster_status,
        "NumCacheNodes": profile.num_cache_nodes,
        "PreferredAvailabilityZone": zone,
    }
    if created is not None:
        row["CacheClusterCreateTime"] = created
    if profile.replication_group_id is not None:
        row["ReplicationGroupId"] = profile.replication_group_id
    if show_nodes:
        nodes = []
        for node_id in profile.node_ids:
            node: dict[str, Any] = {
                "CacheNodeId": node_id,
                "CacheNodeStatus": "available",
                "CustomerAvailabilityZone": zone,
            }
            if created is not None:
                node["CacheNodeCreateTime"] = created
            nodes.append(node)
        row["CacheNodes"] = nodes
    return row


def clusters(
    estate: CanonicalEstate, request_scope: RequestScope, *, cluster_id: str | None = None, show_nodes: bool = False
) -> tuple[dict[str, Any], ...]:
    """The clusters the request's account owns in its region, ordered by ``CacheClusterId``."""
    first_charge = scope.first_charge(estate)
    index = scope.resource_index(estate)
    rows = []
    for profile in estate.aws_cache_clusters:
        resource = index.get(profile.resource_uuid)
        if resource is None or not request_scope.admits(resource):
            continue
        if cluster_id is not None and profile.cache_cluster_id != cluster_id:
            continue
        rows.append(_row(profile, resource, first_charge.get(profile.resource_uuid), show_nodes=show_nodes))
    return tuple(sorted(rows, key=lambda row: row["CacheClusterId"]))