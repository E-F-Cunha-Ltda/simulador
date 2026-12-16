"""The AWS Price List Query API projection (Phase 3, Block 5): ``GetProducts``, ``DescribeServices``, ``GetAttributeValues``.

Official pages (consulted 2026-11-29, https://docs.aws.amazon.com/aws-cost-management/latest/APIReference/):
``API_pricing_GetProducts``, ``API_pricing_DescribeServices``, ``API_pricing_GetAttributeValues``, ``API_pricing_Filter``;
the product / terms structure: https://docs.aws.amazon.com/awsaccountbilling/latest/aboutv2/reading-service-price-list-file-for-services.html.

The catalog is :func:`tools.synthetic_clouds.model.price_catalog.products`: EC2 and RDS products priced at the estate's
own list prices (its module docstring lists the documented attributes and the unverified ones that are NOT emitted).
The Price List is global: the answer does not depend on the account or on the client region (the page says the
region of the endpoint is unrelated to product attributes), so the service is not scoped by the SigV4 credential.

``PriceList`` is a list of JSON **strings**, as documented. ``Filter.Type`` accepts the five documented values
(``TERM_MATCH``, ``EQUALS``, ``CONTAINS``, ``ANY_OF``, ``NONE_OF``); any other is an ``InvalidParameterException``. A filter on a
field no product carries matches nothing (an empty ``PriceList``). ``MaxResults`` is 1..100 (``GetProducts`` and
``DescribeServices``) or 1..10000 (``GetAttributeValues``); the page does not state a default, 100 is served. Unverified: how
``NONE_OF`` treats a product without the field (it does not match here), the exact error for an unknown attribute name in
``GetAttributeValues`` (``NotFoundException``, the page's "requested resource can't be found").
"""
from __future__ import annotations

import json
from decimal import Decimal
from typing import Any

from tools.synthetic_clouds.model import price_catalog as catalog
from tools.synthetic_clouds.model.estate import CanonicalEstate

from aws_sim import k8s_bundle, paging

DEFAULT_PAGE = 100
MAX_PAGE = 100
MAX_ATTRIBUTE_PAGE = 10_000
MAX_FILTERS = 50
MAX_TEXT = 1024
SERVICE_CODE_FIELD = "ServiceCode"


class InvalidParameter(ValueError):
    """Renders as ``InvalidParameterException`` (HTTP 400)."""


class NotFound(ValueError):
    """Renders as ``NotFoundException`` (HTTP 400)."""


class InvalidNextToken(ValueError):
    """Renders as ``InvalidNextTokenException`` (HTTP 400)."""


def _format_version(body: dict[str, Any]) -> None:
    value = body.get("FormatVersion")
    if value is not None and value != catalog.FORMAT_VERSION:
        raise InvalidParameter(f"FormatVersion must be {catalog.FORMAT_VERSION}.")


def _page_size(body: dict[str, Any], maximum: int) -> int:
    size = body.get("MaxResults", DEFAULT_PAGE)
    if isinstance(size, bool) or not isinstance(size, int) or not 1 <= size <= maximum:
        raise InvalidParameter(f"MaxResults must be between 1 and {maximum}.")
    return size


def _paged(rows: list[Any], size: int, body: dict[str, Any]) -> tuple[list[Any], str | None]:
    try:
        return paging.page(rows, size, body.get("NextToken") or None)
    except paging.InvalidToken as exc:
        raise InvalidNextToken("The pagination token is invalid.") from exc


def _filters(body: dict[str, Any]) -> list[tuple[str, str, str]]:
    raw = body.get("Filters") or []
    if not isinstance(raw, list) or len(raw) > MAX_FILTERS:
        raise InvalidParameter(f"Filters must be a list of at most {MAX_FILTERS} filters.")
    parsed: list[tuple[str, str, str]] = []
    for item in raw:
        if not isinstance(item, dict):
            raise InvalidParameter("Every filter must be an object.")
        kind, field, value = item.get("Type"), item.get("Field"), item.get("Value")
        if kind not in catalog.FILTER_TYPES:
            raise InvalidParameter(f"Filter Type must be one of {', '.join(sorted(catalog.FILTER_TYPES))}.")
        for text in (field, value):
            if not isinstance(text, str) or not 1 <= len(text) <= MAX_TEXT:
                raise InvalidParameter("Filter Field and Value are required strings of 1 to 1024 characters.")
        parsed.append((str(kind), str(field), str(value)))
    return parsed


