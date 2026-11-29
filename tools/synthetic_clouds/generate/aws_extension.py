"""Phase 3, Block 2: the names and the hourly CloudWatch series of ElastiCache, Amazon MQ and SNS.

Pure functions of ``(seed, resource uuid, hourly grid)``: no clock, no ``random`` module state, no
``hash()``. Every series is drawn from its OWN stream (``metric/<resource uuid>/<metric>[/<node>]``),
so adding or removing one metric cannot shift another.

**Which metric names exist.** Only names the CloudWatch pages of each service define (consulted
2026-11-28):

* ElastiCache host level https://docs.aws.amazon.com/AmazonElastiCache/latest/dg/CacheMetrics.HostLevel.html
  (``CPUUtilization``), Valkey/Redis OSS https://docs.aws.amazon.com/AmazonElastiCache/latest/dg/CacheMetrics.Redis.html
  (``EngineCPUUtilization``, ``DatabaseMemoryUsagePercentage``, ``CurrConnections``,
  ``NewConnections``, ``CacheHits``, ``CacheMisses``), Memcached
  https://docs.aws.amazon.com/AmazonElastiCache/latest/dg/CacheMetrics.Memcached.html
  (``CurrConnections``, ``NewConnections``, ``GetHits``, ``GetMisses``);
* Amazon MQ ActiveMQ https://docs.aws.amazon.com/amazon-mq/latest/developer-guide/security-logging-monitoring-cloudwatch.html
  (``CpuUtilization``, ``HeapUsage``, ``StorePercentUsage``, ``CurrentConnectionsCount``,
  ``TotalEnqueueCount``, ``TotalDequeueCount``), RabbitMQ
  https://docs.aws.amazon.com/amazon-mq/latest/developer-guide/rabbitmq-logging-monitoring.html
  (``SystemCpuUtilization``, ``MessageCount``, ``ConsumerCount``);
* SNS https://docs.aws.amazon.com/sns/latest/dg/sns-monitoring-using-cloudwatch.html
  (``NumberOfMessagesPublished``, ``NumberOfNotificationsDelivered``, ``NumberOfNotificationsFailed``).

The estate stores the CloudWatch ``MetricName`` verbatim as ``MetricSeries.metric_name`` for these
types. ``TODO-verificar``: the VALUES are synthetic workload shapes (a band per resource times the
estate's diurnal curve), not measurements; the documentation fixes names, units and statistics, not
magnitudes.
"""
from __future__ import annotations

import hashlib
from collections.abc import Sequence
from datetime import datetime

from tools.synthetic_clouds.determinism import stream_rng
from tools.synthetic_clouds.model.aws_services import (
    ELASTICACHE_ENGINE_REDIS,
    MQ_ENGINE_ACTIVEMQ,
)
from tools.synthetic_clouds.model.metrics import MetricPoint, MetricSeries


def short_hash(seed: int, label: str, length: int = 6) -> str:
    """A short lowercase hex tail that makes an identifier unique across the estate's accounts."""
    return hashlib.sha256(f"{seed}:{label}".encode()).hexdigest()[:length]


def _fraction(seed: int, label: str) -> float:
    """A deterministic value in [0, 1] derived from `label` (no stream is consumed)."""
    return int(short_hash(seed, label, 4), 16) / 0xFFFF


def _band(seed: int, resource_uuid: str, metric: str, node: str | None, low: float, high: float) -> tuple[float, float]:
    """A per-series workload band inside ``[low, high]`` (drawn once, like the CPU bands)."""
    rng = stream_rng(seed, f"metric-band/{resource_uuid}/{metric}/{node or ''}")
    first, second = sorted((rng.uniform(low, high), rng.uniform(low, high)))
    return first, max(second, first + (high - low) * 0.05)


def _draw(
    seed: int,
    resource_uuid: str,
    metric: str,
    node: str | None,
    grid: Sequence[tuple[datetime, float]],
    low: float,
    high: float,
    *,
    shaped: bool = True,
    integer: bool = False,
) -> list[float]:
    """One value per grid hour: ``uniform(band) * shape`` (``shape`` omitted when ``shaped`` is false)."""
    band_low, band_high = _band(seed, resource_uuid, metric, node, low, high)
    rng = stream_rng(seed, f"metric/{resource_uuid}/{metric}/{node or ''}")
    values: list[float] = []
    for _ts, shape in grid:
        value = rng.uniform(band_low, band_high) * (shape if shaped else 1.0)
        values.append(float(round(value)) if integer else round(value, 4))
    return values


def _series(
    resource_uuid: str,
    metric: str,
    node: str | None,
    grid: Sequence[tuple[datetime, float]],
    values: Sequence[float],
) -> MetricSeries:
    points = tuple(MetricPoint(ts=ts, value=value) for (ts, _shape), value in zip(grid, values, strict=True))
    return MetricSeries(resource_uuid=resource_uuid, metric_name=metric, points=points, node_id=node)


