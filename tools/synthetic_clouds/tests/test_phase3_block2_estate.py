"""Phase 3, Block 2: the ElastiCache, Amazon MQ and SNS resources of the estate.

Each property the block promises is pinned here:

* **Deterministic** -- two builds of the same ``(seed, profile, currency)`` are identical.
* **Invariant** -- nothing that existed before moves. The digests of the pre-existing resources and
  billing lines are pinned in ``test_phase3_block1_estate`` (they filter the three new types out);
  here the new resources are checked to be appended AFTER the base ones.
* **Bound** -- every profile points at an existing AWS resource of its type and the integrity gate
  refuses a broken binding.
* **Coherent** -- billing, metering and identifiers agree: ElastiCache bills node-hours, a broker
  bills 24 hours, an SNS topic bills the millions of requests its published-messages series counted
  that day, and every metric name is one the CloudWatch pages of the service define.
"""
from __future__ import annotations

from dataclasses import replace
from decimal import Decimal
from typing import Any

import pytest

from tools.synthetic_clouds.generate.aws_extension import short_hash
from tools.synthetic_clouds.generate.estate_builder import build_estate
from tools.synthetic_clouds.model import aws_services as svc
from tools.synthetic_clouds.model.estate import CanonicalEstate
from tools.synthetic_clouds.validate import integrity

_NEW_TYPES = ("elasticache_cluster", "mq_broker", "sns_topic")


@pytest.fixture(scope="module", params=(42, 123))
def built(request: pytest.FixtureRequest) -> tuple[int, CanonicalEstate]:
    return int(request.param), build_estate(int(request.param), "small", "USD")


def _new(estate: CanonicalEstate) -> list[Any]:
    return [r for r in estate.resources if r.resource_type in _NEW_TYPES]


def test_two_builds_are_identical(built: tuple[int, CanonicalEstate]) -> None:
    seed, estate = built
    again = build_estate(seed, "small", "USD")
    assert again.aws_cache_clusters == estate.aws_cache_clusters
    assert again.aws_mq_brokers == estate.aws_mq_brokers
    assert again.aws_sns_topics == estate.aws_sns_topics
    assert again.metrics == estate.metrics
    assert again.billing_lines == estate.billing_lines


def test_the_new_resources_come_after_the_base_ones(built: tuple[int, CanonicalEstate]) -> None:
    _seed, estate = built
    kinds = [r.resource_type in _NEW_TYPES for r in estate.resources]
    first_new = kinds.index(True)
    assert all(kinds[first_new:]) and not any(kinds[:first_new])
    lines = [line.resource_uuid in {r.identity.uuid for r in _new(estate)} for line in estate.billing_lines]
    # the new lines sit after every base usage line (the reservation fee lines come first)
    assert lines.index(True) > len(lines) // 2


def test_every_account_holds_the_three_services(built: tuple[int, CanonicalEstate]) -> None:
    _seed, estate = built
    accounts = {a.account_id for org in estate.aws_orgs for a in org.accounts}
    by_uuid = {r.identity.uuid: r for r in estate.resources}
    for profiles in (estate.aws_cache_clusters, estate.aws_mq_brokers, estate.aws_sns_topics):
        assert {by_uuid[p.resource_uuid].parent_scope_id for p in profiles} == accounts
    engines = {p.engine for p in estate.aws_cache_clusters}
    assert engines == set(svc.ELASTICACHE_ENGINES)
    assert {b.engine_type for b in estate.aws_mq_brokers} == set(svc.MQ_ENGINE_TYPES)


