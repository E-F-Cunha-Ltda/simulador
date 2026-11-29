"""Cloud Error Reporting routes (Phase 3, Block 4): ``projects.groupStats.list``.

``GET /v1beta1/{projectName=projects/*}/groupStats`` and the same under ``projects/*/locations/*`` (the page's two path
forms; the estate has one global location, so the location only has to be well formed). Page consulted 2026-11-29:
https://docs.cloud.google.com/error-reporting/reference/rest/v1beta1/projects.groupStats/list. The data and what is not
served are in :mod:`gcp_sim.projections.errorreporting`.
"""
from __future__ import annotations

import base64
from typing import Any

from fastapi import APIRouter, Query, Request

from gcp_sim.deps import require_bearer, validate_prefix
from gcp_sim.errors import GcpError
from gcp_sim.projections import errorreporting as projection
from gcp_sim.routers import estate

router = APIRouter(tags=["errorreporting"])


def _encode_token(offset: int) -> str:
    return base64.urlsafe_b64encode(f"offset:{offset}".encode()).decode().rstrip("=")


def _decode_token(token: str) -> int:
    try:
        raw = base64.urlsafe_b64decode(token + "=" * (-len(token) % 4)).decode()
        prefix, _, number = raw.partition(":")
        offset = int(number)
    except ValueError as exc:
        raise GcpError(400, "pageToken is not a token this service returned") from exc
    if prefix != "offset" or offset < 0:
        raise GcpError(400, "pageToken is not a token this service returned")
    return offset


@router.get("/v1beta1/{project_name:path}/groupStats")
async def list_group_stats(
    project_name: str,
    request: Request,
    group_id: list[str] | None = Query(default=None, alias="groupId"),
    service: str | None = Query(default=None, alias="serviceFilter.service"),
    version: str | None = Query(default=None, alias="serviceFilter.version"),
    resource_type: str | None = Query(default=None, alias="serviceFilter.resourceType"),
    period: str | None = Query(default=None, alias="timeRange.period"),
    timed_count_duration: str | None = Query(default=None, alias="timedCountDuration"),
    alignment: str | None = Query(default=None),
    alignment_time: str | None = Query(default=None, alias="alignmentTime"),
    order: str | None = Query(default=None),
    page_size: int | None = Query(default=None, alias="pageSize"),
    page_token: str | None = Query(default=None, alias="pageToken"),
) -> dict[str, Any]:
    """``projects.groupStats.list``: ordered ``ErrorGroupStats`` of the project, ``pageSize`` / ``pageToken`` paged."""
    require_bearer(request)
    validate_prefix(project_name, ("projects/",), "projectName")
    parts = project_name.split("/")
    if len(parts) not in (2, 4) or not parts[1] or (len(parts) == 4 and (parts[2] != "locations" or not parts[3])):
        raise GcpError(400, "projectName must be projects/<project> or projects/<project>/locations/<location>")
    if page_size is not None and page_size < 1:
        raise GcpError(400, "pageSize must be a positive integer")
    try:
        query = projection.parse(
            period=period,
            order=order,
            group_ids=group_id,
            service=service,
            version=version,
            resource_type=resource_type,
            timed_count_duration=timed_count_duration,
            alignment=alignment,
            alignment_time=alignment_time,
        )
    except projection.BadRequest as exc:
        raise GcpError(400, str(exc)) from exc
    rows, begin = projection.group_stats(estate(request), parts[1], query)
    size = page_size or projection.PAGE_SIZE_DEFAULT
    start = _decode_token(page_token) if page_token else 0
    chunk = rows[start : start + size]
    body: dict[str, Any] = {"errorGroupStats": chunk, "timeRangeBegin": begin}
    if start + len(chunk) < len(rows):
        body["nextPageToken"] = _encode_token(start + len(chunk))
    return body