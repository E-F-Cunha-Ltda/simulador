"""The CloudWatch projection: metrics and alarms read from the canonical estate.

**What the AWS slice of the estate carries, because it shapes this module.**
The generator meters six resource types (``tools/synthetic_clouds/generate/estate_builder.py``
``_build_metrics``): ``virtual_machine``, ``compute_instance``, ``cloud_sql`` and
``sql_database`` — Azure and GCP types — plus the two AWS types FinOps CloudWatch call
sites and this shim's namespace table agree on, ``ec2_instance`` and ``rds_instance``. The
AWS types carry CPU (``AWS/EC2`` / ``AWS/RDS``), and ``ec2_instance`` also carries memory,
because FinOps rightsizing provider cannot return a window at all without a memory
sample (``CWAgent`` — see :data:`_NAMESPACE`).

So on this estate :func:`metrics` lists those AWS series and :func:`metric_data` answers with
their values. A resource the estate does **not** meter still yields no row rather than a
fabricated ``CPUUtilization``: "absence is absence" holds, and the mapping below remains the
same slice in AWS's vocabulary, no wider.

**Where a value is derived, and from what.** Nothing here is random or clock-derived:

* A metric row is emitted for a series **only** if the estate carries it for a resource's
  uuid (:data:`_METRIC_NAME` maps the estate's metric vocabulary onto CloudWatch's). A
  resource with no series yields no row.
* The namespace and dimension name come from a closed map over the estate's own resource
  types and metric names (:data:`_NAMESPACE`), which are the generator's catalog — a pair
  with no entry reports nothing rather than a guessed namespace. The map is deliberately
  limited to the compute and managed-database families the estate meters in ``AWS/EC2``,
  ``AWS/RDS`` and ``CWAgent``: it is the same slice, in AWS's vocabulary, and no wider.
* The dimension **value** is the resource's own AWS id — the same value the resource's
  ``Describe*`` projection reports and its ARN ends in (``aws_sim.ids``). That is the
  identifier rule :mod:`aws_sim.projections.ec2` and :mod:`aws_sim.projections.rds` hold,
  so a metric read here names exactly the instance ``DescribeInstances`` reported and
  FinOps ``InstanceId`` correlation works across the two calls. It is **not** the
  estate's ``resource_name``: that value is reused across scopes (18 EC2 instances carry 11
  names in the small profile), so two different resources would resolve to one series and
  the rightsizing path would judge several instances on whichever samples matched first.
* Timestamps are the series' own point timestamps. The window the request names selects
  points; it never shifts or resamples them, and a point outside the window is not
  reported.
* The series is sampled **hourly** — one point per hour of every simulated day
  (``estate_builder._METRIC_HOURS_PER_DAY``) — because that is the grain FinOps
  right-sizing provider reads at: it queries with ``Period=3600`` and then prices the
  window in the same unit (``expected_samples = (end - start) // 3600``) against a
  coverage floor, so the buckets below come out one sample deep per hour and the sample
  count a caller derives from ``Values`` is a count of HOURS. This projection does not
  depend on the cadence — it buckets whatever the estate carries — which is exactly why
  the estate had to move to the consumer's grain rather than the reverse.

**Phase 3 / Block 2 adds three namespaces.** `AWS/ElastiCache` (dimensions `CacheClusterId` + `CacheNodeId`), `AWS/AmazonMQ` (`Broker`) and `AWS/SNS` (`TopicName`) are served from the estate's ElastiCache, MQ and SNS resources.
Their series carry the CloudWatch `MetricName` verbatim (`generate/aws_extension.py` lists the documented names), the dimensions come from the resource's profile, and the rows are scoped to the account and region
of the request's SigV4 credential (`aws_sim.request_scope`). `ListMetrics` matches a dimension filter without a `Value` against any value, and `GetMetricData` matches the whole dimension set.

**Alarms (Phase 3 / Block 3) are derived from the estate's threshold crossings.** The canonical model carries
no alarm entity, so an alarm exists here exactly where a metric series of the estate has a run above the
synthetic threshold (``model/signals.py``): one ``MetricAlarm`` per such series, with the series' own
``Namespace``/``MetricName``/``Dimensions`` (the rows ``ListMetrics`` reports) and the state as of the estate's
observation instant. Members the docs mark optional and the estate does not hold (``AlarmDescription``,
``StateReasonData``, ``AlarmConfigurationUpdatedTimestamp``) are omitted. Page:
https://docs.aws.amazon.com/AmazonCloudWatch/latest/APIReference/API_MetricAlarm.html (2026-11-29)."""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from datetime import datetime, timedelta
from typing import Any

