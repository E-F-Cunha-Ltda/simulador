"""Cloud SQL Admin ``instances.list`` (FEAT-003).

``GET /sql/v1beta4/projects/{project}/instances`` -- one ``cloud_sql`` resource of the estate
per item, from the module the ``gcp/sqladmin-instances-list`` renderer imports
(``render/_gcp_read_api.py``), so the artifact and this answer agree. The CloudPilot GCP
inventory (``providers/gcp/resources.py``) reads it with ``sqladmin`` v1beta4.

Official page consulted 2026-11-28:
https://docs.cloud.google.com/sql/docs/mysql/admin-api/rest/v1beta4/instances/list

``databaseVersion`` and ``settings.tier``, which the consumer reads, come from the estate's
``SqlInstanceProfile`` (``model/service_config.py``); the other ``settings`` members are in the
spec's ``unverified`` and absent.
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Query, Request

from tools.synthetic_clouds.render import _gcp_read_api as read_api

from gcp_sim.deps import clamp_page_size, require_bearer
from gcp_sim.routers import estate

router = APIRouter(tags=["sqladmin"])


@router.get("/sql/v1beta4/projects/{project}/instances")
async def list_instances(
    project: str,
    request: Request,
    maxResults: int | None = Query(default=None),  # noqa: N803 - GCP query param casing
) -> dict[str, Any]:
    """Cloud SQL ``instances.list`` for one project."""
    require_bearer(request)
    clamp_page_size(maxResults)
    return read_api.sql_instances_list(estate(request), project)
