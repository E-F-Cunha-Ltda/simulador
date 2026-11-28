"""AWS Security Hub over the REST-JSON protocol: the ``GetFindings`` answer.

Security Hub is not Query and not JSON-1.1: it is a **REST-JSON** service, and the
operation this emulator serves is ``GetFindings`` -- ``POST /findings`` with a JSON body
(https://docs.aws.amazon.com/securityhub/1.0/APIReference/API_GetFindings.html,
consulted 2026-11-27). The path is the one the service model publishes for the
operation, and the method is the one it publishes too: the request is a ``POST``, and a
``GET`` on the same path is not a form this API has.

The request carries four members -- ``Filters``, ``MaxResults``, ``NextToken`` and
``SortCriteria`` -- and the answer carries ``Findings`` and, when there is another page,
``NextToken``. Both the filters and the page token are answered by
:mod:`aws_sim.projections.securityhub`, which reads the estate's findings and the
``aws/security-hub-asff`` renderer's ASFF documents.

The error is the one the service model declares for a bad request:
``InvalidInputException`` (HTTP 400), rendered in the REST-JSON shape -- the body's
``message`` plus the ``x-amzn-errortype`` header botocore reads the code from. The model
also declares ``InvalidAccessException`` (401), ``LimitExceededException`` (429) and
``InternalException`` (500); none of them has a trigger in this emulator, which has no
mutable state, no quota and no second tenant to be refused access to.
"""

from __future__ import annotations

import json
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from tools.synthetic_clouds.model.estate import CanonicalEstate

from aws_sim.projections import securityhub

router = APIRouter()

#: The code the service model declares for a request it refuses to answer.
CODE_INVALID_INPUT = "InvalidInputException"


def _error(code: str, message: str, status_code: int = 400) -> JSONResponse:
    """The REST-JSON error envelope: the message in the body, the code in the header."""
    return JSONResponse(
        {"message": message, "__type": code},
        status_code=status_code,
        headers={"x-amzn-errortype": code},
    )


@router.post("/findings")
async def get_findings(request: Request) -> Any:
    """``securityhub.GetFindings`` -- the findings that match the request.

    The findings are the estate's, projected to the ASFF by the renderer of the
    ``aws/security-hub-asff`` surface; the filters, the sort and the page token are the
    ones the API Reference documents.
    """
    raw = await request.body()
    if raw:
        try:
            body = json.loads(raw)
        except json.JSONDecodeError:
            return _error(CODE_INVALID_INPUT, "The request body is not valid JSON.")
        if not isinstance(body, dict):
            return _error(CODE_INVALID_INPUT, "The request body must be a JSON object.")
    else:
        body = {}

    estate: CanonicalEstate = request.app.state.estate
    try:
        answer = securityhub.query(estate, body)
    except securityhub.InvalidInputError as exc:
        return _error(CODE_INVALID_INPUT, str(exc))
    return JSONResponse(answer)