from tools.synthetic_clouds.model.estate import CanonicalEstate
from tools.synthetic_clouds.model.resource import Resource
from tools.synthetic_clouds.model.signals import MIN_CONSECUTIVE_POINTS, Signal, is_open_at, observation_instant, started_by

from aws_sim import arns as ids_arn
from aws_sim import ids, scope
from aws_sim.request_scope import RequestScope

#: estate ``(resource_type, metric_name)`` -> ``(CloudWatch namespace, dimension name)``.
#:
#: The AWS counterparts of the families the generator meters: compute instances and managed
#: SQL databases for CPU, plus the CloudWatch Agent namespace for an instance's memory. All
#: three halves are the CALLER's own vocabulary, read from the call sites rather than
#: guessed: ``CPUUtilization`` in ``AWS/EC2`` dimensioned by ``InstanceId`` and the RDS one
#: in ``AWS/RDS`` dimensioned by ``DBInstanceIdentifier`` are what
#: ``aws_metrics.py (modulo do consumidor)`` builds from the ``aws_ec2`` / ``aws_rds``
#: templates, and ``CWAgent`` + ``MemoryUtilization`` + ``InstanceId`` is the memory query
#: ``cloudwatch_metrics_provider.py (modulo do consumidor)`` sends beside its CPU one. The
#: key is the PAIR because the namespace is per metric, not per resource: one ``ec2_instance``
#: is metered on CPU in ``AWS/EC2`` and on memory in ``CWAgent``.
_NAMESPACE: dict[tuple[str, str], tuple[str, str]] = {
    ("ec2_instance", "cpu_utilization"): ("AWS/EC2", "InstanceId"),
    ("rds_instance", "cpu_utilization"): ("AWS/RDS", "DBInstanceIdentifier"),
    ("ec2_instance", "memory_utilization"): ("CWAgent", "InstanceId"),
}

#: estate ``metric_name`` -> its CloudWatch ``MetricName``. A metric the estate grows that
#: is not in this map is skipped rather than reported under a guessed name.
_METRIC_NAME: dict[str, str] = {
    "cpu_utilization": "CPUUtilization",
    "memory_utilization": "MemoryUtilization",
}

#: The statistics CloudWatch accepts by name. ``pNN`` is handled separately.
_NAMED_STATISTICS = ("Average", "Sum", "Minimum", "Maximum", "SampleCount")

#: ``GetMetricData`` reports this when a query was answered in full.
_STATUS_COMPLETE = "Complete"


#: ``(name, value)`` pairs of one CloudWatch metric's dimensions.
Dimensions = tuple[tuple[str, str], ...]
#: One row of the metric catalogue: ``(namespace, metric name, dimensions, points)``.
_Row = tuple[str, str, Dimensions, tuple[Any, ...]]

#: Phase 3, Block 2: the namespace of each type whose series carry the CloudWatch ``MetricName`` verbatim
#: (``generate/aws_extension.py``). Their dimensions come from the type's profile, see :func:`_extension_dimensions`.
_EXTENSION_NAMESPACE: dict[str, str] = {
    "elasticache_cluster": "AWS/ElastiCache",
    "mq_broker": "AWS/AmazonMQ",
    "sns_topic": "AWS/SNS",
}


def _identity(resource: Resource, metric_name: str) -> tuple[str, str, str] | None:
    """``(namespace, dimension_name, dimension_value)`` for a series, or ``None``.

    The dimension VALUE is the resource's AWS id (``aws_sim.ids.resource_id``) whichever
    namespace the metric belongs to, so a memory read names the same instance its CPU read
    and ``DescribeInstances`` do — and each instance gets its own series rather than sharing
    the first one its name matched.
    """
    entry = _NAMESPACE.get((resource.resource_type, metric_name))
    if entry is None:
        return None
    namespace, dimension_name = entry
    return namespace, dimension_name, ids.resource_id(resource)


