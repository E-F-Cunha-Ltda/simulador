"""ElastiCache over the Query protocol: ``DescribeCacheClusters``.

The route lives once in ``api.app`` (the Query protocol has one); this module owns the action set,
the request validation and the XML rendering, as ``rds`` does. Documented request members
(https://docs.aws.amazon.com/AmazonElastiCache/latest/APIReference/API_DescribeCacheClusters.html,
consulted 2026-11-28): ``CacheClusterId``, ``MaxRecords`` (20..100, default 100), ``Marker``,
``ShowCacheNodeInfo``, ``ShowCacheClustersNotInReplicationGroups``. The last one is refused
(``InvalidParameterCombination`` would not be the honest answer: the filter is simply not served)
rather than answered with an unfiltered list.

The result is scoped to the account and region of the SigV4 credential (``request_scope``).
"""
from __future__ import annotations

import uuid
from collections.abc import Mapping

from tools.synthetic_clouds.model.estate import CanonicalEstate

from aws_sim import paging, query_xml
from aws_sim.api.cloudformation import (
    CODE_INVALID_ACTION,
    CODE_INVALID_PARAMETER,
    CODE_MISSING_PARAMETER,
    AwsApiError,
)
from aws_sim.projections import elasticache
from aws_sim.request_scope import RequestScope

WIRE = query_xml.ELASTICACHE
#: The documented error of an unknown ``CacheClusterId`` (HTTP 404).
CODE_CLUSTER_NOT_FOUND = "CacheClusterNotFound"
CODE_INVALID_PARAMETER_VALUE = "InvalidParameterValue"
MAX_RECORDS_RANGE = (20, 100)
_ACTIONS: frozenset[str] = frozenset({"DescribeCacheClusters"})


def supported_actions() -> tuple[str, ...]:
    return tuple(sorted(_ACTIONS))


def _flag(form: Mapping[str, str], key: str) -> bool:
    value = form.get(key, "").strip().lower()
    if value not in {"", "true", "false"}:
        raise AwsApiError(CODE_INVALID_PARAMETER_VALUE, f"{key} must be true or false.")
    return value == "true"


def dispatch_form(
    estate: CanonicalEstate,
    region: str,
    form: Mapping[str, str],
    *,
    request_scope: RequestScope,
    min_records: int = MAX_RECORDS_RANGE[0],
) -> str:
    """Answer one ElastiCache Query-protocol request, returning the XML body."""
    action = form.get("Action", "").strip()
    if not action:
        raise AwsApiError(CODE_MISSING_PARAMETER, "Action is required.")
    if form.get("Version", "").strip() != WIRE.api_version():
        raise AwsApiError(
            CODE_INVALID_PARAMETER,
            f"Version {form.get('Version')!r} is not supported; expected {WIRE.api_version()!r}.",
        )
    if action not in _ACTIONS:
        raise AwsApiError(
            CODE_INVALID_ACTION,
            f"Action {action} is not served by the ElastiCache simulator. Supported: {', '.join(supported_actions())}.",
        )
    if "ShowCacheClustersNotInReplicationGroups" in form and _flag(form, "ShowCacheClustersNotInReplicationGroups"):
        raise AwsApiError(
            CODE_INVALID_PARAMETER_VALUE,
            "ShowCacheClustersNotInReplicationGroups is not served by the ElastiCache simulator.",
        )
    show_nodes = _flag(form, "ShowCacheNodeInfo")
    cluster_id = form.get("CacheClusterId", "").strip() or None
    raw_max = form.get("MaxRecords", "").strip()
    try:
        max_records = int(raw_max) if raw_max else MAX_RECORDS_RANGE[1]
    except ValueError as exc:
        raise AwsApiError(CODE_INVALID_PARAMETER_VALUE, "MaxRecords must be an integer.") from exc
    if not min_records <= max_records <= MAX_RECORDS_RANGE[1]:
        raise AwsApiError(
            CODE_INVALID_PARAMETER_VALUE,
            f"Value for parameter MaxRecords must be between {MAX_RECORDS_RANGE[0]} and {MAX_RECORDS_RANGE[1]}.",
        )
    rows = elasticache.clusters(estate, request_scope, cluster_id=cluster_id, show_nodes=show_nodes)
    if cluster_id is not None and not rows:
        raise AwsApiError(CODE_CLUSTER_NOT_FOUND, f"CacheCluster not found: {cluster_id}", 404)
    try:
        chunk, marker = paging.page(rows, max_records, form.get("Marker", "").strip() or None)
    except paging.InvalidToken as exc:
        raise AwsApiError(CODE_INVALID_PARAMETER_VALUE, "Marker is not valid.") from exc
    result: dict[str, object] = {"CacheClusters": chunk}
    if marker is not None:
        result["Marker"] = marker
    return WIRE.render_result(action, result, f"synth-{uuid.uuid4().hex[:8]}")