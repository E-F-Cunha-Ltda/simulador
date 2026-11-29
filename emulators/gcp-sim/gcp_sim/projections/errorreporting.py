"""Cloud Error Reporting ``projects.groupStats.list`` (Phase 3, Block 4).

Pages consulted 2026-11-29 (https://docs.cloud.google.com/error-reporting/reference/rest/v1beta1/): ``projects.groupStats/list``
(query parameters and path), ``ListGroupStatsResponse`` (``errorGroupStats``, ``nextPageToken``, ``timeRangeBegin``,
``ErrorGroupStats``, ``TimedCount``), ``QueryTimeRange`` (``Period`` enum), ``ErrorGroupOrder``, ``TimedCountAlignment``,
``ServiceContextFilter``, ``ServiceContext``, ``ErrorEvent``, ``projects.groups`` (``ErrorGroup``).

One group per ``compute_instance`` / ``cloud_sql`` resource of the project (``model/telemetry.GcpErrorGroupProfile``); its
hourly counts come from the resource's CPU series, bursting in the hours above the signal threshold. Queries are read as of the
estate's observation instant (``sim_now`` 12:00 UTC), the instant "now" every query time range ends at.

Members emitted per ``ErrorGroupStats``: ``group`` (``name``, ``groupId``, ``resolutionStatus`` ``OPEN``), ``count`` and
``affectedUsersCount`` (int64 strings), ``timedCounts`` (only with ``timedCountDuration``), ``firstSeenTime``, ``lastSeenTime``,
``affectedServices``, ``numAffectedServices`` and ``representative`` (``eventTime``, ``serviceContext``, ``message``).
**Not emitted:** ``ErrorEvent.context`` and ``ErrorGroup.trackingIssues`` (no source). **Unverified:** the default time range
when ``timeRange.period`` is absent ("a default time range is used", not named; ``PERIOD_1_HOUR`` is served), and the
maximum ``pageSize``. CloudPilot reads ``representativeError`` and a top-level ``groupId`` (``gcp_collector.py:630-647``);
neither member exists in the schema, so they are not emitted (a blocking limitation recorded in the registry).
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from tools.synthetic_clouds.model import telemetry as tel
from tools.synthetic_clouds.model.estate import CanonicalEstate
from tools.synthetic_clouds.model.resource import Resource
from tools.synthetic_clouds.model.signals import observation_instant

from gcp_sim import scope

#: ``QueryTimeRange.Period`` values and the span each one covers.
PERIODS: dict[str, timedelta] = {
    "PERIOD_1_HOUR": timedelta(hours=1),
    "PERIOD_6_HOURS": timedelta(hours=6),
    "PERIOD_1_DAY": timedelta(days=1),
    "PERIOD_1_WEEK": timedelta(weeks=1),
    "PERIOD_30_DAYS": timedelta(days=30),
}
PERIOD_DEFAULT = "PERIOD_1_HOUR"
#: ``ErrorGroupOrder`` values (``GROUP_ORDER_UNSPECIFIED`` is "no order specified": the default applies).
ORDERS: frozenset[str] = frozenset({"COUNT_DESC", "LAST_SEEN_DESC", "CREATED_DESC", "AFFECTED_USERS_DESC"})
ORDER_UNSPECIFIED = "GROUP_ORDER_UNSPECIFIED"
ORDER_DEFAULT = "COUNT_DESC"
#: ``TimedCountAlignment`` values.
ALIGNMENTS: frozenset[str] = frozenset({"ERROR_COUNT_ALIGNMENT_UNSPECIFIED", "ALIGNMENT_EQUAL_ROUNDED", "ALIGNMENT_EQUAL_AT_END"})
ALIGN_ROUNDED = "ALIGNMENT_EQUAL_ROUNDED"
PAGE_SIZE_DEFAULT = 20
HOUR = timedelta(hours=1)
_DURATION = re.compile(r"^(\d+)(?:\.0+)?s$")


class BadRequest(ValueError):
    """Renders as an ``INVALID_ARGUMENT`` (HTTP 400)."""


def rfc3339(value: datetime) -> str:
    return value.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


@dataclass(slots=True, frozen=True)
class Query:
    period: str = PERIOD_DEFAULT
    order: str = ORDER_DEFAULT
    group_ids: tuple[str, ...] = ()
    service: str | None = None
    version: str | None = None
    resource_type: str | None = None
    timed_count_seconds: int | None = None
    alignment: str = "ALIGNMENT_EQUAL_AT_END"
    alignment_time: datetime | None = None


def parse(
    *,
    period: str | None,
    order: str | None,
    group_ids: list[str] | None,
    service: str | None,
    version: str | None,
    resource_type: str | None,
    timed_count_duration: str | None,
    alignment: str | None,
    alignment_time: str | None,
) -> Query:
    """Validate the query parameters against the documented enums and formats."""
    if period is not None and period not in PERIODS:
        raise BadRequest(f"timeRange.period must be one of {', '.join(PERIODS)}.")
    if order is not None and order not in ORDERS | {ORDER_UNSPECIFIED}:
        raise BadRequest(f"order must be one of {', '.join(sorted(ORDERS))}.")
    if alignment is not None and alignment not in ALIGNMENTS:
        raise BadRequest(f"alignment must be one of {', '.join(sorted(ALIGNMENTS))}.")
    seconds: int | None = None
    if timed_count_duration:
        match = _DURATION.match(timed_count_duration)
        if match is None or int(match.group(1)) % 3600 != 0 or int(match.group(1)) == 0:
            raise BadRequest("timedCountDuration must be a whole number of hours in seconds, e.g. 3600s (the estate's grain).")
        seconds = int(match.group(1))
    anchored: datetime | None = None
    if alignment_time:
        try:
            anchored = datetime.fromisoformat(alignment_time.replace("Z", "+00:00"))
        except ValueError as exc:
            raise BadRequest("alignmentTime must be an RFC 3339 timestamp.") from exc
        anchored = anchored if anchored.tzinfo else anchored.replace(tzinfo=UTC)
    return Query(
        period=period or PERIOD_DEFAULT,
        order=order if order in ORDERS else ORDER_DEFAULT,
        group_ids=tuple(group_ids or ()),
        service=service or None,
        version=version or None,
        resource_type=resource_type or None,
        timed_count_seconds=seconds,
        alignment=alignment or "ALIGNMENT_EQUAL_AT_END",
        alignment_time=anchored,
    )


def _timed_counts(hours: list[tuple[datetime, int]], begin: datetime, now: datetime, query: Query) -> list[dict[str, str]]:
    """``TimedCount`` list: consecutive, non-overlapping, ascending periods inside ``[begin, now]``."""
    width = timedelta(seconds=query.timed_count_seconds or 3600)
    edges: list[datetime] = []
    if query.alignment == ALIGN_ROUNDED:
        anchor = query.alignment_time or datetime.combine(now.date(), datetime.min.time(), tzinfo=UTC)
        k = (begin - anchor) // width
        edge = anchor + k * width
        while edge < now:
            edges.append(edge)
            edge += width
        edges.append(edge)
    else:
        edge = now
        while edge > begin:
            edges.append(edge)
            edge -= width
        edges.append(edge)
        edges.reverse()
    out: list[dict[str, str]] = []
    for low, high in zip(edges, edges[1:], strict=False):
        start, end = max(low, begin), min(high, now)
        if start >= end:
            continue
        total = sum(c for ts, c in hours if start <= ts < end)
        out.append({"count": str(total), "startTime": rfc3339(start), "endTime": rfc3339(end)})
    return out


def _stats(
    estate: CanonicalEstate, resource: Resource, profile: tel.GcpErrorGroupProfile, query: Query, now: datetime, begin: datetime
) -> tuple[dict[str, Any], datetime | None, datetime | None] | None:
    cpu = [p for s in estate.metrics if s.resource_uuid == profile.resource_uuid and s.metric_name == tel.CPU_METRIC for p in s.points]
    rows = [r for r in tel.hourly_error_counts(profile, cpu) if r[0] < now]
    inside = [r for r in rows if begin <= r[0] < now]
    count = sum(c for _, c, _ in inside)
    users = min(count, max((u for _, _, u in inside), default=0) + sum(u for _, _, u in inside) // 8)
    seen = [ts for ts, c, _ in rows if c > 0]
    if (count == 0 and profile.group_id not in query.group_ids) or not seen:
        return None
    first, last = seen[0], seen[-1]
    context = {"service": profile.service, "version": profile.version, "resourceType": profile.resource_type}
    stats: dict[str, Any] = {
        "group": {
            "name": f"projects/{resource.parent_scope_id}/groups/{profile.group_id}",
            "groupId": profile.group_id,
            "resolutionStatus": "OPEN",
        },
        "count": str(count),
        "affectedUsersCount": str(users),
        "firstSeenTime": rfc3339(first),
        "lastSeenTime": rfc3339(last),
        "affectedServices": [context],
        "numAffectedServices": 1,
        "representative": {"eventTime": rfc3339(last), "serviceContext": context, "message": profile.message},
    }
    if query.timed_count_seconds is not None:
        stats["timedCounts"] = _timed_counts([(ts, c) for ts, c, _ in rows], begin, now, query)
    return stats, first, last


def group_stats(estate: CanonicalEstate, project_id: str, query: Query) -> tuple[list[dict[str, Any]], str]:
    """``(ordered ErrorGroupStats of the project, timeRangeBegin)``."""
    now = observation_instant(estate.sim_now)
    begin = now - PERIODS[query.period]
    index = {r.identity.uuid: r for r in scope.resources(estate) if r.parent_scope_id == project_id}
    found: list[tuple[dict[str, Any], datetime, datetime]] = []
    for profile in estate.gcp_error_groups:
        resource = index.get(profile.resource_uuid)
        if resource is None:
            continue
        if query.service is not None and profile.service != query.service:
            continue
        if query.version is not None and profile.version != query.version:
            continue
        if query.resource_type is not None and profile.resource_type != query.resource_type:
            continue
        if query.group_ids and profile.group_id not in query.group_ids:
            continue
        built = _stats(estate, resource, profile, query, now, begin)
        if built is not None:
            found.append((built[0], built[1], built[2]))  # type: ignore[arg-type]
    keys = {
        "COUNT_DESC": lambda item: int(item[0]["count"]),
        "AFFECTED_USERS_DESC": lambda item: int(item[0]["affectedUsersCount"]),
        "LAST_SEEN_DESC": lambda item: item[2],
        "CREATED_DESC": lambda item: item[1],
    }
    found.sort(key=lambda item: item[0]["group"]["groupId"])
    found.sort(key=keys[query.order], reverse=True)
    return [item[0] for item in found], rfc3339(begin)