def _matches(product: catalog.Product, kind: str, field: str, value: str) -> bool:
    actual = product.service_code if field == SERVICE_CODE_FIELD else product.attribute(field)
    if actual is None:
        return False
    if kind in ("TERM_MATCH", "EQUALS"):
        return actual == value
    if kind == "CONTAINS":
        return value in actual
    options = [part.strip() for part in value.split(",")]
    return (actual in options) if kind == "ANY_OF" else (actual not in options)


def _seeded_products(estate: CanonicalEstate) -> list[catalog.Product]:
    """EC2 products for the instance types of the seeded cluster that the estate catalog does not price.

    The price is the one the bundle carries (``unit_price_usd_per_node_hour``, which for the EKS cluster is the
    AWS Price List public on-demand price recorded in the cluster-content contract: t3.medium Linux Shared
    us-east-1, USD 0.0416/Hrs, ``capacitystatus=Used``). Attributes are the documented ones the catalog already
    emits, plus ``capacitystatus=Used``: the CUR data dictionary defines the column
    (``product/capacitystatus``, "Describes the status of your capacity reservations", sample values
    ``UnusedCapacityReservation``/``AllocatedCapacityReservation``/``Used``, service Amazon EC2) and the seeded
    cluster has no Capacity Reservation, so its capacity is the ``Used`` one. That is the literal filter CloudPilot
    sends (``_ec2_price_filters``); without the attribute the lookup returned an empty ``PriceList``.
    """
    cluster = k8s_bundle.active()
    if cluster is None or not cluster.unit_price_usd_per_node_hour:
        return []
    region = next(
        (r for r in estate.resources if r.identity.provider == "aws" and r.region_id == cluster.region), None
    )
    if region is None:
        return []
    ec2_products = [p for p in catalog.products(estate) if p.service_code == catalog.SERVICE_EC2]
    existing = {(p.attribute("regionCode"), p.attribute("instanceType")) for p in ec2_products}
    ec2_name = next((p.attribute("servicename") for p in ec2_products), None)
    iso, version = catalog._stamp(estate.sim_now)  # noqa: SLF001 - same stamp as the estate catalog
    price = Decimal(cluster.unit_price_usd_per_node_hour)
    products: list[catalog.Product] = []
    for instance_type in sorted({n.instance_type for n in cluster.nodes}):
        if (cluster.region, instance_type) in existing:
            continue
        sku = catalog._code(f"price-sku:{catalog.SERVICE_EC2}:{cluster.region}:{instance_type}", 16)  # noqa: SLF001
        term = catalog._code(f"price-term:{sku}", 10)  # noqa: SLF001
        rate = catalog._code(f"price-rate:{sku}:{term}", 10)  # noqa: SLF001
        attributes = [("servicecode", catalog.SERVICE_EC2)]
        if ec2_name:
            attributes.append(("servicename", ec2_name))
        attributes += [
            ("locationType", catalog.LOCATION_TYPE),
            ("location", region.region_name),
            ("regionCode", cluster.region),
            ("instanceType", instance_type),
            ("operatingSystem", "Linux"),
            ("tenancy", "Shared"),
            ("preInstalledSw", "NA"),
            ("capacitystatus", "Used"),
        ]
        products.append(
            catalog.Product(
                service_code=catalog.SERVICE_EC2,
                product_family=catalog.FAMILY_EC2,
                sku=sku,
                attributes=tuple(attributes),
                offer_term_code=term,
                rate_code=f"{sku}.{term}.{rate}",
                unit="Hrs",
                price=price,
                currency="USD",
                description=f"{price} USD per Hrs for {instance_type} in {region.region_name}",
                effective_date=iso,
                publication_date=iso,
                version=version,
            )
        )
    return products


