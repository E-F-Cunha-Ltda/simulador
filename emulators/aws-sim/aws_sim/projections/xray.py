"""The AWS X-Ray projection (Phase 3, Block 5): ``GetTraceSummaries``, ``BatchGetTraces`` and ``GetServiceGraph``.

Official pages (consulted 2026-11-29, https://docs.aws.amazon.com/xray/latest/api/): ``API_GetTraceSummaries``,
``API_TraceSummary``, ``API_BatchGetTraces``, ``API_Segment``, ``API_GetServiceGraph``, ``API_Service``, ``API_ServiceId``,
``API_ServiceStatistics``, ``API_ErrorStatistics``, ``API_FaultStatistics``, and the segment-document page of the developer
guide (https://docs.aws.amazon.com/xray/latest/devguide/xray-api-segmentdocuments.html).

**What is served.** The traces of :mod:`tools.synthetic_clouds.model.xray`, scoped to the account and region of the SigV4
credential (X-Ray is regional and per-account): a region with no EC2 instance of the estate answers the documented empty
envelope. Reads are *as of* the estate's observation instant (``sim_now`` 12:00 UTC): no trace starts after it.

``TraceSummary`` members emitted: ``Id``, ``StartTime``, ``Duration``, ``ResponseTime``, ``HasError``, ``HasFault``,
``HasThrottle``, ``IsPartial`` (false), ``Http`` (``HttpURL``, ``HttpStatus``, ``HttpMethod``), ``EntryPoint``,
``ServiceIds``, ``InstanceIds``, ``ResourceARNs`` and ``AvailabilityZones``. Omitted for lack of a source: ``Annotations``,
``Users``, ``Revision``, ``MatchedEventTime``, the three ``*RootCauses`` (the estate holds no exception data), ``Http.UserAgent``
and ``Http.ClientIp``.

**Not served, refused with the documented ``InvalidRequestException``:** ``FilterExpression`` (the grammar is a separate
guide page), ``Sampling`` true and ``SamplingStrategy``, ``GroupARN`` / ``GroupName`` (no group exists).

**Unverified:** the page size of ``GetTraceSummaries`` (the page does not state one: 100 is served), the meaning of
``TimeRangeType`` ``Event`` and ``Service`` beyond the one-line description (both use the instant the last segment
completed), ``Service.State`` and ``Edge.EdgeType`` (free strings with no published values: not emitted), the inferred
segment of a downstream service in ``BatchGetTraces`` (not emitted), the histograms of ``GetServiceGraph``.
"""
from __future__ import annotations

import base64
import json
from datetime import UTC, datetime, timedelta
from typing import Any

from tools.synthetic_clouds.model import xray as model
from tools.synthetic_clouds.model.estate import CanonicalEstate

from aws_sim import arns, ids
from aws_sim.projections import ec2
from aws_sim.request_scope import RequestScope

#: Summaries per page (unpublished; see the module docstring).
PAGE_SIZE = 100
#: ``BatchGetTraces.TraceIds``: 1..5 items of 1..35 characters.
MAX_TRACE_IDS = 5
MAX_TRACE_ID_LENGTH = 35
#: A trace lasts at most ~1.5 s in the model; the look-behind lets ``Event``/``Service`` windows catch a trace that started just before.
_LOOK_BEHIND = timedelta(seconds=5)


class InvalidRequest(ValueError):
    """Renders as ``InvalidRequestException`` (HTTP 400)."""


def _entries(estate: CanonicalEstate, request_scope: RequestScope | None) -> tuple[model.XrayEntry, ...]:
    found = model.entries(estate)
    if request_scope is None:
        return found
    return tuple(e for e in found if request_scope.admits(e.resource))


def _epoch(body: dict[str, Any], member: str) -> datetime:
    value = body.get(member)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise InvalidRequest(f"{member} is required and must be a Unix time in seconds.")
    try:
        return datetime.fromtimestamp(float(value), tz=UTC)
    except (OverflowError, OSError, ValueError) as exc:
        raise InvalidRequest(f"{member} is out of range.") from exc


def _window(body: dict[str, Any]) -> tuple[datetime, datetime]:
    start, end = _epoch(body, "StartTime"), _epoch(body, "EndTime")
    if start > end:
        raise InvalidRequest("StartTime must not be after EndTime.")
    return start, end


