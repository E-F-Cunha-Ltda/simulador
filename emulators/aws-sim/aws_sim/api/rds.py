"""RDS over the Query protocol: ``DescribeDBInstances``.

The route lives once in ``api.app`` (the Query protocol has one), so this module owns the
RDS action set and its XML rendering, as ``sts`` does for STS.

Paging is not implemented and does not need to be: the result is one page with no
``Marker``, which is what the paginators FinOps uses treat as the end.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any

from tools.synthetic_clouds.model.estate import CanonicalEstate

from aws_sim import paging, query_xml
from aws_sim.api.cloudformation import (
    CODE_INVALID_ACTION,
    CODE_INVALID_PARAMETER,
    CODE_MISSING_PARAMETER,
    AwsApiError,
)
from aws_sim.projections import rds

WIRE = query_xml.RDS

#: RDS's own code for "that instance does not exist", so an emulated miss reads like a
#: real one to a caller that branches on it.
CODE_INSTANCE_NOT_FOUND = "DBInstanceNotFoundFault"
#: The documented error of `DescribeReservedDBInstances` for an unknown reservation (HTTP 404).
CODE_RESERVED_NOT_FOUND = "ReservedDBInstanceNotFound"

#: The documented error of ``DescribeDBClusters`` for an unknown ``DBClusterIdentifier`` (HTTP 404).
CODE_CLUSTER_NOT_FOUND = "DBClusterNotFoundFault"
#: ``MaxRecords`` of ``DescribeEvents`` / ``DescribeDBClusters``: "Minimum 20, maximum 100", default 100.
MAX_RECORDS_RANGE = (20, 100)
_ACTIONS: frozenset[str] = frozenset(
    {"DescribeDBInstances", "DescribeReservedDBInstances", "DescribeDBClusters", "DescribeEvents"}
)


def supported_actions() -> tuple[str, ...]:
    """The actions this slice answers, sorted. Used by tests and by ``InvalidAction``."""
    return tuple(sorted(_ACTIONS))


def dispatch_form(estate: CanonicalEstate, region: str, form: Mapping[str, str]) -> str:
    """Answer one RDS Query-protocol request, returning the XML body."""
    action = form.get("Action", "").strip()
    if not action:
        raise AwsApiError(CODE_MISSING_PARAMETER, "Action is required.")

    version = form.get("Version", "").strip()
    if version != WIRE.api_version():
        raise AwsApiError(
            CODE_INVALID_PARAMETER,
            f"Version {version!r} is not supported; expected {WIRE.api_version()!r}.",
        )

    if action not in _ACTIONS:
        raise AwsApiError(
            CODE_INVALID_ACTION,
            f"Action {action} is not served by the RDS simulator. Supported: {', '.join(supported_actions())}.",
        )

    # ``Filters`` selects on fields the estate does not carry. Refusing is the only
    # honest answer: returning every instance would look like a successful filter that
    # matched everything.
    if any(key.startswith("Filters.") for key in form):
        raise AwsApiError(
            CODE_INVALID_PARAMETER,
            "Filters are not served by the RDS simulator; select with DBInstanceIdentifier.",
        )

    if action == "DescribeDBClusters":
        return _describe_db_clusters(estate, form)
    if action == "DescribeEvents":
        return _describe_events(estate, form)
    if action == "DescribeReservedDBInstances":
        # The estate's RDS Reserved Instances (``AwsReservation``); ``ReservedDBInstanceId`` narrows to one.
        reserved_id = form.get("ReservedDBInstanceId", "").strip()
        reserved = rds.reserved_db_instances(estate, reserved_id or None)
        if reserved_id and not reserved:
            raise AwsApiError(CODE_RESERVED_NOT_FOUND, f"ReservedDBInstance {reserved_id} not found.")
        return WIRE.render_result(action, {"ReservedDBInstances": list(reserved)}, f"synth-{uuid.uuid4().hex[:8]}")
    identifier = form.get("DBInstanceIdentifier", "").strip()
    if not identifier:
        result: dict[str, Any] = {"DBInstances": list(rds.instances(estate))}
    else:
        instance = rds.find(estate, identifier)
        if instance is None:
            raise AwsApiError(CODE_INSTANCE_NOT_FOUND, f"DBInstance {identifier} not found")
        result = {"DBInstances": [instance]}

    return WIRE.render_result(action, result, f"synth-{uuid.uuid4().hex[:8]}")

def _max_records(form: Mapping[str, str]) -> int:
    raw = form.get("MaxRecords", "").strip()
    try:
        value = int(raw) if raw else MAX_RECORDS_RANGE[1]
    except ValueError as exc:
        raise AwsApiError(CODE_INVALID_PARAMETER, "MaxRecords must be an integer.") from exc
    if not MAX_RECORDS_RANGE[0] <= value <= MAX_RECORDS_RANGE[1]:
        raise AwsApiError(
            CODE_INVALID_PARAMETER,
            f"Value for parameter MaxRecords must be between {MAX_RECORDS_RANGE[0]} and {MAX_RECORDS_RANGE[1]}.",
        )
    return value


def _page(rows: tuple[dict[str, Any], ...], form: Mapping[str, str]) -> tuple[list[dict[str, Any]], str | None]:
    try:
        return paging.page(rows, _max_records(form), form.get("Marker", "").strip() or None)
    except paging.InvalidToken as exc:
        raise AwsApiError(CODE_INVALID_PARAMETER, "Marker is not valid.") from exc


def _describe_db_clusters(estate: CanonicalEstate, form: Mapping[str, str]) -> str:
    """``DescribeDBClusters``: the estate has no DB cluster, so the page is the documented empty envelope.

    A ``DBClusterIdentifier`` names a cluster that does not exist: ``DBClusterNotFoundFault`` (HTTP 404).
    """
    identifier = form.get("DBClusterIdentifier", "").strip()
    rows = rds.clusters(estate)
    if identifier:
        rows = tuple(row for row in rows if row["DBClusterIdentifier"] == identifier)
        if not rows:
            raise AwsApiError(CODE_CLUSTER_NOT_FOUND, f"DBCluster not found: {identifier}", 404)
    chunk, marker = _page(rows, form)
    result: dict[str, Any] = {"DBClusters": chunk}
    if marker is not None:
        result["Marker"] = marker
    return WIRE.render_result("DescribeDBClusters", result, f"synth-{uuid.uuid4().hex[:8]}")


def _timestamp(form: Mapping[str, str], key: str) -> datetime | None:
    raw = form.get(key, "").strip()
    if not raw:
        return None
    try:
        parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError as exc:
        raise AwsApiError(CODE_INVALID_PARAMETER, f"{key} is not an ISO 8601 timestamp.") from exc
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def _describe_events(estate: CanonicalEstate, form: Mapping[str, str]) -> str:
    """``DescribeEvents`` for the documented window parameters; see :func:`aws_sim.projections.rds.events`."""
    source_type = form.get("SourceType", "").strip() or None
    source_identifier = form.get("SourceIdentifier", "").strip() or None
    if source_type is not None and source_type not in rds.EVENT_SOURCE_TYPES:
        raise AwsApiError(CODE_INVALID_PARAMETER, f"SourceType {source_type!r} is not a valid source type.")
    if source_identifier and source_type is None:
        raise AwsApiError(CODE_INVALID_PARAMETER, "SourceType must be supplied when SourceIdentifier is supplied.")
    if any(key.startswith("EventCategories.") for key in form):
        raise AwsApiError(CODE_INVALID_PARAMETER, "EventCategories is not served by the RDS simulator.")
    raw_duration = form.get("Duration", "").strip()
    try:
        duration = int(raw_duration) if raw_duration else None
    except ValueError as exc:
        raise AwsApiError(CODE_INVALID_PARAMETER, "Duration must be an integer.") from exc
    rows = rds.events(
        estate,
        source_type=source_type,
        source_identifier=source_identifier,
        start=_timestamp(form, "StartTime"),
        end=_timestamp(form, "EndTime"),
        duration_minutes=duration,
    )
    chunk, marker = _page(rows, form)
    result: dict[str, Any] = {"Events": chunk}
    if marker is not None:
        result["Marker"] = marker
    return WIRE.render_result("DescribeEvents", result, f"synth-{uuid.uuid4().hex[:8]}")
