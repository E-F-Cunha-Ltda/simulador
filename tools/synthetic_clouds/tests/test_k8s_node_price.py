"""The EKS node price is the AWS Price List public on-demand price (t3.medium, us-east-1)."""
from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path

from tools.synthetic_clouds.tests.k8s_content_support import content_for

ROOT = Path(__file__).resolve().parents[3]
SPEC = ROOT / "specs" / "k8s-cluster" / "cluster-content.aws.contract.json"
FIXTURES = ROOT / "emulators" / "k8s-sim" / "k8s_sim" / "fixtures"


def test_aws_contract_records_the_official_t3_medium_price_source() -> None:
    node = json.loads(SPEC.read_text(encoding="utf-8"))["pricing"]["eks_node"]
    assert node["instance_type"] == "t3.medium"
    assert node["region"] == "us-east-1"
    assert node["operating_system"] == "Linux"
    assert node["tenancy"] == "Shared"
    assert node["pre_installed_sw"] == "NA"
    assert node["capacitystatus"] == "Used"
    assert node["term_type"] == "OnDemand"
    assert node["unit"] == "Hrs"
    assert Decimal(node["price_usd_per_hour"]) == Decimal("0.0416")
    assert node["source_url"].startswith(
        "https://pricing.us-east-1.amazonaws.com/offers/v1.0/aws/AmazonEC2/current/us-east-1/"
    )
    assert node["consulted_at"] == "2026-12-16"


def test_generated_eks_content_carries_the_price_list_price() -> None:
    assert Decimal(content_for("aws").unit_price_usd_per_node_hour) == Decimal("0.0416")


def test_published_k8s_fixtures_carry_the_price_list_price() -> None:
    content = json.loads((FIXTURES / "cluster_content.aws.json").read_text(encoding="utf-8"))
    assert content["unit_price_usd_per_node_hour"] == "0.041600"
    assert {day["unit_price"] for day in content["cost_days"]} == {"0.041600"}
    metrics = json.loads((FIXTURES / "karpenter_metrics.aws.json").read_text(encoding="utf-8"))
    assert {offering["price"] for offering in metrics["offerings"]} == {0.0416}