def _service_id(entry: model.XrayEntry) -> dict[str, Any]:
    return {
        "AccountId": entry.resource.parent_scope_id,
        "Name": entry.name,
        "Names": [entry.name],
        "Type": model.ORIGIN_EC2,
    }


def _downstream_id(entry: model.XrayEntry) -> dict[str, Any] | None:
    if entry.downstream is None:
        return None
    name = ids.resource_id(entry.downstream)
    return {"AccountId": entry.downstream.parent_scope_id, "Name": name, "Names": [name], "Type": model.TYPE_REMOTE}


def _http_url(entry: model.XrayEntry, trace: model.XrayTrace) -> str:
    return f"https://{entry.name}{trace.path}"


def _summary(entry: model.XrayEntry, trace: model.XrayTrace) -> dict[str, Any]:
    service_ids = [_service_id(entry)]
    downstream = _downstream_id(entry)
    if downstream is not None:
        service_ids.append(downstream)
    row: dict[str, Any] = {
        "Id": trace.trace_id,
        "StartTime": trace.start.timestamp(),
        "Duration": trace.duration,
        "ResponseTime": trace.duration,
        "HasError": trace.has_error,
        "HasFault": trace.has_fault,
        "HasThrottle": trace.has_throttle,
        "IsPartial": False,
        "Http": {"HttpURL": _http_url(entry, trace), "HttpStatus": trace.status, "HttpMethod": trace.method},
        "EntryPoint": _service_id(entry),
        "ServiceIds": service_ids,
        "InstanceIds": [{"Id": ids.resource_id(entry.resource)}],
        "AvailabilityZones": [{"Name": ec2._availability_zone(entry.resource)}],
    }
    arn = arns.resource_arn(entry.resource)
    if arn is not None:
        row["ResourceARNs"] = [{"ARN": arn}]
    return row


def _key(trace: model.XrayTrace, time_range_type: str) -> datetime:
    """The instant a window applies to: the start for ``TraceId``, the last completion for ``Event`` and ``Service``."""
    return trace.start if time_range_type == "TraceId" else trace.end


def _micros(moment: datetime) -> int:
    return int(moment.timestamp() * 1_000_000)


def _encode_token(key_us: int, trace_id: str) -> str:
    return base64.urlsafe_b64encode(f"xray:{key_us}:{trace_id}".encode()).decode().rstrip("=")


def _decode_token(token: str) -> tuple[int, str]:
    try:
        raw = base64.urlsafe_b64decode(token + "=" * (-len(token) % 4)).decode()
        prefix, key, trace_id = raw.split(":", 2)
        if prefix != "xray":
            raise ValueError(raw)
        return int(key), trace_id
    except (ValueError, UnicodeDecodeError) as exc:
        raise InvalidRequest("NextToken is not valid.") from exc


def trace_summaries(estate: CanonicalEstate, request_scope: RequestScope | None, body: dict[str, Any]) -> dict[str, Any]:
    """``GetTraceSummaries``: newest first, ``NextToken`` paging, the documented request members validated."""
    start, end = _window(body)
    time_range_type = body.get("TimeRangeType", "TraceId")
    if time_range_type not in model.TIME_RANGE_TYPES:
        raise InvalidRequest("TimeRangeType must be TraceId, Event or Service.")
    if body.get("FilterExpression"):
        raise InvalidRequest("FilterExpression is not served by this simulator.")
    if body.get("Sampling") or body.get("SamplingStrategy"):
        raise InvalidRequest("Sampling is not served by this simulator.")
    token = body.get("NextToken") or None
    after = _decode_token(token) if token else None
    scoped = _entries(estate, request_scope)
    matched = [
        (_micros(_key(trace, time_range_type)), trace.trace_id, entry, trace)
        for entry, trace in model.traces_between(estate, scoped, start - _LOOK_BEHIND, end)
        if start <= _key(trace, time_range_type) <= end
    ]
    matched.sort(key=lambda item: (item[0], item[1]), reverse=True)
    if after is not None:
        matched = [item for item in matched if (item[0], item[1]) < after]
    page = matched[:PAGE_SIZE]
    result: dict[str, Any] = {
        "TraceSummaries": [_summary(entry, trace) for _, _, entry, trace in page],
        "TracesProcessedCount": len(page),
    }
    if page:
        result["ApproximateTime"] = page[-1][0] / 1_000_000
    if len(matched) > PAGE_SIZE:
        result["NextToken"] = _encode_token(page[-1][0], page[-1][1])
    return result


