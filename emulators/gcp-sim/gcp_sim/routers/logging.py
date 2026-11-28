"""Cloud Logging routes: the VPC Flow Logs, read the way the API publishes them.

Two methods, the ones the Cloud Logging v2 API publishes for reading:

* ``GET https://logging.googleapis.com/v2/{parent=projects/*}/logs`` -- ``logs.list``:
  "Lists the logs in projects, organizations, folders, or billing accounts. Only logs
  that have entries are listed." The response carries ``logNames``
  (https://docs.cloud.google.com/logging/docs/reference/v2/rest/v2/projects.logs/list).
* ``POST https://logging.googleapis.com/v2/entries:list`` -- ``entries.list``: "Lists
  log entries." The response carries ``entries``
  (https://docs.cloud.google.com/logging/docs/reference/v2/rest/v2/entries/list).

WHY THE SURFACE IS THE CLOUD LOGGING API
----------------------------------------
``specs/gcp/vpc-flow-logs-bigquery.schema.json`` declares the native destination of the
VPC Flow Logs to be Cloud Logging, and the BigQuery paths to be a sink to a write-enabled
dataset or a read-only linked dataset -- neither of them a table this simulator writes.
So the surface a consumer reads is the Logging API, and the entries it serves are the
estate's OWN flow logs: the records the generator renders
(``tools/synthetic_clouds/render/gcp_flow_logs.py``), projected into ``LogEntry`` objects
by ``gcp_sim.projections.logging``. See that module for the members each entry publishes
and for the reason each absent member is absent.

THE FILTER IS READ OR REFUSED
-----------------------------
``entries.list`` takes a filter in the Logging query language. What this emulator reads
is declared in ``gcp_sim.projections.logging_query``; what it does not read is REFUSED
with a ``400`` -- never ignored, because an ignored filter answers a question the caller
did not ask.

WHAT THE ESTATE DOES NOT OWN
----------------------------
``resourceNames`` may only name a project: the estate's flow logs live in the project of
the reporting VPC network, and a project the estate does not carry selects NOTHING (an
empty ``entries``) rather than 404 -- the rule the sibling routers take.
"""

from __future__ import annotations

import json
from typing import Any

from fastapi import APIRouter, Query, Request

from gcp_sim.deps import require_bearer, validate_prefix
from gcp_sim.errors import GcpError
from gcp_sim.projections import logging as logging_projection
from gcp_sim.projections import logging_query
from gcp_sim.routers import estate

router = APIRouter(tags=["logging"])

#: The parents ``logs.list`` accepts. The estate's flow logs live in a project.
_PARENT_PREFIXES = ("projects/",)

#: The default page size ``entries.list`` publishes ("Default is 50").
_DEFAULT_PAGE_SIZE = 50

#: The maximum length of a filter ("The maximum length of a filter is 20,000 characters").
_MAX_FILTER_LENGTH = 20_000

#: The orders ``entries.list`` publishes ("Presently, the only permitted values are
#: 'timestamp asc' (default) and 'timestamp desc'").
_ORDER_BY = ("timestamp asc", "timestamp desc")


def _entries(request: Request) -> tuple[dict[str, Any], ...]:
    """The estate's log entries, built once per application.

    The estate is frozen (it is built once at boot and cached), so the entries are too:
    building them on every request would re-project every flow of the estate per call.
    """
    app = request.app
    built = getattr(app.state, "logging_entries", None)
    if built is None:
        built = logging_projection.entries(estate(request))
        app.state.logging_entries = built
    return built


async def _body(request: Request) -> dict[str, Any]:
    """The request body as a JSON object; a malformed body is a ``400``."""
    raw = await request.body()
    if not raw.strip():
        return {}
    try:
        parsed = json.loads(raw)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise GcpError(400, f"malformed request body: {exc}") from exc
    if not isinstance(parsed, dict):
        raise GcpError(400, "the request body must be a JSON object")
    return parsed


def _page_size(value: Any) -> int:
    """The page size of a request: the published default, and a rejection of a negative."""
    if value is None:
        return _DEFAULT_PAGE_SIZE
    if isinstance(value, bool) or not isinstance(value, int):
        raise GcpError(400, "pageSize must be an integer")
    if value < 0:
        raise GcpError(400, "pageSize must not be negative")
    if value == 0:
        # Not published for this method; the sibling ``logs.list`` publishes "Non-positive
        # values are ignored", and that is the rule applied here.
        return _DEFAULT_PAGE_SIZE
    return value


