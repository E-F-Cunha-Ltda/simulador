"""Phase 3, Block 2: ElastiCache, Amazon MQ and SNS served by aws-sim.

Every test drives a REAL boto3 client against the app on a real socket, so botocore's own
serializer, signer and parser agree with what the emulator writes. The clients sign with the access
key of an estate account (``sts.access_key_for_account``) in the region they name, which is what scopes
the answer to that account and region (``aws_sim.request_scope``).

CloudPilot's discovery loop is replayed from ``cloud_obs/service_discovery.py:485,532,576`` (the three
paginators) and ``_cloudwatch_published_dimension_values`` / ``_resolve_mq_broker_dimension`` (:413,
:444): the assertions are on what that loop would build, not on a private shape.
"""
from __future__ import annotations

import socket
import threading
import time
from datetime import timedelta
from typing import Any

import boto3
import pytest
import uvicorn
from botocore.exceptions import ClientError

from aws_sim import paging
from aws_sim.projections import sts
from aws_sim.request_scope import RequestScope, from_authorization
from tools.synthetic_clouds.model import aws_services as svc
from tools.synthetic_clouds.model.aws_services import METRICS_BY_KIND, METRICS_BY_NAMESPACE
from tools.synthetic_clouds.model.estate import CanonicalEstate


# Documented enums, copied from the pages (NOT imported from the builder, so a wrong builder constant fails here).
# ElastiCache: CacheCluster.CacheClusterStatus / CacheNode.CacheNodeStatus (API_CacheCluster, API_CacheNode);
# Engine: CreateCacheCluster. Amazon MQ: BrokerSummary.BrokerState / EngineType / DeploymentMode (API_BrokerSummary).
DOCUMENTED_CACHE_ENGINES = {"redis", "memcached"}
DOCUMENTED_CACHE_CLUSTER_STATUSES = {
    "available", "creating", "deleted", "deleting", "incompatible-network", "modifying",
    "rebooting cluster nodes", "restore-failed", "snapshotting",
}
DOCUMENTED_CACHE_NODE_STATUSES = {"available", "creating", "rebooting", "deleting"}
DOCUMENTED_MQ_ENGINE_TYPES = {"ACTIVEMQ", "RABBITMQ"}
DOCUMENTED_MQ_BROKER_STATES = {
    "CREATION_IN_PROGRESS", "CREATION_FAILED", "DELETION_IN_PROGRESS", "RUNNING", "REBOOT_IN_PROGRESS",
    "CRITICAL_ACTION_REQUIRED", "REPLICA",
}
DOCUMENTED_MQ_DEPLOYMENT_MODES = {"SINGLE_INSTANCE", "ACTIVE_STANDBY_MULTI_AZ", "CLUSTER_MULTI_AZ"}

def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


@pytest.fixture(scope="module")
def served() -> Any:
    from aws_sim.api.app import create_app
    from aws_sim.config import load_settings

    app = create_app(load_settings(env={}, SEED="42", PROFILE="small", CURRENCY="USD"))
    port = _free_port()
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 20
    while not server.started and time.monotonic() < deadline:
        time.sleep(0.05)
    assert server.started
    try:
        yield f"http://127.0.0.1:{port}", app.state.estate
    finally:
        server.should_exit = True
        thread.join(timeout=20)


def _client(url: str, service: str, account: str | None, region: str) -> Any:
    key = sts.access_key_for_account(account) if account else "AKIAIOSFODNN7EXAMPLE"
    return boto3.client(service, endpoint_url=url, region_name=region, aws_access_key_id=key, aws_secret_access_key="y")


def _by_uuid(estate: CanonicalEstate) -> dict[str, Any]:
    return {r.identity.uuid: r for r in estate.resources}


def _scopes(estate: CanonicalEstate, profiles: Any) -> list[tuple[str, str]]:
    index = _by_uuid(estate)
    return sorted({(index[p.resource_uuid].parent_scope_id, index[p.resource_uuid].region_id) for p in profiles})


