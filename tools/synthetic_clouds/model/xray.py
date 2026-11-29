"""Phase 3, Block 5: the X-Ray traces of the estate, a pure function of series the estate already holds.

Nothing here is a new billed resource or a new estate field: the **entry points** are the estate's own EC2
instances, the **downstream service** of a trace is one of the estate's RDS instances in the same account and
region, the **trace count** of an hour follows that hour's CPU point, and the **error / fault / throttle flags**
follow the signals of :mod:`tools.synthetic_clouds.model.signals` (a trace whose hour is covered by a run of
the instance's own series above the threshold may fail; an hour with no run never does). There is no random draw
and no clock: every timestamp is a point of the series plus a deterministic offset inside the hour.

**What is documented and what is synthetic.** Names, shapes and enums come from the official pages (all consulted
2026-11-29):

* ``GetTraceSummaries`` / ``TraceSummary`` / ``BatchGetTraces`` / ``GetServiceGraph`` / ``Service`` / ``ServiceId``:
  https://docs.aws.amazon.com/xray/latest/api/API_GetTraceSummaries.html, ``API_TraceSummary.html``,
  ``API_BatchGetTraces.html``, ``API_GetServiceGraph.html``, ``API_Service.html``, ``API_ServiceId.html``.
* The segment document (field names, ``origin``, ``aws.ec2``, ``http.request/response``, ``error``/``throttle``/
  ``fault`` meaning, subsegment ``namespace``) and the trace id format ``1-<8 hex epoch>-<24 hex>``:
  https://docs.aws.amazon.com/xray/latest/devguide/xray-api-segmentdocuments.html.

The service ``Type`` values used are the ones ``API_Service.html`` lists: an AWS resource type
(``AWS::EC2::Instance``, the documented ``origin`` of an EC2 application), ``client`` (the clients of a root
service) and ``remote`` (a downstream service of indeterminate type, which is how a database reached through a
subsegment is shown). The URL paths, methods and latencies are synthetic catalog values: the pages fix names and
formats, not magnitudes.
"""
from __future__ import annotations

import hashlib
from collections import defaultdict
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from tools.synthetic_clouds.model.estate import CanonicalEstate
from tools.synthetic_clouds.model.metrics import MetricPoint
from tools.synthetic_clouds.model.resource import Resource
from tools.synthetic_clouds.model.signals import observation_instant

EC2_TYPE = "ec2_instance"
RDS_TYPE = "rds_instance"
CPU_METRIC = "cpu_utilization"

#: ``origin`` of a segment from an EC2 application: one of the three values the segment-document page lists.
ORIGIN_EC2 = "AWS::EC2::Instance"
#: ``Service.Type`` values of the page: the client of a root service and a downstream service of indeterminate type.
TYPE_CLIENT = "client"
TYPE_REMOTE = "remote"
#: The ``TimeRangeType`` values of ``GetTraceSummaries``.
TIME_RANGE_TYPES: frozenset[str] = frozenset({"TraceId", "Event", "Service"})

_HOUR = timedelta(hours=1)
#: A segment ``name`` may hold Unicode letters, digits, whitespace and ``_ . : / % & # = + \ - @`` (the page).
_NAME_ALLOWED = frozenset("_.:/%&#=+\\-@ ")

#: ``(method, path template)`` of the requests an entry point serves; ``{n}`` is replaced by a number.
REQUEST_CATALOG: tuple[tuple[str, str], ...] = (
    ("GET", "/health"),
    ("POST", "/orders"),
    ("GET", "/orders/{n}"),
    ("GET", "/catalog"),
)


def _sha(text: str) -> bytes:
    return hashlib.sha256(text.encode("utf-8")).digest()


def _int(label: str, modulo: int) -> int:
    return int.from_bytes(_sha(label)[:8], "big") % modulo


def segment_name(resource_name: str) -> str:
    """The resource name with every character outside the documented ``name`` alphabet replaced by ``-``."""
    return "".join(ch if ch.isalnum() or ch in _NAME_ALLOWED else "-" for ch in resource_name) or "service"


@dataclass(slots=True, frozen=True)
class XrayEntry:
    """An instrumented application: one EC2 instance, and the RDS instance it calls (if its region has one)."""

    resource: Resource  # the ec2_instance
    name: str  # the segment name
    downstream: Resource | None  # an rds_instance of the same account and region
    cpu: tuple[MetricPoint, ...]  # the instance's hourly ``cpu_utilization`` series
    failing_hours: frozenset[datetime]  # series timestamps covered by a signal run of the instance


@dataclass(slots=True, frozen=True)
class XrayTrace:
    """One request served by an entry point, the unit both ``GetTraceSummaries`` and ``BatchGetTraces`` project."""

    trace_id: str  # ``1-<8 hex epoch>-<24 hex>``
    segment_id: str  # 16 hex digits
    downstream_segment_id: str | None
    entry_uuid: str
    start: datetime  # microsecond resolution, UTC
    duration: float  # seconds; the work is synchronous, so it is also the response time
    method: str
    path: str
    status: int  # 200 | 429 | 503
    has_error: bool  # a 4XX response (the segment-document page: ``error``)
    has_fault: bool  # a 5XX response (``fault``)
    has_throttle: bool  # a 429 response (``throttle``)

    @property
    def end(self) -> datetime:
        return self.start + timedelta(seconds=self.duration)


