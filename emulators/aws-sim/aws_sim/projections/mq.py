"""The Amazon MQ projection: ``ListBrokers`` over the estate's ``mq_broker`` resources.

Official shape (https://docs.aws.amazon.com/amazon-mq/latest/api-reference/rest-api-brokers.html,
consulted 2026-11-28): ``BrokerSummary`` has ``brokerArn``, ``brokerId``, ``brokerName``,
``brokerState``, ``created``, ``deploymentMode`` (required), ``engineType`` (required) and
``hostInstanceType``; ``ListBrokersOutput`` adds ``nextToken``. Every member is emitted except
``created`` for a broker the estate never billed (the earliest billed day is the only timestamp the
estate asserts). The broker id is a DERIVED ``b-<uuid>`` (``TODO-verificar``: AWS mints the real one).
"""
from __future__ import annotations

from typing import Any

from tools.synthetic_clouds.model.estate import CanonicalEstate

from aws_sim import arns, scope
from aws_sim.request_scope import RequestScope


def brokers(estate: CanonicalEstate, request_scope: RequestScope) -> tuple[dict[str, Any], ...]:
    """The broker summaries (wire member names) the request's account owns in its region, by name."""
    first_charge = scope.first_charge(estate)
    index = scope.resource_index(estate)
    rows = []
    for profile in estate.aws_mq_brokers:
        resource = index.get(profile.resource_uuid)
        if resource is None or not request_scope.admits(resource):
            continue
        row: dict[str, Any] = {
            "brokerArn": arns.resource_arn(resource),
            "brokerId": profile.broker_id,
            "brokerName": profile.broker_name,
            "brokerState": profile.broker_state,
            "deploymentMode": profile.deployment_mode,
            "engineType": profile.engine_type,
            "hostInstanceType": profile.host_instance_type,
        }
        created = first_charge.get(profile.resource_uuid)
        if created is not None:
            row["created"] = created.strftime("%Y-%m-%dT%H:%M:%S.000Z")
        rows.append(row)
    return tuple(sorted(rows, key=lambda row: str(row["brokerName"])))