def cache_series(
    seed: int, resource_uuid: str, engine: str, node_ids: Sequence[str], grid: Sequence[tuple[datetime, float]]
) -> list[MetricSeries]:
    """The per-node series of one ElastiCache cluster (``CacheClusterId`` + ``CacheNodeId``)."""
    out: list[MetricSeries] = []
    for node in node_ids:
        def draw(metric: str, low: float, high: float, *, node: str = node, **kw: bool) -> list[float]:
            return _draw(seed, resource_uuid, metric, node, grid, low, high, **kw)

        cpu = draw("CPUUtilization", 4.0, 38.0)
        out.append(_series(resource_uuid, "CPUUtilization", node, grid, cpu))
        connections = draw("CurrConnections", 20.0, 220.0, integer=True)
        out.append(_series(resource_uuid, "CurrConnections", node, grid, connections))
        out.append(_series(resource_uuid, "NewConnections", node, grid, draw("NewConnections", 2.0, 60.0, integer=True)))
        if engine == ELASTICACHE_ENGINE_REDIS:
            # The engine thread is a share of the host CPU: ``EngineCPUUtilization`` never exceeds it.
            share = 0.45 + 0.4 * _fraction(seed, f"engine-share/{resource_uuid}/{node}")
            out.append(_series(resource_uuid, "EngineCPUUtilization", node, grid, [round(v * share, 4) for v in cpu]))
            out.append(
                _series(
                    resource_uuid,
                    "DatabaseMemoryUsagePercentage",
                    node,
                    grid,
                    draw("DatabaseMemoryUsagePercentage", 25.0, 62.0, shaped=False),
                )
            )
            hits = draw("CacheHits", 4000.0, 40000.0, integer=True)
            out.append(_series(resource_uuid, "CacheHits", node, grid, hits))
            ratio = 0.03 + 0.12 * _fraction(seed, f"miss-ratio/{resource_uuid}/{node}")
            out.append(_series(resource_uuid, "CacheMisses", node, grid, [float(round(v * ratio)) for v in hits]))
        else:
            hits = draw("GetHits", 3000.0, 30000.0, integer=True)
            out.append(_series(resource_uuid, "GetHits", node, grid, hits))
            ratio = 0.03 + 0.12 * _fraction(seed, f"miss-ratio/{resource_uuid}/{node}")
            out.append(_series(resource_uuid, "GetMisses", node, grid, [float(round(v * ratio)) for v in hits]))
    return out


def broker_series(
    seed: int, resource_uuid: str, engine: str, grid: Sequence[tuple[datetime, float]]
) -> list[MetricSeries]:
    """The broker-level series of one Amazon MQ broker (dimension ``Broker``)."""

    def draw(metric: str, low: float, high: float, **kw: bool) -> list[float]:
        return _draw(seed, resource_uuid, metric, None, grid, low, high, **kw)

    out: list[MetricSeries] = []
    if engine == MQ_ENGINE_ACTIVEMQ:
        out.append(_series(resource_uuid, "CpuUtilization", None, grid, draw("CpuUtilization", 6.0, 42.0)))
        out.append(_series(resource_uuid, "HeapUsage", None, grid, draw("HeapUsage", 18.0, 58.0, shaped=False)))
        out.append(_series(resource_uuid, "StorePercentUsage", None, grid, draw("StorePercentUsage", 1.0, 9.0, shaped=False)))
        out.append(
            _series(resource_uuid, "CurrentConnectionsCount", None, grid, draw("CurrentConnectionsCount", 8.0, 90.0, integer=True))
        )
        enqueued = draw("TotalEnqueueCount", 2000.0, 24000.0, integer=True)
        out.append(_series(resource_uuid, "TotalEnqueueCount", None, grid, enqueued))
        # Messages are consumed after they are sent: dequeues never exceed enqueues.
        share = 0.9 + 0.1 * _fraction(seed, f"dequeue-share/{resource_uuid}")
        out.append(_series(resource_uuid, "TotalDequeueCount", None, grid, [float(round(v * share)) for v in enqueued]))
    else:
        out.append(_series(resource_uuid, "SystemCpuUtilization", None, grid, draw("SystemCpuUtilization", 5.0, 40.0)))
        out.append(_series(resource_uuid, "MessageCount", None, grid, draw("MessageCount", 0.0, 1800.0, integer=True)))
        out.append(_series(resource_uuid, "ConsumerCount", None, grid, draw("ConsumerCount", 2.0, 24.0, shaped=False, integer=True)))
    return out


def topic_series(
    seed: int, resource_uuid: str, subscription_count: int, grid: Sequence[tuple[datetime, float]]
) -> tuple[list[MetricSeries], list[float]]:
    """The series of one SNS topic (dimension ``TopicName``) and its hourly published counts.

    Every published message reaches each subscription, so ``NumberOfNotificationsDelivered`` is the
    published count times the topic's subscription count, less the notifications that failed.
    """
    published = _draw(seed, resource_uuid, "NumberOfMessagesPublished", None, grid, 800.0, 9000.0, integer=True)
    fail_ratio = 0.002 + 0.01 * _fraction(seed, f"fail-ratio/{resource_uuid}")
    failed = [float(round(v * subscription_count * fail_ratio)) for v in published]
    delivered = [float(v * subscription_count - f) for v, f in zip(published, failed, strict=True)]
    return (
        [
            _series(resource_uuid, "NumberOfMessagesPublished", None, grid, published),
            _series(resource_uuid, "NumberOfNotificationsDelivered", None, grid, delivered),
            _series(resource_uuid, "NumberOfNotificationsFailed", None, grid, failed),
        ],
        published,
    )
