"""Phase 3, Block 4: Performance Insights, CloudWatch Logs and the RDS calls Database Insights needs.

REAL boto3 clients (``pi``, ``logs``, ``rds``, ``cloudwatch``) drive the app on a real socket, signing with the access key of an
estate account in the region it names. They replay the call shapes of CloudPilot's
``database_insights/client.py`` (``pi_get_resource_metrics`` with ``MaxResults=25`` and ``NextToken`` paging,
``logs_describe_log_groups``, ``logs_filter_events``, ``describe_clusters``, ``describe_events``, ``get_db_load``).
Documented shapes (consulted 2026-11-29): the Performance Insights, CloudWatch Logs and RDS API references cited in
``aws_sim.projections.pi`` / ``.logs`` / ``.rds``.
"""
from __future__ import annotations

import socket
import threading
import time
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Any

import boto3
import pytest
import uvicorn
from botocore.exceptions import ClientError

from aws_sim.projections import cloudwatch, logs as logs_projection, pi as pi_projection, rds, sts
from tools.synthetic_clouds.generate.estate_builder import build_estate
from tools.synthetic_clouds.model import telemetry as tel
from tools.synthetic_clouds.model.estate import CanonicalEstate

DOCUMENTED_EVENT_SOURCE_TYPES = {
    "db-instance", "db-parameter-group", "db-security-group", "db-snapshot", "db-cluster", "db-cluster-snapshot",
    "custom-engine-version", "db-proxy", "blue-green-deployment", "db-shard-group", "zero-etl",
}
DOCUMENTED_PI_SERVICE_TYPES = {"RDS", "DOCDB"}
DOCUMENTED_PERIODS = {1, 60, 300, 3600, 86400}
DOCUMENTED_DETAIL_STATUS = {"AVAILABLE", "PROCESSING", "UNAVAILABLE"}
DOCUMENTED_LOG_GROUP_CLASSES = {"STANDARD", "INFREQUENT_ACCESS", "DELIVERY", "ESSENTIALS"}
DOCUMENTED_FEATURE_STATUS = {"ENABLED", "DISABLED", "UNSUPPORTED", "ENABLED_PENDING_REBOOT", "DISABLED_PENDING_REBOOT", "UNKNOWN"}


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


@pytest.fixture(scope="module")
def served() -> Any:
    from aws_sim.api.app import create_app
    from aws_sim.config import load_settings

    app = create_app(load_settings(env={}, SEED="123", PROFILE="small", CURRENCY="USD"))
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


def _client(url: str, service: str, account: str, region: str) -> Any:
    return boto3.client(
        service, endpoint_url=url, region_name=region, aws_access_key_id=sts.access_key_for_account(account), aws_secret_access_key="y"
    )


def _rds_case(served: Any, family: str | None = None) -> tuple[Any, tel.RdsTelemetry, Any, CanonicalEstate]:
    url, estate = served
    by_uuid = {r.identity.uuid: r for r in estate.resources}
    for item in estate.aws_rds_telemetry:
        if family is None or item.family == family:
            resource = by_uuid[item.resource_uuid]
            return _client(url, "pi", resource.parent_scope_id, resource.region_id), item, resource, estate
    raise AssertionError("no RDS instance of that family")


def _window(item: tel.RdsTelemetry, hours: int = 6, offset_hours: int = 30) -> tuple[datetime, datetime]:
    start = item.load[offset_hours].ts
    return start, start + timedelta(hours=hours)


def _metric_pages(client: Any, **kwargs: Any) -> list[dict[str, Any]]:
    """CloudPilot's ``_paginate_pi``: follow ``NextToken`` until it is absent, MaxResults 25."""
    items: list[dict[str, Any]] = []
    token = None
    for _ in range(50):
        call = dict(kwargs)
        if token:
            call["NextToken"] = token
        response = client.get_resource_metrics(**call)
        items.extend(response["MetricList"])
        token = response.get("NextToken")
        if not token:
            return items
    raise AssertionError("pagination did not terminate")


