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
    """Every disk type is placed with its instance type; a profile always names a same-region partner."""
    by_uuid = {r.identity.uuid: r for r in estate.resources}
    disk_types = {"aws": "ebs_volume", "azure": "managed_disk", "gcp": "persistent_disk"}
    instance_types = {"aws": "ec2_instance", "azure": "virtual_machine", "gcp": "compute_instance"}
    assert {profile.provider for profile in estate.disk_profiles} == set(disk_types)
    for provider, disk_type in disk_types.items():
        profiled = [p for p in estate.disk_profiles if p.provider == provider]
        assert len(profiled) == sum(r.resource_type == disk_type for r in estate.resources if r.identity.provider == provider)
        attached = [p for p in profiled if p.instance_uuid is not None]
        assert attached and len(attached) < len(profiled), f"{provider}: both states are exercised"
        for profile in profiled:
            disk = by_uuid[profile.resource_uuid]
            assert disk.resource_type == disk_type
            if provider == "azure":
                assert profile.size_gb is None
            else:
                assert profile.size_gb in (20, 100, 500)
            if profile.instance_uuid is not None:
                instance = by_uuid[profile.instance_uuid]
                assert instance.resource_type == instance_types[provider]
                assert (instance.parent_scope_id, instance.region_id) == (disk.parent_scope_id, disk.region_id)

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
        if commitment.identity.provider == "aws" and commitment.kind == "savings_plan":
            assert commitment.plan_type == "Compute"
        else:
            # A Reserved Instance (kind ``reservation``) is not a Savings Plan: no plan type.
            assert commitment.plan_type is None

def test_public_ip_profiles_bind_to_a_vm_of_the_same_subscription_and_region(estate: CanonicalEstate) -> None:
    by_uuid = {r.identity.uuid: r for r in estate.resources}
    ips = [r for r in estate.resources if r.resource_type == "public_ip"]
    assert ips and len(estate.public_ip_profiles) == len(ips)
    assert all(by_uuid[p.resource_uuid].resource_type == "public_ip" for p in estate.public_ip_profiles)
    for profile in estate.public_ip_profiles:
        assert profile.address.startswith(("198.18.", "198.19."))
        if profile.instance_uuid is not None:
            ip, vm = by_uuid[profile.resource_uuid], by_uuid[profile.instance_uuid]
            assert vm.resource_type == "virtual_machine"
            assert (vm.parent_scope_id, vm.region_id) == (ip.parent_scope_id, ip.region_id)
    assert len({p.address for p in estate.public_ip_profiles}) == len(estate.public_ip_profiles)
    attached = [p for p in estate.public_ip_profiles if p.instance_uuid is not None]
    assert attached and len(attached) < len(estate.public_ip_profiles)
    nic_resources = {i.resource_uuid for i in estate.network_interfaces}
    assert all(p.instance_uuid in nic_resources for p in attached), "a bound IP names a VM that has a NIC"


def test_the_gate_refuses_a_public_ip_bound_across_regions(estate: CanonicalEstate) -> None:
    attached = next(p for p in estate.public_ip_profiles if p.instance_uuid is not None)
    by_uuid = {r.identity.uuid: r for r in estate.resources}
    ip = by_uuid[attached.resource_uuid]
    foreign = next(
        r
        for r in estate.resources
        if r.resource_type == "virtual_machine" and (r.parent_scope_id, r.region_id) != (ip.parent_scope_id, ip.region_id)
    )
    broken = replace(estate, public_ip_profiles=(replace(attached, instance_uuid=foreign.identity.uuid),))
    with pytest.raises(integrity.IntegrityError, match="outro escopo/regiao"):
        integrity.check_no_orphans(broken)


def test_sql_profiles_use_documented_values_and_are_deterministic(estate: CanonicalEstate) -> None:
    sql = [r for r in estate.resources if r.resource_type == "cloud_sql"]
    assert sql and len(estate.sql_profiles) == len(sql)
    assert {p.database_version for p in estate.sql_profiles} <= {"MYSQL_5_7", "MYSQL_8_0", "MYSQL_8_4"}
    assert len({p.database_version for p in estate.sql_profiles}) >= 2
    assert {p.tier for p in estate.sql_profiles} == {"db-custom-1-3840"}
    again = build_estate(seed=123, profile="small", currency="USD")
    assert again.sql_profiles == estate.sql_profiles


def test_azure_reservations_reserve_the_subscriptions_vms(estate: CanonicalEstate) -> None:
    vms: dict[tuple[str, str], int] = {}
    for r in estate.resources:
        if r.resource_type == "virtual_machine":
            vms[(r.parent_scope_id, r.sku_id)] = vms.get((r.parent_scope_id, r.sku_id), 0) + 1
    assert {(r.scope_id, r.sku_id): r.quantity for r in estate.azure_reservations} == vms
    for reservation in estate.azure_reservations:
        assert reservation.term in {"P1Y", "P3Y"}
        assert reservation.effective_date < reservation.expiry_date
        assert reservation.expiry_date.year - reservation.effective_date.year == int(reservation.term[1])
    assert len({r.reservation_uuid for r in estate.azure_reservations}) == len(estate.azure_reservations)


def test_eks_nodegroup_profiles_are_the_ec2_instances_of_the_clusters_account_and_region(estate: CanonicalEstate) -> None:
    by_uuid = {r.identity.uuid: r for r in estate.resources}
    assert estate.eks_nodegroup_profiles
    for profile in estate.eks_nodegroup_profiles:
        cluster = by_uuid[profile.resource_uuid]
        assert cluster.resource_type == "eks_cluster"
        members = [
            r
            for r in estate.resources
            if r.resource_type == "ec2_instance" and (r.parent_scope_id, r.region_id) == (cluster.parent_scope_id, cluster.region_id)
        ]
        assert profile.size == len(members) > 0
        assert profile.instance_types == tuple(sorted(profile.instance_types))


def test_dependent_types_share_the_region_of_the_type_they_attach_to(estate: CanonicalEstate) -> None:
    pairs = {"ebs_volume": "ec2_instance", "managed_disk": "virtual_machine", "public_ip": "virtual_machine"}
    regions: dict[tuple[str, str], set[str]] = {}
    for r in estate.resources:
        regions.setdefault((r.parent_scope_id, r.resource_type), set()).add(r.region_id)
    for dependent, partner in pairs.items():
        for (scope, rtype), found in regions.items():
            if rtype == dependent:
                assert found <= regions[(scope, partner)], f"{dependent} outside the {partner} regions in {scope}"
