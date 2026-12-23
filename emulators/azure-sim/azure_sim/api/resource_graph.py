"""Resource Graph router: resources / resourcechanges / securityresources (design §5.1, §8 C11).

POSTs the Resource Graph query envelope; results are projected from
``projections/inventory.py`` (native inventory + IaC-delta change rows). Paging
uses ``$skipToken`` per the Resource Graph continuation convention.

**Where the continuation token lives.** The official request carries it in the BODY,
under ``options.$skipToken``, and the official response returns it in ``$skipToken`` as
an opaque string that the caller hands back in the next request's body
(https://learn.microsoft.com/en-us/rest/api/azureresourcegraph/resourcegraph/resources/resources?view=rest-azureresourcegraph-resourcegraph-2022-10-01).
This router therefore reads the token from ``options.$skipToken`` (falling back to the
query parameter, for a caller that puts it there) and answers with the opaque token
itself -- not with a URL. The query parameter ``$top`` is honoured when the body
carries it, clamped to the official per-query maximum of 1000 rows.

TODO-verificar §11.8: the exact Resource Graph request/response envelope keys and
the ``$skipToken`` placement are NOT offline-verifiable; emitted official-shaped
and flagged.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Request

from azure_sim.api.common import get_estate, get_settings, require_api_version
from azure_sim.api.paging import encode_token, paginate
from azure_sim.projections.inventory import (
    project_resource_changes,
    project_resources,
    project_security_resources,
)

router = APIRouter()

# TODO-verificar §11.8: official Resource Graph api-version strings.
_API_VERSIONS: frozenset[str] = frozenset({"2021-03-01", "2022-10-01", "2024-04-01"})
_TOKEN_FIELD = "$skipToken"  # noqa: S105 - a paging field name, not a credential
_TOP_FIELD = "$top"  # noqa: S105 - a paging field name, not a credential

#: The official per-query maximum: Resource Graph answers at most 1000 rows per query.
_TOP_MAX = 1000


async def _body(request: Request) -> dict[str, Any]:
    """The request body as a dict (empty when the caller sent no readable body)."""
    try:
        payload = await request.json()
    except ValueError:
        return {}
    return payload if isinstance(payload, dict) else {}


def _options(body: dict[str, Any]) -> dict[str, Any]:
    """The request's ``options`` object (empty when the body carries none)."""
    options = body.get("options")
    return options if isinstance(options, dict) else {}


def _skip_token(body: dict[str, Any], request: Request) -> str | None:
    """The continuation token: the body first, the query string second.

    The official placement is the body (``options.$skipToken``); the query parameter is
    kept as a fallback so a caller that puts the token there is answered instead of
    silently starting again from the first page.
    """
    token = _options(body).get(_TOKEN_FIELD)
    if isinstance(token, str) and token:
        return token
    token = request.query_params.get(_TOKEN_FIELD)
    return token if token else None


def _page_size(settings: Any, body: dict[str, Any]) -> int:
    """The page size to serve: the emulator's, narrowed by the caller's ``$top``.

    ``$top`` is the official per-query row count; the emulator's own page size is the
    ceiling, and the official maximum (1000) is the outer bound.
    """
    size = settings.api_page_size
    top = _options(body).get(_TOP_FIELD)
    if isinstance(top, int) and top > 0:
        size = min(size, top)
    return max(1, min(size, _TOP_MAX))


def _page(request: Request, rows: list[dict[str, Any]], body: dict[str, Any]) -> dict[str, Any]:
    """Return the Resource Graph ``{count,data,$skipToken}`` envelope for a page."""
    settings = get_settings(request)
    page = paginate(
        list(rows),
        page_size=_page_size(settings, body),
        token=_skip_token(body, request),
    )
    envelope: dict[str, Any] = {"count": len(page.rows), "data": page.rows}
    if page.next_offset is not None:
        envelope[_TOKEN_FIELD] = encode_token(page.next_offset)
    return envelope


@router.post("/providers/Microsoft.ResourceGraph/resources")
async def resources(request: Request) -> dict[str, Any]:
    """Return Resource Graph ``resources`` rows (native inventory)."""
    require_api_version(request, _API_VERSIONS)
    body = await _body(request)
    return _page(request, project_resources(get_estate(request)), body)


@router.post("/providers/Microsoft.ResourceGraph/resourcechanges")
async def resource_changes(request: Request) -> dict[str, Any]:
    """Return ``resourcechanges`` rows (drift INPUT: cloud-present, not declared)."""
    require_api_version(request, _API_VERSIONS)
    body = await _body(request)
    return _page(request, project_resource_changes(get_estate(request)), body)


@router.post("/providers/Microsoft.ResourceGraph/securityresources")
async def security_resources(request: Request) -> dict[str, Any]:
    """Return ``securityresources`` rows (native inventory + finding counts)."""
    require_api_version(request, _API_VERSIONS)
    body = await _body(request)
    return _page(request, project_security_resources(get_estate(request)), body)