def test_describe_db_instances_carries_the_database_insights_members(served: Any) -> None:
    _, item, resource, _ = _rds_case(served)
    url, _estate = served
    rows = _client(url, "rds", resource.parent_scope_id, resource.region_id).describe_db_instances()["DBInstances"]
    row = next(r for r in rows if r["DbiResourceId"] == item.dbi_resource_id)
    assert row["PerformanceInsightsEnabled"] is True and row["PerformanceInsightsRetentionPeriod"] == 7
    assert row["DatabaseInsightsMode"] in {"standard", "advanced"} and row["MonitoringInterval"] == 0
    assert row["Engine"] == item.engine and "EnabledCloudwatchLogsExports" not in row


def test_rds_engine_pick_equals_the_model_catalog(served: Any) -> None:
    _, estate = served
    by_uuid = {r.identity.uuid: r for r in estate.resources}
    for item in estate.aws_rds_telemetry:
        assert rds.engine_of(by_uuid[item.resource_uuid]) == tel.rds_engine_of(item.resource_uuid)
    assert rds.ENGINES is tel.RDS_ENGINES


def test_get_resource_metrics_follows_period_window_and_pages(served: Any) -> None:
    """``db.load.avg`` data points follow ``PeriodInSeconds`` and the window; ``MaxResults`` pages terminate."""
    client, item, _, _ = _rds_case(served)
    start, end = _window(item, hours=6)
    base = {"ServiceType": "RDS", "Identifier": item.dbi_resource_id, "StartTime": start, "EndTime": end, "MaxResults": 25}
    load = {p.ts: p.value for p in item.load}
    hourly = _metric_pages(client, **base, PeriodInSeconds=3600, MetricQueries=[{"Metric": "db.load.avg"}])
    assert len(hourly) == 1 and hourly[0]["Key"] == {"Metric": "db.load.avg"}
    points = hourly[0]["DataPoints"]
    assert [p["Timestamp"] for p in points] == [start + timedelta(hours=h + 1) for h in range(6)]  # END_TIME alignment
    assert [p["Value"] for p in points] == [load[start + timedelta(hours=h)] for h in range(6)]
    starts = _metric_pages(client, **base, PeriodInSeconds=3600, PeriodAlignment="START_TIME", MetricQueries=[{"Metric": "db.load.avg"}])
    assert [p["Timestamp"] for p in starts[0]["DataPoints"]] == [start + timedelta(hours=h) for h in range(6)]
    five = _metric_pages(client, **base, PeriodInSeconds=300, MetricQueries=[{"Metric": "db.load.avg"}])
    assert len(five[0]["DataPoints"]) == 6 * 12
    day0 = item.load[0].ts
    daily = _metric_pages(client, **{**base, "StartTime": day0, "EndTime": day0 + timedelta(days=2)}, PeriodInSeconds=86400, MetricQueries=[{"Metric": "db.load.avg"}])
    first_day = [p.value for p in item.load[:24]]
    assert daily[0]["DataPoints"][0]["Value"] == pytest.approx(sum(first_day) / 24, abs=1e-3)
    with pytest.raises(ClientError) as raised:
        client.get_resource_metrics(**base, PeriodInSeconds=7, MetricQueries=[{"Metric": "db.load.avg"}])
    assert raised.value.response["Error"]["Code"] == "InvalidArgumentException"


def test_get_resource_metrics_groups_add_up_and_page_by_max_results(served: Any) -> None:
    client, item, _, _ = _rds_case(served)
    start, end = _window(item)
    base = {"ServiceType": "RDS", "Identifier": item.dbi_resource_id, "StartTime": start, "EndTime": end, "PeriodInSeconds": 3600}
    query = [{"Metric": "db.load.avg", "GroupBy": {"Group": "db.wait_event", "Limit": 25}}]
    everything = _metric_pages(client, **base, MaxResults=25, MetricQueries=query)
    tiny = _metric_pages(client, **base, MaxResults=2, MetricQueries=query)
    assert everything == tiny and len(everything) == 1 + len(item.keys_of("db.wait_event"))
    total, keys = everything[0], everything[1:]
    for index, point in enumerate(total["DataPoints"]):
        assert sum(k["DataPoints"][index]["Value"] for k in keys) == pytest.approx(point["Value"], abs=2e-3)