# ── ElastiCache ──────────────────────────────────────────────────────────────


def test_describe_cache_clusters_replays_the_discovery_loop(served: Any) -> None:
    """``_discover_elasticache_sync``: the ids, engines and node ids it builds services from."""
    url, estate = served
    index = _by_uuid(estate)
    seen: set[str] = set()
    for account, region in _scopes(estate, estate.aws_cache_clusters):
        client = _client(url, "elasticache", account, region)
        built: list[tuple[str, str, str]] = []
        for page in client.get_paginator("describe_cache_clusters").paginate(ShowCacheNodeInfo=True):
            for cluster in page.get("CacheClusters", []):
                cluster_id = str(cluster.get("CacheClusterId") or "")
                engine = str(cluster.get("Engine") or "").lower()
                node_ids = [str(n.get("CacheNodeId")) for n in (cluster.get("CacheNodes") or []) if n.get("CacheNodeId")] or ["0001"]
                built.extend((cluster_id, engine, node) for node in node_ids)
        expected = {
            (p.cache_cluster_id, p.engine, node)
            for p in estate.aws_cache_clusters
            if index[p.resource_uuid].parent_scope_id == account and index[p.resource_uuid].region_id == region
            for node in p.node_ids
        }
        assert set(built) == expected and len(built) == len(expected)
        seen.update(cluster_id for cluster_id, _e, _n in built)
    assert seen == {p.cache_cluster_id for p in estate.aws_cache_clusters}


def test_cache_clusters_members_are_documented_and_enums_are_subsets(served: Any) -> None:
    url, estate = served
    documented = {
        "CacheClusterId", "ARN", "CacheNodeType", "Engine", "EngineVersion", "CacheClusterStatus", "NumCacheNodes",
        "PreferredAvailabilityZone", "CacheClusterCreateTime", "ReplicationGroupId", "CacheNodes", "ResponseMetadata",
    }
    node_documented = {"CacheNodeId", "CacheNodeStatus", "CacheNodeCreateTime", "CustomerAvailabilityZone"}
    rows = 0
    for account, region in _scopes(estate, estate.aws_cache_clusters):
        client = _client(url, "elasticache", account, region)
        for cluster in client.describe_cache_clusters(ShowCacheNodeInfo=True)["CacheClusters"]:
            rows += 1
            assert set(cluster) <= documented
            assert cluster["Engine"] in DOCUMENTED_CACHE_ENGINES
            assert cluster["CacheClusterStatus"] in DOCUMENTED_CACHE_CLUSTER_STATUSES
            assert cluster["NumCacheNodes"] == len(cluster["CacheNodes"])
            assert (cluster["Engine"] == "redis") == ("ReplicationGroupId" in cluster)
            if cluster["Engine"] == "redis":
                # replication-group members are ``<group>-001``... and hold ONE node
                assert cluster["CacheClusterId"] == f"{cluster['ReplicationGroupId']}-{int(cluster['CacheClusterId'][-3:]):03d}"
                assert cluster["NumCacheNodes"] == 1
            for node in cluster["CacheNodes"]:
                assert set(node) <= node_documented and node["CacheNodeStatus"] in DOCUMENTED_CACHE_NODE_STATUSES
            assert [n["CacheNodeId"] for n in cluster["CacheNodes"]] == [f"{i:04d}" for i in range(1, cluster["NumCacheNodes"] + 1)]
    assert rows == len(estate.aws_cache_clusters)


def test_cache_nodes_are_only_returned_when_asked(served: Any) -> None:
    url, estate = served
    account, region = _scopes(estate, estate.aws_cache_clusters)[0]
    clusters = _client(url, "elasticache", account, region).describe_cache_clusters()["CacheClusters"]
    assert clusters and all("CacheNodes" not in c for c in clusters)


