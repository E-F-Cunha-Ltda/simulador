"""Performance Insights over the AWS JSON-1.1 protocol (Phase 3, Block 4).

Target prefix ``PerformanceInsightsv20180227`` (read from the botocore model by :class:`json_wire.JsonWire`), served on the
endpoint root like the other JSON-1.1 slices. The eight read operations CloudPilot's Database Insights feature can call
(``database_insights/client.py``): ``GetResourceMetrics`` (25 metric results a page, ``NextToken``),
``DescribeDimensionKeys``, ``GetDimensionKeyDetails``, ``ListAvailableResourceDimensions``, ``GetResourceMetadata``,
``ListAvailableResourceMetrics``, ``ListPerformanceAnalysisReports`` and ``GetPerformanceAnalysisReport``. The write
``CreatePerformanceAnalysisReport`` is not served. Every answer is scoped to the account and region of the SigV4
credential, as the identifier (``DbiResourceId``) is "unique for an AWS Region".

Errors are the three the pages list: ``InvalidArgumentException``, ``NotAuthorizedException``, ``InternalServiceError``.
The projection (:mod:`aws_sim.projections.pi`) documents what each answer is made of.
"""
from __future__ import annotations

from typing import Any

from tools.synthetic_clouds.model.estate import CanonicalEstate

from aws_sim import json_wire
from aws_sim.json_wire import JsonApiError
from aws_sim.projections import pi
from aws_sim.request_scope import RequestScope

WIRE = json_wire.JsonWire("pi")
#: Told apart by ``api.app`` so the request's SigV4 scope reaches ``render``.
SCOPED = True
CODE_INVALID_ARGUMENT = "InvalidArgumentException"
_ACTIONS: frozenset[str] = frozenset(
    {
        "GetResourceMetrics",
        "DescribeDimensionKeys",
        "GetDimensionKeyDetails",
        "ListAvailableResourceDimensions",
        "GetResourceMetadata",
        "ListAvailableResourceMetrics",
        "ListPerformanceAnalysisReports",
        "GetPerformanceAnalysisReport",
    }
)


def supported_actions() -> tuple[str, ...]:
    return tuple(sorted(_ACTIONS))


def _source(estate: CanonicalEstate, request_scope: RequestScope | None, body: dict[str, Any]) -> pi.Source:
    service_type = body.get("ServiceType")
    identifier = body.get("Identifier")
    if not isinstance(service_type, str) or not isinstance(identifier, str) or not identifier:
        raise pi.InvalidArgument("ServiceType and Identifier are required.")
    return pi.resolve(estate, request_scope, service_type, identifier)


def _get_resource_metrics(estate: CanonicalEstate, source: pi.Source, body: dict[str, Any]) -> dict[str, Any]:
    start, end = pi.window(body)
    queries = body.get("MetricQueries")
    if not isinstance(queries, list) or not 1 <= len(queries) <= pi.MAX_QUERIES:
        raise pi.InvalidArgument(f"MetricQueries must hold 1 to {pi.MAX_QUERIES} queries.")
    period = pi.choose_period(body.get("PeriodInSeconds"), start, end)
    align = body.get("PeriodAlignment", "END_TIME")
    if align not in pi.PERIOD_ALIGNMENTS:
        raise pi.InvalidArgument("PeriodAlignment must be END_TIME or START_TIME.")
    rows = pi.metric_list(estate, source, queries, start, end, period, align)
    chunk, token = pi.paged(rows, body)
    first, last = pi.aligned(start, end, period)
    result: dict[str, Any] = {
        "AlignedStartTime": first.timestamp(),
        "AlignedEndTime": last.timestamp(),
        "Identifier": source.telemetry.dbi_resource_id,
        "MetricList": chunk,
    }
    if token is not None:
        result["NextToken"] = token
    return result


def _describe_dimension_keys(estate: CanonicalEstate, source: pi.Source, body: dict[str, Any]) -> dict[str, Any]:
    start, end = pi.window(body)
    period = pi.choose_period(body.get("PeriodInSeconds"), start, end)
    rows, partition_keys = pi.dimension_keys(estate, source, body, start, end)
    chunk, token = pi.paged(rows, body)
    first, last = pi.aligned(start, end, period)
    result: dict[str, Any] = {"AlignedStartTime": first.timestamp(), "AlignedEndTime": last.timestamp(), "Keys": chunk}
    if partition_keys is not None:
        result["PartitionKeys"] = partition_keys
    if token is not None:
        result["NextToken"] = token
    return result


def dispatch(
    estate: CanonicalEstate, operation: str, body: dict[str, Any], request_scope: RequestScope | None = None
) -> dict[str, Any]:
    """Answer one Performance Insights request, returning the result dict."""
    if operation not in _ACTIONS:
        raise JsonApiError(
            "UnknownOperationException",
            f"Operation {operation} is not served by the Performance Insights simulator. Supported: {', '.join(supported_actions())}.",
        )
    try:
        source = _source(estate, request_scope, body)
        item = source.telemetry
        if operation == "GetResourceMetrics":
            return _get_resource_metrics(estate, source, body)
        if operation == "DescribeDimensionKeys":
            return _describe_dimension_keys(estate, source, body)
        if operation == "GetDimensionKeyDetails":
            return {"Dimensions": pi.key_details(item, body)}
        if operation == "ListAvailableResourceDimensions":
            metrics = body.get("Metrics")
            if not isinstance(metrics, list) or not 1 <= len(metrics) <= 5:
                raise pi.InvalidArgument("Metrics must hold 1 to 5 metric types.")
            return {"MetricDimensions": pi.available_dimensions(item, [str(m) for m in metrics])}
        if operation == "GetResourceMetadata":
            return {"Identifier": item.dbi_resource_id, "Features": pi.feature_metadata()}
        if operation == "ListAvailableResourceMetrics":
            metric_types = body.get("MetricTypes")
            if not isinstance(metric_types, list) or not metric_types:
                raise pi.InvalidArgument("MetricTypes is required.")
            chunk, token = pi.paged(pi.available_metrics(item, [str(m) for m in metric_types]), body)
            result: dict[str, Any] = {"Metrics": chunk}
            if token is not None:
                result["NextToken"] = token
            return result
        if operation == "ListPerformanceAnalysisReports":
            # Reports exist only after CreatePerformanceAnalysisReport (a write); the estate holds none.
            return {"AnalysisReports": []}
        # GetPerformanceAnalysisReport: no report exists, so every id is unknown.
        raise pi.InvalidArgument(f"AnalysisReportId {body.get('AnalysisReportId')!r} does not exist.")
    except pi.InvalidArgument as exc:
        raise JsonApiError(CODE_INVALID_ARGUMENT, str(exc)) from exc


def render(
    estate: CanonicalEstate, target: str | None, body: dict[str, Any], request_scope: RequestScope | None = None
) -> str:
    """Render the JSON body for an ``X-Amz-Target`` request."""
    operation = WIRE.operation_for_target(target)
    if operation is None:
        raise JsonApiError("UnknownOperationException", f"Target {target!r} is not served.")
    return WIRE.render_result(dispatch(estate, operation, body, request_scope))