def test_per_sql_statistics_and_counters_use_the_names_list_available_resource_metrics_reports(served: Any) -> None:
    """The consumer discovers the stat names, then queries them grouped by ``db.sql_tokenized`` (db_load.py:434)."""
    client, item, _, _ = _rds_case(served)
    start, end = _window(item)
    stats = client.list_available_resource_metrics(ServiceType="RDS", Identifier=item.dbi_resource_id, MetricTypes=["db.sql_tokenized.stats"])["Metrics"]
    assert {m["Metric"] for m in stats} == {f"{name}.avg" for name, _ in tel.SQL_STATS_BY_FAMILY[item.family]}
    queries = [
        {"Metric": "db.load.avg", "GroupBy": {"Group": "db.sql_tokenized", "Dimensions": ["db.sql_tokenized.id", "db.sql_tokenized.statement"], "Limit": 25}},
        *[{"Metric": m["Metric"], "GroupBy": {"Group": "db.sql_tokenized", "Dimensions": ["db.sql_tokenized.id", "db.sql_tokenized.statement"], "Limit": 25}} for m in stats[:2]],
    ]
    rows = _metric_pages(client, ServiceType="RDS", Identifier=item.dbi_resource_id, StartTime=start, EndTime=end, PeriodInSeconds=3600, MaxResults=25, MetricQueries=queries)
    sql_ids = {r["Key"]["Dimensions"]["db.sql_tokenized.id"] for r in rows if "Dimensions" in r["Key"]}
    assert len(sql_ids) == 6 and {r["Key"]["Metric"] for r in rows} == {"db.load.avg", *[m["Metric"] for m in stats[:2]]}
    counters = client.list_available_resource_metrics(ServiceType="RDS", Identifier=item.dbi_resource_id, MetricTypes=["db"])["Metrics"]
    chosen = counters[0]["Metric"]
    series = _metric_pages(client, ServiceType="RDS", Identifier=item.dbi_resource_id, StartTime=start, EndTime=end, PeriodInSeconds=3600, MaxResults=25, MetricQueries=[{"Metric": f"{chosen}.avg"}])
    assert series[0]["Key"]["Metric"] == f"{chosen}.avg" and len(series[0]["DataPoints"]) == 6


def test_describe_dimension_keys_total_equals_the_load_for_the_window(served: Any) -> None:
    client, item, _, _ = _rds_case(served)
    start, end = _window(item, hours=12)
    window_load = [p.value for p in item.load if start <= p.ts < end]
    for group in ("db.wait_event", "db.sql_tokenized", "db.user", "db.host", "db"):
        answer = client.describe_dimension_keys(
            ServiceType="RDS", Identifier=item.dbi_resource_id, StartTime=start, EndTime=end, Metric="db.load.avg",
            GroupBy={"Group": group, "Limit": 25}, MaxResults=25,
        )
        assert sum(k["Total"] for k in answer["Keys"]) == pytest.approx(sum(window_load) / len(window_load), abs=1e-4), group
        assert all(set(k["Dimensions"]) <= set(tel.DIMENSIONS_BY_GROUP[group]) for k in answer["Keys"])
    answer = client.describe_dimension_keys(
        ServiceType="RDS", Identifier=item.dbi_resource_id, StartTime=start, EndTime=end, Metric="db.load.avg",
        GroupBy={"Group": "db.sql_tokenized", "Limit": 3}, PartitionBy={"Group": "db.user", "Limit": 3},
        AdditionalMetrics=[f"{tel.SQL_STATS_BY_FAMILY[item.family][0][0]}.avg"], MaxResults=2,
    )
    assert len(answer["Keys"]) == 2 and answer["NextToken"] and len(answer["PartitionKeys"]) == 3
    assert all(len(k["Partitions"]) == 3 and abs(sum(k["Partitions"]) - k["Total"]) < 1e-5 for k in answer["Keys"])
    assert all(len(k["AdditionalMetrics"]) == 1 for k in answer["Keys"])


