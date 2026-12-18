"""Phase 3, Block 1: the estate extensions (route tables, AWS reservations, GCP regional commitments).

Three properties each new entity must hold, tested here for the entities the block added:

* **Deterministic** -- two builds of the same ``(seed, profile, currency)`` are identical.
* **Invariant** -- nothing that existed before moves. The digests below were taken on the commit
  the block branched from (``06134728``), over the resources, the billing lines and the commitments
  that existed then; the current estate, with the new lines and commitments filtered out, must hash
  to the same values. A change that shifted a seeded stream, an id or a pre-existing line fails here.
* **Bound** -- every new entity points at what the estate has (``validate/integrity``), and the
  integrity gate refuses a broken binding.
"""
from __future__ import annotations

import hashlib
from dataclasses import replace
from decimal import Decimal
from typing import Any

import pytest

from tools.synthetic_clouds.generate.estate_builder import build_estate
from tools.synthetic_clouds.model.estate import CanonicalEstate
from tools.synthetic_clouds.validate import integrity

#: (seed) -> (resources digest, pre-existing billing lines digest, pre-existing commitments digest),
#: measured on ``06134728`` (small profile, USD). SIM-K8S-F1 updated only the billing lines digest: the EKS node
#: t3.medium on-demand price moved from $0.1632/h to the AWS Price List $0.0416/h (resources and commitments unchanged).
#: SIM-K8S-F2 updated it again: the AKS node (Standard_D2s_v4, westeurope) moved from $0.192/h to the Azure
#: Retail Prices $0.115/h and the GKE node (e2-standard-2, southamerica-east1) from $0.134/h to the
#: published $0.1063704/h (resources and commitments unchanged).
# K8S-FINAL (2026-12-18): the FR-D4 duplicate_billing_lines copies are retired from the estate.
# Proof that ONLY the billing lines index moved: for BOTH seeds the resources digest and the
# commitments digest are byte-identical to the previous baseline; only the lines digest changes
# (the ~2% :dup copies are gone). The 24h cap lives at the FOCUS ConsumedQuantity level (usage), not
# in the priced quantity, so pricing_quantity/commitment quantities are untouched.
_BASELINE = {
    42: (
        "3082dae8d4a779c64fe9aae46661a1d6eabad282871fe9cedeef95fc794e337c",
        "bbbd463c99c20474b03e3d4be9ab4e55921f1f7e482f6d02c33c34ac15dddf7d",
        "d6eba84120bf04b3da917fcd5b9af5cb5082ad4e691aed4ede24652d9bf4fba4",
    ),
    123: (
        "33d7b2bacf726284bf7be783f2e7d5321797eb994faa38496670b601938a5d43",
        "1587a08a527e9d6b9517efede42d539ca1f2d1026d26bb64eda84a09a66b7178",
        "ed18eb03409cdb266ae9652834c208842c6328f9a33c9fff16e756ddcf535f44",
    ),
}


def _digest(rows: list[str]) -> str:
    digest = hashlib.sha256()
    for row in rows:
        digest.update(row.encode())
        digest.update(b"\n")
    return digest.hexdigest()


@pytest.fixture(scope="module", params=sorted(_BASELINE))
def built(request: pytest.FixtureRequest) -> tuple[int, CanonicalEstate]:
    return int(request.param), build_estate(int(request.param), "small", "USD")


def test_two_builds_are_identical(built: tuple[int, CanonicalEstate]) -> None:
    seed, estate = built
    again = build_estate(seed, "small", "USD")
    assert again.aws_route_tables == estate.aws_route_tables
    assert again.aws_reservations == estate.aws_reservations
    assert again.gcp_region_commitments == estate.gcp_region_commitments
    assert again.commitments == estate.commitments
    assert again.billing_lines == estate.billing_lines


