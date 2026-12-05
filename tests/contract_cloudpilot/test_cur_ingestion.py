"""Decision 4 (2026-12-04): CloudPilot's AWS account in HML points ``endpoint_url`` at aws-sim, so the CUR must be in
aws-sim's S3 store. The legacy CUR is published there by the generator's REAL deliverer (``_stack.deliver_cur``,
``deliver.surfaces_delivery.deliver_aws_surface``), and CloudPilot's REAL ingestion reader and parser read it back
through the account's own client (``cur_ingestion.s3_reader.CurS3Reader`` + ``parser``)."""

from __future__ import annotations

import json
from decimal import Decimal
from typing import Any

import pytest

from . import _expected, _stack
from .conftest import Contract


@pytest.fixture(scope="module")
def cur(contract: Contract) -> tuple[list[Any], list[Any]]:
    from sqlalchemy import select

    from app.models.cloud_account import CloudAccount
    from app.services.cur_ingestion.parser import parse_cur_bytes, parse_cur_cost_dataframe_with_resources
    from app.services.cur_ingestion.s3_reader import CurS3Reader
    from app.services.providers.aws.credential_bridge import get_aws_client_for_account

    async def go(db: Any) -> tuple[list[Any], list[Any]]:
        import asyncio

        account = (await db.execute(select(CloudAccount).where(CloudAccount.id == contract.seed.accounts["aws"]))).scalar_one()
        reader = CurS3Reader(await get_aws_client_for_account(account, db), _stack.AWS_BUCKET)
        groups = await asyncio.to_thread(reader.discover, "cur-legacy", _stack.AWS_CUR_EXPORT)
        frames = []
        for group in groups:
            for key in group.keys:
                frames.append(parse_cur_bytes(await asyncio.to_thread(reader.download, key), key))
        rows = [row for frame in frames for row in parse_cur_cost_dataframe_with_resources(frame)]
        return groups, rows

    return contract.run(go)


def test_the_delivered_cur_is_read_through_the_account_endpoint(contract: Contract, cur: tuple[list[Any], list[Any]]) -> None:
    groups, rows = cur
    assert groups, "no CUR execution discovered under cur-legacy/<export>"
    cluster = contract.bundles["aws"]["content"]["identity"]["resource_uuid"]
    focus = json.loads((_stack.WORK / "billing" / "aws.json").read_text(encoding="utf-8"))
    expected = sum((Decimal(r["EffectiveCost"]) for r in focus if r["ChargePeriodStart"][:10] == _expected.AS_OF_DAY), Decimal(0))
    got = sum((r.effective_cost for r in rows if r.resource_id == cluster and r.charge_period_start.isoformat() == _expected.AS_OF_DAY), Decimal(0))
    assert abs(got - expected) < Decimal("0.000001"), (got, expected)


def test_documented_finding_the_legacy_cur_parser_drops_the_aws_cluster_tag(contract: Contract, cur: tuple[list[Any], list[Any]]) -> None:
    """FINDING A13 (asserted): cur_ingestion/parser.py reads legacy-CUR tags only from ``resourceTags/user:*``
    columns, so the AWS-generated ``resourceTags/aws:eks:cluster-name`` the CUR carries is dropped; the RESOURCE_TAG
    tier of cur_cluster_cost cannot match a cluster ingested from the legacy CUR (it falls to the account-scoped tier,
    which sums the whole account's EKS/EC2 cost). The FOCUS 1.2 ingestion keeps it (the overview test proves it)."""
    _groups, rows = cur
    cluster = contract.bundles["aws"]["content"]["identity"]["resource_uuid"]
    mine = [r for r in rows if r.resource_id == cluster]
    assert mine
    assert all("aws:eks:cluster-name" not in (r.tags or {}) for r in mine)
