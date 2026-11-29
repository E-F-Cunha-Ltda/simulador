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

from typing import Any

from fastapi import APIRouter, Query, Request

from gcp_sim.deps import clamp_page_size, require_bearer, validate_prefix
from gcp_sim.routers import store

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
