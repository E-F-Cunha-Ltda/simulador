"""The node prices are the published on-demand prices of the instance types the estate emits.

* **AWS** -- the Price List public price of the EKS node type (t3.medium, us-east-1).
* **Azure** -- the Retail Prices price of the AKS node type (Standard_D2s_v4, westeurope,
  Linux PAYG).
* **GCP** -- the on-demand price of the GKE node type (e2-standard-2, southamerica-east1).

Each one cites the official source it was read from, the date of the reading and the
meter/SKU it came from. The generator publishes that price: the contracted price of these
SKUs IS the published price (no invented discount on top of it), quantized to the FOCUS
6-dp the billing lines carry.
"""
from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path

from tools.synthetic_clouds.tests.k8s_content_support import content_for

ROOT = Path(__file__).resolve().parents[3]
FIXTURES = ROOT / "emulators" / "k8s-sim" / "k8s_sim" / "fixtures"
#: The contract of each cloud, by its path in the repository: the contract carries the
#: price and the official source it was read from.
CONTRACTS = {
    "aws": "specs/k8s-cluster/cluster-content.aws.contract.json",
    "azure": "specs/k8s-cluster/cluster-content.azure.contract.json",
    "gcp": "specs/k8s-cluster/cluster-content.gcp.contract.json",
}
#: The FOCUS precision the billing lines carry (estate_builder._q).
FOCUS_DP = Decimal("0.000001")


def _pricing(cloud: str) -> dict:
    document = json.loads((ROOT / CONTRACTS[cloud]).read_text(encoding="utf-8"))
    return document["pricing"]


def test_aws_contract_records_the_official_t3_medium_price_source() -> None:
    node = _pricing("aws")["eks_node"]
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


def test_azure_contract_records_the_official_d2s_v4_price_source() -> None:
    node = _pricing("azure")["aks_node"]
    assert node["instance_type"] == "Standard_D2s_v4"
    assert node["region"] == "westeurope"
    assert node["operating_system"] == "Linux"
    assert node["unit"] == "1 Hour"
    assert node["currency"] == "USD"
    assert Decimal(node["price_usd_per_hour"]) == Decimal("0.115")
    assert node["meter_id"] == "ee6e2e65-b1d2-5863-a209-c584a58606a8"
    assert node["meter_name"] == "D2s v4"
    assert node["product_id"] == "DZH318Z0CSHJ"
    assert node["sku_id"] == "DZH318Z0CSHJ/006D"
    assert node["source_url"].startswith("https://prices.azure.com/api/retail/prices")
    assert node["consulted_at"] == "2026-12-17"


def test_gcp_contract_records_the_official_e2_standard_2_price_source() -> None:
    node = _pricing("gcp")["gke_node"]
    assert node["instance_type"] == "e2-standard-2"
    assert node["region"] == "southamerica-east1"
    assert node["unit"] == "1 hour"
    assert node["currency"] == "USD"
    assert Decimal(node["price_usd_per_hour"]) == Decimal("0.1063704")
    assert node["source_url"] == "https://cloud.google.com/products/compute/pricing/general-purpose"
    assert node["consulted_at"] == "2026-12-17"


def test_the_contract_says_what_the_billing_lines_carry_at_focus_precision() -> None:
    """The official price is exact; the billing line carries it at the FOCUS 6-dp."""
    for cloud, key in (("aws", "eks_node"), ("azure", "aks_node"), ("gcp", "gke_node")):
        node = _pricing(cloud)[key]
        official = Decimal(node["price_usd_per_hour"])
        assert Decimal(node["billed_price_usd_per_hour"]) == official.quantize(FOCUS_DP)
        assert Decimal(content_for(cloud).unit_price_usd_per_node_hour) == official.quantize(FOCUS_DP)


def test_generated_eks_content_carries_the_price_list_price() -> None:
    assert Decimal(content_for("aws").unit_price_usd_per_node_hour) == Decimal("0.0416")


def test_generated_aks_content_carries_the_retail_prices_price() -> None:
    assert Decimal(content_for("azure").unit_price_usd_per_node_hour) == Decimal("0.115")


def test_generated_gke_content_carries_the_published_on_demand_price() -> None:
    assert Decimal(content_for("gcp").unit_price_usd_per_node_hour) == Decimal("0.106370")


def test_published_k8s_fixtures_carry_the_price_list_price() -> None:
    content = json.loads((FIXTURES / "cluster_content.aws.json").read_text(encoding="utf-8"))
    assert content["unit_price_usd_per_node_hour"] == "0.041600"
    assert {day["unit_price"] for day in content["cost_days"]} == {"0.041600"}
    metrics = json.loads((FIXTURES / "karpenter_metrics.aws.json").read_text(encoding="utf-8"))
    assert {offering["price"] for offering in metrics["offerings"]} == {0.0416}


def test_published_k8s_fixtures_carry_the_azure_and_gcp_prices() -> None:
    azure = json.loads((FIXTURES / "cluster_content.azure.json").read_text(encoding="utf-8"))
    assert azure["unit_price_usd_per_node_hour"] == "0.115000"
    assert {day["unit_price"] for day in azure["cost_days"]} == {"0.115000"}
    gcp = json.loads((FIXTURES / "cluster_content.gcp.json").read_text(encoding="utf-8"))
    assert gcp["unit_price_usd_per_node_hour"] == "0.106370"
    assert {day["unit_price"] for day in gcp["cost_days"]} == {"0.106370"}
    metrics = json.loads((FIXTURES / "karpenter_metrics.gcp.json").read_text(encoding="utf-8"))
    assert {offering["price"] for offering in metrics["offerings"]} == {0.10637}