def _document(entry: model.XrayEntry, trace: model.XrayTrace) -> str:
    """The root segment document of a trace (the segment-document page's field names), as the JSON string ``Segment.Document`` is."""
    doc: dict[str, Any] = {
        "id": trace.segment_id,
        "name": entry.name,
        "start_time": trace.start.timestamp(),
        "end_time": trace.end.timestamp(),
        "trace_id": trace.trace_id,
        "origin": model.ORIGIN_EC2,
        "aws": {
            "ec2": {
                "instance_id": ids.resource_id(entry.resource),
                "instance_size": ec2.INSTANCE_TYPES_BY_SKU[entry.resource.sku_id],
                "availability_zone": ec2._availability_zone(entry.resource),
            }
        },
        "http": {
            "request": {"url": _http_url(entry, trace), "method": trace.method},
            "response": {"status": trace.status},
        },
    }
    if trace.has_error:
        doc["error"] = True
    if trace.has_throttle:
        doc["throttle"] = True
    if trace.has_fault:
        doc["fault"] = True
    if entry.downstream is not None and trace.downstream_segment_id is not None:
        call = trace.duration * 0.4
        doc["subsegments"] = [
            {
                "id": trace.downstream_segment_id,
                "name": ids.resource_id(entry.downstream),
                "start_time": trace.start.timestamp() + trace.duration * 0.1,
                "end_time": trace.start.timestamp() + trace.duration * 0.1 + call,
                "namespace": "remote",
            }
        ]
    return json.dumps(doc, separators=(",", ":"))


def batch_get_traces(estate: CanonicalEstate, request_scope: RequestScope | None, body: dict[str, Any]) -> dict[str, Any]:
    """``BatchGetTraces``: the full traces of 1..5 ids; an id the scope has no trace for is simply absent."""
    trace_ids = body.get("TraceIds")
    if not isinstance(trace_ids, list) or not 1 <= len(trace_ids) <= MAX_TRACE_IDS:
        raise InvalidRequest(f"TraceIds must hold 1 to {MAX_TRACE_IDS} ids.")
    if any(not isinstance(i, str) or not 1 <= len(i) <= MAX_TRACE_ID_LENGTH for i in trace_ids):
        raise InvalidRequest(f"Every trace id must be 1 to {MAX_TRACE_ID_LENGTH} characters.")
    if body.get("NextToken"):
        raise InvalidRequest("NextToken is not valid.")
    scoped = _entries(estate, request_scope)
    traces: list[dict[str, Any]] = []
    for trace_id in dict.fromkeys(trace_ids):
        found = model.trace_by_id(scoped, trace_id)
        if found is None:
            continue
        entry, trace = found
        traces.append(
            {
                "Id": trace.trace_id,
                "Duration": trace.duration,
                "LimitExceeded": False,
                "Segments": [{"Id": trace.segment_id, "Document": _document(entry, trace)}],
            }
        )
    return {"Traces": traces, "UnprocessedTraceIds": []}


def _statistics(traces: list[model.XrayTrace]) -> dict[str, Any]:
    faults = sum(1 for t in traces if t.has_fault)
    errors = sum(1 for t in traces if t.has_error)
    return {
        "OkCount": sum(1 for t in traces if 200 <= t.status < 300),
        "ErrorStatistics": {
            "OtherCount": errors - sum(1 for t in traces if t.has_throttle),
            "ThrottleCount": sum(1 for t in traces if t.has_throttle),
            "TotalCount": errors,
        },
        # The page defines no tracked 5xx code, so every fault is an "untracked" one.
        "FaultStatistics": {"OtherCount": faults, "TotalCount": faults},
        "TotalCount": len(traces),
        "TotalResponseTime": round(sum(t.duration for t in traces), 6),
    }