def test_cache_cluster_lookup_and_refusals(served: Any) -> None:
    url, estate = served
    account, region = _scopes(estate, estate.aws_cache_clusters)[0]
    client = _client(url, "elasticache", account, region)
    first = client.describe_cache_clusters()["CacheClusters"][0]["CacheClusterId"]
    assert [c["CacheClusterId"] for c in client.describe_cache_clusters(CacheClusterId=first)["CacheClusters"]] == [first]
    with pytest.raises(ClientError) as missing:
        client.describe_cache_clusters(CacheClusterId="no-such-cluster")
    assert missing.value.response["Error"]["Code"] == "CacheClusterNotFound"
    assert missing.value.response["ResponseMetadata"]["HTTPStatusCode"] == 404
    with pytest.raises(ClientError) as too_small:
        client.describe_cache_clusters(MaxRecords=5)  # documented range is 20..100
    assert too_small.value.response["Error"]["Code"] == "InvalidParameterValue"
    with pytest.raises(ClientError) as bad_marker:
        client.describe_cache_clusters(Marker="not-a-marker")
    assert bad_marker.value.response["Error"]["Code"] == "InvalidParameterValue"


def test_cache_clusters_are_scoped_to_account_and_region(served: Any) -> None:
    url, estate = served
    index = _by_uuid(estate)
    account, region = _scopes(estate, estate.aws_cache_clusters)[0]
    got = {c["CacheClusterId"] for c in _client(url, "elasticache", account, region).describe_cache_clusters()["CacheClusters"]}
    assert got == {
        p.cache_cluster_id
        for p in estate.aws_cache_clusters
        if index[p.resource_uuid].parent_scope_id == account and index[p.resource_uuid].region_id == region
    }
    other = _client(url, "elasticache", account, "eu-central-1").describe_cache_clusters()["CacheClusters"]
    assert other == []
    # an unsigned-looking key that carries no account sees the whole region
    anonymous = _client(url, "elasticache", None, region).describe_cache_clusters()["CacheClusters"]
    assert len(anonymous) >= len(got)


def test_marker_paging_is_stable_and_complete() -> None:
    rows = list(range(7))
    seen: list[int] = []
    token: str | None = None
    while True:
        chunk, token = paging.page(rows, 3, token)
        seen.extend(chunk)
        if token is None:
            break
    assert seen == rows
    assert paging.page(rows, 3, None)[1] == paging.encode(3)
    with pytest.raises(paging.InvalidToken):
        paging.decode("garbage")


def test_describe_cache_clusters_pages_with_a_marker(served: Any) -> None:
    from aws_sim.api import elasticache as api

    _url, estate = served
    form = {"Action": "DescribeCacheClusters", "Version": api.WIRE.api_version(), "MaxRecords": "1"}
    first = api.dispatch_form(estate, "us-east-1", form, request_scope=RequestScope(), min_records=1)
    assert "<Marker>" in first
    marker = first.split("<Marker>")[1].split("</Marker>")[0]
    second = api.dispatch_form(
        estate, "us-east-1", {**form, "Marker": marker}, request_scope=RequestScope(), min_records=1
    )
    first_id = first.split("<CacheClusterId>")[1].split("</CacheClusterId>")[0]
    second_id = second.split("<CacheClusterId>")[1].split("</CacheClusterId>")[0]
    assert first_id != second_id


# ── SNS ──────────────────────────────────────────────────────────────────────