def entries(estate: CanonicalEstate) -> tuple[XrayEntry, ...]:
    """Every EC2 instance of the estate with an hourly CPU series, in resource order."""
    cpu_by_uuid = {
        s.resource_uuid: tuple(sorted(s.points, key=lambda p: p.ts))
        for s in estate.metrics
        if s.metric_name == CPU_METRIC and s.node_id is None
    }
    covered: dict[str, list[tuple[datetime, datetime]]] = defaultdict(list)
    for signal in estate.signals:
        covered[signal.resource_uuid].append((signal.first_crossing, signal.last_crossing))
    databases: dict[tuple[str, str], list[Resource]] = defaultdict(list)
    for resource in estate.resources:
        if resource.identity.provider == "aws" and resource.resource_type == RDS_TYPE:
            databases[(resource.parent_scope_id, resource.region_id)].append(resource)
    found: list[XrayEntry] = []
    for resource in estate.resources:
        if resource.identity.provider != "aws" or resource.resource_type != EC2_TYPE:
            continue
        series = cpu_by_uuid.get(resource.identity.uuid)
        if not series:
            continue
        pool = sorted(databases.get((resource.parent_scope_id, resource.region_id), ()), key=lambda r: r.identity.uuid)
        downstream = pool[_int(f"xray-downstream:{resource.identity.uuid}", len(pool))] if pool else None
        runs = covered.get(resource.identity.uuid, ())
        failing = frozenset(p.ts for p in series if any(lo <= p.ts <= hi for lo, hi in runs))
        found.append(XrayEntry(resource, segment_name(resource.resource_name), downstream, series, failing))
    return tuple(found)


def _trace_count(cpu: float) -> int:
    """Traces an hour holds: one, plus one per started 30 % of CPU (1..4 on the 0..100 scale)."""
    return 1 + max(0, min(3, int(cpu // 30)))


def hour_traces(entry: XrayEntry, point: MetricPoint) -> tuple[XrayTrace, ...]:
    """The traces of the hour that ``point`` stamps, from the point's CPU value and the entry's signals."""
    uuid = entry.resource.identity.uuid
    stamp = int(point.ts.timestamp())
    failing = point.ts in entry.failing_hours
    traces: list[XrayTrace] = []
    for j in range(_trace_count(point.value)):
        key = f"xray:{uuid}:{stamp}:{j}"
        offset_us = _int(f"{key}:offset", 3600 * 1_000_000)
        start = point.ts + timedelta(microseconds=offset_us)
        base = 0.03 + 0.0045 * point.value + _int(f"{key}:jitter", 20_000) / 1_000_000
        method, template = REQUEST_CATALOG[_int(f"{key}:request", len(REQUEST_CATALOG))]
        path = template.replace("{n}", str(1 + _int(f"{key}:n", 9_999)))
        status, duration = 200, base
        if failing and j % 3 == 0:
            status, duration = 503, base * 3.0
        elif failing and j % 3 == 1:
            status, duration = 429, base * 0.5
        digest = _sha(f"{key}:id").hex()
        trace_id = f"1-{int(start.timestamp()):08x}-{digest[:24]}"
        traces.append(
            XrayTrace(
                trace_id=trace_id,
                segment_id=digest[24:40],
                downstream_segment_id=digest[40:56] if entry.downstream is not None else None,
                entry_uuid=uuid,
                start=start,
                duration=round(duration, 6),
                method=method,
                path=path,
                status=status,
                has_error=status == 429,
                has_fault=status == 503,
                has_throttle=status == 429,
            )
        )
    return tuple(traces)


def traces_between(estate: CanonicalEstate, entry_set: tuple[XrayEntry, ...], lo: datetime, hi: datetime) -> Iterator[tuple[XrayEntry, XrayTrace]]:
    """Every trace of ``entry_set`` that started in ``[lo, hi]`` and by the estate's observation instant."""
    horizon = min(hi, observation_instant(estate.sim_now))
    for entry in entry_set:
        for point in entry.cpu:
            if point.ts > horizon or point.ts + _HOUR <= lo:
                continue
            for trace in hour_traces(entry, point):
                if lo <= trace.start <= horizon:
                    yield entry, trace


def epoch_of_trace_id(trace_id: str) -> int | None:
    """The epoch seconds a well-formed trace id carries, else ``None``."""
    parts = trace_id.split("-")
    if len(parts) != 3 or parts[0] != "1" or len(parts[1]) != 8 or len(parts[2]) != 24:
        return None
    try:
        int(parts[2], 16)
        return int(parts[1], 16)
    except ValueError:
        return None


def trace_by_id(entry_set: tuple[XrayEntry, ...], trace_id: str) -> tuple[XrayEntry, XrayTrace] | None:
    """The trace with this id among ``entry_set``, regenerated from the hour its epoch names."""
    epoch = epoch_of_trace_id(trace_id)
    if epoch is None:
        return None
    moment = datetime.fromtimestamp(epoch, tz=UTC)
    for entry in entry_set:
        for point in entry.cpu:
            if point.ts <= moment < point.ts + _HOUR:
                for trace in hour_traces(entry, point):
                    if trace.trace_id == trace_id:
                        return entry, trace
    return None