def test_dimension_key_details_and_the_other_pi_reads(served: Any) -> None:
    client, item, _, _ = _rds_case(served)
    sql = item.keys_of("db.sql")[0]
    values = dict(sql.dimensions)
    details = client.get_dimension_key_details(ServiceType="RDS", Identifier=item.dbi_resource_id, Group="db.sql", GroupIdentifier=values["db.sql.id"], RequestedDimensions=["db.sql.statement"])
    assert details["Dimensions"] == [{"Dimension": "db.sql.statement", "Status": "AVAILABLE", "Value": values["db.sql.statement"]}]
    # CloudPilot's first try, the tokenized group, is not a documented group of this operation.
    with pytest.raises(ClientError) as raised:
        client.get_dimension_key_details(ServiceType="RDS", Identifier=item.dbi_resource_id, Group="db.sql_tokenized", GroupIdentifier="x", RequestedDimensions=["db.sql_tokenized.statement"])
    assert raised.value.response["Error"]["Code"] == "InvalidArgumentException"
    unknown = client.get_dimension_key_details(ServiceType="RDS", Identifier=item.dbi_resource_id, Group="db.sql", GroupIdentifier="NOPE")
    assert unknown["Dimensions"][0]["Status"] in DOCUMENTED_DETAIL_STATUS and "Value" not in unknown["Dimensions"][0]
    dims = client.list_available_resource_dimensions(ServiceType="RDS", Identifier=item.dbi_resource_id, Metrics=["db.load"])["MetricDimensions"]
    groups = {g["Group"]: [d["Identifier"] for d in g["Dimensions"]] for g in dims[0]["Groups"]}
    assert groups["db.user"] == ["db.user.id", "db.user.name"] and set(groups) == {g for g, _ in item.groups}
    meta = client.get_resource_metadata(ServiceType="RDS", Identifier=item.dbi_resource_id)
    assert meta["Identifier"] == item.dbi_resource_id and {f["Status"] for f in meta["Features"].values()} <= DOCUMENTED_FEATURE_STATUS
    os_metrics = client.list_available_resource_metrics(ServiceType="RDS", Identifier=item.dbi_resource_id, MetricTypes=["os"])["Metrics"]
    assert {m["Metric"] for m in os_metrics} == {m for m, _, _ in tel.OS_COUNTERS}
    assert client.list_performance_analysis_reports(ServiceType="RDS", Identifier=item.dbi_resource_id)["AnalysisReports"] == []
    with pytest.raises(ClientError) as raised:
        client.get_performance_analysis_report(ServiceType="RDS", Identifier=item.dbi_resource_id, AnalysisReportId="report-0")
    assert raised.value.response["Error"]["Code"] == "InvalidArgumentException"


def test_pi_is_scoped_to_the_signing_account_and_region(served: Any) -> None:
    url, estate = served
    client, item, resource, _ = _rds_case(served)
    other_region = next(r for r in ("eu-west-1", "ap-south-1") if r != resource.region_id)
    wrong = _client(url, "pi", resource.parent_scope_id, other_region)
    with pytest.raises(ClientError) as raised:
        wrong.get_resource_metadata(ServiceType="RDS", Identifier=item.dbi_resource_id)
    assert raised.value.response["Error"]["Code"] == "InvalidArgumentException"
    assert item.dbi_resource_id in {i for i in pi_projection.sources(estate, None)}
    with pytest.raises(ClientError):
        client.get_resource_metadata(ServiceType="DOCDB", Identifier=item.dbi_resource_id)


def test_cloudwatch_serves_the_db_load_metrics_consistently_with_pi(served: Any) -> None:
    """``get_db_load`` (client.py:158): DBLoad and DBLoadRelativeToNumVCPUs, Average, ``DBInstanceIdentifier`` dimension."""
    url, estate = served
    _, item, resource, _ = _rds_case(served)
    client = _client(url, "cloudwatch", resource.parent_scope_id, resource.region_id)
    from aws_sim import ids

    identifier = ids.resource_id(resource)
    start, end = _window(item, hours=3)
    queries = [
        {"Id": f"{prefix}0", "MetricStat": {"Metric": {"Namespace": "AWS/RDS", "MetricName": name, "Dimensions": [{"Name": "DBInstanceIdentifier", "Value": identifier}]}, "Period": 3600, "Stat": "Average"}}
        for prefix, name in (("a", "DBLoad"), ("r", "DBLoadRelativeToNumVCPUs"))
    ]
    result = {r["Id"]: r for r in client.get_metric_data(MetricDataQueries=queries, StartTime=start, EndTime=end, ScanBy="TimestampAscending")["MetricDataResults"]}
    load = [p.value for p in item.load if start <= p.ts < end]
    assert result["a0"]["Values"] == load
    assert result["r0"]["Values"] == [round(v / item.vcpus, 4) for v in load]
    names = {m["MetricName"] for m in client.list_metrics(Namespace="AWS/RDS")["Metrics"]}
    assert {"DBLoad", "DBLoadCPU", "DBLoadNonCPU", "DBLoadRelativeToNumVCPUs"} <= names
    assert cloudwatch.metrics(estate, namespace="AWS/RDS", metric_name="DBLoad")