def test_list_topics_replays_the_discovery_loop(served: Any) -> None:
    """``_discover_sns_sync``: the topic name is the last ``:`` segment of ``TopicArn``."""
    url, estate = served
    index = _by_uuid(estate)
    names: list[str] = []
    for account, region in _scopes(estate, estate.aws_sns_topics):
        client = _client(url, "sns", account, region)
        got = []
        for page in client.get_paginator("list_topics").paginate():
            for topic in page.get("Topics", []):
                arn = str(topic.get("TopicArn") or "")
                assert set(topic) == {"TopicArn"}
                assert arn.startswith(f"arn:aws:sns:{region}:{account}:")
                got.append(arn.rsplit(":", 1)[-1])
        assert sorted(got) == sorted(
            p.topic_name
            for p in estate.aws_sns_topics
            if index[p.resource_uuid].parent_scope_id == account and index[p.resource_uuid].region_id == region
        )
        names.extend(got)
    assert sorted(names) == sorted(p.topic_name for p in estate.aws_sns_topics)


def test_list_topics_pages_with_a_next_token(served: Any) -> None:
    from aws_sim.api import sns as api

    _url, estate = served
    form = {"Action": "ListTopics", "Version": api.WIRE.api_version()}
    first = api.dispatch_form(estate, "us-east-1", form, request_scope=RequestScope(), page_size=2)
    assert "<NextToken>" in first
    token = first.split("<NextToken>")[1].split("</NextToken>")[0]
    second = api.dispatch_form(estate, "us-east-1", {**form, "NextToken": token}, request_scope=RequestScope(), page_size=2)
    assert first.split("<TopicArn>")[1] != second.split("<TopicArn>")[1]
    from aws_sim.api.cloudformation import AwsApiError

    with pytest.raises(AwsApiError):
        api.dispatch_form(estate, "us-east-1", {**form, "NextToken": "garbage"}, request_scope=RequestScope())


# ── Amazon MQ ────────────────────────────────────────────────────────────────


def test_list_brokers_replays_the_discovery_loop(served: Any) -> None:
    """``_discover_mq_sync``: ``BrokerId``, ``BrokerName`` and ``EngineType`` of every summary."""
    url, estate = served
    index = _by_uuid(estate)
    documented = {
        "BrokerArn", "BrokerId", "BrokerName", "BrokerState", "Created", "DeploymentMode", "EngineType",
        "HostInstanceType", "ResponseMetadata",
    }
    found: dict[str, dict[str, Any]] = {}
    for account, region in _scopes(estate, estate.aws_mq_brokers):
        client = _client(url, "mq", account, region)
        summaries: list[dict[str, Any]] = []
        for page in client.get_paginator("list_brokers").paginate():
            summaries.extend(page.get("BrokerSummaries", []))
        expected = {
            p.broker_name
            for p in estate.aws_mq_brokers
            if index[p.resource_uuid].parent_scope_id == account and index[p.resource_uuid].region_id == region
        }
        assert {s["BrokerName"] for s in summaries} == expected
        for summary in summaries:
            assert set(summary) <= documented
            assert summary["EngineType"] in DOCUMENTED_MQ_ENGINE_TYPES
            assert summary["BrokerState"] in DOCUMENTED_MQ_BROKER_STATES
            assert summary["DeploymentMode"] in DOCUMENTED_MQ_DEPLOYMENT_MODES
            assert summary["BrokerArn"].endswith(f":broker:{summary['BrokerName']}:{summary['BrokerId']}")
            assert summary["BrokerId"].startswith("b-")
            found[summary["BrokerName"]] = summary
    assert set(found) == {p.broker_name for p in estate.aws_mq_brokers}


def test_list_brokers_validates_max_results_and_pages(served: Any) -> None:
    url, estate = served
    account, region = _scopes(estate, estate.aws_mq_brokers)[0]
    client = _client(url, "mq", account, region)
    for bad in (4, 101):
        with pytest.raises(ClientError) as refused:
            client.list_brokers(MaxResults=bad)
        assert refused.value.response["ResponseMetadata"]["HTTPStatusCode"] == 400
    anonymous = _client(url, "mq", None, region)
    first = anonymous.list_brokers(MaxResults=5)
    assert len(first["BrokerSummaries"]) <= 5
    with pytest.raises(ClientError):
        client.list_brokers(NextToken="garbage")


