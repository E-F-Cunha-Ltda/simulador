"""Phase 3, Block 4: application telemetry of the estate (Database Insights, CloudWatch Logs, Error Reporting).

Three kinds of profile, none of them a new billed resource, each a **pure function of series the estate already
holds**; no random draw, no clock, every timestamp is one of the series' own point timestamps:

* :class:`RdsTelemetry` -- per ``rds_instance``: the ``DbiResourceId``, the hourly ``db.load.avg`` series (the
  instance's CPU series times its vCPU count) and the dimension samples (wait events, SQL, users, hosts,
  databases) whose integer weights sum to 1000, so the keys of every group add up to the load.
* :class:`AwsLogGroupProfile` -- per billed ``cloudwatch_logs`` resource: the log group name, its streams and the
  resource whose CPU series shapes the events (:func:`log_events`).
* :class:`GcpErrorGroupProfile` -- per ``compute_instance`` / ``cloud_sql`` resource: one Error Reporting group whose
  hourly counts come from the resource's CPU series (:func:`hourly_error_counts`).

**What is documented and what is synthetic.** Names, enums and member shapes come from the official pages (all consulted
2026-11-29):

* Performance Insights ``DimensionGroup`` / ``GetResourceMetrics`` / ``DescribeDimensionKeys``:
  https://docs.aws.amazon.com/performance-insights/latest/APIReference/API_DimensionGroup.html (the group and dimension
  names) and the per-SQL statistics page
  https://docs.aws.amazon.com/AmazonRDS/latest/UserGuide/USER_PerfInsights.UsingDashboard.AnalyzeDBLoad.AdditionalMetrics.PostgreSQL.html
  (+ ``.MySQL.html``); counter names and units: https://docs.aws.amazon.com/AmazonRDS/latest/UserGuide/USER_PerfInsights_Counters.html.
* PostgreSQL wait events: https://docs.aws.amazon.com/AmazonRDS/latest/UserGuide/PostgreSQL.Tuning.concepts.summary.html.
  MySQL wait events: only the Aurora MySQL page lists them
  (https://docs.aws.amazon.com/AmazonRDS/latest/AuroraUserGuide/AuroraMySQL.Managing.Tuning.wait-events.html); the same
  performance-schema names are used for RDS for MySQL and that reuse is ``unverified``.
* vCPU count of ``db.m5.large`` (2): https://docs.aws.amazon.com/AmazonRDS/latest/UserGuide/Concepts.DBInstanceClass.Summary.html.
* Error Reporting ``ErrorGroupStats`` / ``ErrorGroup`` / ``ErrorEvent`` / ``ServiceContext``:
  https://docs.cloud.google.com/error-reporting/reference/rest/v1beta1/ListGroupStatsResponse and the sibling type pages.

**The values are synthetic.** The pages fix names, units and shapes, not magnitudes: the SQL texts, user and host names,
log messages and error messages are catalog text of this module, the weights and rates are deterministic functions of
the resource uuid and its series.
"""
from __future__ import annotations

import base64
import hashlib
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime

from tools.synthetic_clouds.model.metrics import MetricPoint
from tools.synthetic_clouds.model.signals import THRESHOLD_PERCENT

# --- RDS engines (moved here from aws_sim.projections.rds so the estate and the emulator agree) ------------------

FAMILY_POSTGRES = "postgres"
FAMILY_MYSQL = "mysql"

#: engine, engine version, listening port: the closed catalog ``DescribeDBInstances`` picks from by resource uuid.
RDS_ENGINES: tuple[tuple[str, str, int], ...] = (
    ("postgres", "15.4", 5432),
    ("mysql", "8.0.35", 3306),
    ("aurora-postgresql", "15.4", 5432),
)
#: engine -> the family whose Performance Insights vocabulary it uses.
FAMILY_BY_ENGINE: dict[str, str] = {
    "postgres": FAMILY_POSTGRES,
    "aurora-postgresql": FAMILY_POSTGRES,
    "mysql": FAMILY_MYSQL,
}
#: ``sku_id`` -> vCPUs. ``db.m5.large`` has 2 vCPUs (the instance-class summary page).
VCPUS_BY_SKU: dict[str, int] = {"aws-rds-db-m5-lg": 2}
#: The per-instance load is ``cpu% / 100 * vCPUs``: an instance whose vCPUs are all busy carries ``vCPUs`` active sessions.
CPU_METRIC = "cpu_utilization"