def test_identifiers_are_unique_and_documented_in_shape(built: tuple[int, CanonicalEstate]) -> None:
    _seed, estate = built
    cluster_ids = [c.cache_cluster_id for c in estate.aws_cache_clusters]
    assert len(set(cluster_ids)) == len(cluster_ids)
    for cluster in estate.aws_cache_clusters:
        assert 1 <= len(cluster.cache_cluster_id) <= 50 and cluster.cache_cluster_id[0].isalpha()
        assert "--" not in cluster.cache_cluster_id and not cluster.cache_cluster_id.endswith("-")
        if cluster.engine == svc.ELASTICACHE_ENGINE_REDIS:
            group, _, member = cluster.cache_cluster_id.rpartition("-")
            assert group == cluster.replication_group_id and member in {"001", "002"}
            assert cluster.num_cache_nodes == 1 and cluster.node_ids == ("0001",)
        else:
            assert cluster.replication_group_id is None and cluster.node_ids == ("0001", "0002")
    for broker in estate.aws_mq_brokers:
        assert 1 <= len(broker.broker_name) <= 50
        assert all(ch.isalnum() or ch in "-_" for ch in broker.broker_name)
        assert broker.broker_id.startswith("b-") and len(broker.broker_id) == 38
    assert len({b.broker_name for b in estate.aws_mq_brokers}) == len(estate.aws_mq_brokers)
    assert len({t.topic_name for t in estate.aws_sns_topics}) == len(estate.aws_sns_topics)


def test_the_profiles_are_bound_and_the_gate_refuses_a_broken_binding(built: tuple[int, CanonicalEstate]) -> None:
    _seed, estate = built
    integrity.check_no_orphans(estate)
    for field, row in (
        ("aws_cache_clusters", estate.aws_cache_clusters[0]),
        ("aws_mq_brokers", estate.aws_mq_brokers[0]),
        ("aws_sns_topics", estate.aws_sns_topics[0]),
    ):
        broken = replace(row, resource_uuid="missing")
        with pytest.raises(integrity.IntegrityError):
            integrity.check_no_orphans(replace(estate, **{field: (broken, *getattr(estate, field)[1:])}))  # type: ignore[arg-type]
    bad_engine = replace(estate.aws_cache_clusters[0], engine="valkey")
    with pytest.raises(integrity.IntegrityError, match="fora do conjunto documentado"):
        integrity.check_no_orphans(replace(estate, aws_cache_clusters=(bad_engine, *estate.aws_cache_clusters[1:])))
    # a series naming a metric the namespace does not define is refused
    series = next(s for s in estate.metrics if s.metric_name == "CPUUtilization")
    rogue = replace(series, metric_name="InventedMetric")
    with pytest.raises(integrity.IntegrityError, match="nao documentada"):
        integrity.check_no_orphans(replace(estate, metrics=(*estate.metrics, rogue)))


def test_billing_is_coherent_with_the_metering(built: tuple[int, CanonicalEstate]) -> None:
    _seed, estate = built
    days = (estate.sim_now - estate.sim_start).days + 1
    profiles: tuple[Any, ...] = (*estate.aws_cache_clusters, *estate.aws_mq_brokers, *estate.aws_sns_topics)
    profile: dict[str, Any] = {p.resource_uuid: p for p in profiles}
    published: dict[str, list[float]] = {}
    for s in estate.metrics:
        if s.metric_name == "NumberOfMessagesPublished":
            published[s.resource_uuid] = [p.value for p in s.points]
    for resource in _new(estate):
        lines = sorted(
            (line for line in estate.billing_lines if line.resource_uuid == resource.identity.uuid),
            key=lambda line: line.charge_period_start,
        )
        assert len(lines) == days and {line.charge_category for line in lines} == {"Usage"}
        assert {line.sub_account_id for line in lines} == {resource.parent_scope_id}
        if resource.resource_type == "elasticache_cluster":
            nodes = profile[resource.identity.uuid].num_cache_nodes
            assert {line.pricing_quantity for line in lines} == {Decimal(24 * nodes)}
            assert {line.pricing_unit for line in lines} == {"Hours"}
        elif resource.resource_type == "mq_broker":
            assert {line.pricing_quantity for line in lines} == {Decimal(24)}
        else:
            values = published[resource.identity.uuid]
            for day, line in enumerate(lines):
                expected = (Decimal(str(sum(values[day * 24 : (day + 1) * 24]))) / Decimal(1_000_000)).quantize(
                    Decimal("0.000001")
                )
                assert line.pricing_quantity == expected
            assert {line.pricing_unit for line in lines} == {"1M-Requests"}
    # the SKUs the lines name are priced
    priced = {price.sku_id for price in estate.list_prices}
    assert {r.sku_id for r in _new(estate)} <= priced


