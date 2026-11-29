"""The Performance Insights projection (Phase 3, Block 4): ``db.load`` and its dimensions for the estate's RDS instances.

Official pages (all consulted 2026-11-29, https://docs.aws.amazon.com/performance-insights/latest/APIReference/):
``API_GetResourceMetrics``, ``API_DescribeDimensionKeys``, ``API_GetDimensionKeyDetails``,
``API_ListAvailableResourceDimensions``, ``API_GetResourceMetadata``, ``API_ListAvailableResourceMetrics``,
``API_ListPerformanceAnalysisReports``, ``API_GetPerformanceAnalysisReport``, ``API_DimensionGroup``,
``API_DimensionKeyDetail``, ``API_FeatureMetadata``, ``API_ResponseResourceMetric``.

**What a data point is.** The estate's load is hourly (``model/telemetry.py``: the instance's CPU series times its
vCPUs). A data point of any ``PeriodInSeconds`` is the hourly value of the hour that contains its bucket (periods under
an hour hold the hour's value, as the estate has no finer grain) or the mean of the hours it covers (periods of an
hour or more). Nothing is resampled between the estate's points, and a bucket with no estate hour is absent.
Timestamps are the end of the bucket (``PeriodAlignment`` ``END_TIME``, the default) or its start (``START_TIME``);
``AlignedStartTime`` / ``AlignedEndTime`` are the request window widened to the period.

**What a key is.** A dimension key's value is the total load times its share (thousandths summing to 1000 in each
group), so the keys of a group add up to the load: ``DescribeDimensionKeys.Keys[].Total`` is the mean of the hourly load
inside the window times the share.

**Not served, by design (unverified, stated rather than guessed):** the ``.sum`` / ``.sample_count`` statistic
functions (the estate has no finer sample count), ``db.application`` / ``db.session_type`` / ``db.plans`` groups and
execution plans / lock snapshots (no source in the estate), the 7-days-ago start limit (it is relative to the wall
clock, the estate to its own ``sim_now``), and ``CreatePerformanceAnalysisReport`` (a write).
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from tools.synthetic_clouds.model import telemetry as tel
from tools.synthetic_clouds.model.estate import CanonicalEstate
from tools.synthetic_clouds.model.resource import Resource

from aws_sim import paging, scope
from aws_sim.request_scope import RequestScope

SERVICE_TYPE_RDS = "RDS"
#: ``ServiceType`` valid values (``RDS | DOCDB``); the estate has no DocumentDB.
SERVICE_TYPES: frozenset[str] = frozenset({"RDS", "DOCDB"})
#: ``PeriodInSeconds`` valid values.
PERIODS: tuple[int, ...] = (1, 60, 300, 3600, 86400)
PAGE_MAX = 25
#: ``GroupBy.Limit`` is 1..25 and its default is not published; 10 is used (unverified).
LIMIT_DEFAULT = 10
LIMIT_MAX = 25
#: ``MetricQueries`` holds 1..15 items.
MAX_QUERIES = 15
#: Statistic functions served: for hourly data min, max and avg of a bucket are the same number.
AGGREGATES: frozenset[str] = frozenset({"avg", "min", "max"})
LOAD_METRICS: frozenset[str] = frozenset({tel.LOAD_METRIC, tel.SAMPLED_LOAD_METRIC})
#: The load metrics without their statistic suffix.
LOAD_NAMES: frozenset[str] = frozenset(m.rpartition(".")[0] for m in LOAD_METRICS)
#: ``GetDimensionKeyDetails.Group`` values the page lists, and the ones the estate can answer.
DETAIL_GROUPS: frozenset[str] = frozenset({"db.execution_plan", "db.lock_snapshot", "db.query", "db.sql"})
DETAIL_GROUPS_SERVED: frozenset[str] = frozenset({"db.sql"})
STATEMENT_DIMENSIONS: frozenset[str] = frozenset({"db.sql.statement", "statement"})
#: ``ListAvailableResourceMetrics.MetricTypes`` valid values.
METRIC_TYPES: frozenset[str] = frozenset({"os", "db", "db.sql.stats", "db.sql_tokenized.stats"})
DB_LOAD_TYPE = "db.load"
PERIOD_ALIGNMENTS: frozenset[str] = frozenset({"END_TIME", "START_TIME"})
STATUS_AVAILABLE = "AVAILABLE"
STATUS_UNAVAILABLE = "UNAVAILABLE"
FEATURE_SQL_DIGEST = "SQL_DIGEST_STATISTICS"
FEATURE_ENABLED = "ENABLED"
_STAT_SUFFIX = re.compile(r"^(?P<name>.+)\.(?P<aggregate>[a-z_]+)$")


class InvalidArgument(ValueError):
    """Renders as the documented ``InvalidArgumentException`` (HTTP 400)."""


@dataclass(slots=True, frozen=True)
class Source:
    """One RDS instance as Performance Insights sees it."""

    resource: Resource
    telemetry: tel.RdsTelemetry


def sources(estate: CanonicalEstate, request_scope: RequestScope | None) -> dict[str, Source]:
    """``DbiResourceId -> Source`` of the instances the request's account and region can see."""
    index = scope.resource_index(estate)
    found: dict[str, Source] = {}
    for item in estate.aws_rds_telemetry:
        resource = index.get(item.resource_uuid)
        if resource is None or (request_scope is not None and not request_scope.admits(resource)):
            continue
        found[item.dbi_resource_id] = Source(resource, item)
    return found


