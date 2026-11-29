"""ELBv2 over the Query protocol: ``DescribeLoadBalancers``, ``DescribeTags``,
``DescribeTargetGroups`` and ``DescribeTargetHealth``.

Both wire operations FinOps ALB collector calls (``resources (modulo do consumidor)``).
The collector asks for the balancers, then asks for their tags one ARN at a time, so the
two answers must agree — they do, because both project the same estate rows.

Only two list filters exist and both are honored (``Names``, ``LoadBalancerArns``):
silently ignoring a filter would answer a narrow question with a wide result and look
like success.
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Mapping
from typing import Any

from tools.synthetic_clouds.model.estate import CanonicalEstate

from aws_sim import query_xml
from aws_sim.api.cloudformation import (
    CODE_INVALID_ACTION,
    CODE_INVALID_PARAMETER,
    CODE_MISSING_PARAMETER,
    AwsApiError,
)
from aws_sim.projections import elbv2

#: Documented ELBv2 error code (HTTP 400) for an ARN that names no target group.
CODE_TARGET_GROUP_NOT_FOUND = "TargetGroupNotFound"
WIRE = query_xml.ELBV2

_ACTIONS: frozenset[str] = frozenset(
    {"DescribeLoadBalancers", "DescribeTags", "DescribeTargetGroups", "DescribeTargetHealth"}
)

#: Query-protocol lists are ``<Name>.member.<n>`` (they are not flattened in the ELBv2
#: model, which botocore's own serializer confirms).
_MEMBER_KEY = re.compile(r"^(?P<name>[A-Za-z]+)\.member\.(?P<index>\d+)$")


def supported_actions() -> tuple[str, ...]:
    """The actions this slice answers, sorted. Used by tests and by ``InvalidAction``."""
    return tuple(sorted(_ACTIONS))


def _members(form: Mapping[str, str], name: str) -> tuple[str, ...]:
    """Read one Query-protocol list parameter, in the order the client sent it."""
    indexed: list[tuple[int, str]] = []
    for key, value in form.items():
        match = _MEMBER_KEY.match(key)
        if match is not None and match.group("name") == name:
            indexed.append((int(match.group("index")), value.strip()))
    return tuple(value for _, value in sorted(indexed) if value)


def dispatch_form(estate: CanonicalEstate, region: str, form: Mapping[str, str]) -> str:
    """Answer one ELBv2 Query-protocol request, returning the XML body."""
    action = form.get("Action", "").strip()
    if not action:
        raise AwsApiError(CODE_MISSING_PARAMETER, "Action is required.")

    version = form.get("Version", "").strip()
    if version != WIRE.api_version():
        raise AwsApiError(
            CODE_INVALID_PARAMETER,
            f"Version {version!r} is not supported; expected {WIRE.api_version()!r}.",
        )

    if action == "DescribeLoadBalancers":
        result = _describe_load_balancers(estate, form)
    elif action == "DescribeTags":
        result = _describe_tags(estate, form)
    elif action == "DescribeTargetGroups":
        result = _describe_target_groups(estate, form)
    elif action == "DescribeTargetHealth":
        result = _describe_target_health(estate, form)
    else:
        raise AwsApiError(
            CODE_INVALID_ACTION,
            f"Action {action} is not served by the ELBv2 simulator. Supported: {', '.join(supported_actions())}.",
        )

    return WIRE.render_result(action, result, f"synth-{uuid.uuid4().hex[:8]}")


def _describe_load_balancers(estate: CanonicalEstate, form: Mapping[str, str]) -> dict[str, Any]:
    """``DescribeLoadBalancers``, filtered by the ARNs or names the caller named."""
    arns = _members(form, "LoadBalancerArns")
    names = _members(form, "Names")
    rows: list[dict[str, Any]] = list(elbv2.load_balancers(estate))
    if arns:
        rows = [row for row in rows if row["LoadBalancerArn"] in arns]
    if names:
        rows = [row for row in rows if row["LoadBalancerName"] in names]
    return {"LoadBalancers": rows}


def _describe_tags(estate: CanonicalEstate, form: Mapping[str, str]) -> dict[str, Any]:
    """``DescribeTags`` for the requested ARNs.

    ``ResourceArns`` is required by the real service and by this one: without it the
    operation has no question to answer, and "every balancer's tags" is not what the
    caller asked for.
    """
    arns = _members(form, "ResourceArns")
    if not arns:
        raise AwsApiError(CODE_MISSING_PARAMETER, "ResourceArns is required for this operation.")
    return {"TagDescriptions": list(elbv2.tag_descriptions(estate, arns))}


def _describe_target_groups(estate: CanonicalEstate, form: Mapping[str, str]) -> dict[str, Any]:
    """``DescribeTargetGroups``, narrowed by ``LoadBalancerArn``, ``TargetGroupArns`` or ``Names``.

    Each filter is honored (the real service accepts one of the three per call; combining them
    narrows further here, which is a subset of what it would answer).
    """
    balancer_arn = form.get("LoadBalancerArn", "").strip()
    group_arns = _members(form, "TargetGroupArns")
    names = _members(form, "Names")
    rows: list[dict[str, Any]] = list(elbv2.target_groups(estate))
    if balancer_arn:
        rows = [row for row in rows if balancer_arn in row["LoadBalancerArns"]]
    if group_arns:
        rows = [row for row in rows if row["TargetGroupArn"] in group_arns]
    if names:
        rows = [row for row in rows if row["TargetGroupName"] in names]
    return {"TargetGroups": rows}


def _describe_target_health(estate: CanonicalEstate, form: Mapping[str, str]) -> dict[str, Any]:
    """``DescribeTargetHealth`` of one target group; ``TargetGroupNotFound`` for an unknown ARN."""
    group_arn = form.get("TargetGroupArn", "").strip()
    if not group_arn:
        raise AwsApiError(CODE_MISSING_PARAMETER, "TargetGroupArn is required for this operation.")
    targets = [
        value.strip() for key, value in form.items() if re.match(r"^Targets\.member\.\d+\.Id$", key) and value.strip()
    ]
    rows = elbv2.target_health(estate, group_arn, targets or None)
    if rows is None:
        raise AwsApiError(CODE_TARGET_GROUP_NOT_FOUND, "One or more target groups not found")
    return {"TargetHealthDescriptions": list(rows)}