def _published_dimension_values(client: Any, namespace: str, dimension: str) -> set[str]:
    """``service_discovery._cloudwatch_published_dimension_values`` (:413), verbatim logic."""
    values: set[str] = set()
    for page in client.get_paginator("list_metrics").paginate(Namespace=namespace, Dimensions=[{"Name": dimension}]):
        for metric in page.get("Metrics", []):
            for item in metric.get("Dimensions", []):
                if item.get("Name") == dimension and item.get("Value"):
                    values.add(str(item["Value"]))
    return values


def _resolve_mq_broker_dimension(broker_id: str, broker_name: str, published: set[str]) -> str:
    """``service_discovery._resolve_mq_broker_dimension`` (:444), verbatim logic."""
    for candidate in (broker_id, broker_name):
        if candidate and candidate in published:
            return candidate
    if broker_name:
        suffixed = sorted(value for value in published if value.startswith(f"{broker_name}-"))
        if suffixed:
            return suffixed[0]
    return broker_name or broker_id


def test_the_broker_dimension_resolves_through_list_metrics(served: Any) -> None:
    url, estate = served
    index = _by_uuid(estate)
    for account, region in _scopes(estate, estate.aws_mq_brokers):
        cloudwatch = _client(url, "cloudwatch", account, region)
        published = _published_dimension_values(cloudwatch, "AWS/AmazonMQ", "Broker")
        assert published, "the Broker dimension must be published for the region's brokers"
        for profile in estate.aws_mq_brokers:
            resource = index[profile.resource_uuid]
            if (resource.parent_scope_id, resource.region_id) != (account, region):
                continue
            resolved = _resolve_mq_broker_dimension(profile.broker_id, profile.broker_name, published)
            assert resolved == profile.cloudwatch_broker_dimension
            # ActiveMQ publishes ``<name>-1`` (single instance); RabbitMQ the bare name.
            assert resolved.endswith("-1") == (profile.engine_type == svc.MQ_ENGINE_ACTIVEMQ)


# ── CloudWatch ───────────────────────────────────────────────────────────────


def _window(estate: CanonicalEstate) -> tuple[Any, Any]:
    from datetime import UTC, datetime, time

    return (
        datetime.combine(estate.sim_start, time(0, 0), tzinfo=UTC),
        datetime.combine(estate.sim_now + timedelta(days=1), time(0, 0), tzinfo=UTC),
    )


def _get(cloudwatch: Any, estate: CanonicalEstate, namespace: str, metric: str, dims: list[dict[str, str]], stat: str) -> Any:
    start, end = _window(estate)
    answer = cloudwatch.get_metric_data(
        MetricDataQueries=[
            {"Id": "q", "MetricStat": {"Metric": {"Namespace": namespace, "MetricName": metric, "Dimensions": dims}, "Period": 3600, "Stat": stat}}
        ],
        StartTime=start,
        EndTime=end,
    )
    return answer["MetricDataResults"][0]