def _extension_dimensions(estate: CanonicalEstate) -> dict[str, tuple[str, Any]]:
    """``resource uuid`` -> ``(namespace, profile)`` of the ElastiCache / MQ / SNS resources."""
    out: dict[str, tuple[str, Any]] = {}
    for profile in estate.aws_cache_clusters:
        out[profile.resource_uuid] = ("AWS/ElastiCache", profile)
    for broker in estate.aws_mq_brokers:
        out[broker.resource_uuid] = ("AWS/AmazonMQ", broker)
    for topic in estate.aws_sns_topics:
        out[topic.resource_uuid] = ("AWS/SNS", topic)
    return out


def _extension_row_dimensions(namespace: str, profile: Any, node_id: str | None) -> Dimensions:
    """The documented dimensions a metric of that namespace is published with.

    ElastiCache: ``CacheClusterId`` and ``CacheNodeId`` ("each metric is calculated at the cache node
    level"); Amazon MQ: ``Broker`` (ActiveMQ: the name with the ``-1`` suffix of a single-instance
    broker); SNS: ``TopicName``.
    """
    if namespace == "AWS/ElastiCache":
        return (("CacheClusterId", profile.cache_cluster_id), ("CacheNodeId", node_id or profile.node_ids[0]))
    if namespace == "AWS/AmazonMQ":
        return (("Broker", profile.cloudwatch_broker_dimension),)
    return (("TopicName", profile.topic_name),)


def _keyed_rows(
    estate: CanonicalEstate, request_scope: RequestScope | None = None
) -> list[tuple[Resource, str, str | None, _Row]]:
    """Every metric row with the series it comes from: ``(resource, estate metric name, node id, row)``.

    ``request_scope`` narrows only the Block 2 namespaces (regional and per-account in AWS); the
    EC2/RDS/CWAgent rows are answered for the whole estate, as they always were.
    """
    index = scope.resource_index(estate)
    extension = _extension_dimensions(estate)
    rows: list[tuple[Resource, str, str | None, _Row]] = []
    for series in estate.metrics:
        resource = index.get(series.resource_uuid)
        if resource is None:
            continue  # a non-AWS (or unknown) resource's series is not this endpoint's
        owner = extension.get(series.resource_uuid)
        if owner is not None:
            namespace, profile = owner
            if request_scope is not None and not request_scope.admits(resource):
                continue
            row: _Row = (
                namespace,
                series.metric_name,
                _extension_row_dimensions(namespace, profile, series.node_id),
                series.points,
            )
            rows.append((resource, series.metric_name, series.node_id, row))
            continue
        metric_name = _METRIC_NAME.get(series.metric_name)
        if metric_name is None:
            continue
        identity = _identity(resource, series.metric_name)
        if identity is None:
            continue
        namespace, dimension_name, dimension_value = identity
        rows.append(
            (resource, series.metric_name, series.node_id, (namespace, metric_name, ((dimension_name, dimension_value),), series.points))
        )
    rows.extend(_db_load_rows(estate, index))
    return rows


#: The Performance Insights metrics published to CloudWatch (namespace ``AWS/RDS``, dimension ``DBInstanceIdentifier``):
#: https://docs.aws.amazon.com/AmazonRDS/latest/UserGuide/USER_PerfInsights.Cloudwatch.html (2026-11-29). They are the
#: estate's hourly ``db.load.avg`` (``DBLoad``), its CPU part (``DBLoadCPU``: the share of the ``CPU`` wait),
#: the rest (``DBLoadNonCPU``) and the ratio to the vCPUs (``DBLoadRelativeToNumVCPUs``).
DB_LOAD_METRICS: tuple[str, ...] = ("DBLoad", "DBLoadCPU", "DBLoadNonCPU", "DBLoadRelativeToNumVCPUs")


