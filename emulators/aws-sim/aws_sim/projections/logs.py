"""The CloudWatch Logs projection (Phase 3, Block 4): the log groups the estate bills and their events.

Official pages (consulted 2026-11-29, https://docs.aws.amazon.com/AmazonCloudWatchLogs/latest/APIReference/):
``API_DescribeLogGroups``, ``API_LogGroup``, ``API_FilterLogEvents``, ``API_FilteredLogEvent``, ``API_SearchedLogStream``.

**A log group exists where the estate bills one.** Each ``cloudwatch_logs`` resource (a billed ingestion line) is a log
group named ``/app/<resource name>`` (``model/telemetry.log_group_name``) in the resource's own account and region; the
database log groups of RDS (``/aws/rds/instance/<id>/<type>``) are not served because the estate bills none and its RDS
instances export no log (``EnabledCloudwatchLogsExports`` is absent). Events come from
:func:`tools.synthetic_clouds.model.telemetry.log_events`: a pure function of the shaping EC2 instance's CPU series,
with the error bursts in the hours above the signal threshold.

Members emitted per ``LogGroup``: ``logGroupName``, ``creationTime`` (the resource's earliest billed day, omitted when
never billed), ``metricFilterCount`` (0), ``arn`` (with the trailing ``:*``), ``logGroupArn`` (without it) and
``logGroupClass`` (``STANDARD``). Omitted for lack of a source: ``retentionInDays`` (the group never expires),
``storedBytes``, ``kmsKeyId``, ``dataProtectionStatus``, ``inheritedProperties``.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from tools.synthetic_clouds.model import telemetry as tel
from tools.synthetic_clouds.model.estate import CanonicalEstate
from tools.synthetic_clouds.model.resource import Resource

from aws_sim import arns, paging, scope
from aws_sim.request_scope import RequestScope

#: ``DescribeLogGroups.limit`` is 1..50, default 50.
DESCRIBE_LIMIT_MAX = 50
#: ``FilterLogEvents.limit`` is 1..10000, default 10000.
FILTER_LIMIT_MAX = 10_000
LOG_GROUP_CLASS_STANDARD = "STANDARD"
#: Open end of the time range when ``endTime`` is absent.
NO_END_MS = 2**62
#: Plain whitespace-separated terms: the part of the filter-pattern grammar the estate evaluates.
_PLAIN_PATTERN = re.compile(r"^[A-Za-z0-9_.:/ -]*$")


class InvalidParameter(ValueError):
    """Renders as ``InvalidParameterException`` (HTTP 400)."""


class ResourceNotFound(ValueError):
    """Renders as ``ResourceNotFoundException`` (HTTP 400)."""


@dataclass(slots=True, frozen=True)
class Group:
    resource: Resource
    profile: tel.AwsLogGroupProfile


def groups(estate: CanonicalEstate, request_scope: RequestScope | None) -> list[Group]:
    """The log groups of the request's account and region, ASCII-sorted by name (as the page says)."""
    index = scope.resource_index(estate)
    found = [
        Group(resource, profile)
        for profile in estate.aws_log_groups
        if (resource := index.get(profile.resource_uuid)) is not None
        and (request_scope is None or request_scope.admits(resource))
    ]
    return sorted(found, key=lambda g: g.profile.log_group_name)


def _group_row(group: Group, created_ms: int | None, *, full: bool) -> dict[str, Any]:
    resource, profile = group.resource, group.profile
    arn = arns.arn("logs", resource.region_id, resource.parent_scope_id, f"log-group:{profile.log_group_name}")
    row: dict[str, Any] = {"logGroupName": profile.log_group_name}
    if created_ms is not None:
        row["creationTime"] = created_ms
    row["arn"] = f"{arn}:*"
    if full:
        row["metricFilterCount"] = 0
        row["logGroupArn"] = arn
        row["logGroupClass"] = LOG_GROUP_CLASS_STANDARD
    return row