def test_series_are_hourly_documented_and_consistent(built: tuple[int, CanonicalEstate]) -> None:
    _seed, estate = built
    hours = ((estate.sim_now - estate.sim_start).days + 1) * 24
    by_uuid = {r.identity.uuid: r for r in estate.resources}
    namespace = {"elasticache_cluster": "AWS/ElastiCache", "mq_broker": "AWS/AmazonMQ", "sns_topic": "AWS/SNS"}
    series_of: dict[tuple[str, str, str | None], Any] = {}
    for s in estate.metrics:
        resource = by_uuid[s.resource_uuid]
        if resource.resource_type not in namespace:
            continue
        assert s.metric_name in svc.METRICS_BY_NAMESPACE[namespace[resource.resource_type]]
        assert len(s.points) == hours and all(p.ts.minute == 0 for p in s.points)
        assert all(p.value >= 0 for p in s.points)
        series_of[(s.resource_uuid, s.metric_name, s.node_id)] = [p.value for p in s.points]
    # every cache node has its own series; Redis carries the engine metrics, Memcached its own
    for cluster in estate.aws_cache_clusters:
        names = {"CPUUtilization", "CurrConnections", "NewConnections"} | (
            {"EngineCPUUtilization", "DatabaseMemoryUsagePercentage", "CacheHits", "CacheMisses"}
            if cluster.engine == "redis"
            else {"GetHits", "GetMisses"}
        )
        for node in cluster.node_ids:
            for name in names:
                assert (cluster.resource_uuid, name, node) in series_of
        if cluster.engine == "redis":
            cpu = series_of[(cluster.resource_uuid, "CPUUtilization", "0001")]
            engine = series_of[(cluster.resource_uuid, "EngineCPUUtilization", "0001")]
            assert all(e <= c + 1e-6 for e, c in zip(engine, cpu, strict=True))
    for broker in estate.aws_mq_brokers:
        if broker.engine_type == svc.MQ_ENGINE_ACTIVEMQ:
            enq = series_of[(broker.resource_uuid, "TotalEnqueueCount", None)]
            deq = series_of[(broker.resource_uuid, "TotalDequeueCount", None)]
            assert all(d <= e for d, e in zip(deq, enq, strict=True))
    for topic in estate.aws_sns_topics:
        pub = series_of[(topic.resource_uuid, "NumberOfMessagesPublished", None)]
        delivered = series_of[(topic.resource_uuid, "NumberOfNotificationsDelivered", None)]
        failed = series_of[(topic.resource_uuid, "NumberOfNotificationsFailed", None)]
        for p, d, f in zip(pub, delivered, failed, strict=True):
            assert d + f == p * topic.subscription_count


def test_the_broker_cloudwatch_dimension_follows_the_documentation(built: tuple[int, CanonicalEstate]) -> None:
    _seed, estate = built
    for broker in estate.aws_mq_brokers:
        if broker.engine_type == svc.MQ_ENGINE_ACTIVEMQ:
            assert broker.cloudwatch_broker_dimension == f"{broker.broker_name}-1"
        else:
            assert broker.cloudwatch_broker_dimension == broker.broker_name


def test_short_hash_is_stable() -> None:
    assert short_hash(42, "x") == short_hash(42, "x") != short_hash(43, "x")
    assert len(short_hash(1, "a")) == 6