def _log_case(served: Any) -> tuple[Any, tel.AwsLogGroupProfile, Any]:
    url, estate = served
    by_uuid = {r.identity.uuid: r for r in estate.resources}
    group = estate.aws_log_groups[0]
    resource = by_uuid[group.resource_uuid]
    return _client(url, "logs", resource.parent_scope_id, resource.region_id), group, resource


def test_describe_log_groups_lists_the_billed_groups_of_the_scope_only(served: Any) -> None:
    client, group, resource = _log_case(served)
    _, estate = served
    pages = list(client.get_paginator("describe_log_groups").paginate(logGroupNamePrefix="/app"))
    names = [g["logGroupName"] for page in pages for g in page["logGroups"]]
    by_uuid = {r.identity.uuid: r for r in estate.resources}
    expected = sorted(
        p.log_group_name for p in estate.aws_log_groups
        if by_uuid[p.resource_uuid].parent_scope_id == resource.parent_scope_id and by_uuid[p.resource_uuid].region_id == resource.region_id
    )
    assert names == expected and group.log_group_name in names
    row = next(g for page in pages for g in page["logGroups"] if g["logGroupName"] == group.log_group_name)
    assert row["arn"] == f"arn:aws:logs:{resource.region_id}:{resource.parent_scope_id}:log-group:{group.log_group_name}:*"
    assert row["logGroupArn"] == row["arn"].removesuffix(":*") and row["logGroupClass"] in DOCUMENTED_LOG_GROUP_CLASSES
    assert client.describe_log_groups(logGroupNamePrefix="/aws/rds/instance/")["logGroups"] == []
    small = client.describe_log_groups(limit=1)
    assert len(small["logGroups"]) == 1 and small["nextToken"]
    pattern = client.describe_log_groups(logGroupNamePattern="cloudwatch_logs-0007")["logGroups"]
    assert pattern and set(pattern[0]) <= {"arn", "creationTime", "logGroupName"}
    with pytest.raises(ClientError) as raised:
        client.describe_log_groups(logGroupNamePrefix="/app", logGroupNamePattern="x")
    assert raised.value.response["Error"]["Code"] == "InvalidParameterException"


def test_filter_log_events_honours_window_limit_streams_and_pages(served: Any) -> None:
    """``logs_filter_events`` (client.py:573): ``limit``, ``interleaved``, ``logStreamNames``, ``nextToken`` until empty."""
    client, group, _ = _log_case(served)
    _, estate = served
    cpu = next(m for m in estate.metrics if m.resource_uuid == group.source_uuid and m.metric_name == "cpu_utilization")
    start = int(cpu.points[48].ts.timestamp() * 1000)
    end = int(cpu.points[48 + 72].ts.timestamp() * 1000)
    base = {"logGroupName": group.log_group_name, "startTime": start, "endTime": end, "interleaved": True}
    full = client.filter_log_events(**base)
    assert full["events"] and all(start <= e["timestamp"] <= end for e in full["events"]) and full["searchedLogStreams"] == []
    assert {"eventId", "ingestionTime", "logStreamName", "message", "timestamp"} == set(full["events"][0])
    walked: list[dict[str, Any]] = []
    token = None
    for _ in range(500):
        response = client.filter_log_events(**base, limit=40, **({"nextToken": token} if token else {}))
        assert len(response["events"]) <= 40
        walked.extend(response["events"])
        token = response.get("nextToken")
        if not token:
            break
    else:
        raise AssertionError("the nextToken loop did not terminate")
    assert walked == full["events"]
    one_stream = client.filter_log_events(**base, logStreamNames=[group.streams[0]])["events"]
    assert one_stream and {e["logStreamName"] for e in one_stream} == {group.streams[0]}
    assert len(one_stream) < len(full["events"])
    newest = client.filter_log_events(**base, startFromHead=False, limit=3)["events"]
    assert newest == list(reversed(full["events"]))[:3]
    errors = client.filter_log_events(**base, filterPattern="ERROR")["events"]
    assert errors and all("ERROR" in e["message"] for e in errors)
    after = int(cpu.points[-1].ts.timestamp() * 1000) + 2 * 3600 * 1000
    assert client.filter_log_events(logGroupName=group.log_group_name, startTime=after, endTime=after + 10**9)["events"] == []


