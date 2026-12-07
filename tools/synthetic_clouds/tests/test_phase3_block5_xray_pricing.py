"""Phase 3, Block 5: the pure models behind X-Ray and the Price List (``model/xray.py``, ``model/price_catalog.py``).

Neither adds an estate field or a billed resource, so the invariance of the existing data is the absence of change: the
estate dataclass keeps the Block 4 field set (asserted) and the Block 4 digests still hold (``test_phase3_block4_telemetry``).
Documented enums and formats (consulted 2026-11-29): X-Ray ``TimeRangeType`` (GetTraceSummaries), ``Service.Type``
(``API_Service``), segment ``origin`` and the trace id format (segment-document page); Price List ``Filter.Type``,
``ServiceCode`` and the term structure (``API_pricing_GetProducts`` / ``API_pricing_Filter`` / the offer-file page).
"""
from __future__ import annotations

import re
from dataclasses import fields
from decimal import Decimal

import pytest

from tools.synthetic_clouds.generate.estate_builder import build_estate
from tools.synthetic_clouds.model import price_catalog as catalog
from tools.synthetic_clouds.model import xray
from tools.synthetic_clouds.model.estate import CanonicalEstate

DOCUMENTED_ORIGINS = {"AWS::EC2::Instance", "AWS::ECS::Container", "AWS::ElasticBeanstalk::Environment"}
DOCUMENTED_SERVICE_TYPES = {"client", "remote"}  # plus an AWS resource type such as AWS::EC2::Instance
TRACE_ID = re.compile(r"^1-[0-9a-f]{8}-[0-9a-f]{24}$")


@pytest.fixture(scope="module")
def estate() -> CanonicalEstate:
    return build_estate(seed=123, profile="small", currency="USD")


def test_no_estate_field_was_added(estate: CanonicalEstate) -> None:
    names = {f.name for f in fields(estate)}
    assert not {n for n in names if "xray" in n or "catalog" in n}


def test_entries_and_traces_are_deterministic(estate: CanonicalEstate) -> None:
    again = build_estate(seed=123, profile="small", currency="USD")
    first = [(e.name, t.trace_id, t.status) for e in xray.entries(estate) for p in e.cpu for t in xray.hour_traces(e, p)]
    second = [(e.name, t.trace_id, t.status) for e in xray.entries(again) for p in e.cpu for t in xray.hour_traces(e, p)]
    assert first and first == second


def test_enums_and_formats_are_documented(estate: CanonicalEstate) -> None:
    assert xray.ORIGIN_EC2 in DOCUMENTED_ORIGINS
    assert {xray.TYPE_CLIENT, xray.TYPE_REMOTE} == DOCUMENTED_SERVICE_TYPES
    assert xray.TIME_RANGE_TYPES == {"TraceId", "Event", "Service"}
    for entry in xray.entries(estate):
        assert re.fullmatch(r"[\w .:/%&#=+\\@-]+", entry.name)
        for point in entry.cpu[:48]:
            for trace in xray.hour_traces(entry, point):
                assert TRACE_ID.match(trace.trace_id) and len(trace.trace_id) <= 35
                assert xray.epoch_of_trace_id(trace.trace_id) == int(trace.start.timestamp())
                assert re.fullmatch(r"[0-9a-f]{16}", trace.segment_id)
                assert trace.status in {200, 429, 503}
                assert (trace.has_fault, trace.has_throttle, trace.has_error) == (
                    trace.status == 503, trace.status == 429, trace.status == 429,
                )


def test_a_trace_fails_only_inside_a_signal_run(estate: CanonicalEstate) -> None:
    saw_failure = False
    for entry in xray.entries(estate):
        for point in entry.cpu:
            statuses = {t.status for t in xray.hour_traces(entry, point)}
            if point.ts in entry.failing_hours:
                saw_failure = saw_failure or statuses != {200}
            else:
                assert statuses == {200}
    assert saw_failure


def test_trace_lookup_by_id_round_trips(estate: CanonicalEstate) -> None:
    entries = xray.entries(estate)
    entry = entries[0]
    trace = xray.hour_traces(entry, entry.cpu[10])[0]
    found = xray.trace_by_id(entries, trace.trace_id)
    assert found is not None and found[1] == trace
    assert xray.trace_by_id(entries, "1-00000000-" + "0" * 24) is None
    assert xray.trace_by_id(entries, "not-a-trace-id") is None


def test_catalog_is_documented_and_priced_from_the_estate(estate: CanonicalEstate) -> None:
    products = catalog.products(estate)
    assert {p.service_code for p in products} == {"AmazonEC2", "AmazonRDS"} == set(catalog.SERVICE_CODES)
    list_price = {p.sku_id: p.unit_price for p in estate.list_prices}
    for product in products:
        names = {name for name, _ in product.attributes}
        assert names <= set(catalog.ATTRIBUTE_NAMES[product.service_code])
        # Documented and emitted: the EC2 capacity status of a product with no Capacity Reservation.
        if product.service_code == "AmazonEC2":
            assert dict(product.attributes)["capacitystatus"] == "Used"
        else:
            assert dict(product.attributes).get("capacitystatus") is None
        assert not names & {"databaseEngine", "deploymentOption"}  # RDS: unverified, never emitted
        assert re.fullmatch(r"[0-9A-Z]{16}", product.sku) and re.fullmatch(r"[0-9A-Z]{10}", product.offer_term_code)
        assert re.fullmatch(rf"{product.sku}\.{product.offer_term_code}\.[0-9A-Z]{{10}}", product.rate_code)
        assert product.unit == "Hrs" and product.currency == "USD"
        sku_id = next(s for s, (svc, _c) in catalog.CLASS_BY_SKU.items() if svc == product.service_code)
        assert product.price == list_price[sku_id] and product.price > Decimal(0)
    assert len({p.sku for p in products}) == len(products)
    assert catalog.products(estate) == catalog.products(build_estate(seed=123, profile="small", currency="USD"))
    assert catalog.FILTER_TYPES == {"TERM_MATCH", "EQUALS", "CONTAINS", "ANY_OF", "NONE_OF"}
