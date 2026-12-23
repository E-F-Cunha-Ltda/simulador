"""Cloud Asset Inventory routes (design sec. 5.1).

``GET /v1/{scope}:searchAllResources`` -- the route the consumer's inventory
collector calls, projected from the estate, paginated by ``nextPageToken``, with the
IaC marker inside the asset ``labels``. ``POST /v1/{scope}:searchAllResources`` /
``:searchAllIamPolicies`` / ``:analyzeIamPolicy`` serve the rendered fixture.

The ``{scope}`` path param must be ``organizations/*|projects/*|folders/*|billingAccounts/*`
(400 on mismatch); a bearer is required (401 on missing).

**Why the GET is a projection and the POST is a fixture.** The official method is a GET:
the discovery document of the v1 API declares ``searchAllResources`` with
``httpMethod: GET``, and its parameters (``pageSize``, ``pageToken``, ``readMask``)
travel in the query string
(https://docs.cloud.google.com/asset-inventory/docs/reference/rest/v1/TopLevel/searchAllResources).
The collector that consumes this surface therefore calls the GET, and the GET answers
from the estate -- one row per resource, the official fields, and the pagination the
method documents. The POST stays as it was (the rendered fixture, audited by
``render/gcp_cai_search_all_resources.py``); it is not what the consumer calls, and
removing it would break a surface other readers still use.
"""

from __future__ import annotations

import base64
import binascii
from typing import Any

from fastapi import APIRouter, Query, Request

from gcp_sim import scope as gcp_scope
from gcp_sim.deps import require_bearer, validate_prefix
from gcp_sim.errors import GcpError
from gcp_sim.routers import estate, store

router = APIRouter(tags=["cai"])

_SCOPE_PREFIXES = ("organizations/", "projects/", "folders/", "billingAccounts/")

#: The page size CAI caps at: "Page size is capped at 500 even if a larger value is
#: given" (the discovery document of the v1 method). A request above the cap is clamped,
#: not rejected -- the cap belongs to the service, not to the caller.
_PAGE_SIZE_MAX = 500
_PAGE_SIZE_MIN = 1

#: The prefix of the opaque continuation token this route mints.
_TOKEN_PREFIX = "offset:"  # noqa: S105 - a token-format prefix, not a credential


def _page_size(page_size: int | None) -> int:
    """The page size to serve, clamped to the documented cap."""
    if page_size is None:
        return _PAGE_SIZE_MAX
    return max(_PAGE_SIZE_MIN, min(_PAGE_SIZE_MAX, page_size))


def _encode_page_token(offset: int) -> str:
    """Return the opaque continuation token for ``offset``."""
    return base64.urlsafe_b64encode(f"{_TOKEN_PREFIX}{offset}".encode()).decode("ascii")


def _decode_page_token(token: str) -> int:
    """Return the offset carried by ``token``, or raise a 400 for a malformed one.

    The official contract says only that the token "must be the value of
    ``next_page_token`` from the previous response" -- its content is opaque to the
    caller, and so it is here: the token encodes the offset of the row the next page
    starts at, which makes the paging deterministic for a given estate.
    """
    try:
        raw = base64.urlsafe_b64decode(token.encode("ascii")).decode("utf-8")
    except (binascii.Error, UnicodeDecodeError, ValueError) as exc:
        raise GcpError(400, "pageToken is malformed") from exc
    if not raw.startswith(_TOKEN_PREFIX):
        raise GcpError(400, "pageToken is malformed")
    try:
        offset = int(raw[len(_TOKEN_PREFIX) :])
    except ValueError as exc:
        raise GcpError(400, "pageToken is malformed") from exc
    if offset < 0:
        raise GcpError(400, "pageToken is malformed")
    return offset


def _apply_read_mask(row: dict[str, Any], read_mask: str | None) -> dict[str, Any]:
    """Keep only the fields ``readMask`` names.

    The official description: "A comma-separated list of fields that you want returned in
    the results". A field the row does not carry is simply absent -- the read mask
    narrows what the caller asked for, it does not invent a value.
    """
    if not read_mask:
        return row
    fields = {name.strip() for name in read_mask.split(",") if name.strip()}
    return {key: value for key, value in row.items() if key in fields}


@router.get("/v1/{scope:path}:searchAllResources")
async def search_all_resources(
    scope: str,
    request: Request,
    pageSize: int | None = Query(default=None),  # noqa: N803 - GCP query param casing
    pageToken: str | None = Query(default=None),  # noqa: N803 - GCP query param casing
    readMask: str | None = Query(default=None),  # noqa: N803 - GCP query param casing
) -> dict[str, Any]:
    """CAI ``searchAllResources`` over the estate, paginated by ``nextPageToken``."""
    require_bearer(request)
    validate_prefix(scope, _SCOPE_PREFIXES, "scope")
    rows = gcp_scope.cai_results(estate(request), scope)
    size = _page_size(pageSize)
    offset = _decode_page_token(pageToken) if pageToken else 0
    page = rows[offset : offset + size]
    next_offset = offset + size
    token = _encode_page_token(next_offset) if next_offset < len(rows) else ""
    return {
        "results": [_apply_read_mask(dict(row), readMask) for row in page],
        "nextPageToken": token,
    }


@router.post("/v1/{scope:path}:searchAllResources")
async def search_all_resources_fixture(scope: str, request: Request) -> dict[str, Any]:
    """CAI searchAllResources served from the rendered fixture (TODO-verificar #7)."""
    require_bearer(request)
    validate_prefix(scope, _SCOPE_PREFIXES, "scope")
    return store(request).get("cai_search_all_resources.json")


@router.post("/v1/{scope:path}:searchAllIamPolicies")
async def search_all_iam_policies(scope: str, request: Request) -> dict[str, Any]:
    """CAI searchAllIamPolicies (TODO-verificar #7)."""
    require_bearer(request)
    validate_prefix(scope, _SCOPE_PREFIXES, "scope")
    return store(request).get("cai_search_all_iam_policies.json")


@router.post("/v1/{scope:path}:analyzeIamPolicy")
async def analyze_iam_policy(scope: str, request: Request) -> dict[str, Any]:
    """CAI analyzeIamPolicy (TODO-verificar #7)."""
    require_bearer(request)
    validate_prefix(scope, _SCOPE_PREFIXES, "scope")
    return store(request).get("cai_analyze_iam_policy.json")
