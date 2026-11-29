"""The SNS projection: ``ListTopics`` over the estate's ``sns_topic`` resources.

Official shape: ``Topics[].TopicArn`` and ``NextToken``
(https://docs.aws.amazon.com/sns/latest/api/API_ListTopics.html, https://docs.aws.amazon.com/sns/latest/api/API_Topic.html,
consulted 2026-11-28). A topic's ARN is ``arn:aws:sns:<region>:<account>:<TopicName>``; the name is
also the ``TopicName`` CloudWatch dimension. Nothing else is published by ``ListTopics``.
"""
from __future__ import annotations

from typing import Any

from tools.synthetic_clouds.model.estate import CanonicalEstate

from aws_sim import arns, scope
from aws_sim.request_scope import RequestScope


def topics(estate: CanonicalEstate, request_scope: RequestScope) -> tuple[dict[str, Any], ...]:
    """The topics the request's account owns in its region, ordered by ARN."""
    index = scope.resource_index(estate)
    rows = []
    for profile in estate.aws_sns_topics:
        resource = index.get(profile.resource_uuid)
        if resource is None or not request_scope.admits(resource):
            continue
        rows.append({"TopicArn": arns.resource_arn(resource)})
    return tuple(sorted(rows, key=lambda row: str(row["TopicArn"])))