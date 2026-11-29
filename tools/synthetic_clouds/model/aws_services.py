"""Phase 3, Block 2: the state of the ElastiCache, Amazon MQ and SNS resources of the estate.

The resources themselves are ``Resource`` rows (``elasticache_cluster``, ``mq_broker``,
``sns_topic``); these profiles carry what the three ``List*``/``Describe*`` reads publish and
the cost basis does not. Every enum below is the closed set the provider documents (pages
consulted 2026-11-28):

* ElastiCache ``CacheCluster``: https://docs.aws.amazon.com/AmazonElastiCache/latest/APIReference/API_CacheCluster.html
  (``Engine`` "memcached or redis"; ``CacheClusterStatus`` the nine values listed;
  ``CacheNodeStatus`` in https://docs.aws.amazon.com/AmazonElastiCache/latest/APIReference/API_CacheNode.html).
* Amazon MQ ``BrokerSummary``: https://docs.aws.amazon.com/amazon-mq/latest/api-reference/rest-api-brokers.html
  (``EngineType``, ``BrokerState``, ``DeploymentMode``).
* SNS ``ListTopics``: https://docs.aws.amazon.com/sns/latest/api/API_ListTopics.html (``Topics[].TopicArn``).

``TODO-verificar``: ``EngineVersion`` and the ``HostInstanceType`` literal are free strings in the
documentation (no closed vocabulary is published on those pages); the values chosen by the builder
are ordinary version strings and are not asserted as an enum.
"""
from __future__ import annotations

import uuid as _uuid
from dataclasses import dataclass
from hashlib import sha256

ELASTICACHE_ENGINE_REDIS = "redis"
ELASTICACHE_ENGINE_MEMCACHED = "memcached"
#: "The name of the cache engine (``memcached`` or ``redis``)". ``valkey`` is NOT listed by that page.
ELASTICACHE_ENGINES = (ELASTICACHE_ENGINE_REDIS, ELASTICACHE_ENGINE_MEMCACHED)
ELASTICACHE_CLUSTER_STATUSES = (
    "available",
    "creating",
    "deleted",
    "deleting",
    "incompatible-network",
    "modifying",
    "rebooting cluster nodes",
    "restore-failed",
    "snapshotting",
)
ELASTICACHE_NODE_STATUSES = ("available", "creating", "rebooting", "deleting")
STATUS_AVAILABLE = "available"

MQ_ENGINE_ACTIVEMQ = "ACTIVEMQ"
MQ_ENGINE_RABBITMQ = "RABBITMQ"
MQ_ENGINE_TYPES = (MQ_ENGINE_ACTIVEMQ, MQ_ENGINE_RABBITMQ)
MQ_BROKER_STATES = (
    "CREATION_IN_PROGRESS",
    "CREATION_FAILED",
    "DELETION_IN_PROGRESS",
    "RUNNING",
    "REBOOT_IN_PROGRESS",
    "CRITICAL_ACTION_REQUIRED",
    "REPLICA",
)
MQ_DEPLOYMENT_MODES = ("SINGLE_INSTANCE", "ACTIVE_STANDBY_MULTI_AZ", "CLUSTER_MULTI_AZ")
MQ_STATE_RUNNING = "RUNNING"
MQ_DEPLOYMENT_SINGLE = "SINGLE_INSTANCE"


