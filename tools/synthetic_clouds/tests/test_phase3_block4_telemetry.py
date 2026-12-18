"""Phase 3, Block 4: the estate's application telemetry (Performance Insights, CloudWatch Logs, Error Reporting).

* **Determinism** -- two builds of one seed are equal, telemetry included.
* **Invariance** -- nothing that existed before moves: the digests below were taken on the Block 3 commit (301b469e)
  for resources, billing lines, metric series and signals, and the telemetry adds no billed resource.
* **Coherence** -- load = CPU x vCPUs; the keys of every dimension group add up to the load; log bursts and error
  bursts sit exactly in the hours above the signal threshold; enums and names are subsets of the documented sets.
"""
from __future__ import annotations

import hashlib
import re
from dataclasses import replace

import pytest

from tools.synthetic_clouds.generate.estate_builder import build_estate
from tools.synthetic_clouds.model import telemetry as tel
from tools.synthetic_clouds.model.estate import CanonicalEstate
from tools.synthetic_clouds.model.signals import THRESHOLD_PERCENT
from tools.synthetic_clouds.validate import integrity
from tools.synthetic_clouds.validate.integrity import IntegrityError

#: seed -> (resources, billing lines, metric series, signals) digests taken on the Block 3 commit.
#: SIM-K8S-F1 updated only the billing lines digest: the EKS node t3.medium on-demand price moved from $0.1632/h
#: to the AWS Price List $0.0416/h (resources, metric series and signals unchanged).
#: SIM-K8S-F2 updated it again: the AKS node (Standard_D2s_v4, westeurope) moved from $0.192/h to the Azure
#: Retail Prices $0.115/h and the GKE node (e2-standard-2, southamerica-east1) from $0.134/h to the
#: published $0.1063704/h (resources, metric series and signals unchanged).
# K8S-FINAL (2026-12-18): FR-D4 duplicate billing lines retired. For both seeds ONLY index 1 (the billing
# lines digest) changes; resources, metrics and signals digests are byte-identical (verified before/after).
PRE_EXISTING_DIGESTS = {
    42: (
        "3085fdedc7f96914e7b8cad3cf3cba33a7a437b246855ec68ea6f6cf4a0c1ad3",
        "ae107f69e130e4e5e56019264940056d03928a0ef6063450122af54b75ea56dd",
        "10828670e68bb74f7a0b545ce5bc60a340fbd9f12caeddf8a188e41c88c87205",
        "b014f385c430516205092ea99a5212967dfde8e60fe351fc7a6fb3fd2969bac1",
    ),
    123: (
        "dd43f5be2312288601a21518bb27ff25c398a0b5271fa890a1e2923c8dca6fd6",
        "e4c11a0e833f2bc35aa550b2a8399ec53cb8f7a7e2d00f17072739b3e4f6bdfd",
        "f3c7f9732a6570225603f91c02b19746e37c7591a9c8e15391408e9abb101e49",
        "9229f9575f8cea1fe8be9517bc5e0e0eaf3fd2d0386ab4d2854a12b0ecd1983b",
    ),
}
#: ``DimensionGroup.Dimensions`` valid values (API_DimensionGroup, 2026-11-29), the subset the estate may emit.
DOCUMENTED_DIMENSIONS = frozenset(
    {
        "db.name", "db.host.id", "db.host.name", "db.sql.id", "db.sql.db_id", "db.sql.statement", "db.sql.tokenized_id",
        "db.sql_tokenized.id", "db.sql_tokenized.db_id", "db.sql_tokenized.statement", "db.user.id", "db.user.name",
        "db.wait_event.name", "db.wait_event.type", "db.wait_event_type.name",
    }
)
DOCUMENTED_GROUPS = frozenset({"db", "db.application", "db.host", "db.plans", "db.session_type", "db.sql", "db.sql_tokenized", "db.user", "db.wait_event", "db.wait_event_type"})
DOCUMENTED_PG_WAIT_EVENTS = frozenset({"CPU", "IO:DataFileRead", "Client:ClientRead", "Lock:transactionid", "IO:WALWrite", "LWLock:BufferMapping"})
DOCUMENTED_MYSQL_WAIT_EVENTS = frozenset(
    {"cpu", "io/table/sql/handler", "io/socket/sql/client_connection", "io/redo_log_flush", "synch/cond/innodb/row_lock_wait", "synch/mutex/innodb/aurora_lock_thread_slot_futex"}
)
DOCUMENTED_SQL_STATS = frozenset(
    {
        "db.sql_tokenized.stats.calls_per_sec", "db.sql_tokenized.stats.rows_per_sec", "db.sql_tokenized.stats.rows_per_call",
        "db.sql_tokenized.stats.avg_latency_per_call", "db.sql_tokenized.stats.count_star_per_sec",
        "db.sql_tokenized.stats.sum_timer_wait_per_call", "db.sql_tokenized.stats.sum_rows_examined_per_call",
    }
)
DOCUMENTED_COUNTERS = frozenset(
    {
        "db.Transactions.xact_commit", "db.Transactions.xact_rollback", "db.Cache.blks_hit", "db.IO.blks_read", "db.SQL.tup_inserted",
        "db.SQL.tup_updated", "db.SQL.tup_deleted", "db.Concurrency.deadlocks", "db.SQL.Innodb_rows_read", "db.SQL.Innodb_rows_inserted",
        "db.SQL.Innodb_rows_updated", "db.SQL.Innodb_rows_deleted", "db.Cache.Innodb_buffer_pool_reads",
        "db.Cache.Innodb_buffer_pool_read_requests", "db.Locks.Innodb_row_lock_time",
    }
)
LOG_GROUP_PATTERN = re.compile(r"^[\.\-_/#A-Za-z0-9]+$")


