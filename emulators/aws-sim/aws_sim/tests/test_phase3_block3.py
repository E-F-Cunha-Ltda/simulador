"""Phase 3, Block 3: CloudWatch alarms derived from the estate's threshold crossings.

A REAL boto3 client drives the app on a real socket, signing with the access key of an estate account in the
region it names (``aws_sim.request_scope``), and replays CloudPilot's two ``describe_alarms`` calls:

* ``cloud_health/aws_collector.py:48`` -- ``get_paginator("describe_alarms").paginate(StateValue="ALARM", MaxRecords=100)``;
* ``database_insights/client.py:250`` -- ``_paginate(cloudwatch, "describe_alarms", StateValue="ALARM")``.

Documented shapes: https://docs.aws.amazon.com/AmazonCloudWatch/latest/APIReference/API_DescribeAlarms.html and
https://docs.aws.amazon.com/AmazonCloudWatch/latest/APIReference/API_MetricAlarm.html (2026-11-29).
"""

from __future__ import annotations

import socket
import threading
import time
from typing import Any

import boto3
import pytest
import uvicorn
from botocore.exceptions import ClientError

from aws_sim.projections import cloudwatch, sts
from tools.synthetic_clouds.model.estate import CanonicalEstate
from tools.synthetic_clouds.model.signals import is_open_at, observation_instant, started_by

DOCUMENTED_STATE_VALUES = {"OK", "ALARM", "INSUFFICIENT_DATA"}
DOCUMENTED_COMPARISON_OPERATORS = {
    "GreaterThanOrEqualToThreshold",
    "GreaterThanThreshold",
    "LessThanThreshold",
    "LessThanOrEqualToThreshold",
    "LessThanLowerOrGreaterThanUpperThreshold",
    "LessThanLowerThreshold",
    "GreaterThanUpperThreshold",
}
DOCUMENTED_STATISTICS = {"SampleCount", "Average", "Sum", "Minimum", "Maximum"}
DOCUMENTED_UNITS = {"Percent"}  # the subset of the documented Unit values this projection emits
DOCUMENTED_METRIC_ALARM_MEMBERS = {
    "ActionConfiguration", "ActionsEnabled", "AlarmActions", "AlarmArn", "AlarmConfigurationUpdatedTimestamp",
    "AlarmDescription", "AlarmName", "ComparisonOperator", "DatapointsToAlarm", "Dimensions",
    "EvaluateLowSampleCountPercentile", "EvaluationCriteria", "EvaluationInterval", "EvaluationPeriods",
    "EvaluationState", "EvaluationWindow", "ExtendedStatistic", "InsufficientDataActions", "MetricName", "Metrics",
    "Namespace", "OKActions", "Period", "StateReason", "StateReasonData", "StateTransitionedTimestamp",
    "StateUpdatedTimestamp", "StateValue", "Statistic", "Threshold", "ThresholdMetricId", "TreatMissingData",
    "Unit", "WarmUpConfiguration",
}  # fmt: skip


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


def _cloudwatch(url: str, account: str, region: str) -> Any:
    return boto3.client(
        "cloudwatch",
        endpoint_url=url,
        region_name=region,
        aws_access_key_id=sts.access_key_for_account(account),
        aws_secret_access_key="y",
    )


def _alarm_scopes(estate: CanonicalEstate) -> list[tuple[str, str]]:
    """The ``(account, region)`` pairs that own an alarm-bearing AWS series, from the signals."""
    by_uuid = {r.identity.uuid: r for r in estate.resources}
    pairs = {
        (by_uuid[s.resource_uuid].parent_scope_id, by_uuid[s.resource_uuid].region_id)
        for s in estate.signals
        if by_uuid[s.resource_uuid].identity.provider == "aws"
    }
    return sorted(pairs)


def _all_alarms(client: Any, **kwargs: Any) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for page in client.get_paginator("describe_alarms").paginate(**kwargs):
        out.extend(page["MetricAlarms"])
    return out


def test_estate_has_aws_signals_and_an_open_one(served: Any) -> None:
    _, estate = served
    now = observation_instant(estate.sim_now)
    by_uuid = {r.identity.uuid: r for r in estate.resources}
    aws_open = [s for s in estate.signals if is_open_at(s, now) and by_uuid[s.resource_uuid].identity.provider == "aws"]
    assert aws_open, "the estate must hold at least one AWS run open at the observation instant"


def test_describe_alarms_alarm_state_as_cloudpilot_calls_it(served: Any) -> None:
    """``aws_collector.py:48``: StateValue=ALARM, MaxRecords=100, paginated; reads the members the collector uses."""
    url, estate = served
    now = observation_instant(estate.sim_now)
    by_uuid = {r.identity.uuid: r for r in estate.resources}
    expected: dict[tuple[str, str], int] = {}
    for s in estate.signals:
        r = by_uuid[s.resource_uuid]
        if r.identity.provider == "aws" and is_open_at(s, now):
            expected[(r.parent_scope_id, r.region_id)] = expected.get((r.parent_scope_id, r.region_id), 0) + 1
    assert expected
    for (account, region), count in expected.items():
        alarms = _all_alarms(_cloudwatch(url, account, region), StateValue="ALARM", MaxRecords=100)
        assert len(alarms) >= 1
        assert len(alarms) <= count  # one alarm per series, a series has at most one latest open run
        for alarm in alarms:
            assert alarm["StateValue"] == "ALARM"
            for member in ("AlarmName", "StateReason", "StateTransitionedTimestamp", "MetricName", "Namespace", "Threshold",
                           "ComparisonOperator", "EvaluationPeriods"):  # fmt: skip
                assert alarm.get(member) not in (None, ""), member
            assert float(alarm["Threshold"]) == 80.0


