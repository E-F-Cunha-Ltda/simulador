"""SNS over the Query protocol: ``ListTopics``.

Documented behaviour (https://docs.aws.amazon.com/sns/latest/api/API_ListTopics.html, consulted
2026-11-28): "up to 100" topics per call and a ``NextToken`` when more remain. Scoped to the account
and region of the SigV4 credential (``request_scope``).
"""
from __future__ import annotations

import uuid
from collections.abc import Mapping

from tools.synthetic_clouds.model.estate import CanonicalEstate

from aws_sim import paging, query_xml
from aws_sim.api.cloudformation import (
    CODE_INVALID_ACTION,
    CODE_INVALID_PARAMETER,
    CODE_MISSING_PARAMETER,
    AwsApiError,
)
from aws_sim.projections import sns
from aws_sim.request_scope import RequestScope

WIRE = query_xml.SNS
#: SNS's own code for a malformed request member (HTTP 400).
CODE_SNS_INVALID_PARAMETER = "InvalidParameter"
PAGE_SIZE = 100
_ACTIONS: frozenset[str] = frozenset({"ListTopics"})


def supported_actions() -> tuple[str, ...]:
    return tuple(sorted(_ACTIONS))


def dispatch_form(
    estate: CanonicalEstate,
    region: str,
    form: Mapping[str, str],
    *,
    request_scope: RequestScope,
    page_size: int = PAGE_SIZE,
) -> str:
    """Answer one SNS Query-protocol request, returning the XML body."""
    action = form.get("Action", "").strip()
    if not action:
        raise AwsApiError(CODE_MISSING_PARAMETER, "Action is required.")
    if form.get("Version", "").strip() != WIRE.api_version():
        raise AwsApiError(
            CODE_INVALID_PARAMETER,
            f"Version {form.get('Version')!r} is not supported; expected {WIRE.api_version()!r}.",
        )
    if action not in _ACTIONS:
        raise AwsApiError(
            CODE_INVALID_ACTION,
            f"Action {action} is not served by the SNS simulator. Supported: {', '.join(supported_actions())}.",
        )
    try:
        chunk, token = paging.page(sns.topics(estate, request_scope), page_size, form.get("NextToken", "").strip() or None)
    except paging.InvalidToken as exc:
        raise AwsApiError(CODE_SNS_INVALID_PARAMETER, "Invalid parameter: NextToken") from exc
    result: dict[str, object] = {"Topics": chunk}
    if token is not None:
        result["NextToken"] = token
    return WIRE.render_result(action, result, f"synth-{uuid.uuid4().hex[:8]}")