def describe_log_groups(
    estate: CanonicalEstate, request_scope: RequestScope | None, body: dict[str, Any]
) -> dict[str, Any]:
    """``DescribeLogGroups``: prefix / pattern filters, ``limit`` and ``nextToken`` paging."""
    prefix = body.get("logGroupNamePrefix")
    pattern = body.get("logGroupNamePattern")
    if prefix and pattern is not None:
        raise InvalidParameter("logGroupNamePrefix and logGroupNamePattern are mutually exclusive.")
    if body.get("includeLinkedAccounts") or body.get("accountIdentifiers") or body.get("logGroupIdentifiers"):
        raise InvalidParameter("Cross-account observability is not served by this simulator.")
    limit = body.get("limit", DESCRIBE_LIMIT_MAX)
    if not isinstance(limit, int) or not 1 <= limit <= DESCRIBE_LIMIT_MAX:
        raise InvalidParameter(f"limit must be between 1 and {DESCRIBE_LIMIT_MAX}.")
    wanted_class = body.get("logGroupClass")
    first = scope.first_charge(estate)
    rows: list[dict[str, Any]] = []
    for group in groups(estate, request_scope):
        name = group.profile.log_group_name
        if prefix and not name.startswith(str(prefix)):
            continue
        if pattern and str(pattern) not in name:
            continue
        if wanted_class and wanted_class != LOG_GROUP_CLASS_STANDARD:
            continue
        created = first.get(group.profile.resource_uuid)
        rows.append(_group_row(group, int(created.timestamp() * 1000) if created else None, full=not pattern))
    try:
        chunk, token = paging.page(rows, limit, body.get("nextToken") or None)
    except paging.InvalidToken as exc:
        raise InvalidParameter("nextToken is not valid.") from exc
    result: dict[str, Any] = {"logGroups": chunk}
    if token is not None:
        result["nextToken"] = token
    return result


def _matches(message: str, pattern: str) -> bool:
    """Every plain term of the pattern occurs in the message (case-sensitive), the documented default for terms."""
    return all(term in message for term in pattern.split())


def filter_log_events(
    estate: CanonicalEstate, request_scope: RequestScope | None, body: dict[str, Any]
) -> dict[str, Any]:
    """``FilterLogEvents``: group, time range, stream names, plain-term filter pattern, ``limit`` and ``nextToken``.

    ``startTime`` is inclusive and ``endTime`` inclusive ("events with a timestamp later than this time are not
    returned"). ``interleaved`` is ignored (the page: the value is assumed to be true), ``searchedLogStreams`` is the
    empty list the page says is returned since 2020-05-15. Events come back ascending unless ``startFromHead`` is false.
    """
    name = body.get("logGroupName")
    identifier = body.get("logGroupIdentifier")
    if bool(name) == bool(identifier):
        raise InvalidParameter("Specify exactly one of logGroupName and logGroupIdentifier.")
    if body.get("logStreamNames") and body.get("logStreamNamePrefix"):
        raise InvalidParameter("logStreamNames and logStreamNamePrefix are mutually exclusive.")
    pattern = str(body.get("filterPattern") or "")
    if not _PLAIN_PATTERN.match(pattern):
        raise InvalidParameter("Only plain-term filter patterns are served by this simulator.")
    limit = body.get("limit", FILTER_LIMIT_MAX)
    if not isinstance(limit, int) or not 1 <= limit <= FILTER_LIMIT_MAX:
        raise InvalidParameter(f"limit must be between 1 and {FILTER_LIMIT_MAX}.")
    wanted = str(name or str(identifier).rpartition("log-group:")[2].removesuffix(":*"))
    group = next((g for g in groups(estate, request_scope) if g.profile.log_group_name == wanted), None)
    if group is None:
        raise ResourceNotFound("The specified log group does not exist.")
    start_ms = int(body.get("startTime", 0))
    end_ms = int(body.get("endTime", NO_END_MS))
    if start_ms < 0 or end_ms < 0:
        raise InvalidParameter("startTime and endTime must not be negative.")
    source = [p for s in estate.metrics if s.resource_uuid == group.profile.source_uuid and s.metric_name == tel.CPU_METRIC for p in s.points]
    events = tel.log_events(group.profile, source, start_ms, end_ms)
    names = body.get("logStreamNames")
    stream_prefix = body.get("logStreamNamePrefix")
    if names:
        events = [e for e in events if e.log_stream_name in names]
    if stream_prefix:
        events = [e for e in events if e.log_stream_name.startswith(str(stream_prefix))]
    if pattern:
        events = [e for e in events if _matches(e.message, pattern)]
    if body.get("startFromHead") is False:
        events = list(reversed(events))
    try:
        chunk, token = paging.page(events, limit, body.get("nextToken") or None)
    except paging.InvalidToken as exc:
        raise InvalidParameter("nextToken is not valid.") from exc
    result: dict[str, Any] = {
        "events": [
            {
                "eventId": e.event_id,
                "ingestionTime": e.ingestion_time_ms,
                "logStreamName": e.log_stream_name,
                "message": e.message,
                "timestamp": e.timestamp_ms,
            }
            for e in chunk
        ],
        "searchedLogStreams": [],
    }
    if token is not None:
        result["nextToken"] = token
    return result