def _service(estate: CanonicalEstate, code: str) -> list[catalog.Product]:
    if code not in catalog.SERVICE_CODES:
        raise NotFound(f"Service {code} was not found.")
    rows = [p for p in catalog.products(estate) if p.service_code == code]
    if code == catalog.SERVICE_EC2:
        rows.extend(_seeded_products(estate))
    return rows


def _price_list_item(product: catalog.Product) -> str:
    """One ``PriceList`` entry: the product and its On-Demand term as the JSON string the page documents."""
    dimension = {
        "unit": product.unit,
        "endRange": "Inf",
        "description": product.description,
        "appliesTo": [],
        "rateCode": product.rate_code,
        "beginRange": "0",
        "pricePerUnit": {product.currency: f"{product.price:.10f}"},
    }
    term_key = f"{product.sku}.{product.offer_term_code}"
    document = {
        "product": {
            "productFamily": product.product_family,
            "attributes": dict(product.attributes),
            "sku": product.sku,
        },
        "serviceCode": product.service_code,
        "terms": {
            "OnDemand": {
                term_key: {
                    "priceDimensions": {product.rate_code: dimension},
                    "sku": product.sku,
                    "effectiveDate": product.effective_date,
                    "offerTermCode": product.offer_term_code,
                    "termAttributes": {},
                }
            }
        },
        "version": product.version,
        "publicationDate": product.publication_date,
    }
    return json.dumps(document, separators=(",", ":"))


def get_products(estate: CanonicalEstate, body: dict[str, Any]) -> dict[str, Any]:
    """``GetProducts``: the products of ``ServiceCode`` that match every filter."""
    code = body.get("ServiceCode")
    if not isinstance(code, str) or not code:
        raise InvalidParameter("ServiceCode is required.")
    _format_version(body)
    size = _page_size(body, MAX_PAGE)
    filters = _filters(body)
    matched = [
        p for p in _service(estate, code) if all(_matches(p, kind, field, value) for kind, field, value in filters)
    ]
    chunk, token = _paged(matched, size, body)
    result: dict[str, Any] = {"FormatVersion": catalog.FORMAT_VERSION, "PriceList": [_price_list_item(p) for p in chunk]}
    if token is not None:
        result["NextToken"] = token
    return result


def describe_services(estate: CanonicalEstate, body: dict[str, Any]) -> dict[str, Any]:
    """``DescribeServices``: the service codes of the catalog and the attribute names their products carry."""
    _format_version(body)
    size = _page_size(body, MAX_PAGE)
    code = body.get("ServiceCode")
    present = {p.service_code for p in catalog.products(estate)}
    if code:
        if code not in catalog.SERVICE_CODES:
            raise NotFound(f"Service {code} was not found.")
        codes = [code] if code in present else []
    else:
        codes = [c for c in catalog.SERVICE_CODES if c in present]
    chunk, token = _paged(
        [{"ServiceCode": c, "AttributeNames": list(catalog.ATTRIBUTE_NAMES[c])} for c in codes], size, body
    )
    result: dict[str, Any] = {"FormatVersion": catalog.FORMAT_VERSION, "Services": chunk}
    if token is not None:
        result["NextToken"] = token
    return result


def get_attribute_values(estate: CanonicalEstate, body: dict[str, Any]) -> dict[str, Any]:
    """``GetAttributeValues``: the distinct values of one attribute across a service's products."""
    code, name = body.get("ServiceCode"), body.get("AttributeName")
    if not isinstance(code, str) or not code or not isinstance(name, str) or not name:
        raise InvalidParameter("ServiceCode and AttributeName are required.")
    size = _page_size(body, MAX_ATTRIBUTE_PAGE)
    if name not in catalog.ATTRIBUTE_NAMES.get(code, ()) and code in catalog.SERVICE_CODES:
        raise NotFound(f"Attribute {name} was not found for {code}.")
    values = sorted({v for p in _service(estate, code) if (v := p.attribute(name)) is not None})
    chunk, token = _paged([{"Value": v} for v in values], size, body)
    result: dict[str, Any] = {"AttributeValues": chunk}
    if token is not None:
        result["NextToken"] = token
    return result