def _digest(rows: list[str]) -> str:
    h = hashlib.sha256()
    for row in rows:
        h.update(row.encode())
        h.update(b"\n")
    return h.hexdigest()


@pytest.fixture(scope="module")
def estate() -> CanonicalEstate:
    return build_estate(seed=123, profile="small", currency="USD")


@pytest.mark.parametrize("seed", [42, 123])
def test_pre_existing_resources_lines_series_and_signals_do_not_move(seed: int) -> None:
    e = build_estate(seed, "small", "USD")
    got = (
        _digest(sorted(r.identity.uuid for r in e.resources)),
        _digest(sorted(f"{x.line_id}|{x.billed_cost}|{x.effective_cost}" for x in e.billing_lines)),
        _digest(
            sorted(
                f"{m.resource_uuid}|{m.metric_name}|{m.node_id}|" + ",".join(f"{p.ts.isoformat()}={p.value}" for p in m.points)
                for m in e.metrics
            )
        ),
        _digest(sorted(f"{s.resource_uuid}|{s.metric_name}|{s.first_crossing}" for s in e.signals)),
    )
    assert got == PRE_EXISTING_DIGESTS[seed]


def test_two_builds_are_equal_including_telemetry() -> None:
    a, b = build_estate(7, "small", "USD"), build_estate(7, "small", "USD")
    assert (a.aws_rds_telemetry, a.aws_log_groups, a.gcp_error_groups) == (b.aws_rds_telemetry, b.aws_log_groups, b.gcp_error_groups)
    assert a.aws_rds_telemetry and a.aws_log_groups and a.gcp_error_groups


def test_dbi_resource_ids_have_the_documented_shape_and_are_unique(estate: CanonicalEstate) -> None:
    ids = [t.dbi_resource_id for t in estate.aws_rds_telemetry]
    assert all(re.fullmatch(r"db-[A-Z0-9]{26}", i) for i in ids)
    assert len(set(ids)) == len(ids) == sum(1 for r in estate.resources if r.resource_type == "rds_instance")


def test_load_is_the_cpu_series_times_the_vcpus(estate: CanonicalEstate) -> None:
    cpu = {m.resource_uuid: m.points for m in estate.metrics if m.metric_name == "cpu_utilization"}
    for item in estate.aws_rds_telemetry:
        assert item.vcpus == 2
        assert [(p.ts, p.value) for p in item.load] == [(p.ts, round(p.value / 100 * 2, 4)) for p in cpu[item.resource_uuid]]


def test_every_group_adds_up_to_the_load_and_uses_documented_names(estate: CanonicalEstate) -> None:
    for item in estate.aws_rds_telemetry:
        for group, keys in item.groups:
            assert group in DOCUMENTED_GROUPS
            assert sum(k.permille for k in keys) == 1000
            for key in keys:
                assert {n for n, _ in key.dimensions} <= DOCUMENTED_DIMENSIONS
        waits = {dict(k.dimensions)["db.wait_event.name"] for k in item.keys_of("db.wait_event")}
        assert waits <= (DOCUMENTED_PG_WAIT_EVENTS if item.family == "postgres" else DOCUMENTED_MYSQL_WAIT_EVENTS)
        assert {name for name, _ in tel.SQL_STATS_BY_FAMILY[item.family]} <= DOCUMENTED_SQL_STATS
        assert {c[0] for c in tel.COUNTERS_BY_FAMILY[item.family]} <= DOCUMENTED_COUNTERS