def test_alarm_dimensions_match_list_metrics(served: Any) -> None:
    """Acceptance: Namespace/MetricName/Dimensions are rows ``ListMetrics`` reports for the same series."""
    url, estate = served
    for account, region in _alarm_scopes(estate):
        client = _cloudwatch(url, account, region)
        alarms = _all_alarms(client)
        assert alarms
        for alarm in alarms:
            listed = client.list_metrics(
                Namespace=alarm["Namespace"], MetricName=alarm["MetricName"], Dimensions=alarm["Dimensions"]
            )["Metrics"]
            assert any(m["Dimensions"] == alarm["Dimensions"] for m in listed), alarm["AlarmName"]


def test_every_alarm_is_a_series_that_really_crossed(served: Any) -> None:
    """The alarm count equals the number of series with a run that started by the observation instant."""
    url, estate = served
    now = observation_instant(estate.sim_now)
    by_uuid = {r.identity.uuid: r for r in estate.resources}
    series_with_runs: dict[tuple[str, str], set[tuple[str, str | None]]] = {}
    for s in estate.signals:
        r = by_uuid[s.resource_uuid]
        if r.identity.provider == "aws" and started_by(s, now):
            series_with_runs.setdefault((r.parent_scope_id, r.region_id), set()).add((s.resource_uuid + s.metric_name, s.node_id))
    total = 0
    for (account, region), keys in series_with_runs.items():
        got = _all_alarms(_cloudwatch(url, account, region))
        # EC2/RDS rows are served only where a metric row exists (every AWS series with a crossing has one)
        assert len(got) == len(keys)
        total += len(got)
    assert total > 0


def test_documented_members_and_enums_only(served: Any) -> None:
    url, estate = served
    for account, region in _alarm_scopes(estate):
        for alarm in _all_alarms(_cloudwatch(url, account, region)):
            assert set(alarm) <= DOCUMENTED_METRIC_ALARM_MEMBERS
            assert alarm["StateValue"] in DOCUMENTED_STATE_VALUES
            assert alarm["StateValue"] in cloudwatch.ALARM_STATE_VALUES
            assert alarm["ComparisonOperator"] in DOCUMENTED_COMPARISON_OPERATORS
            assert alarm["Statistic"] in DOCUMENTED_STATISTICS
            assert alarm["Unit"] in DOCUMENTED_UNITS
            assert alarm["TreatMissingData"] in {"breaching", "notBreaching", "ignore", "missing"}
            assert alarm["AlarmArn"].startswith(f"arn:aws:cloudwatch:{region}:{account}:alarm:")
            assert 1 <= alarm["DatapointsToAlarm"] <= alarm["EvaluationPeriods"]


def test_state_value_name_and_prefix_filters(served: Any) -> None:
    url, estate = served
    account, region = _alarm_scopes(estate)[0]
    client = _cloudwatch(url, account, region)
    everything = _all_alarms(client)
    names = [a["AlarmName"] for a in everything]
    assert names == sorted(names)
    assert {a["AlarmName"] for a in _all_alarms(client, AlarmNames=names[:1])} == set(names[:1])
    assert all(a["AlarmName"].startswith("high-") for a in _all_alarms(client, AlarmNamePrefix="high-"))
    assert _all_alarms(client, AlarmNamePrefix="no-such-prefix") == []
    ok = _all_alarms(client, StateValue="OK")
    firing = _all_alarms(client, StateValue="ALARM")
    assert len(ok) + len(firing) == len(everything)
    assert _all_alarms(client, StateValue="INSUFFICIENT_DATA") == []


def test_composite_alarms_stay_empty_and_log_alarm_types_select_nothing(served: Any) -> None:
    url, estate = served
    account, region = _alarm_scopes(estate)[0]
    client = _cloudwatch(url, account, region)
    assert client.describe_alarms()["CompositeAlarms"] == []
    assert client.describe_alarms(AlarmTypes=["CompositeAlarm"])["MetricAlarms"] == []


def test_paging_with_max_records_walks_every_alarm_once(served: Any) -> None:
    url, estate = served
    account, region = max(_alarm_scopes(estate), key=lambda p: len(_all_alarms(_cloudwatch(url, *p))))
    client = _cloudwatch(url, account, region)
    full = [a["AlarmName"] for a in _all_alarms(client)]
    assert len(full) >= 2
    paged: list[str] = []
    token: str | None = None
    pages = 0
    while True:
        kwargs: dict[str, Any] = {"MaxRecords": 1}
        if token:
            kwargs["NextToken"] = token
        page = client.describe_alarms(**kwargs)
        paged.extend(a["AlarmName"] for a in page["MetricAlarms"])
        pages += 1
        token = page.get("NextToken")
        if not token:
            break
    assert paged == full and pages == len(full)


def test_invalid_inputs_are_refused_with_documented_errors(served: Any) -> None:
    url, estate = served
    account, region = _alarm_scopes(estate)[0]
    client = _cloudwatch(url, account, region)
    with pytest.raises(ClientError) as bad_token:
        client.describe_alarms(NextToken="not-a-token")
    assert bad_token.value.response["Error"]["Code"] == "InvalidNextToken"
    with pytest.raises(ClientError):
        client.describe_alarms(StateValue="BROKEN")


def test_a_scope_without_signals_gets_the_documented_empty_page(served: Any) -> None:
    """A scope no alarm belongs to answers ``MetricAlarms: []`` (never a missing key, never a token)."""
    url, estate = served
    account, _ = _alarm_scopes(estate)[0]
    page = _cloudwatch(url, account, "xx-nowhere-1").describe_alarms(StateValue="ALARM")
    assert page["MetricAlarms"] == [] and "NextToken" not in page