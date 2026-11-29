"""CloudWatch Logs over the AWS JSON-1.1 protocol (Phase 3, Block 4): ``DescribeLogGroups`` and ``FilterLogEvents``.

Target prefix ``Logs_20140328`` (read from the botocore model). Answers are scoped to the account and region of the SigV4
credential. Errors: ``InvalidParameterException`` and ``ResourceNotFoundException`` (HTTP 400), the ones the pages list.
The projection (:mod:`aws_sim.projections.logs`) documents the data and what is not served.
"""
from __future__ import annotations

from typing import Any

from tools.synthetic_clouds.model.estate import CanonicalEstate

from aws_sim import json_wire
from aws_sim.json_wire import JsonApiError
from aws_sim.projections import logs
from aws_sim.request_scope import RequestScope

WIRE = json_wire.JsonWire("logs")
#: Told apart by ``api.app`` so the request's SigV4 scope reaches ``render``.
SCOPED = True
_ACTIONS: frozenset[str] = frozenset({"DescribeLogGroups", "FilterLogEvents"})


def supported_actions() -> tuple[str, ...]:
    return tuple(sorted(_ACTIONS))


def dispatch(
    estate: CanonicalEstate, operation: str, body: dict[str, Any], request_scope: RequestScope | None = None
) -> dict[str, Any]:
    """Answer one CloudWatch Logs request, returning the result dict."""
    try:
        if operation == "DescribeLogGroups":
            return logs.describe_log_groups(estate, request_scope, body)
        if operation == "FilterLogEvents":
            return logs.filter_log_events(estate, request_scope, body)
    except logs.InvalidParameter as exc:
        raise JsonApiError("InvalidParameterException", str(exc)) from exc
    except logs.ResourceNotFound as exc:
        raise JsonApiError("ResourceNotFoundException", str(exc)) from exc
    raise JsonApiError(
        "UnknownOperationException",
        f"Operation {operation} is not served by the CloudWatch Logs simulator. Supported: {', '.join(supported_actions())}.",
    )


def render(
    estate: CanonicalEstate, target: str | None, body: dict[str, Any], request_scope: RequestScope | None = None
) -> str:
    """Render the JSON body for an ``X-Amz-Target`` request."""
    operation = WIRE.operation_for_target(target)
    if operation is None:
        raise JsonApiError("UnknownOperationException", f"Target {target!r} is not served.")
    return WIRE.render_result(dispatch(estate, operation, body, request_scope))
