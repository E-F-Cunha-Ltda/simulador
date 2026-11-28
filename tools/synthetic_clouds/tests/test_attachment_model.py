"""O anexo de disco e o tipo do Savings Plan: o estado os afirma onde pode, e o gate o confere.

``DiskProfile`` (``model/attachment.py``) so existe para o disco que tem instancia candidata
na mesma conta e regiao; ``Commitment.plan_type`` e ``Compute`` so para o plano da AWS.
"""
from __future__ import annotations

from dataclasses import replace

import pytest

from tools.synthetic_clouds.generate.estate_builder import build_estate
from tools.synthetic_clouds.model.estate import CanonicalEstate
from tools.synthetic_clouds.validate import integrity


@pytest.fixture(scope="module")
def estate() -> CanonicalEstate:
    return build_estate(seed=123, profile="small", currency="USD")


def test_disk_profiles_exist_only_where_an_instance_shares_the_region(estate: CanonicalEstate) -> None:
    """AWS volumes and Azure disks sit in other regions than the instances: no profile, no claim."""
    by_uuid = {r.identity.uuid: r for r in estate.resources}
    assert {profile.provider for profile in estate.disk_profiles} == {"gcp"}
    assert len(estate.disk_profiles) == sum(r.resource_type == "persistent_disk" for r in estate.resources)
    for profile in estate.disk_profiles:
        disk = by_uuid[profile.resource_uuid]
        assert disk.resource_type == "persistent_disk"
        assert profile.size_gb in (20, 100, 500)
        if profile.instance_uuid is not None:
            instance = by_uuid[profile.instance_uuid]
            assert instance.resource_type == "compute_instance"
            assert (instance.parent_scope_id, instance.region_id) == (disk.parent_scope_id, disk.region_id)
    attached = [p for p in estate.disk_profiles if p.instance_uuid is not None]
    assert attached and len(attached) < len(estate.disk_profiles), "both states are exercised"


def test_disk_profiles_are_deterministic_for_a_seed(estate: CanonicalEstate) -> None:
    again = build_estate(seed=123, profile="small", currency="USD")
    assert again.disk_profiles == estate.disk_profiles
    assert build_estate(seed=124, profile="small", currency="USD").disk_profiles != estate.disk_profiles


def test_the_gate_refuses_an_attachment_across_regions(estate: CanonicalEstate) -> None:
    attached = next(p for p in estate.disk_profiles if p.instance_uuid is not None)
    by_uuid = {r.identity.uuid: r for r in estate.resources}
    disk = by_uuid[attached.resource_uuid]
    foreign = next(
        r
        for r in estate.resources
        if r.resource_type == "compute_instance"
        and (r.parent_scope_id, r.region_id) != (disk.parent_scope_id, disk.region_id)
    )
    broken = replace(
        estate,
        disk_profiles=(replace(attached, instance_uuid=foreign.identity.uuid),),
    )
    with pytest.raises(integrity.IntegrityError, match="outro escopo/regiao"):
        integrity.check_no_orphans(broken)
    orphan = replace(estate, disk_profiles=(replace(attached, resource_uuid="missing"),))
    with pytest.raises(integrity.IntegrityError, match="orphan disk profile"):
        integrity.check_no_orphans(orphan)


def test_only_the_aws_savings_plan_carries_a_plan_type(estate: CanonicalEstate) -> None:
    for commitment in estate.commitments:
        if commitment.identity.provider == "aws":
            assert commitment.kind == "savings_plan"
            assert commitment.plan_type == "Compute"
        else:
            assert commitment.plan_type is None