def _db_load_rows(estate: CanonicalEstate, index: Mapping[str, Resource]) -> list[tuple[Resource, str, str | None, _Row]]:
    """The four ``DBLoad*`` rows of every RDS instance that carries Performance Insights telemetry."""
    from tools.synthetic_clouds.model.metrics import MetricPoint

    rows: list[tuple[Resource, str, str | None, _Row]] = []
    # Like every other row, a DBLoad row exists only while the estate carries the series it derives from (the CPU one).
    metered = {s.resource_uuid for s in estate.metrics if s.metric_name == "cpu_utilization"}
    for item in estate.aws_rds_telemetry:
        resource = index.get(item.resource_uuid)
        if resource is None or item.resource_uuid not in metered:
            continue
        dimensions: Dimensions = (("DBInstanceIdentifier", ids.resource_id(resource)),)
        cpu_share = item.cpu_permille / 1000.0
        derived = {
            "DBLoad": lambda p: p.value,
            "DBLoadCPU": lambda p: round(p.value * cpu_share, 4),
            "DBLoadNonCPU": lambda p: round(p.value - round(p.value * cpu_share, 4), 4),
            "DBLoadRelativeToNumVCPUs": lambda p: round(p.value / item.vcpus, 4),
        }
        for name in DB_LOAD_METRICS:
            points = tuple(MetricPoint(ts=p.ts, value=derived[name](p)) for p in item.load)
            rows.append((resource, name, None, ("AWS/RDS", name, dimensions, points)))
    return rows

def _series(estate: CanonicalEstate, request_scope: RequestScope | None = None) -> list[_Row]:
    """Every metric row the estate supports, as ``(namespace, metric, dimensions, points)``.

    Sorted, so two calls about the same estate answer in the same order — the pagination
    ``list_metrics`` clients do would otherwise be non-deterministic.
    """
    return sorted((row for _, _, _, row in _keyed_rows(estate, request_scope)), key=lambda row: (row[0], row[1], row[2]))

def _filter_matches(dimensions: Sequence[Mapping[str, Any]] | None, row_dimensions: Dimensions) -> bool:
    """``ListMetrics`` filter: every requested dimension is on the row (a missing ``Value`` matches any)."""
    if not dimensions:
        return True
    have = dict(row_dimensions)
    for dimension in dimensions:
        name = str(dimension.get("Name"))
        if name not in have:
            return False
        value = dimension.get("Value")
        if value is not None and str(value) != have[name]:
            return False
    return True


def _exact_matches(dimensions: Sequence[Mapping[str, Any]] | None, row_dimensions: Dimensions) -> bool:
    """``GetMetricData``: the requested dimension set IS the row's (none requested keeps the old leniency)."""
    if not dimensions:
        return True
    requested = {(str(d.get("Name")), str(d.get("Value"))) for d in dimensions}
    return requested == set(row_dimensions)


def metrics(
    estate: CanonicalEstate,
    *,
    namespace: str | None = None,
    metric_name: str | None = None,
    dimensions: Sequence[Mapping[str, Any]] | None = None,
    request_scope: RequestScope | None = None,
) -> list[dict[str, Any]]:
    """The ``ListMetrics`` rows the estate supports, filtered by the request."""
    rows: list[dict[str, Any]] = []
    for row_namespace, row_metric, row_dimensions, _points in _series(estate, request_scope):
        if namespace and row_namespace != namespace:
            continue
        if metric_name and row_metric != metric_name:
            continue
        if not _filter_matches(dimensions, row_dimensions):
            continue
        rows.append(
            {
                "Namespace": row_namespace,
                "MetricName": row_metric,
                "Dimensions": [{"Name": name, "Value": value} for name, value in row_dimensions],
            },
        )
    return rows

#: The documented ``MetricAlarm`` enum values this projection emits (each a subset of the published set).
ALARM_STATE_VALUES: frozenset[str] = frozenset({"OK", "ALARM", "INSUFFICIENT_DATA"})
ALARM_COMPARISON_OPERATOR = "GreaterThanThreshold"
ALARM_STATISTIC = "Average"
ALARM_TREAT_MISSING_DATA = "missing"  # the documented default when the parameter is omitted
ALARM_UNIT = "Percent"
#: ``Period`` of the alarm, in seconds: the estate's series are hourly.
ALARM_PERIOD_SECONDS = 3600
#: ``DescribeAlarms`` bounds: ``MaxRecords`` 1..100 (default 50 by the AWS docs' convention for paging).
ALARM_MAX_RECORDS = 100
ALARM_DEFAULT_RECORDS = 50
_ALARM_TYPE_METRIC = "MetricAlarm"


def _alarm_name(row: _Row) -> str:
    """``<MetricName>-<kind>-<dimension values>``: unique per series, a pure function of its identity."""
    _, metric, dimensions, _ = row
    return "-".join(("high", metric, *(value for _, value in dimensions)))