#: CloudWatch namespace of each estate type.
NAMESPACE_BY_TYPE = {
    "elasticache_cluster": "AWS/ElastiCache",
    "mq_broker": "AWS/AmazonMQ",
    "sns_topic": "AWS/SNS",
}
#: The metrics each kind of resource reports, by CloudWatch ``MetricName`` (documented names only).
METRICS_BY_KIND: dict[str, tuple[str, ...]] = {
    ELASTICACHE_ENGINE_REDIS: (
        "CPUUtilization",
        "EngineCPUUtilization",
        "DatabaseMemoryUsagePercentage",
        "CurrConnections",
        "NewConnections",
        "CacheHits",
        "CacheMisses",
    ),
    ELASTICACHE_ENGINE_MEMCACHED: ("CPUUtilization", "CurrConnections", "NewConnections", "GetHits", "GetMisses"),
    MQ_ENGINE_ACTIVEMQ: (
        "CpuUtilization",
        "HeapUsage",
        "StorePercentUsage",
        "CurrentConnectionsCount",
        "TotalEnqueueCount",
        "TotalDequeueCount",
    ),
    MQ_ENGINE_RABBITMQ: ("SystemCpuUtilization", "MessageCount", "ConsumerCount"),
    "sns": ("NumberOfMessagesPublished", "NumberOfNotificationsDelivered", "NumberOfNotificationsFailed"),
}
#: Every metric name the estate may carry for each namespace (the union over the kinds above).
METRICS_BY_NAMESPACE: dict[str, frozenset[str]] = {
    "AWS/ElastiCache": frozenset(
        METRICS_BY_KIND[ELASTICACHE_ENGINE_REDIS] + METRICS_BY_KIND[ELASTICACHE_ENGINE_MEMCACHED]
    ),
    "AWS/AmazonMQ": frozenset(METRICS_BY_KIND[MQ_ENGINE_ACTIVEMQ] + METRICS_BY_KIND[MQ_ENGINE_RABBITMQ]),
    "AWS/SNS": frozenset(METRICS_BY_KIND["sns"]),
}


def aws_mq_broker_id(resource_uuid: str) -> str:
    """The Amazon MQ ``BrokerId`` of an estate broker: ``b-`` and a UUID-shaped tail.

    The MQ documentation shows broker ids as ``b-<uuid>`` (e.g. in the ARN examples of the
    developer guide). ``TODO-verificar``: this is a DERIVED id in that shape, not an id AWS minted.
    Derived from the resource uuid with ``hashlib`` (``hash()`` is salted per process and banned
    here), so every projection that needs the id computes the same value.
    """
    tail = _uuid.UUID(sha256(f"mq-broker:{resource_uuid}".encode()).hexdigest()[:32])
    return f"b-{tail}"


@dataclass(slots=True, frozen=True)
class AwsCacheClusterProfile:
    """One ElastiCache cache cluster (``CacheCluster``): a Redis replication-group member or a Memcached cluster."""

    resource_uuid: str
    cache_cluster_id: str
    #: ``None`` for a Memcached cluster (it belongs to no replication group).
    replication_group_id: str | None
    engine: str
    engine_version: str
    cache_node_type: str
    num_cache_nodes: int
    cache_cluster_status: str = STATUS_AVAILABLE

    @property
    def node_ids(self) -> tuple[str, ...]:
        """``CacheNodeId`` of each node: "a numeric identifier (0001, 0002, etc.)"."""
        return tuple(f"{index:04d}" for index in range(1, self.num_cache_nodes + 1))


@dataclass(slots=True, frozen=True)
class AwsMqBrokerProfile:
    """One Amazon MQ broker (``BrokerSummary``)."""

    resource_uuid: str
    broker_name: str
    engine_type: str
    engine_version: str
    host_instance_type: str
    deployment_mode: str = MQ_DEPLOYMENT_SINGLE
    broker_state: str = MQ_STATE_RUNNING

    @property
    def broker_id(self) -> str:
        return aws_mq_broker_id(self.resource_uuid)

    @property
    def cloudwatch_broker_dimension(self) -> str:
        """The ``Broker`` dimension value CloudWatch publishes the broker's metrics under.

        ActiveMQ: "the name of the broker. A single-instance broker has the suffix ``-1``"
        (https://docs.aws.amazon.com/amazon-mq/latest/developer-guide/security-logging-monitoring-cloudwatch.html,
        2026-11-28). RabbitMQ: "the name of the broker"
        (https://docs.aws.amazon.com/amazon-mq/latest/developer-guide/rabbitmq-logging-monitoring.html).
        """
        if self.engine_type == MQ_ENGINE_ACTIVEMQ and self.deployment_mode == MQ_DEPLOYMENT_SINGLE:
            return f"{self.broker_name}-1"
        return self.broker_name


@dataclass(slots=True, frozen=True)
class AwsSnsTopicProfile:
    """One standard SNS topic: ``TopicArn`` ends in the topic name, which is also the ``TopicName`` dimension."""

    resource_uuid: str
    topic_name: str
    #: Subscriptions a published message fans out to (shapes ``NumberOfNotificationsDelivered``).
    subscription_count: int