def _offset(token: Any) -> int:
    """Where a page starts; a token that is not one this service issued is a ``400``."""
    if token is None or token == "":
        return 0
    if isinstance(token, bool) or not isinstance(token, (str, int)):
        raise GcpError(400, "pageToken must be the value of nextPageToken of a previous call")
    try:
        offset = int(token)
    except ValueError as exc:
        raise GcpError(400, "pageToken must be the value of nextPageToken of a previous call") from exc
    if offset < 0:
        raise GcpError(400, "pageToken must be the value of nextPageToken of a previous call")
    return offset


def _projects_of(names: list[Any]) -> set[str]:
    """The projects a request asks about; a name that is not a project is a ``400``."""
    projects: set[str] = set()
    for name in names:
        if not isinstance(name, str):
            raise GcpError(400, "resourceNames must hold strings")
        if not name.startswith("projects/"):
            raise GcpError(400, f"resourceNames must name a project: {name}")
        projects.add(name[len("projects/") :])
    return projects


@router.get("/v2/{parent:path}/logs")
async def list_logs(
    parent: str,
    request: Request,
    pageSize: int | None = Query(default=None),  # noqa: N803 - GCP query param casing
    pageToken: str | None = Query(default=None),  # noqa: N803 - GCP query param casing
    resourceNames: list[str] | None = Query(default=None),  # noqa: N803 - GCP query param casing
) -> dict[str, Any]:
    """Cloud Logging ``logs.list`` -- the logs that have entries in one project."""
    require_bearer(request)
    validate_prefix(parent, _PARENT_PREFIXES, "parent")
    project = parent[len("projects/") :]
    # "The resource name in the parent field is added to this list."
    projects = {project}
    if resourceNames:
        projects |= _projects_of(list(resourceNames))
    # "Only logs that have entries are listed."
    names = sorted(
        {
            str(entry["logName"])
            for entry in _entries(request)
            if logging_projection.project_of(entry) in projects
        }
    )
    start = _offset(pageToken)
    limit = len(names) if pageSize is None or pageSize <= 0 else pageSize
    page = names[start : start + limit]
    body: dict[str, Any] = {"logNames": page}
    if start + limit < len(names):
        body["nextPageToken"] = str(start + limit)
    return body


@router.post("/v2/entries:list")
async def list_log_entries(request: Request) -> dict[str, Any]:
    """Cloud Logging ``entries.list`` -- the log entries of the projects asked about."""
    require_bearer(request)
    body = await _body(request)

    resource_names = body.get("resourceNames") or []
    project_ids = body.get("projectIds") or []
    if not isinstance(resource_names, list) or not isinstance(project_ids, list):
        raise GcpError(400, "resourceNames must be a list")
    names = list(resource_names)
    names.extend(f"projects/{project}" for project in project_ids)
    if not names:
        raise GcpError(400, "resourceNames is required")
    projects = _projects_of(names)

    filter_text = body.get("filter") or ""
    if not isinstance(filter_text, str):
        raise GcpError(400, "filter must be a string")
    if len(filter_text) > _MAX_FILTER_LENGTH:
        raise GcpError(400, f"filter exceeds the {_MAX_FILTER_LENGTH} character maximum")
    try:
        terms = logging_query.parse(filter_text)
    except logging_query.FilterError as exc:
        raise GcpError(400, str(exc)) from exc

    order_by = body.get("orderBy") or "timestamp asc"
    if order_by not in _ORDER_BY:
        raise GcpError(400, 'orderBy must be "timestamp asc" or "timestamp desc"')

    size = _page_size(body.get("pageSize"))

    selected = [
        entry
        for entry in _entries(request)
        if logging_projection.project_of(entry) in projects and logging_query.matches(entry, terms)
    ]
    # "Entries with equal timestamps are returned in order of their insertId values."
    selected.sort(key=lambda entry: str(entry.get("insertId") or ""))
    selected.sort(key=lambda entry: str(entry.get("timestamp") or ""), reverse=order_by == "timestamp desc")

    start = _offset(body.get("pageToken"))
    page = selected[start : start + size]
    answer: dict[str, Any] = {"entries": page}
    if start + size < len(selected):
        answer["nextPageToken"] = str(start + size)
    return answer