def _sha(text: str) -> bytes:
    return hashlib.sha256(text.encode("utf-8")).digest()


def rds_engine_of(resource_uuid: str) -> tuple[str, str, int]:
    """(engine, engine version, port) of an estate RDS resource: a stable pick from :data:`RDS_ENGINES`."""
    index = int(hashlib.sha256(resource_uuid.encode("utf-8")).hexdigest()[:8], 16) % len(RDS_ENGINES)
    return RDS_ENGINES[index]


def dbi_resource_id(resource_uuid: str) -> str:
    """The ``DbiResourceId`` of an instance: ``db-`` and 26 upper-case alphanumerics.

    The PI reference's examples have that shape (``db-ABCDEFGHIJKLMNOPQRSTU1VW2X``) and the ``Identifier`` pattern is
    ``^[a-zA-Z0-9-]+$``. AWS mints the real value; this one is derived from the uuid so every answer agrees.
    """
    return "db-" + base64.b32encode(_sha(f"dbi-resource-id:{resource_uuid}")).decode("ascii")[:26]


def _token(label: str, length: int = 40) -> str:
    """An upper-case alphanumeric hash of ``label`` (the shape of the ``db.sql*.id`` examples, 40 characters)."""
    return base64.b32encode(_sha(label)).decode("ascii").rstrip("=")[:length]


# --- dimension catalogs ----------------------------------------------------------------------------------------

#: Groups of the ``db.load`` metric the estate answers, in the order ``ListAvailableResourceDimensions`` reports them.
GROUP_DB = "db"
GROUP_HOST = "db.host"
GROUP_SQL = "db.sql"
GROUP_SQL_TOKENIZED = "db.sql_tokenized"
GROUP_USER = "db.user"
GROUP_WAIT_EVENT = "db.wait_event"
GROUP_WAIT_EVENT_TYPE = "db.wait_event_type"

#: The dimensions each served group exposes (all taken from the ``DimensionGroup.Dimensions`` list of the PI reference).
DIMENSIONS_BY_GROUP: dict[str, tuple[str, ...]] = {
    GROUP_DB: ("db.name",),
    GROUP_HOST: ("db.host.id", "db.host.name"),
    GROUP_SQL: ("db.sql.id", "db.sql.db_id", "db.sql.statement", "db.sql.tokenized_id"),
    GROUP_SQL_TOKENIZED: ("db.sql_tokenized.id", "db.sql_tokenized.db_id", "db.sql_tokenized.statement"),
    GROUP_USER: ("db.user.id", "db.user.name"),
    GROUP_WAIT_EVENT: ("db.wait_event.name", "db.wait_event.type"),
    GROUP_WAIT_EVENT_TYPE: ("db.wait_event_type.name",),
}
GROUP_ORDER: tuple[str, ...] = tuple(DIMENSIONS_BY_GROUP)

#: ``(wait event name, wait event type, share of the load in thousandths)``. The CPU share is drawn per instance.
_PG_WAITS: tuple[tuple[str, str], ...] = (
    ("IO:DataFileRead", "IO"),
    ("Client:ClientRead", "Client"),
    ("Lock:transactionid", "Lock"),
    ("IO:WALWrite", "IO"),
    ("LWLock:BufferMapping", "LWLock"),
)
_MYSQL_WAITS: tuple[str, ...] = (
    "io/table/sql/handler",
    "io/socket/sql/client_connection",
    "io/redo_log_flush",
    "synch/cond/innodb/row_lock_wait",
    "synch/mutex/innodb/aurora_lock_thread_slot_futex",
)
CPU_WAIT_NAME = "CPU"
CPU_WAIT_TYPE = "CPU"
#: The Aurora MySQL wait-event page spells the CPU event in lower case.
MYSQL_CPU_WAIT_NAME = "cpu"
#: Share (thousandths) of the load the non-CPU waits split among them, by rank: 4 waits that sum to 1000.
_REST_SPLIT: tuple[int, ...] = (400, 300, 200, 100)