def resolve(
    estate: CanonicalEstate, request_scope: RequestScope | None, service_type: str, identifier: str
) -> Source:
    if service_type not in SERVICE_TYPES:
        raise InvalidArgument(f"ServiceType must be one of {', '.join(sorted(SERVICE_TYPES))}.")
    found = sources(estate, request_scope).get(identifier) if service_type == SERVICE_TYPE_RDS else None
    if found is None:
        raise InvalidArgument(f"Identifier {identifier!r} is not a Performance Insights data source.")
    return found


def instant(value: Any, name: str) -> datetime:
    """A request timestamp (epoch seconds on the JSON wire) as an aware datetime."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise InvalidArgument(f"{name} is required and must be a timestamp.")
    return datetime.fromtimestamp(float(value), tz=UTC)


def _epoch(value: datetime) -> float:
    return value.timestamp()


def window(body: dict[str, Any]) -> tuple[datetime, datetime]:
    start = instant(body.get("StartTime"), "StartTime")
    end = instant(body.get("EndTime"), "EndTime")
    if end <= start:
        raise InvalidArgument("EndTime must be later than StartTime.")
    return start, end


def choose_period(requested: Any, start: datetime, end: datetime) -> int:
    """``PeriodInSeconds`` as requested, else the finest period giving at most 200 points ("roughly 100-200")."""
    if requested is not None:
        if requested not in PERIODS:
            raise InvalidArgument(f"PeriodInSeconds must be one of {', '.join(str(p) for p in PERIODS)}.")
        return int(requested)
    span = (end - start).total_seconds()
    return next((p for p in PERIODS if span / p <= 200), PERIODS[-1])


def aligned(start: datetime, end: datetime, period: int) -> tuple[datetime, datetime]:
    """The window widened to period boundaries: ``AlignedStartTime <= StartTime`` and ``AlignedEndTime >= EndTime``."""
    first = int(_epoch(start)) // period * period
    last = -(-int(_epoch(end)) // period) * period
    return datetime.fromtimestamp(first, tz=UTC), datetime.fromtimestamp(last, tz=UTC)


def _hourly(points: Any) -> dict[int, float]:
    return {int(p.ts.timestamp()): p.value for p in points}


def buckets(
    hourly: dict[int, float], start: datetime, end: datetime, period: int, align: str
) -> list[tuple[float, float]]:
    """``(timestamp, value)`` per bucket of the aligned window that has estate data, ascending."""
    first, last = aligned(start, end, period)
    out: list[tuple[float, float]] = []
    for begin in range(int(_epoch(first)), int(_epoch(last)), period):
        if period < 3600:
            hour = begin // 3600 * 3600
            value = hourly.get(hour)
        else:
            covered = [hourly[h] for h in range(begin // 3600 * 3600, begin + period, 3600) if h in hourly and begin <= h < begin + period]
            value = sum(covered) / len(covered) if covered else None
        if value is None:
            continue
        out.append((float(begin if align == "START_TIME" else begin + period), round(value, 4)))
    return out


def mean_over(hourly: dict[int, float], start: datetime, end: datetime) -> float | None:
    """Mean of the hourly values whose hour begins inside ``[start, end)``; ``None`` when no hour does."""
    values = [v for h, v in hourly.items() if _epoch(start) <= h < _epoch(end)]
    return sum(values) / len(values) if values else None


# --- groups and filters -----------------------------------------------------------------------------------------


def _group_of_dimension(dimension: str) -> str | None:
    for group, names in tel.DIMENSIONS_BY_GROUP.items():
        if dimension in names:
            return group
    return None


def filter_share(item: tel.RdsTelemetry, filters: dict[str, str] | None) -> float:
    """The fraction of the load that matches every ``Filter`` entry (filters are treated as independent)."""
    share = 1.0
    for dimension, value in (filters or {}).items():
        group = _group_of_dimension(dimension)
        if group is None:
            raise InvalidArgument(f"Filter dimension {dimension!r} is not a dimension of a served group.")
        matched = [k.permille for k in item.keys_of(group) if dict(k.dimensions).get(dimension) == value]
        share *= (matched[0] / 1000.0) if matched else 0.0
    return share


def group_keys(item: tel.RdsTelemetry, spec: dict[str, Any]) -> tuple[str, list[tel.DimensionKey], tuple[str, ...]]:
    """``(group, keys ordered by share, requested dimension names)`` of a ``DimensionGroup`` request object."""
    group = spec.get("Group")
    if not isinstance(group, str) or group not in tel.DIMENSIONS_BY_GROUP:
        raise InvalidArgument(f"Group {group!r} is not a dimension group served for this data source.")
    keys = list(item.keys_of(group))
    if not keys:
        raise InvalidArgument(f"Group {group!r} is not available for this data source's engine.")
    requested = tuple(spec.get("Dimensions") or tel.DIMENSIONS_BY_GROUP[group])
    unknown = [name for name in requested if name not in tel.DIMENSIONS_BY_GROUP[group]]
    if unknown:
        raise InvalidArgument(f"Dimensions {unknown} do not belong to the group {group!r}.")
    limit = spec.get("Limit", LIMIT_DEFAULT)
    if not isinstance(limit, int) or not 1 <= limit <= LIMIT_MAX:
        raise InvalidArgument(f"Limit must be between 1 and {LIMIT_MAX}.")
    keys.sort(key=lambda k: (-k.permille, k.dimensions))
    return group, keys[:limit], requested


def key_dimensions(key: tel.DimensionKey, requested: tuple[str, ...]) -> dict[str, str]:
    return {name: value for name, value in key.dimensions if name in requested}


# --- GetResourceMetrics -----------------------------------------------------------------------------------------


def _split_metric(metric: str) -> tuple[str, str]:
    match = _STAT_SUFFIX.match(metric)
    if match is None or match.group("aggregate") not in AGGREGATES:
        raise InvalidArgument(
            f"Metric {metric!r} must end in one of the served aggregate functions ({', '.join(sorted(AGGREGATES))})."
        )
    return match.group("name"), match.group("aggregate")


def _family_stats(item: tel.RdsTelemetry) -> set[str]:
    return {name for name, _ in tel.SQL_STATS_BY_FAMILY[item.family]}


def _counter_series(item: tel.RdsTelemetry, name: str, cpu: dict[int, float]) -> dict[int, float] | None:
    """The hourly series of a counter metric, or ``None`` when the estate has no such counter."""
    load = _hourly(item.load)
    if name in {c[0] for c in tel.COUNTERS_BY_FAMILY[item.family]}:
        return {h: tel.counter_value(item.family, name, v) for h, v in load.items()}
    if name in {c[0] for c in tel.OS_COUNTERS}:
        return {h: tel.os_counter_value(name, cpu[h], item.vcpus) for h in load}
    return None


def metric_list(
    estate: CanonicalEstate, source: Source, queries: list[dict[str, Any]], start: datetime, end: datetime, period: int, align: str
) -> list[dict[str, Any]]:
    """The ``MetricList`` of ``GetResourceMetrics``: per query, the total series then one series per key."""
    item = source.telemetry
    cpu: dict[int, float] | None = None
    load = _hourly(item.load)
    rows: list[dict[str, Any]] = []
    for query in queries:
        metric = query.get("Metric")
        if not isinstance(metric, str) or not metric:
            raise InvalidArgument("Each metric query needs a Metric.")
        name, _aggregate = _split_metric(metric)
        group_spec = query.get("GroupBy")
        filters = query.get("Filter") or None
        share = filter_share(item, filters)
        if name in LOAD_NAMES:
            base = {h: v * share for h, v in load.items()}
            rows.append(_entry(metric, None, buckets(base, start, end, period, align)))
            if group_spec:
                group, keys, requested = group_keys(item, group_spec)
                for key in keys:
                    series = {h: v * key.permille / 1000.0 for h, v in base.items()}
                    rows.append(_entry(metric, key_dimensions(key, requested), buckets(series, start, end, period, align)))
            continue
        if name.startswith("db.sql_tokenized.stats."):
            if name not in _family_stats(item):
                raise InvalidArgument(f"Metric {metric!r} is not available for this data source's engine.")
            if not group_spec or group_spec.get("Group") != tel.GROUP_SQL_TOKENIZED:
                raise InvalidArgument(f"Metric {metric!r} requires GroupBy.Group {tel.GROUP_SQL_TOKENIZED}.")
            group, keys, requested = group_keys(item, group_spec)
            for key in keys:
                series = {
                    h: tel.sql_stat_value(name, item.family, key.sql_rank, v, item.vcpus, key.permille) for h, v in load.items()
                }
                rows.append(_entry(metric, key_dimensions(key, requested), buckets(series, start, end, period, align)))
            continue
        if cpu is None:
            cpu = {
                int(p.ts.timestamp()): p.value
                for s in estate.metrics
                if s.resource_uuid == item.resource_uuid and s.metric_name == tel.CPU_METRIC
                for p in s.points
            }
        counter = _counter_series(item, name, cpu)
        if counter is None:
            raise InvalidArgument(f"Metric {metric!r} is not available for this data source.")
        rows.append(_entry(metric, None, buckets(counter, start, end, period, align)))
    return rows


def _entry(metric: str, dimensions: dict[str, str] | None, points: list[tuple[float, float]]) -> dict[str, Any]:
    key: dict[str, Any] = {"Metric": metric}
    if dimensions is not None:
        key["Dimensions"] = dimensions
    return {"Key": key, "DataPoints": [{"Timestamp": ts, "Value": value} for ts, value in points]}


def page_size(body: dict[str, Any]) -> int:
    size = body.get("MaxResults", PAGE_MAX)
    if not isinstance(size, int) or not 0 <= size <= PAGE_MAX:
        raise InvalidArgument(f"MaxResults must be between 0 and {PAGE_MAX}.")
    return size or PAGE_MAX


def paged(rows: list[Any], body: dict[str, Any]) -> tuple[list[Any], str | None]:
    try:
        return paging.page(rows, page_size(body), body.get("NextToken") or None)
    except paging.InvalidToken as exc:
        raise InvalidArgument("NextToken is not valid.") from exc


# --- DescribeDimensionKeys --------------------------------------------------------------------------------------


def dimension_keys(
    estate: CanonicalEstate, source: Source, body: dict[str, Any], start: datetime, end: datetime
) -> tuple[list[dict[str, Any]], list[dict[str, Any]] | None]:
    """``(Keys, PartitionKeys)`` of ``DescribeDimensionKeys`` for the window."""
    item = source.telemetry
    metric = body.get("Metric")
    if metric not in LOAD_METRICS:
        raise InvalidArgument(f"Metric must be one of {', '.join(sorted(LOAD_METRICS))}.")
    group_spec = body.get("GroupBy")
    if not isinstance(group_spec, dict):
        raise InvalidArgument("GroupBy is required.")
    load = _hourly(item.load)
    mean = mean_over(load, start, end)
    total = (mean or 0.0) * filter_share(item, body.get("Filter") or None)
    group, keys, requested = group_keys(item, group_spec)
    partition_spec = body.get("PartitionBy")
    partitions: list[tel.DimensionKey] = []
    partition_requested: tuple[str, ...] = ()
    if partition_spec:
        _pgroup, partitions, partition_requested = group_keys(item, partition_spec)
    additional = [str(m) for m in body.get("AdditionalMetrics") or []]
    if additional and group != tel.GROUP_SQL_TOKENIZED:
        raise InvalidArgument("AdditionalMetrics requires GroupBy.Group db.sql_tokenized.")
    served = _family_stats(item)
    for name in additional:
        base, aggregate = _split_metric(name)
        if aggregate != "avg" or base not in served:
            raise InvalidArgument(f"AdditionalMetrics entry {name!r} is not an avg metric of this engine.")
    rows: list[dict[str, Any]] = []
    for key in keys:
        value = total * key.permille / 1000.0
        row: dict[str, Any] = {"Dimensions": key_dimensions(key, requested), "Total": round(value, 6)}
        if partitions:
            row["Partitions"] = [round(value * p.permille / 1000.0, 6) for p in partitions]
        if additional:
            hours = [v for h, v in load.items() if _epoch(start) <= h < _epoch(end)]
            row["AdditionalMetrics"] = {
                name: round(
                    sum(
                        tel.sql_stat_value(_split_metric(name)[0], item.family, key.sql_rank, v, item.vcpus, key.permille)
                        for v in hours
                    )
                    / len(hours),
                    4,
                )
                if hours
                else 0.0
                for name in additional
            }
        rows.append(row)
    partition_keys = (
        [{"Dimensions": key_dimensions(p, partition_requested)} for p in partitions] if partitions else None
    )
    return rows, partition_keys


# --- the small operations -----------------------------------------------------------------------------------------


def key_details(item: tel.RdsTelemetry, body: dict[str, Any]) -> list[dict[str, str]]:
    group = body.get("Group")
    identifier = body.get("GroupIdentifier")
    if group not in DETAIL_GROUPS:
        raise InvalidArgument(f"Group must be one of {', '.join(sorted(DETAIL_GROUPS))}.")
    if group not in DETAIL_GROUPS_SERVED or not isinstance(identifier, str) or not identifier:
        raise InvalidArgument(f"Group {group!r} has no details for this data source.")
    requested = body.get("RequestedDimensions")
    if requested is not None and not set(requested) <= STATEMENT_DIMENSIONS:
        raise InvalidArgument("RequestedDimensions for db.sql may only name db.sql.statement.")
    for key in item.keys_of(tel.GROUP_SQL):
        values = dict(key.dimensions)
        if values["db.sql.id"] == identifier:
            return [{"Dimension": "db.sql.statement", "Status": STATUS_AVAILABLE, "Value": values["db.sql.statement"]}]
    return [{"Dimension": "db.sql.statement", "Status": STATUS_UNAVAILABLE}]


def available_dimensions(item: tel.RdsTelemetry, metrics: list[str]) -> list[dict[str, Any]]:
    for metric in metrics:
        if metric != DB_LOAD_TYPE:
            raise InvalidArgument(f"Metric type {metric!r} has no dimensions in this data source.")
    groups = [
        {"Group": group, "Dimensions": [{"Identifier": name} for name in tel.DIMENSIONS_BY_GROUP[group]]}
        for group in tel.GROUP_ORDER
        if item.keys_of(group)
    ]
    return [{"Metric": DB_LOAD_TYPE, "Groups": groups}]


def available_metrics(item: tel.RdsTelemetry, metric_types: list[str]) -> list[dict[str, str]]:
    rows: list[dict[str, str]] = []
    for kind in metric_types:
        if kind not in METRIC_TYPES:
            raise InvalidArgument(f"MetricTypes entry {kind!r} is not one of {', '.join(sorted(METRIC_TYPES))}.")
        if kind == "os":
            rows += [{"Metric": m, "Unit": u, "Description": d} for m, u, d in tel.OS_COUNTERS]
        elif kind == "db":
            rows += [{"Metric": m, "Unit": u} for m, u, _b, _p in tel.COUNTERS_BY_FAMILY[item.family]]
        elif kind == "db.sql_tokenized.stats":
            rows += [{"Metric": f"{m}.avg", "Description": d} for m, d in tel.SQL_STATS_BY_FAMILY[item.family]]
    return rows


def feature_metadata() -> dict[str, dict[str, str]]:
    """``GetResourceMetadata.Features``: only the feature the page's sample names, enabled (per-SQL digest statistics)."""
    return {FEATURE_SQL_DIGEST: {"Status": FEATURE_ENABLED}}