def test_nothing_that_existed_before_moves(built: tuple[int, CanonicalEstate]) -> None:
    seed, estate = built
    reservation_commitments = {c.identity.uuid for c in estate.commitments if c.kind == "reservation"}
    # Block 2 appended ElastiCache / MQ / SNS resources (and their lines): they are not what existed before.
    new_types = {"elasticache_cluster", "mq_broker", "sns_topic"}
    new_uuids = {r.identity.uuid for r in estate.resources if r.resource_type in new_types}
    resources = _digest(sorted(r.identity.uuid for r in estate.resources if r.identity.uuid not in new_uuids))
    lines = _digest(
        sorted(
            f"{line.line_id}|{line.billed_cost}|{line.effective_cost}|{line.charge_category}|"
            f"{line.commitment_discount_id}|{line.invoice_id}"
            for line in estate.billing_lines
            if line.commitment_discount_id not in reservation_commitments and line.resource_uuid not in new_uuids
        )
    )
    commitments = _digest(
        sorted(
            f"{c.identity.uuid}|{c.kind}|{c.scope_id}|{c.quantity}|{c.status}"
            for c in estate.commitments
            if c.kind != "reservation"
        )
    )
    assert (resources, lines, commitments) == _BASELINE[seed]


def test_the_new_entities_exist_and_are_bound(built: tuple[int, CanonicalEstate]) -> None:
    _seed, estate = built
    assert estate.aws_route_tables and estate.aws_reservations and estate.gcp_region_commitments
    integrity.check_no_orphans(estate)
    assert {r.service for r in estate.aws_reservations} == {"ec2", "rds"}
    # one main table per AWS VPC (segment), plus one custom table per NAT gateway
    vpcs = {s.segment_uuid for s in estate.network_segments if s.provider == "aws"}
    mains = [t for t in estate.aws_route_tables if t.is_main]
    assert {t.segment_uuid for t in mains} == vpcs and len(mains) == len(vpcs)
    nat = {r.identity.uuid for r in estate.resources if r.resource_type == "nat_gateway"}
    routed = {route.nat_gateway_uuid for t in estate.aws_route_tables for route in t.routes if route.nat_gateway_uuid}
    assert routed and routed <= nat
    assert all(len(t.routes) == 1 for t in mains)
    # ids have the AWS shape and are unique
    ids = [t.route_table_id for t in estate.aws_route_tables]
    assert len(set(ids)) == len(ids) and all(i.startswith("rtb-") and len(i) == 21 for i in ids)


def test_the_reservation_fee_lines_are_the_commitments_only_cost(built: tuple[int, CanonicalEstate]) -> None:
    _seed, estate = built
    commitments = {c.identity.uuid: c for c in estate.commitments if c.kind == "reservation"}
    by_reservation = {r.commitment_uuid: r for r in estate.aws_reservations}
    assert set(commitments) == set(by_reservation)
    days = (estate.sim_now - estate.sim_start).days + 1
    for uuid, reservation in by_reservation.items():
        lines = [line for line in estate.billing_lines if line.commitment_discount_id == uuid]
        assert len(lines) == days
        assert {line.charge_category for line in lines} == {"Purchase"}
        assert {line.sub_account_id for line in lines} == {reservation.scope_id}
        # the daily fee is the hourly recurring charge of every covered instance, for 24 hours
        assert {line.billed_cost for line in lines} == {
            (reservation.hourly_recurring_amount * reservation.count * 24).quantize(Decimal("0.000001"))
        }
        assert commitments[uuid].unit == "Hours" and commitments[uuid].plan_type is None


@pytest.mark.parametrize(
    ("field", "message"),
    [
        ("aws_route_tables", "segmento AWS inexistente"),
        ("aws_reservations", "commitment inexistente"),
        ("gcp_region_commitments", "instancia fora do projeto/regiao"),
    ],
)
def test_the_integrity_gate_refuses_a_broken_binding(
    built: tuple[int, CanonicalEstate], field: str, message: str
) -> None:
    _seed, estate = built
    row = getattr(estate, field)[0]
    breakers = {
        "aws_route_tables": {"segment_uuid": "missing"},
        "aws_reservations": {"commitment_uuid": "missing"},
        "gcp_region_commitments": {"region_id": "nowhere"},
    }
    broken_row = replace(row, **breakers[field])
    with pytest.raises(integrity.IntegrityError, match=message):
        changes: dict[str, Any] = {field: (broken_row, *getattr(estate, field)[1:])}
        integrity.check_no_orphans(replace(estate, **changes))