#: Synthetic catalog: ``(tokenized statement, statement with its literal, rows per call, mean latency in ms)``.
_SQL_CATALOG: tuple[tuple[str, str, int, float], ...] = (
    ("SELECT id, status FROM orders WHERE customer_id = ? ORDER BY created_at DESC LIMIT ?", "SELECT id, status FROM orders WHERE customer_id = 1042 ORDER BY created_at DESC LIMIT 20", 20, 4.2),
    ("UPDATE inventory SET quantity = quantity - ? WHERE sku = ?", "UPDATE inventory SET quantity = quantity - 1 WHERE sku = 'SKU-77120'", 1, 2.1),
    ("INSERT INTO audit_log (actor, action, created_at) VALUES (?, ?, ?)", "INSERT INTO audit_log (actor, action, created_at) VALUES ('svc-api', 'login', '2026-01-02 10:00:00')", 1, 0.9),
    ("SELECT COUNT(*) FROM sessions WHERE expires_at > ?", "SELECT COUNT(*) FROM sessions WHERE expires_at > '2026-01-02 10:00:00'", 1, 11.8),
    ("SELECT p.id, p.name FROM products p JOIN categories c ON c.id = p.category_id WHERE c.slug = ?", "SELECT p.id, p.name FROM products p JOIN categories c ON c.id = p.category_id WHERE c.slug = 'books'", 48, 7.5),
    ("DELETE FROM carts WHERE updated_at < ?", "DELETE FROM carts WHERE updated_at < '2025-12-01 00:00:00'", 130, 35.0),
)
#: Weights (thousandths) of the six statements by rank; sum 1000.
_SQL_SPLIT: tuple[int, ...] = (300, 230, 180, 130, 100, 60)
_USERS: tuple[str, ...] = ("app_rw", "app_ro", "report_batch")
_USER_SPLIT: tuple[int, ...] = (550, 300, 150)
_HOST_OCTETS: tuple[tuple[int, int], ...] = ((1, 14), (1, 87), (2, 31), (3, 9))
_HOST_SPLIT: tuple[int, ...] = (400, 300, 200, 100)
_DATABASES: tuple[str, ...] = ("appdb", "reporting")
_DB_SPLIT: tuple[int, ...] = (800, 200)

#: ``db.sql_tokenized.stats.*`` metrics (documented per-SQL statistics), per family: ``(name, description)``.
#: Descriptions are the page's own wording.
SQL_STATS_BY_FAMILY: dict[str, tuple[tuple[str, str], ...]] = {
    FAMILY_POSTGRES: (
        ("db.sql_tokenized.stats.calls_per_sec", "Calls per second"),
        ("db.sql_tokenized.stats.rows_per_sec", "Rows per second"),
        ("db.sql_tokenized.stats.rows_per_call", "Rows per call"),
        ("db.sql_tokenized.stats.avg_latency_per_call", "Average latency per call (in ms)"),
    ),
    FAMILY_MYSQL: (
        ("db.sql_tokenized.stats.count_star_per_sec", "Calls per second"),
        ("db.sql_tokenized.stats.sum_timer_wait_per_call", "Average latency per call (in ms)"),
        ("db.sql_tokenized.stats.sum_rows_examined_per_call", "Rows examined per call"),
    ),
}
#: ``db`` counters (documented in the counters page): ``(metric, unit, base rate, per-session rate)``.
COUNTERS_BY_FAMILY: dict[str, tuple[tuple[str, str, float, float], ...]] = {
    FAMILY_POSTGRES: (
        ("db.Transactions.xact_commit", "Commits per second", 6.0, 38.0),
        ("db.Transactions.xact_rollback", "Rollbacks per second", 0.1, 0.4),
        ("db.Cache.blks_hit", "Blocks per second", 900.0, 5200.0),
        ("db.IO.blks_read", "Blocks per second", 20.0, 140.0),
        ("db.SQL.tup_inserted", "Tuples per second", 3.0, 22.0),
        ("db.SQL.tup_updated", "Tuples per second", 2.0, 15.0),
        ("db.SQL.tup_deleted", "Tuples per second", 0.2, 1.6),
        ("db.Concurrency.deadlocks", "Deadlocks per minute", 0.0, 0.05),
    ),
    FAMILY_MYSQL: (
        ("db.SQL.Innodb_rows_read", "Rows per second", 400.0, 3100.0),
        ("db.SQL.Innodb_rows_inserted", "Rows per second", 3.0, 21.0),
        ("db.SQL.Innodb_rows_updated", "Rows per second", 2.0, 14.0),
        ("db.SQL.Innodb_rows_deleted", "Rows per second", 0.2, 1.5),
        ("db.Cache.Innodb_buffer_pool_reads", "Pages per second", 15.0, 110.0),
        ("db.Cache.Innodb_buffer_pool_read_requests", "Pages per second", 1200.0, 6400.0),
        ("db.Locks.Innodb_row_lock_time", "Milliseconds (average)", 0.5, 3.5),
    ),
}
#: ``os`` counters the estate can value: ``(metric, unit, description)`` -- the counters page's own wording.
OS_COUNTERS: tuple[tuple[str, str, str], ...] = (
    ("os.general.numVCPUs", "vCPUs", "The number of virtual CPUs (vCPUs) for the DB instance."),
    ("os.cpuUtilization.total", "Percentage", "The total percentage of the CPU in use. This value includes the nice value."),
)
#: ``db.load`` metrics PI accepts as the measured metric (``DescribeDimensionKeys.Metric``): the load and its raw twin.
LOAD_METRIC = "db.load.avg"
SAMPLED_LOAD_METRIC = "db.sampledload.avg"