def _metric_alarm(resource: Resource, metric: str, row: _Row, signals: Sequence[Signal], now: datetime) -> dict[str, Any]:
    """The ``MetricAlarm`` of one series: configuration is synthetic, the state is read off the signals."""
    namespace, metric_name, dimensions, _ = row
    latest = signals[-1]
    firing = is_open_at(latest, now)
    name = _alarm_name(row)
    updated = latest.first_crossing if firing else latest.resolved_at
    state_reason = (
        f"Threshold Crossed: the {ALARM_STATISTIC} of {metric_name} over {ALARM_PERIOD_SECONDS} seconds "
        f"was greater than the threshold ({latest.threshold})."
        if firing
        else f"Threshold not crossed: the {ALARM_STATISTIC} of {metric_name} over {ALARM_PERIOD_SECONDS} "
        f"seconds is not greater than the threshold ({latest.threshold})."
    )
    return {
        "AlarmName": name,
        "AlarmArn": ids_arn.arn("cloudwatch", resource.region_id, resource.parent_scope_id, f"alarm:{name}"),
        "ActionsEnabled": False,
        "OKActions": [],
        "AlarmActions": [],
        "InsufficientDataActions": [],
        "StateValue": "ALARM" if firing else "OK",
        "StateReason": state_reason,
        "StateUpdatedTimestamp": updated,
        "StateTransitionedTimestamp": updated,
        "MetricName": metric_name,
        "Namespace": namespace,
        "Statistic": ALARM_STATISTIC,
        "Dimensions": [{"Name": n, "Value": v} for n, v in dimensions],
        "Period": ALARM_PERIOD_SECONDS,
        "EvaluationPeriods": MIN_CONSECUTIVE_POINTS,
        "DatapointsToAlarm": MIN_CONSECUTIVE_POINTS,
        "Threshold": latest.threshold,
        "ComparisonOperator": ALARM_COMPARISON_OPERATOR,
        "TreatMissingData": ALARM_TREAT_MISSING_DATA,
        "Unit": ALARM_UNIT,
    }


def alarms(
    estate: CanonicalEstate,
    request_scope: RequestScope | None = None,
    *,
    state_value: str | None = None,
    alarm_names: Sequence[str] | None = None,
    alarm_name_prefix: str | None = None,
) -> list[dict[str, Any]]:
    """The ``MetricAlarm`` rows, one per metered series that has crossed its threshold as of the estate's `now`.

    A signal is the evidence that the alarm exists in this estate (nothing else models one); the state is
    ``ALARM`` while the latest run covers :func:`observation_instant` and ``OK`` once a healthy point
    followed it. ``INSUFFICIENT_DATA`` is never emitted: the series are complete. Composite alarms stay
    empty (the estate defines none). Ordered by ``AlarmName``.
    """
    now = observation_instant(estate.sim_now)
    by_key: dict[tuple[str, str, str | None], list[Signal]] = {}
    for signal in estate.signals:
        if started_by(signal, now):
            by_key.setdefault((signal.resource_uuid, signal.metric_name, signal.node_id), []).append(signal)
    rows: list[dict[str, Any]] = []
    for resource, metric, node_id, row in _keyed_rows(estate, request_scope):
        found = by_key.get((resource.identity.uuid, metric, node_id))
        if not found:
            continue
        if request_scope is not None and not request_scope.admits(resource):
            continue
        alarm = _metric_alarm(resource, metric, row, found, now)
        if state_value and alarm["StateValue"] != state_value:
            continue
        if alarm_names and alarm["AlarmName"] not in alarm_names:
            continue
        if alarm_name_prefix and not str(alarm["AlarmName"]).startswith(alarm_name_prefix):
            continue
        rows.append(alarm)
    return sorted(rows, key=lambda alarm: str(alarm["AlarmName"]))

def _percentile(values: Sequence[float], percentile: float) -> float:
    """The nearest-rank percentile of ``values``.

    CloudWatch does not publish its exact percentile algorithm, so this uses the standard
    nearest-rank definition rather than imitating a formula it never documented: sort, then
    take the ``ceil(p/100 * n)``-th value, clamped into range.
    """
    ordered = sorted(values)
    rank = math.ceil(percentile / 100 * len(ordered))
    index = min(max(rank, 1), len(ordered)) - 1
    return ordered[index]


