"""Phase 3, Block 5: the AWS Price List view of the estate's list prices (EC2 and RDS only).

A pure function of the estate: one product per ``(region, billing SKU)`` that an EC2 or RDS resource of the estate
uses, priced at the estate's own ``ListPrice`` of that SKU. Nothing is stored and nothing is drawn: the ``sku``,
``offerTermCode`` and ``rateCode`` are derived from the region and the billing SKU, the dates from ``sim_now``.

**Only documented product attributes are emitted** (pages consulted 2026-11-29):

* the product / terms structure: https://docs.aws.amazon.com/awsaccountbilling/latest/aboutv2/reading-service-price-list-file-for-services.html
  and the ``GetProducts`` sample response (https://docs.aws.amazon.com/aws-cost-management/latest/APIReference/API_pricing_GetProducts.html:
  ``product.{productFamily,attributes,sku}``, ``serviceCode``, ``terms.OnDemand.<sku>.<offerTermCode>.priceDimensions.<rateCode>``
  with ``unit``, ``endRange``, ``beginRange``, ``description``, ``appliesTo``, ``rateCode``, ``pricePerUnit``, then ``sku``,
  ``effectiveDate``, ``offerTermCode``, ``termAttributes``, and ``version`` / ``publicationDate``);
* EC2 attribute names and the values ``Linux`` / ``Shared`` / ``NA`` and the product family ``Compute Instance``:
  https://docs.aws.amazon.com/code-library/latest/ug/pricing_example_pricing_GetProducts_section.html (sample product) and
  ``reading-service-price-list-file-for-services.html`` (``Linux`` as an OS value);
* EC2 ``capacitystatus`` and its value ``Used``: the CUR data dictionary column ``product/capacitystatus``
  (https://docs.aws.amazon.com/cur/latest/userguide/product-columns.html#product-details-C-capacity, read 2026-12-07;
  same column already declared ``verified`` in ``specs/aws/cur-legacy.schema.json``) — "Describes the status of your
  capacity reservations", sample values ``UnusedCapacityReservation``, ``AllocatedCapacityReservation``, ``Used``,
  service Amazon EC2. The estate bills no Capacity Reservation, so every product of the catalog is the ``Used`` one —
  and that is the literal filter CloudPilot sends (``tasks/k8s_cluster_management_sync.py::_ec2_price_filters``),
  which used to match nothing;
* RDS: product family ``Database Instance`` and the attributes ``regionCode``, ``locationType``, ``vcpu``, ``memory``
  (value format ``<n> GiB``) from https://docs.aws.amazon.com/awsaccountbilling/latest/aboutv2/using-price-list-query-api.html;
  the ``db.m5.large`` class is 2 vCPU and 8 GiB (https://docs.aws.amazon.com/AmazonRDS/latest/UserGuide/Concepts.DBInstanceClass.Summary.html).

**Unverified, therefore NOT emitted** (no official page defines them): the RDS attributes ``databaseEngine`` and
``deploymentOption`` and ``instanceType`` on an RDS product. A ``TERM_MATCH`` on any of them matches no product,
which is what the real API does for a field no product carries.
The estate has ONE list price per SKU, so engine and Multi-AZ do not change the price; not asserting them is also
what keeps the catalog from implying a Multi-AZ price the estate cannot support.
"""
from __future__ import annotations

import hashlib
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Decimal

from tools.synthetic_clouds.model.estate import CanonicalEstate

SERVICE_EC2 = "AmazonEC2"
SERVICE_RDS = "AmazonRDS"
SERVICE_CODES: tuple[str, ...] = (SERVICE_EC2, SERVICE_RDS)
FAMILY_EC2 = "Compute Instance"
FAMILY_RDS = "Database Instance"
FORMAT_VERSION = "aws_v1"
#: ``Filter.Type`` values of the page.
FILTER_TYPES: frozenset[str] = frozenset({"TERM_MATCH", "EQUALS", "CONTAINS", "ANY_OF", "NONE_OF"})
LOCATION_TYPE = "AWS Region"
#: The unit the billing catalog calls ``Hours`` is ``Hrs`` in the Price List (the term-definitions page).
UNIT_BY_BILLING_UNIT: dict[str, str] = {"Hours": "Hrs"}

