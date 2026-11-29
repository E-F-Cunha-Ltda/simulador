"""Cloud Monitoring routes (design sec. 5.1).

``GET /v3/{name=projects/*}/timeSeries`` -- metric series for GCP resources from
the estate. TODO-verificar #7: official response envelope.

``GET /v3/{name=projects/*}/alertPolicies`` (``projects.alertPolicies.list``, page consulted
2026-11-29: https://docs.cloud.google.com/monitoring/api/ref_v3/rest/v3/projects.alertPolicies/list)
-- Phase 2 / Block 3. The same fixture the gRPC ``AlertPolicyService/ListAlertPolicies`` serves
(``monitoring_alert_policies.json``, rendered by ``specs/gcp/monitoring-alert-policies``): one
policy DERIVED per series the estate reports, with an absence condition and no invented
threshold. The fixture is the whole list, so ``pageSize`` only has to be in range.
"""

from __future__ import annotations

import base64
from typing import Any

from fastapi import APIRouter, Query, Request

from gcp_sim.deps import clamp_page_size, require_bearer, validate_prefix
from gcp_sim.errors import GcpError
from gcp_sim.projections import alerts as alert_projection
from gcp_sim.routers import estate, store

router = APIRouter(tags=["monitoring"])


@router.get("/v3/{name:path}/timeSeries")
async def list_time_series(
    name: str,
    request: Request,
    pageSize: int | None = Query(default=None),  # noqa: N803 - GCP query param casing
) -> dict[str, Any]:
    """Cloud Monitoring timeSeries list under ``projects/*`` (TODO-verificar #7)."""
    require_bearer(request)
    validate_prefix(name, ("projects/",), "name")
    clamp_page_size(pageSize)
    return store(request).get("monitoring_time_series.json")


@router.get("/v3/{name:path}/alertPolicies")
async def list_alert_policies(
    name: str,
    request: Request,
    pageSize: int | None = Query(default=None),  # noqa: N803 - GCP query param casing
) -> dict[str, Any]:
    """Cloud Monitoring ``projects.alertPolicies.list`` under ``projects/*``."""
    require_bearer(request)
    validate_prefix(name, ("projects/",), "name")
    clamp_page_size(pageSize)
    return store(request).get("monitoring_alert_policies.json")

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


@router.get("/v3/{name:path}/alerts")
async def list_alerts(
    name: str,
    request: Request,
    pageSize: int | None = Query(default=None),  # noqa: N803 - GCP query param casing
    pageToken: str | None = Query(default=None),  # noqa: N803
    orderBy: str | None = Query(default=None),  # noqa: N803
    filter: str | None = Query(default=None),  # noqa: A002 - GCP query param name
) -> dict[str, Any]:
    """``projects.alerts.list``: the alerts of the estate's CPU series runs (``projections/alerts.py``).

    ``pageSize`` defaults to 50 and is coerced to 1000 above that, as the page documents; ``nextPageToken`` is
    omitted on the last page; ``totalSize`` is the number of matching alerts.
    """
    require_bearer(request)
    validate_prefix(name, ("projects/",), "parent")
    project_id = name.split("/", 1)[1]
    if not project_id or "/" in project_id:
        raise GcpError(400, "parent must be projects/<project>")
    try:
        order = alert_projection.parse_order_by(orderBy)
        wanted_state = alert_projection.parse_filter(filter)
    except ValueError as exc:
        raise GcpError(400, str(exc)) from exc
    rows = alert_projection.alerts(estate(request), project_id)
    if wanted_state is not None:
        rows = [row for row in rows if row["state"] == wanted_state]
    rows = alert_projection.ordered(rows, order)
    size = alert_projection.PAGE_SIZE_DEFAULT if not pageSize or pageSize < 1 else min(pageSize, alert_projection.PAGE_SIZE_MAX)
    start = _decode_token(pageToken) if pageToken else 0
    chunk = rows[start : start + size]
    body: dict[str, Any] = {"alerts": chunk, "totalSize": len(rows)}
    if start + len(chunk) < len(rows):
        body["nextPageToken"] = _encode_token(start + len(chunk))
    return body
