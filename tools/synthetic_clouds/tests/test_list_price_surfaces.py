"""The published price surfaces serve the LIST price; the negotiated price is declared synthetic.

SIM-K8S-F3. The SIM-K8S-F2 phase assumed "published price = contracted price". Measured
on the HML estate, the opposite is true and it is what the clouds publish:

* the AWS Price List (model/price_catalog.py) serves estate.list_prices;
* the Azure Retail Prices (azure_sim/projections/prices.py) serves estate.list_prices;
* the list_price of the GCP pricing export (render/gcp_bigquery_topology.py) serves
  estate.list_prices;
* the Cost Management Price Sheet (azure_sim/projections/prices.py) serves
  estate.contracted_prices, because a Price Sheet IS the negotiated price.

The simulator's negotiated price is a SIMULATED discount (CONTRACTED_DISCOUNT), so no
cloud publishes it for this account: it exists only in the billing columns
(ContractedCost, ContractedUnitPrice, cost_at_effective_price_default) and is declared
as synthetic in the spec of each surface that publishes it.
"""
from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path

from tools.synthetic_clouds.generate.constants import CONTRACTED_DISCOUNT, PUBLIC_PRICE_SKUS
from tools.synthetic_clouds.model import price_catalog
from tools.synthetic_clouds.tests.k8s_content_support import estate_for

ROOT = Path(__file__).resolve().parents[3]
SPECS = ROOT / "specs"

#: The surfaces whose price a cloud publishes at LIST price.
FOCUS_SPECS = (
    SPECS / "aws" / "bcm-data-exports-focus12.schema.json",
    SPECS / "azure" / "cost-management-export-focus12.schema.json",
)


def test_the_focus_specs_declare_the_synthetic_negotiated_price() -> None:
    """The discount a simulator invents is declared where it is published."""
    for path in FOCUS_SPECS:
        document = json.loads(path.read_text(encoding="utf-8"))
        notes = "\n".join(str(note) for note in document.get("notes", []))
        assert "CONTRACTED_DISCOUNT" in notes, path.name
        assert "synthetic" in notes.lower(), path.name
        # the declaration says WHERE the list price is served and that the discount is
        # only in the billing
        assert "list_prices" in notes, path.name
        assert "contracted_prices" in notes, path.name


def test_the_aws_price_list_serves_the_list_price() -> None:
    """No published price is a negotiated price."""
    estate = estate_for("aws")
    list_by_sku = {price.sku_id: price.unit_price for price in estate.list_prices}
    contracted_by_sku = {price.sku_id: price.unit_price for price in estate.contracted_prices}
    covered = {
        resource.sku_id
        for resource in estate.resources
        if resource.identity.provider == "aws" and resource.sku_id in price_catalog.CLASS_BY_SKU
    }
    assert covered
    published = {list_by_sku[sku] for sku in covered}
    negotiated_only = {contracted_by_sku[sku] for sku in covered} - published
    assert negotiated_only, "the estate has negotiated prices to keep out of the Price List"
    products = price_catalog.products(estate)
    assert products
    assert {product.price for product in products} <= published
    assert not ({product.price for product in products} & negotiated_only)


def test_the_negotiated_price_is_the_simulated_discount_of_the_list_price() -> None:
    """The discount exists in the billing, and it is the simulator's own factor."""
    estate = estate_for("aws")
    list_by_sku = {price.sku_id: price.unit_price for price in estate.list_prices}
    contracted_by_sku = {price.sku_id: price.unit_price for price in estate.contracted_prices}
    discounted = [sku for sku in contracted_by_sku if contracted_by_sku[sku] != list_by_sku[sku]]
    assert discounted
    for sku in discounted:
        expected = (list_by_sku[sku] * CONTRACTED_DISCOUNT).quantize(Decimal("0.000001"))
        assert contracted_by_sku[sku] == expected, sku
    # the SKUs whose price a cloud publishes carry no discount
    for sku in PUBLIC_PRICE_SKUS:
        assert sku in list_by_sku
        assert contracted_by_sku[sku] == list_by_sku[sku], sku


def test_the_bundle_publishes_the_list_price_of_the_node_type() -> None:
    """The node price the bundle and the Price List publish is the list price."""
    from tools.synthetic_clouds.tests.k8s_content_support import content_for

    for cloud, sku in (("aws", "aws-eks-node-m5lg"), ("azure", "azure-aks-node-d4s"), ("gcp", "gcp-gke-node-e2-std4")):
        estate = estate_for(cloud)
        list_by_sku = {price.sku_id: price.unit_price for price in estate.list_prices}
        contracted_by_sku = {price.sku_id: price.unit_price for price in estate.contracted_prices}
        assert sku in list_by_sku, cloud
        published = Decimal(content_for(cloud).unit_price_usd_per_node_hour)
        assert published == list_by_sku[sku], cloud
        assert published == contracted_by_sku[sku], cloud