#: ``sku_id`` -> (service code, instance type). ``aws_sim.projections.ec2/rds`` hold the same mappings (a test pins them).
CLASS_BY_SKU: dict[str, tuple[str, str]] = {
    "aws-ec2-m5-large": (SERVICE_EC2, "m5.large"),
    "aws-rds-db-m5-lg": (SERVICE_RDS, "db.m5.large"),
}
#: db.m5.large: 2 vCPU, 8 GiB (the instance-class summary page).
RDS_SHAPE: dict[str, tuple[str, str]] = {"db.m5.large": ("2", "8 GiB")}

#: The attribute names each service's products carry, in emission order (what ``DescribeServices`` reports).
ATTRIBUTE_NAMES: dict[str, tuple[str, ...]] = {
    SERVICE_EC2: (
        "productFamily", "servicecode", "servicename", "locationType", "location", "regionCode",
        "instanceType", "operatingSystem", "tenancy", "preInstalledSw", "capacitystatus",
    ),
    SERVICE_RDS: ("productFamily", "servicecode", "servicename", "locationType", "location", "regionCode", "vcpu", "memory"),
}


def _code(label: str, length: int) -> str:
    digest = hashlib.sha256(label.encode("utf-8")).digest()
    alphabet = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"
    return "".join(alphabet[b % len(alphabet)] for b in digest[:length])


@dataclass(slots=True, frozen=True)
class Product:
    """One Price List product with its single On-Demand term."""

    service_code: str
    product_family: str
    sku: str
    attributes: tuple[tuple[str, str], ...]
    offer_term_code: str
    rate_code: str
    unit: str
    price: Decimal
    currency: str
    description: str
    effective_date: str
    publication_date: str
    version: str

    def attribute(self, name: str) -> str | None:
        """A filterable field: ``productFamily`` (a member of ``product``, listed among the attribute names by ``DescribeServices``) or an attribute."""
        if name == "productFamily":
            return self.product_family
        for key, value in self.attributes:
            if key == name:
                return value
        return None


def _stamp(sim_now: date) -> tuple[str, str]:
    """(ISO instant, ``version``) of the first day of the estate's month at 00:00:00 UTC."""
    moment = datetime(sim_now.year, sim_now.month, 1, tzinfo=UTC)
    return moment.strftime("%Y-%m-%dT%H:%M:%SZ"), moment.strftime("%Y%m%d%H%M%S")


def products(estate: CanonicalEstate) -> tuple[Product, ...]:
    """The catalog, ordered by service code then region then instance type."""
    prices = {p.sku_id: p for p in estate.list_prices}
    iso, version = _stamp(estate.sim_now)
    seen: dict[tuple[str, str, str], Product] = {}
    for resource in estate.resources:
        if resource.identity.provider != "aws" or resource.sku_id not in CLASS_BY_SKU:
            continue
        service, instance_type = CLASS_BY_SKU[resource.sku_id]
        price = prices.get(resource.sku_id)
        key = (service, resource.region_id, instance_type)
        if price is None or key in seen:
            continue
        sku = _code(f"price-sku:{service}:{resource.region_id}:{instance_type}", 16)
        term = _code(f"price-term:{sku}", 10)
        rate = _code(f"price-rate:{sku}:{term}", 10)
        attributes: list[tuple[str, str]] = [
            ("servicecode", service),
            ("servicename", resource.service_name),
            ("locationType", LOCATION_TYPE),
            ("location", resource.region_name),
            ("regionCode", resource.region_id),
        ]
        if service == SERVICE_EC2:
            attributes += [
                ("instanceType", instance_type),
                ("operatingSystem", "Linux"),
                ("tenancy", "Shared"),
                ("preInstalledSw", "NA"),
                # The estate bills no Capacity Reservation, so the product is the one its capacity is "Used" for.
                ("capacitystatus", "Used"),
            ]
            family = FAMILY_EC2
        else:
            vcpu, memory = RDS_SHAPE[instance_type]
            attributes += [("vcpu", vcpu), ("memory", memory)]
            family = FAMILY_RDS
        unit = UNIT_BY_BILLING_UNIT[price.unit]
        seen[key] = Product(
            service_code=service,
            product_family=family,
            sku=sku,
            attributes=tuple(attributes),
            offer_term_code=term,
            rate_code=f"{sku}.{term}.{rate}",
            unit=unit,
            price=price.unit_price,
            currency=price.currency,
            description=f"{price.unit_price} {price.currency} per {unit} for {instance_type} in {resource.region_name}",
            effective_date=iso,
            publication_date=iso,
            version=version,
        )
    return tuple(seen[k] for k in sorted(seen))