def test_filter_log_events_errors_are_the_documented_ones(served: Any) -> None:
    client, group, _ = _log_case(served)
    with pytest.raises(ClientError) as raised:
        client.filter_log_events(logGroupName="/app/does-not-exist")
    assert raised.value.response["Error"]["Code"] == "ResourceNotFoundException"
    with pytest.raises(ClientError) as raised:
        client.filter_log_events(logGroupName=group.log_group_name, logStreamNames=["a"], logStreamNamePrefix="a")
    assert raised.value.response["Error"]["Code"] == "InvalidParameterException"
    other = _client(served[0], "logs", "000000000000", "us-west-2")
    with pytest.raises(ClientError) as raised:
        other.filter_log_events(logGroupName=group.log_group_name)
    assert raised.value.response["Error"]["Code"] == "ResourceNotFoundException"


def test_describe_db_clusters_is_the_empty_envelope_and_unknown_ids_are_not_found(served: Any) -> None:
    url, _estate = served
    _, _, resource, _ = _rds_case(served)
    client = _client(url, "rds", resource.parent_scope_id, resource.region_id)
    pages = list(client.get_paginator("describe_db_clusters").paginate())
    assert [c for page in pages for c in page["DBClusters"]] == [] and "Marker" not in pages[0]
    with pytest.raises(ClientError) as raised:
        client.describe_db_clusters(DBClusterIdentifier="nope")
    assert raised.value.response["Error"]["Code"] == "DBClusterNotFoundFault"


def test_describe_events_validates_the_documented_enum_and_serves_the_creation_event(served: Any) -> None:
    url, _estate = served
    _, _, resource, _ = _rds_case(served)
    client = _client(url, "rds", resource.parent_scope_id, resource.region_id)
    for source_type in sorted(DOCUMENTED_EVENT_SOURCE_TYPES):
        assert "Events" in client.describe_events(SourceType=source_type, Duration=60)
    with pytest.raises(ClientError):
        client.describe_events(SourceType="db-instances")
    assert rds.EVENT_SOURCE_TYPES == DOCUMENTED_EVENT_SOURCE_TYPES
    # a window short enough for the 14-day retention to hold the creation date: a day-addressable estate
    short = build_estate(seed=123, profile="small", currency="USD", sim_start=datetime(2026, 2, 10, tzinfo=UTC).date(), window_days=5)
    now = datetime.combine(short.sim_now, datetime.min.time(), tzinfo=UTC) + timedelta(hours=12)
    events = rds.events(short, source_type="db-instance", source_identifier=None, start=now - timedelta(days=14), end=now, duration_minutes=None)
    assert events and {e["SourceType"] for e in events} == {"db-instance"} and {e["Message"] for e in events} == {"DB instance created."}
    assert all(e["EventCategories"] == ["creation"] and e["SourceArn"].startswith("arn:aws:rds:") for e in events)
    one = events[0]["SourceIdentifier"]
    assert [e["SourceIdentifier"] for e in rds.events(short, source_type="db-instance", source_identifier=one, start=None, end=now, duration_minutes=14 * 24 * 60)] == [one]
    assert rds.events(short, source_type="db-cluster", source_identifier=None, start=None, end=now, duration_minutes=14 * 24 * 60) == ()
    _ = replace  # keep the import used for estate edits in future cases