def _statistic(values: Sequence[float], stat: str) -> float:
    """Compute one datapoint's statistic over a bucket's values."""
    if stat == "Sum":
        return math.fsum(values)
    if stat == "Minimum":
        return min(values)
    if stat == "Maximum":
        return max(values)
    if stat == "SampleCount":
        return float(len(values))
    if stat == "Average":
        return math.fsum(values) / len(values)
    if stat.startswith("p") and stat[1:].isdigit():
        return _percentile(values, float(stat[1:]))
    raise ValueError(f"Unsupported statistic: {stat!r}")


def _points_in_window(
    points: Sequence[Any],
    start: datetime,
    end: datetime,
) -> list[Any]:
    """The series' points inside ``[start, end)`` — CloudWatch's own half-open window."""
    return [point for point in points if start <= point.ts < end]


def _bucketed(
    points: Sequence[Any],
    start: datetime,
    period: int,
    stat: str,
) -> tuple[list[datetime], list[float]]:
    """Aggregate ``points`` into ``period``-second buckets anchored at ``start``.

    A bucket with no samples contributes neither a timestamp nor a value: absence is
    absence, so a gap stays a gap instead of becoming a fabricated zero.
    """
    buckets: dict[int, list[float]] = {}
    for point in points:
        offset = int((point.ts - start).total_seconds() // period)
        buckets.setdefault(offset, []).append(float(point.value))
    timestamps: list[datetime] = []
    values: list[float] = []
    for offset in sorted(buckets):
        timestamps.append(start + timedelta(seconds=offset * period))
        values.append(_statistic(buckets[offset], stat))
    return timestamps, values


def _metric_for_series(
    estate: CanonicalEstate,
    metric: Mapping[str, Any],
    request_scope: RequestScope | None = None,
) -> tuple[Any, ...] | None:
    """The estate's series named by a ``MetricStat.Metric``, or ``None`` if it has none."""
    namespace = str(metric.get("Namespace") or "")
    metric_name = str(metric.get("MetricName") or "")
    dimensions = metric.get("Dimensions") or []
    for row_namespace, row_metric, row_dimensions, points in _series(estate, request_scope):
        if row_namespace != namespace or row_metric != metric_name:
            continue
        if not _exact_matches(dimensions, row_dimensions):
            continue
        return points
    return None


def metric_data(
    estate: CanonicalEstate,
    *,
    queries: Sequence[Mapping[str, Any]],
    start: datetime,
    end: datetime,
    request_scope: RequestScope | None = None,
) -> list[dict[str, Any]]:
    """The ``GetMetricData`` results for ``queries``, in request order.

    Every query yields a result row, because FinOps reads ``MetricDataResults`` by
    ``Id`` and a missing row is indistinguishable from a dropped request. A query that
    names a metric the estate does not carry yields a row with empty ``Values`` — the
    metric genuinely has no samples — whereas a query the emulator cannot evaluate at all
    (an ``Expression``, which needs a math evaluator this emulator does not have) is
    refused, so the caller sees a real error instead of a silent empty answer.
    """
    results: list[dict[str, Any]] = []
    for query in queries:
        query_id = str(query.get("Id") or "")
        metric_stat = query.get("MetricStat")
        if not isinstance(metric_stat, Mapping):
            raise ValueError(
                f"MetricDataQuery {query_id!r} carries no MetricStat. This simulator serves "
                "metric statistics only; math expressions are not evaluated.",
            )
        metric = metric_stat.get("Metric") or {}
        period = int(metric_stat.get("Period") or 60)
        stat = str(metric_stat.get("Stat") or "Average")
        requested_label = query.get("Label")
        points = _metric_for_series(estate, metric, request_scope)
        timestamps: list[datetime] = []
        values: list[float] = []
        if points is not None:
            timestamps, values = _bucketed(_points_in_window(points, start, end), start, period, stat)
        label = str(requested_label) if requested_label else str(metric.get("MetricName") or "")
        results.append(
            {
                "Id": query_id,
                "Label": label,
                "Timestamps": timestamps,
                "Values": values,
                "StatusCode": _STATUS_COMPLETE,
            },
        )
    return results