def test_get_metric_data_serves_the_three_namespaces(served: Any) -> None:
    url, estate = served
    index = _by_uuid(estate)
    hours = ((estate.sim_now - estate.sim_start).days + 1) * 24
    redis = next(p for p in estate.aws_cache_clusters if p.engine == "redis")
    memcached = next(p for p in estate.aws_cache_clusters if p.engine == "memcached")
    activemq = next(p for p in estate.aws_mq_brokers if p.engine_type == "ACTIVEMQ")
    rabbit = next(p for p in estate.aws_mq_brokers if p.engine_type == "RABBITMQ")
    topic = estate.aws_sns_topics[0]
    cases: list[tuple[Any, str, str, list[dict[str, str]], str]] = [
        (redis, "AWS/ElastiCache", "CPUUtilization", [("CacheClusterId", redis.cache_cluster_id), ("CacheNodeId", "0001")], "Average"),
        (memcached, "AWS/ElastiCache", "GetHits", [("CacheClusterId", memcached.cache_cluster_id), ("CacheNodeId", "0002")], "Sum"),
        (activemq, "AWS/AmazonMQ", "CpuUtilization", [("Broker", activemq.cloudwatch_broker_dimension)], "Average"),
        (rabbit, "AWS/AmazonMQ", "SystemCpuUtilization", [("Broker", rabbit.broker_name)], "Average"),
        (topic, "AWS/SNS", "NumberOfMessagesPublished", [("TopicName", topic.topic_name)], "Sum"),
    ]
    for profile, namespace, metric, dims, stat in cases:
        resource = index[profile.resource_uuid]
        cloudwatch = _client(url, "cloudwatch", resource.parent_scope_id, resource.region_id)
        result = _get(cloudwatch, estate, namespace, metric, [{"Name": n, "Value": v} for n, v in dims], stat)
        assert len(result["Values"]) == hours, (namespace, metric)
        assert result["StatusCode"] == "Complete"
    # CloudWatch matches the whole dimension set: the cluster id alone is not a published metric
    redis_resource = index[redis.resource_uuid]
    cloudwatch = _client(url, "cloudwatch", redis_resource.parent_scope_id, redis_resource.region_id)
    partial = _get(cloudwatch, estate, "AWS/ElastiCache", "CPUUtilization", [{"Name": "CacheClusterId", "Value": redis.cache_cluster_id}], "Average")
    assert partial["Values"] == []


def test_list_metrics_names_are_documented_and_dimensioned(served: Any) -> None:
    url, estate = served
    seen: dict[str, set[str]] = {ns: set() for ns in METRICS_BY_NAMESPACE}
    dims_of = {"AWS/ElastiCache": {"CacheClusterId", "CacheNodeId"}, "AWS/AmazonMQ": {"Broker"}, "AWS/SNS": {"TopicName"}}
    for region in sorted({r.region_id for r in estate.resources if r.identity.provider == "aws"}):
        cloudwatch = _client(url, "cloudwatch", None, region)
        for namespace, allowed in METRICS_BY_NAMESPACE.items():
            for page in cloudwatch.get_paginator("list_metrics").paginate(Namespace=namespace):
                for metric in page["Metrics"]:
                    assert metric["MetricName"] in allowed
                    assert {d["Name"] for d in metric["Dimensions"]} == dims_of[namespace]
                    seen[namespace].add(metric["MetricName"])
    assert seen["AWS/ElastiCache"] >= set(METRICS_BY_KIND["redis"]) | set(METRICS_BY_KIND["memcached"])
    assert seen["AWS/AmazonMQ"] >= set(METRICS_BY_KIND["ACTIVEMQ"]) | set(METRICS_BY_KIND["RABBITMQ"])
    assert seen["AWS/SNS"] == set(METRICS_BY_KIND["sns"])


def test_a_name_only_dimension_filter_matches_any_value(served: Any) -> None:
    """CloudWatch's ``Dimensions=[{Name: Broker}]`` (no Value) matches every value of that dimension."""
    url, estate = served
    account, region = _scopes(estate, estate.aws_mq_brokers)[0]
    cloudwatch = _client(url, "cloudwatch", account, region)
    rows = cloudwatch.list_metrics(Namespace="AWS/AmazonMQ", Dimensions=[{"Name": "Broker"}])["Metrics"]
    assert rows and all(r["Dimensions"][0]["Name"] == "Broker" for r in rows)


def test_the_signed_scope_is_read_from_the_authorization_header() -> None:
    header = (
        f"AWS4-HMAC-SHA256 Credential={sts.access_key_for_account('123456789012')}/20260101/eu-west-1/sns/aws4_request, "
        "SignedHeaders=host, Signature=x"
    )
    assert from_authorization(header) == RequestScope(account="123456789012", region="eu-west-1")
    assert from_authorization(None) == RequestScope()
    assert from_authorization("garbage") == RequestScope()
