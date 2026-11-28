"""Savings Plans over the AWS REST-JSON protocol: ``DescribeSavingsPlans``.

The service model puts the operation at ``POST /DescribeSavingsPlans`` (REST-JSON), so it routes
through an ``APIRouter`` like EKS and Security Hub. The plans are the estate's AWS Savings Plans,
projected by ``render/_aws_read_api`` -- the same records the
``aws/savingsplans-describe-savings-plans`` artifact carries -- and scoped to the account of the
SigV4 credential (``projections/sts``), the one account-from-credential rule of the package.

Only ``savingsPlanIds``, ``savingsPlanArns`` and ``states`` narrow the answer. ``filters`` select
on attributes the estate does not carry (``region``, ``savings-plan-type``, ``term`` ...), so a
request using them is refused rather than answered with an unfiltered list that would read as
"the filter matched everything".
"""
from __future__ import annotations

import json
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from tools.synthetic_clouds.model.estate import CanonicalEstate
from tools.synthetic_clouds.render import _aws_read_api as read_api

from aws_sim import scope
from aws_sim.projections import sts

router = APIRouter()
CODE_VALIDATION = "ValidationException"


def _error(code: str, message: str, status_code: int = 400) -> JSONResponse:
    return JSONResponse({"message": message, "__type": code}, status_code=status_code, headers={"x-amzn-errortype": code})


def _account(request: Request, estate: CanonicalEstate) -> str:
    access_key = sts.parse_access_key(request.headers.get("authorization"))
    account = sts.account_from_access_key(access_key) if access_key else None
    known = scope.scope_ids(estate)
    if account in known:
        return str(account)
    return min(known) if known else "000000000000"


@router.post("/DescribeSavingsPlans")
async def describe_savings_plans(request: Request) -> Any:
    """``savingsplans.DescribeSavingsPlans`` -- the account's Savings Plans."""
    raw = await request.body()
    try:
        body = json.loads(raw) if raw else {}
    except json.JSONDecodeError:
        return _error(CODE_VALIDATION, "The request body is not valid JSON.")
    if not isinstance(body, dict):
        return _error(CODE_VALIDATION, "The request body must be a JSON object.")
    if body.get("filters"):
        return _error(CODE_VALIDATION, "filters are not served by the Savings Plans simulator.")
    estate: CanonicalEstate = request.app.state.estate
    account = _account(request, estate)
    ids = set(body.get("savingsPlanIds") or [])
    arns = set(body.get("savingsPlanArns") or [])
    states = set(body.get("states") or [])
    plans = []
    for commitment in read_api.aws_savings_plans(estate):
        if commitment.scope_id != account:
            continue
        record = read_api.savings_plan_record(commitment, estate.sim_now, estate.currency)
        if ids and record["savingsPlanId"] not in ids:
            continue
        if arns and record["savingsPlanArn"] not in arns:
            continue
        if states and record["state"] not in states:
            continue
        plans.append(record)
    return JSONResponse({"savingsPlans": plans})