def service_graph(estate: CanonicalEstate, request_scope: RequestScope | None, body: dict[str, Any]) -> dict[str, Any]:
    """``GetServiceGraph``: a ``client`` node, one root node per instrumented instance and one ``remote`` node per database."""
    start, end = _window(body)
    if body.get("GroupName") or body.get("GroupARN"):
        raise InvalidRequest("Groups are not served by this simulator.")
    if body.get("NextToken"):
        raise InvalidRequest("NextToken is not valid.")
    scoped = _entries(estate, request_scope)
    by_entry: dict[str, tuple[model.XrayEntry, list[model.XrayTrace]]] = {}
    for entry, trace in model.traces_between(estate, scoped, start, end):
        by_entry.setdefault(entry.resource.identity.uuid, (entry, []))[1].append(trace)
    result: dict[str, Any] = {"StartTime": start.timestamp(), "EndTime": end.timestamp(), "Services": [], "ContainsOldGroupVersions": False}
    if not by_entry:
        return result
    ordered = sorted(by_entry.values(), key=lambda item: item[0].resource.identity.uuid)
    all_traces = [t for _, traces in ordered for t in traces]
    first = min(t.start for t in all_traces).timestamp()
    last = max(t.end for t in all_traces).timestamp()
    roots: dict[str, int] = {entry.resource.identity.uuid: index + 1 for index, (entry, _t) in enumerate(ordered)}
    remotes: dict[str, int] = {}
    for entry, _traces in ordered:
        if entry.downstream is not None and entry.downstream.identity.uuid not in remotes:
            remotes[entry.downstream.identity.uuid] = len(roots) + 1 + len(remotes)
    services: list[dict[str, Any]] = [
        {
            "ReferenceId": 0,
            "Name": "client",
            "Names": ["client"],
            "Root": False,
            "Type": model.TYPE_CLIENT,
            "StartTime": first,
            "EndTime": last,
            "Edges": [
                {
                    "ReferenceId": roots[entry.resource.identity.uuid],
                    "StartTime": min(t.start for t in traces).timestamp(),
                    "EndTime": max(t.end for t in traces).timestamp(),
                    "SummaryStatistics": _statistics(traces),
                }
                for entry, traces in ordered
            ],
            "SummaryStatistics": _statistics(all_traces),
        }
    ]
    remote_traces: dict[str, list[model.XrayTrace]] = {}
    remote_entries: dict[str, model.XrayEntry] = {}
    for entry, traces in ordered:
        node: dict[str, Any] = {
            "ReferenceId": roots[entry.resource.identity.uuid],
            "Name": entry.name,
            "Names": [entry.name],
            "Root": True,
            "AccountId": entry.resource.parent_scope_id,
            "Type": model.ORIGIN_EC2,
            "StartTime": min(t.start for t in traces).timestamp(),
            "EndTime": max(t.end for t in traces).timestamp(),
            "Edges": [],
            "SummaryStatistics": _statistics(traces),
        }
        if entry.downstream is not None:
            down = entry.downstream.identity.uuid
            remote_traces.setdefault(down, []).extend(traces)
            remote_entries.setdefault(down, entry)
            node["Edges"].append(
                {
                    "ReferenceId": remotes[down],
                    "StartTime": node["StartTime"],
                    "EndTime": node["EndTime"],
                    "SummaryStatistics": {
                        "OkCount": len(traces),
                        "ErrorStatistics": {"OtherCount": 0, "ThrottleCount": 0, "TotalCount": 0},
                        "FaultStatistics": {"OtherCount": 0, "TotalCount": 0},
                        "TotalCount": len(traces),
                        "TotalResponseTime": round(sum(t.duration for t in traces) * 0.4, 6),
                    },
                }
            )
        services.append(node)
    for down, traces in remote_traces.items():
        downstream_id = _downstream_id(remote_entries[down])
        assert downstream_id is not None
        services.append(
            {
                "ReferenceId": remotes[down],
                "Name": downstream_id["Name"],
                "Names": downstream_id["Names"],
                "Root": False,
                "AccountId": downstream_id["AccountId"],
                "Type": model.TYPE_REMOTE,
                "StartTime": min(t.start for t in traces).timestamp(),
                "EndTime": max(t.end for t in traces).timestamp(),
                "Edges": [],
                "SummaryStatistics": {
                    "OkCount": len(traces),
                    "ErrorStatistics": {"OtherCount": 0, "ThrottleCount": 0, "TotalCount": 0},
                    "FaultStatistics": {"OtherCount": 0, "TotalCount": 0},
                    "TotalCount": len(traces),
                    "TotalResponseTime": round(sum(t.duration for t in traces) * 0.4, 6),
                },
            }
        )
    result["Services"] = services
    return result
