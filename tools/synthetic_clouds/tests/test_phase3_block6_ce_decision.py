"""Phase 3, Block 6: why the Cost Explorer commitment reads stay ``DataUnavailableException``.

FEAT-006 asked whether ``GetSavingsPlansCoverage``, ``GetSavingsPlansUtilization`` and
``GetReservationUtilization`` can be answered from the estate with members that are documented
AND exactly derivable from its billing lines. These tests pin the estate facts that decide it
(official pages read 2026-11-29):

* https://docs.aws.amazon.com/aws-cost-management/latest/APIReference/API_GetSavingsPlansCoverage.html
* https://docs.aws.amazon.com/aws-cost-management/latest/APIReference/API_SavingsPlansUtilization.html
* https://docs.aws.amazon.com/aws-cost-management/latest/APIReference/API_ReservationAggregates.html
* https://docs.aws.amazon.com/savingsplans/latest/userguide/plan-types.html

If one of these facts changes (a real hourly commitment, eligible-only coverage, instance-hours
capped at the contracted hours), the decision is open again and a test here fails on purpose.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import date
from decimal import Decimal

import pytest

from tools.synthetic_clouds.fidelity import cloudpilot_reads as reads
from tools.synthetic_clouds.generate.estate_builder import build_estate
from tools.synthetic_clouds.model.commitments import Commitment
from tools.synthetic_clouds.model.estate import CanonicalEstate

_AWS = "Amazon Web Services"
#: The services a Compute Savings Plan applies to (plan-types page): EC2, Fargate and Lambda. Its note
#: says EKS charges, and every non-compute service (VPC, ELB, RDS ...), are not covered.
_COMPUTE_SP_SERVICES = frozenset(
    {"Amazon Elastic Compute Cloud", "AWS Fargate", "AWS Lambda", "Amazon Elastic Container Service"}
)
_ROWS = (
    "aws-ce-sp-coverage",
    "aws-ce-sp-utilization",
    "aws-ce-ri-utilization",
    "aws-ce-sp-recommendation",
    "aws-ce-ri-recommendation",
)


@pytest.fixture(scope="module")
def estate() -> CanonicalEstate:
    return build_estate(42, "small", "USD")


def _plans(estate: CanonicalEstate) -> dict[str, Commitment]:
    return {c.identity.uuid: c for c in estate.commitments if c.kind == "savings_plan" and c.plan_type}


def test_plan_commitment_is_far_larger_than_the_usage_it_covers(estate: CanonicalEstate) -> None:
    """``TotalCommitment`` would be the placeholder ``committed_amount``, ~200x the covered spend."""
    plans = _plans(estate)
    assert plans
    assert {c.committed_amount for c in plans.values()} == {Decimal("500.000000")}
    per_day: dict[tuple[str, date], Decimal] = defaultdict(Decimal)
    for line in estate.billing_lines:
        if line.service_provider_name == _AWS and line.commitment_discount_id in plans and line.charge_category == "Usage":
            per_day[(line.sub_account_id, line.charge_period_start.date())] += line.billed_cost
    assert per_day
    assert max(per_day.values()) < Decimal("500") * 24 / 50  # utilization would read under 2 %


def test_plan_coverage_marks_services_a_compute_plan_does_not_cover(estate: CanonicalEstate) -> None:
    """The estate flags VPC, ELB, EKS and RDS lines as covered; AWS would not, so coverage cannot be derived."""
    plans = _plans(estate)
    covered = {
        line.service_name
        for line in estate.billing_lines
        if line.service_provider_name == _AWS and line.commitment_discount_id in plans and line.charge_category == "Usage"
    }
    assert covered - _COMPUTE_SP_SERVICES
    assert "Amazon Virtual Private Cloud" in covered


def test_no_savings_plan_fee_or_negation_line_exists(estate: CanonicalEstate) -> None:
    """The only plan line is a one-unit ``Unused`` Purchase; there is no recurring-fee/negation pair."""
    lines = [line for line in estate.billing_lines if line.service_name == "AWS Savings Plans"]
    # The base build has none; the scenario emitters (the aws-sim estate) add the Unused one.
    assert {(line.charge_category, line.commitment_discount_status, line.pricing_quantity) for line in lines} <= {
        ("Purchase", "Unused", Decimal("1.000000"))
    }


def test_reserved_instance_hours_can_exceed_the_purchased_hours(estate: CanonicalEstate) -> None:
    """``TotalActualHours`` > ``PurchasedHours`` (``UnusedHours`` negative) on some reservation-day."""
    assert estate.aws_reservations
    hours: dict[tuple[str, date], Decimal] = defaultdict(Decimal)
    for line in estate.billing_lines:
        if line.service_provider_name == _AWS and line.resource_uuid and line.charge_category == "Usage" and line.pricing_unit == "Hours":
            hours[(line.resource_uuid, line.charge_period_start.date())] += line.pricing_quantity
    exceeded = False
    for reservation in estate.aws_reservations:
        for (uuid, _day), actual in hours.items():
            if uuid in reservation.resource_uuids and actual > 24:
                exceeded = True
    assert exceeded


def test_the_five_rows_stay_partial_and_name_the_block_decision() -> None:
    by_id = {read.id: read for read in reads.READS}
    for row in _ROWS:
        assert by_id[row].status == "partial"
        assert "Bloco 6" in by_id[row].note_pt
        assert "Block 6" in by_id[row].note_en