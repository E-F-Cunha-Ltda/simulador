"""AWS X-Ray over the REST-JSON protocol (Phase 3, Block 5): ``POST /TraceSummaries``, ``/Traces`` and ``/ServiceGraph``.

The paths and the POST method are the ones the API reference publishes for ``GetTraceSummaries``, ``BatchGetTraces`` and
``GetServiceGraph`` (https://docs.aws.amazon.com/xray/latest/api/, consulted 2026-11-29). Answers are scoped to the account
and region of the SigV4 credential; a region the estate has nothing in answers the documented empty envelope.

The errors are the two the pages list: ``InvalidRequestException`` (HTTP 400) for a missing or invalid member, and
``ThrottledException`` (429), which has no trigger here (no quota). The error is rendered in the REST-JSON shape: the
message in the body and the code in the ``x-amzn-errortype`` header botocore reads it from.

The routes collide with no other: every other service answers on the endpoint root or on other paths. The router is
included before S3, whose ``/{bucket}`` templates would otherwise be considered first.
"""
from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from aws_sim import request_scope
from aws_sim.projections import xray
from tools.synthetic_clouds.model.estate import CanonicalEstate

router = APIRouter()

CODE_INVALID_REQUEST = "InvalidRequestException"


def _error(message: str) -> JSONResponse:
    return JSONResponse(
        {"message": message, "__type": CODE_INVALID_REQUEST},
        status_code=400,
        headers={"x-amzn-errortype": CODE_INVALID_REQUEST},
    )


async def _body(request: Request) -> dict[str, Any] | JSONResponse:
    raw = await request.body()
    if not raw:
        return {}
    try:
        body = json.loads(raw)
    except json.JSONDecodeError:
        return _error("The request body is not valid JSON.")
    if not isinstance(body, dict):
        return _error("The request body must be a JSON object.")
    return body


async def _serve(
    request: Request,
    operation: Callable[[CanonicalEstate, request_scope.RequestScope | None, dict[str, Any]], dict[str, Any]],
) -> JSONResponse:
    body = await _body(request)
    if isinstance(body, JSONResponse):
        return body
    estate: CanonicalEstate = request.app.state.estate
    try:
        return JSONResponse(operation(estate, request_scope.from_headers(request.headers), body))
    except xray.InvalidRequest as exc:
        return _error(str(exc))


@router.post("/TraceSummaries")
async def get_trace_summaries(request: Request) -> JSONResponse:
    """``xray.GetTraceSummaries``."""
    return await _serve(request, xray.trace_summaries)


@router.post("/Traces")
async def batch_get_traces(request: Request) -> JSONResponse:
    """``xray.BatchGetTraces``."""
    return await _serve(request, xray.batch_get_traces)


@router.post("/ServiceGraph")
async def get_service_graph(request: Request) -> JSONResponse:
    """``xray.GetServiceGraph``."""
    return await _serve(request, xray.service_graph)