def test_mysql_waits_carry_no_type_and_have_no_type_group(estate: CanonicalEstate) -> None:
    mysql = [t for t in estate.aws_rds_telemetry if t.family == "mysql"]
    assert mysql
    for item in mysql:
        assert not item.keys_of("db.wait_event_type")
        assert all("db.wait_event.type" not in dict(k.dimensions) for k in item.keys_of("db.wait_event"))


def test_log_groups_are_billed_resources_with_documented_names(estate: CanonicalEstate) -> None:
    index = {r.identity.uuid: r for r in estate.resources}
    billed = {line.resource_uuid for line in estate.billing_lines}
    for group in estate.aws_log_groups:
        assert index[group.resource_uuid].resource_type == "cloudwatch_logs" and group.resource_uuid in billed
        assert LOG_GROUP_PATTERN.fullmatch(group.log_group_name) and len(group.log_group_name) <= 512
        assert index[group.source_uuid].parent_scope_id == index[group.resource_uuid].parent_scope_id
    assert {g.resource_uuid for g in estate.aws_log_groups} == {r.identity.uuid for r in estate.resources if r.resource_type == "cloudwatch_logs"}


def test_log_events_stay_in_the_window_sorted_and_burst_with_the_signals(estate: CanonicalEstate) -> None:
    group = estate.aws_log_groups[0]
    cpu = next(m for m in estate.metrics if m.resource_uuid == group.source_uuid and m.metric_name == "cpu_utilization")
    start_ms = int(cpu.points[24].ts.timestamp() * 1000)
    end_ms = int(cpu.points[24 * 6].ts.timestamp() * 1000)
    events = tel.log_events(group, cpu.points, start_ms, end_ms)
    assert events and all(start_ms <= e.timestamp_ms <= end_ms for e in events)
    assert [(e.timestamp_ms, e.ingestion_time_ms, e.event_id) for e in events] == sorted((e.timestamp_ms, e.ingestion_time_ms, e.event_id) for e in events)
    assert all(e.log_stream_name in group.streams and e.ingestion_time_ms > e.timestamp_ms and re.fullmatch(r"\d{56}", e.event_id) for e in events)
    above = {int(p.ts.timestamp()) for p in cpu.points if p.value > THRESHOLD_PERCENT}
    for e in events:
        hour = e.timestamp_ms // 1000 // 3600 * 3600
        if e.message.startswith(("ERROR", "WARN")):
            assert hour in above
    # an hour above the threshold really carries the burst
    full = tel.log_events(group, cpu.points, 0, 2**62)
    for hour in sorted(above)[:5]:
        assert any(e.message.startswith(("ERROR", "WARN")) and e.timestamp_ms // 1000 // 3600 * 3600 == hour for e in full)


def test_error_counts_burst_exactly_in_the_signal_hours(estate: CanonicalEstate) -> None:
    cpu = {m.resource_uuid: m.points for m in estate.metrics if m.metric_name == "cpu_utilization"}
    assert estate.gcp_error_groups
    for profile in estate.gcp_error_groups:
        for (ts, count, users), point in zip(tel.hourly_error_counts(profile, cpu[profile.resource_uuid]), cpu[profile.resource_uuid], strict=True):
            assert ts == point.ts and users <= count and (count >= 8) == (point.value > THRESHOLD_PERCENT)
        assert profile.resource_type in {"gce_instance", "cloudsql_database"} and re.fullmatch(r"[A-Za-z0-9_-]{14}", profile.group_id)


def test_integrity_rejects_a_broken_profile(estate: CanonicalEstate) -> None:
    item = estate.aws_rds_telemetry[0]
    with pytest.raises(IntegrityError):
        integrity._check_telemetry_integrity(replace(estate, aws_rds_telemetry=(replace(item, dbi_resource_id="db-WRONG"),) + estate.aws_rds_telemetry[1:]))
    group = estate.aws_log_groups[0]
    with pytest.raises(IntegrityError):
        integrity._check_telemetry_integrity(replace(estate, aws_log_groups=(replace(group, log_group_name="/app/has space"),) + estate.aws_log_groups[1:]))
    error = estate.gcp_error_groups[0]
    with pytest.raises(IntegrityError):
        integrity._check_telemetry_integrity(replace(estate, gcp_error_groups=(replace(error, group_id="x"),) + estate.gcp_error_groups[1:]))
    integrity._check_telemetry_integrity(estate)