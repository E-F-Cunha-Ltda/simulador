"""Golden tests for the seven AWS read-API surfaces closed by FEAT-002.

Each rendered artifact is confronted with its spec (``check_artifact``) and with the facts the
estate carries. The specs are cited literally, as ``report.golden_gaps`` requires:

* iam-list-users.schema.json
* iam-get-login-profile.schema.json
* iam-list-mfa-devices.schema.json
* eks-describe-nodegroup.schema.json
* eks-describe-addon.schema.json
* savingsplans-describe-savings-plans.schema.json
* s3-get-bucket-location.schema.json
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from tools.synthetic_clouds.fidelity import matrix
from tools.synthetic_clouds.fidelity.checker import check_artifact, is_faithful
from tools.synthetic_clouds.fidelity.spec import load_spec
from tools.synthetic_clouds.generate.estate_builder import build_estate
from tools.synthetic_clouds.model.estate import CanonicalEstate
from tools.synthetic_clouds.render import _aws_read_api as api
from tools.synthetic_clouds.render import aws_read_api as mod
from tools.synthetic_clouds.render.base import registered_names

_SPECS = Path(__file__).resolve().parents[3] / "specs" / "aws"

#: (surface slug, renderer class, renderer name, response file)
CASES = (
    ("iam-list-users", mod.IamListUsersRenderer, "list-users-response.json"),
    ("iam-get-login-profile", mod.IamGetLoginProfileRenderer, "get-login-profile-response.json"),
    ("iam-list-mfa-devices", mod.IamListMfaDevicesRenderer, "list-mfa-devices-response.json"),
    ("eks-describe-nodegroup", mod.EksDescribeNodegroupRenderer, "describe-nodegroup-response.json"),
    ("eks-describe-addon", mod.EksDescribeAddonRenderer, "describe-addon-response.json"),
    (
        "savingsplans-describe-savings-plans",
        mod.SavingsPlansDescribeSavingsPlansRenderer,
        "describe-savings-plans-response.json",
    ),
    ("s3-get-bucket-location", mod.S3GetBucketLocationRenderer, "get-bucket-location-response.json"),
)


@pytest.fixture(scope="module")
def estate() -> CanonicalEstate:
    return build_estate(seed=123, profile="small", currency="USD")


@pytest.fixture(scope="module")
def delivered(estate: CanonicalEstate, tmp_path_factory: pytest.TempPathFactory) -> Path:
    out = tmp_path_factory.mktemp("aws_read_api")
    for _slug, renderer, _file in CASES:
        renderer().render(estate, out)
    return out


def _records(delivered: Path, renderer_name: str, response: str) -> list[dict[str, Any]]:
    loaded = json.loads((delivered / renderer_name / response).read_text(encoding="utf-8"))
    assert isinstance(loaded, list)
    return loaded


@pytest.mark.parametrize(("slug", "renderer", "response"), CASES)
def test_surface_is_registered_and_artifact_matches_spec(
    slug: str, renderer: Any, response: str, delivered: Path
) -> None:
    surface = f"aws/{slug}"
    coverage = matrix.coverage_for(surface)
    assert coverage is not None
    assert coverage.renderer == renderer.name
    assert renderer.name in registered_names()
    spec = load_spec(_SPECS / f"{slug}.schema.json")
    path = delivered / renderer.name / response
    findings = check_artifact(spec, path)
    assert is_faithful(findings), findings
    records = _records(delivered, renderer.name, response)
    documented = {c.name for c in spec.columns if c.belongs_to_schema}
    for record in records:
        assert set(record) <= documented


@pytest.mark.parametrize(("slug", "renderer", "response"), CASES)
def test_unverified_members_never_reach_the_artifact(
    slug: str, renderer: Any, response: str, delivered: Path
) -> None:
    spec = load_spec(_SPECS / f"{slug}.schema.json")
    forbidden = set(spec.unverified)
    for record in _records(delivered, renderer.name, response):
        assert not (forbidden & set(record))


def test_list_users_are_the_credential_report_users(estate: CanonicalEstate, delivered: Path) -> None:
    records = _records(delivered, "iam_list_users", "list-users-response.json")
    expected = {user.arn for posture in estate.aws_identity_postures for user in posture.users}
    assert expected
    assert {r["Arn"] for r in records} == expected


def test_login_profile_only_for_console_users(estate: CanonicalEstate, delivered: Path) -> None:
    records = _records(delivered, "iam_get_login_profile", "get-login-profile-response.json")
    console = {u.user_name for p in estate.aws_identity_postures for u in p.users if u.password_enabled}
    assert {r["UserName"] for r in records} == console
    assert any(not u.password_enabled for p in estate.aws_identity_postures for u in p.users)


def test_mfa_devices_follow_mfa_active(estate: CanonicalEstate, delivered: Path) -> None:
    records = _records(delivered, "iam_list_mfa_devices", "list-mfa-devices-response.json")
    with_mfa = [u.user_name for p in estate.aws_identity_postures for u in p.users if u.mfa_active]
    assert sorted(r["UserName"] for r in records) == sorted(with_mfa)


def test_nodegroup_and_addons_cover_every_cluster(estate: CanonicalEstate, delivered: Path) -> None:
    clusters = api.eks_clusters(estate)
    assert clusters
    ngs = _records(delivered, "eks_describe_nodegroup", "describe-nodegroup-response.json")
    addons = _records(delivered, "eks_describe_addon", "describe-addon-response.json")
    assert len(ngs) == len(clusters)
    assert len(addons) == len(clusters) * len(api.EKS_DEFAULT_ADDONS)
    assert {a["addonName"] for a in addons} == set(api.EKS_DEFAULT_ADDONS)
    # ``subnets`` is the subnet of the cluster's own network segment (the estate's relation).
    segments = api.segments_by_resource(estate)
    for cluster, ng in zip(clusters, ngs, strict=True):
        assert ng["subnets"] == [segments[cluster.identity.uuid].subnet_id]
        assert ng["subnets"][0].startswith("subnet-")


def test_savings_plan_arn_matches_the_documented_pattern(estate: CanonicalEstate, delivered: Path) -> None:
    import re

    pattern = re.compile(
        r"^arn:aws:[a-z]+:([a-z]{2}-[a-z]+-\d{1}|):(\d{12}):savingsplan/"
        r"([0-9a-f]{8}-[0-9a-f]{4}-[1-5][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12})$"
    )
    records = _records(
        delivered, "savingsplans_describe_savings_plans", "describe-savings-plans-response.json"
    )
    assert len(records) == len(api.aws_savings_plans(estate)) > 0
    for record in records:
        assert pattern.match(record["savingsPlanArn"]), record
        assert record["state"] == "active"
        assert record["currency"] == "USD"
        # Compute: a spend commitment with no family and no region (``Commitment.plan_type``).
        assert record["savingsPlanType"] == "Compute"


def test_location_constraint_is_null_only_for_us_east_1(estate: CanonicalEstate, delivered: Path) -> None:
    records = _records(delivered, "s3_get_bucket_location", "get-bucket-location-response.json")
    postures = api.bucket_postures(estate)
    assert len(records) == len(postures) > 0
    for record, posture in zip(records, postures, strict=True):
        expected = None if posture.region_id == "us-east-1" else posture.region_id
        assert record["LocationConstraint"] == expected