@dataclass(slots=True, frozen=True)
class DimensionKey:
    """One key of a dimension group: its dimensions and its share of the load, in thousandths."""

    dimensions: tuple[tuple[str, str], ...]
    permille: int
    #: Index into :data:`_SQL_CATALOG` for the SQL groups, else ``-1`` (the per-SQL statistics are valued from it).
    sql_rank: int = -1


@dataclass(slots=True, frozen=True)
class RdsTelemetry:
    """The Performance Insights state of one ``rds_instance`` (FK -> ``Resource`` uuid)."""

    resource_uuid: str
    dbi_resource_id: str
    engine: str
    family: str
    vcpus: int
    #: Hourly ``db.load.avg`` in average active sessions: the CPU series times ``vcpus`` / 100.
    load: tuple[MetricPoint, ...]
    #: Share of the load spent on CPU (thousandths): the weight of the ``CPU`` wait event.
    cpu_permille: int
    #: ``group name -> keys``; the permille of the keys of one group sum to 1000.
    groups: tuple[tuple[str, tuple[DimensionKey, ...]], ...]

    def keys_of(self, group: str) -> tuple[DimensionKey, ...]:
        for name, keys in self.groups:
            if name == group:
                return keys
        return ()


def _spread(total: int, parts: Sequence[int]) -> tuple[int, ...]:
    """``parts`` rescaled so they sum to ``total`` exactly (the last part absorbs the rounding)."""
    scaled = [part * total // sum(parts) for part in parts]
    scaled[-1] += total - sum(scaled)
    return tuple(scaled)


def _waits(uuid: str, family: str, cpu_permille: int) -> tuple[DimensionKey, ...]:
    rest = _spread(1000 - cpu_permille, _REST_SPLIT)
    keys: list[DimensionKey] = []
    if family == FAMILY_POSTGRES:
        keys.append(DimensionKey((("db.wait_event.name", CPU_WAIT_NAME), ("db.wait_event.type", CPU_WAIT_TYPE)), cpu_permille))
        for (name, kind), weight in zip(_PG_WAITS, rest, strict=False):
            keys.append(DimensionKey((("db.wait_event.name", name), ("db.wait_event.type", kind)), weight))
    else:
        # The wait-event TYPE of a MySQL event is not published for RDS for MySQL (unverified), so only the name is emitted.
        keys.append(DimensionKey((('db.wait_event.name', MYSQL_CPU_WAIT_NAME),), cpu_permille))
        for name, weight in zip(_MYSQL_WAITS, rest, strict=False):
            keys.append(DimensionKey((("db.wait_event.name", name),), weight))
    return tuple(keys)


def _wait_types(waits: Sequence[DimensionKey]) -> tuple[DimensionKey, ...]:
    """The ``db.wait_event_type`` group: the waits that carry a type, merged by type (the MySQL waits carry none)."""
    merged: dict[str, int] = {}
    for key in waits:
        kind = dict(key.dimensions).get("db.wait_event.type")
        if kind is not None:
            merged[kind] = merged.get(kind, 0) + key.permille
    return tuple(DimensionKey((("db.wait_event_type.name", kind),), weight) for kind, weight in merged.items())


def _sql_keys(uuid: str) -> tuple[tuple[DimensionKey, ...], tuple[DimensionKey, ...]]:
    plain: list[DimensionKey] = []
    tokenized: list[DimensionKey] = []
    for rank, ((token_text, text, _rows, _ms), weight) in enumerate(zip(_SQL_CATALOG, _SQL_SPLIT, strict=True)):
        tokenized_id = _token(f"sql-tokenized:{uuid}:{rank}")
        native = "pi-" + str(int.from_bytes(_sha(f"sql-native:{uuid}:{rank}")[:4], "big") % 10_000_000_000)
        plain.append(
            DimensionKey(
                (
                    ("db.sql.id", _token(f"sql:{uuid}:{rank}")),
                    ("db.sql.db_id", native),
                    ("db.sql.statement", text),
                    ("db.sql.tokenized_id", tokenized_id),
                ),
                weight,
                rank,
            )
        )
        tokenized.append(
            DimensionKey(
                (
                    ("db.sql_tokenized.id", tokenized_id),
                    ("db.sql_tokenized.db_id", native),
                    ("db.sql_tokenized.statement", token_text),
                ),
                weight,
                rank,
            )
        )
    return tuple(plain), tuple(tokenized)


def build_rds_telemetry(
    resource_uuid: str, sku_id: str, cpu_points: Iterable[MetricPoint]
) -> RdsTelemetry:
    """The telemetry of one RDS instance, from its uuid, its SKU and its ``cpu_utilization`` series."""
    engine, _version, _port = rds_engine_of(resource_uuid)
    family = FAMILY_BY_ENGINE[engine]
    vcpus = VCPUS_BY_SKU[sku_id]
    cpu_permille = 400 + int.from_bytes(_sha(f"cpu-share:{resource_uuid}")[:2], "big") % 301  # 400..700
    waits = _waits(resource_uuid, family, cpu_permille)
    sql_plain, sql_tokenized = _sql_keys(resource_uuid)
    users = tuple(
        DimensionKey((("db.user.id", _token(f"user:{resource_uuid}:{name}")), ("db.user.name", name)), weight)
        for name, weight in zip(_USERS, _USER_SPLIT, strict=True)
    )
    hosts = tuple(
        DimensionKey(
            (("db.host.id", f"10.0.{a}.{b}"), ("db.host.name", f"ip-10-0-{a}-{b}.ec2.internal")), weight
        )
        for (a, b), weight in zip(_HOST_OCTETS, _HOST_SPLIT, strict=True)
    )
    databases = tuple(
        DimensionKey((("db.name", name),), weight) for name, weight in zip(_DATABASES, _DB_SPLIT, strict=True)
    )
    groups: list[tuple[str, tuple[DimensionKey, ...]]] = [
        (GROUP_DB, databases),
        (GROUP_HOST, hosts),
        (GROUP_SQL, sql_plain),
        (GROUP_SQL_TOKENIZED, sql_tokenized),
        (GROUP_USER, users),
        (GROUP_WAIT_EVENT, waits),
    ]
    wait_types = _wait_types(waits)
    if wait_types:
        groups.append((GROUP_WAIT_EVENT_TYPE, wait_types))
    load = tuple(
        MetricPoint(ts=point.ts, value=round(point.value / 100.0 * vcpus, 4))
        for point in sorted(cpu_points, key=lambda p: p.ts)
    )
    return RdsTelemetry(
        resource_uuid=resource_uuid,
        dbi_resource_id=dbi_resource_id(resource_uuid),
        engine=engine,
        family=family,
        vcpus=vcpus,
        load=load,
        cpu_permille=cpu_permille,
        groups=tuple(groups),
    )


# --- per-SQL statistics and counters (values derived from the hourly load) -----------------------------------------


def sql_stat_value(metric: str, family: str, rank: int, load: float, vcpus: int, permille: int) -> float:
    """One per-SQL statistic of the statement of ``rank`` for an hour whose total load is ``load`` sessions.

    The statistic names are documented; the magnitudes are not: calls per second grow with the statement's share
    of the load, latency per call with the instance's utilisation, rows per call are the catalog's.
    """
    _token_text, _text, rows, latency = _SQL_CATALOG[rank]
    share = load * permille / 1000.0
    utilisation = load / vcpus if vcpus else 0.0
    suffix = metric.rpartition(".")[2]
    if suffix in {"calls_per_sec", "count_star_per_sec"}:
        return round(share * (60.0 / (1.0 + rank)), 4)
    if suffix in {"avg_latency_per_call", "sum_timer_wait_per_call"}:
        return round(latency * (0.8 + 0.4 * min(utilisation, 1.0)), 4)
    if suffix == "rows_per_call" or suffix == "sum_rows_examined_per_call":
        return float(rows if family == FAMILY_POSTGRES else rows * 3)
    if suffix == "rows_per_sec":
        return round(share * (60.0 / (1.0 + rank)) * rows, 4)
    raise KeyError(metric)


def counter_value(family: str, metric: str, load: float) -> float:
    """A ``db`` counter for an hour of total load ``load`` (documented name and unit, synthetic magnitude)."""
    for name, _unit, base, per_session in COUNTERS_BY_FAMILY[family]:
        if name == metric:
            return round(base + per_session * load, 4)
    raise KeyError(metric)


def os_counter_value(metric: str, cpu_percent: float, vcpus: int) -> float:
    """An ``os`` counter: ``os.general.numVCPUs`` is the instance's, ``os.cpuUtilization.total`` its CPU series."""
    if metric == "os.general.numVCPUs":
        return float(vcpus)
    if metric == "os.cpuUtilization.total":
        return round(cpu_percent, 4)
    raise KeyError(metric)


# --- CloudWatch Logs --------------------------------------------------------------------------------------------

#: ``LogGroup.logGroupName`` pattern: ``[\.\-_/#A-Za-z0-9]+``.
LOG_GROUP_ALLOWED = frozenset("._-/#abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789")


def log_group_name(resource_name: str) -> str:
    """``/app/<resource name>`` with every character outside the documented pattern replaced by ``-``."""
    cleaned = "".join(ch if ch in LOG_GROUP_ALLOWED else "-" for ch in resource_name)
    collapsed = "-".join(part for part in cleaned.split("-") if part)
    return f"/app/{collapsed}"


@dataclass(slots=True, frozen=True)
class AwsLogGroupProfile:
    """A log group the estate bills (a ``cloudwatch_logs`` resource) and what shapes its events."""

    resource_uuid: str  # FK -> the cloudwatch_logs Resource
    log_group_name: str
    streams: tuple[str, ...]
    source_uuid: str  # FK -> the ec2_instance whose CPU series shapes the events (same account)


@dataclass(slots=True, frozen=True)
class LogEvent:
    """A ``FilteredLogEvent``: only the members the page defines."""

    timestamp_ms: int
    ingestion_time_ms: int
    log_stream_name: str
    message: str
    event_id: str


_INFO_MESSAGES: tuple[str, ...] = (
    "INFO request completed method=GET path=/health status=200 duration_ms={n}",
    "INFO request completed method=POST path=/orders status=201 duration_ms={n}",
    "INFO cache lookup key=session:{n} result=hit",
    "INFO job finished name=sync-catalog items={n}",
)
_ERROR_MESSAGES: tuple[str, ...] = (
    "ERROR upstream request timed out after {n}ms path=/orders status=504",
    "WARN worker pool saturated queue_depth={n}",
    "ERROR database call exceeded deadline duration_ms={n}",
)
_HOUR_SECONDS = 3600


def _int(label: str, modulo: int) -> int:
    return int.from_bytes(_sha(label)[:8], "big") % modulo


def _event_id(label: str) -> str:
    """A 56-digit decimal id (the shape CloudWatch Logs event ids have; the page only says "the ID of the event")."""
    return str(int.from_bytes(_sha(f"event-id:{label}"), "big")).zfill(56)[-56:]


def log_events(
    profile: AwsLogGroupProfile, source_points: Iterable[MetricPoint], start_ms: int, end_ms: int
) -> list[LogEvent]:
    """The events of a group with ``start_ms <= timestamp <= end_ms``, ascending (timestamp, ingestion time, id).

    Each hour of the source series yields 2-4 INFO lines and, when the source's CPU is above the signal threshold
    (:data:`THRESHOLD_PERCENT`, so exactly the hours ``model/signals.py`` turns into runs), 3-5 WARN/ERROR lines.
    """
    events: list[LogEvent] = []
    for point in sorted(source_points, key=lambda p: p.ts):
        hour_ms = int(point.ts.timestamp()) * 1000
        if hour_ms > end_ms or hour_ms + _HOUR_SECONDS * 1000 <= start_ms:
            continue
        label = f"{profile.resource_uuid}:{hour_ms}"
        info = 2 + _int(f"info-count:{label}", 3)
        burst = 3 + _int(f"burst-count:{label}", 3) if point.value > THRESHOLD_PERCENT else 0
        for index in range(info + burst):
            is_burst = index >= info
            catalog = _ERROR_MESSAGES if is_burst else _INFO_MESSAGES
            seconds = _int(f"offset:{label}:{index}", _HOUR_SECONDS)
            timestamp = hour_ms + seconds * 1000 + _int(f"ms:{label}:{index}", 1000)
            if timestamp < start_ms or timestamp > end_ms:
                continue
            text = catalog[_int(f"text:{label}:{index}", len(catalog))].format(n=10 + _int(f"n:{label}:{index}", 900))
            events.append(
                LogEvent(
                    timestamp_ms=timestamp,
                    ingestion_time_ms=timestamp + 200 + _int(f"ingest:{label}:{index}", 4800),
                    log_stream_name=profile.streams[_int(f"stream:{label}:{index}", len(profile.streams))],
                    message=text,
                    event_id=_event_id(f"{label}:{index}"),
                )
            )
    events.sort(key=lambda e: (e.timestamp_ms, e.ingestion_time_ms, e.event_id))
    return events


# --- Error Reporting --------------------------------------------------------------------------------------------

#: ``MonitoredResource`` type of each GCP resource type (the monitored-resource list).
ERROR_RESOURCE_TYPES: dict[str, str] = {"compute_instance": "gce_instance", "cloud_sql": "cloudsql_database"}
_ERROR_MESSAGES_BY_KIND: dict[str, str] = {
    "compute_instance": (
        "Traceback (most recent call last):\n"
        '  File "app/handlers/orders.py", line 88, in create_order\n'
        "    response = upstream.call(payload, timeout=2.0)\n"
        "TimeoutError: upstream deadline exceeded"
    ),
    "MYSQL": "Error 1213 (40001): Deadlock found when trying to get lock; try restarting transaction",
    "POSTGRES": "ERROR: deadlock detected",
    "SQLSERVER": "Transaction (Process ID 55) was deadlocked on lock resources with another process and has been chosen as the deadlock victim.",
}


def error_message(resource_type: str, database_version: str | None) -> str:
    """The representative message of the resource's group (the engine's own deadlock text for Cloud SQL)."""
    if resource_type == "compute_instance":
        return _ERROR_MESSAGES_BY_KIND["compute_instance"]
    version = database_version or ""
    for prefix in ("MYSQL", "POSTGRES", "SQLSERVER"):
        if version.startswith(prefix):
            return _ERROR_MESSAGES_BY_KIND[prefix]
    return _ERROR_MESSAGES_BY_KIND["MYSQL"]


@dataclass(slots=True, frozen=True)
class GcpErrorGroupProfile:
    """The one Error Reporting group of a ``compute_instance`` / ``cloud_sql`` resource."""

    resource_uuid: str
    group_id: str
    service: str  # ServiceContext.service
    version: str  # ServiceContext.version
    resource_type: str  # ServiceContext.resourceType (a MonitoredResource type)
    message: str  # ErrorEvent.message of the representative event


def error_group_id(resource_uuid: str) -> str:
    """An opaque 14-character id (URL-safe base64 of 10 hash bytes): the page only calls ``groupId`` opaque."""
    return base64.urlsafe_b64encode(_sha(f"error-group:{resource_uuid}")[:10]).decode("ascii").rstrip("=")


def hourly_error_counts(profile: GcpErrorGroupProfile, cpu_points: Iterable[MetricPoint]) -> list[tuple[datetime, int, int]]:
    """``(hour, occurrences, affected users)`` per hour of the resource's CPU series.

    A quiet hour has 0-2 occurrences; an hour above the signal threshold has 8-12 more, so the bursts coincide with
    the runs of ``model/signals.py``. Users are at most the occurrences (one per occurrence at most) and at most 7.
    """
    rows: list[tuple[datetime, int, int]] = []
    for point in sorted(cpu_points, key=lambda p: p.ts):
        label = f"{profile.resource_uuid}:{point.ts.isoformat()}"
        count = _int(f"err-quiet:{label}", 3)
        if point.value > THRESHOLD_PERCENT:
            count += 8 + _int(f"err-burst:{label}", 5)
        users = min(count, 1 + _int(f"err-users:{label}", 7)) if count else 0
        rows.append((point.ts, count, users))
    return rows

