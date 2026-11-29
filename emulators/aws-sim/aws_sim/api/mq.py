"""Amazon MQ over the AWS REST-JSON protocol: ``GET /v1/brokers`` (``ListBrokers``).

Documented request members (https://docs.aws.amazon.com/amazon-mq/latest/api-reference/rest-api-brokers.html,
consulted 2026-11-28): ``maxResults`` (an integer from 5 to 100, 20 by default) and ``nextToken``. The
answer is ``ListBrokersOutput``: ``brokerSummaries`` and ``nextToken``. A bad request is the
documented HTTP 400 ``Error`` (``errorAttribute``, ``message``). The route collides with no other:
``/v1/brokers`` is registered before the S3 router, whose ``/{bucket}/{key}`` templates would
otherwise match it. Scoped to the account and region of the SigV4 credential.
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from tools.synthetic_clouds.model.estate import CanonicalEstate

from aws_sim import paging, request_scope
from aws_sim.projections import mq

router = APIRouter()
DEFAULT_MAX_RESULTS = 20
MAX_RESULTS_RANGE = (5, 100)


def _bad_request(message: str, attribute: str) -> JSONResponse:
    return JSONResponse(
        {"errorAttribute": attribute, "message": message},
        status_code=400,
        headers={"x-amzn-errortype": "BadRequestException"},
    )


@router.get("/v1/brokers")
async def list_brokers(request: Request) -> Any:
    """``mq.ListBrokers`` — the brokers the credential's account owns in its region."""
    estate: CanonicalEstate = request.app.state.estate
    raw_max = request.query_params.get("maxResults")
    try:
        max_results = int(raw_max) if raw_max else DEFAULT_MAX_RESULTS
    except ValueError:
        return _bad_request("maxResults must be an integer.", "maxResults")
    if not MAX_RESULTS_RANGE[0] <= max_results <= MAX_RESULTS_RANGE[1]:
        return _bad_request(
            f"maxResults must be an integer from {MAX_RESULTS_RANGE[0]} to {MAX_RESULTS_RANGE[1]}.", "maxResults"
        )
    rows = mq.brokers(estate, request_scope.from_headers(request.headers))
    try:
        chunk, token = paging.page(rows, max_results, request.query_params.get("nextToken") or None)
    except paging.InvalidToken:
        return _bad_request("nextToken is not valid.", "nextToken")
    body: dict[str, Any] = {"brokerSummaries": chunk}
    if token is not None:
        body["nextToken"] = token
    return body