"""Phase 3, Block 5: AWS X-Ray traces and the AWS Price List.

REAL boto3 clients (``xray``, ``pricing``) drive the app on a real socket, signing with the access key of an estate account
in the region it names. They replay CloudPilot's calls: ``ops/cloud_traces.py:_xray_summaries_sync`` (``StartTime``, ``EndTime``,
``NextToken`` loop; ``parse_xray_trace_summary`` reads ``Id``, ``StartTime``, ``Duration``, ``Http``, ``EntryPoint``,
``ServiceIds``, ``HasError``/``HasFault``/``HasThrottle``) and ``iac/plan_estimate/pricing.py:PriceListClient._get_products`` +
``_first_price`` (``GetProducts`` with ``TERM_MATCH`` filters and ``MaxResults=1``; ``sku``, ``publicationDate``,
``product.attributes``, ``terms.OnDemand.*.priceDimensions.*.pricePerUnit.USD``).

Documented shapes and enums (consulted 2026-11-29): the X-Ray API reference (``API_GetTraceSummaries``, ``API_TraceSummary``,
``API_BatchGetTraces``, ``API_GetServiceGraph``, ``API_Service``), the segment-document page and the Price List Query API
reference (``API_pricing_GetProducts``, ``API_pricing_Filter``, ``API_pricing_DescribeServices``, ``API_pricing_GetAttributeValues``).
"""
from __future__ import annotations

import json
import re
import socket
import threading
import time
import urllib.error
import urllib.request
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

import boto3
import pytest
import uvicorn
from botocore.exceptions import ClientError

from aws_sim.projections import ec2, rds, sts
from tools.synthetic_clouds.model import price_catalog as catalog
from tools.synthetic_clouds.model import xray as model
from tools.synthetic_clouds.model.estate import CanonicalEstate
from tools.synthetic_clouds.model.signals import observation_instant

DOCUMENTED_TIME_RANGE_TYPES = {"TraceId", "Event", "Service"}
DOCUMENTED_FILTER_TYPES = {"TERM_MATCH", "EQUALS", "CONTAINS", "ANY_OF", "NONE_OF"}
DOCUMENTED_SERVICE_TYPES = {"AWS::EC2::Instance", "client", "remote"}
DOCUMENTED_ORIGINS = {"AWS::EC2::Instance", "AWS::ECS::Container", "AWS::ElasticBeanstalk::Environment"}
DOCUMENTED_SERVICE_CODES = {"AmazonEC2", "AmazonRDS"}
TRACE_ID = re.compile(r"^1-[0-9a-f]{8}-[0-9a-f]{24}$")
SERVICE_ID_MEMBERS = {"AccountId", "Name", "Names", "Type"}
TRACE_SUMMARY_MEMBERS = {
    "Annotations", "AvailabilityZones", "Duration", "EntryPoint", "ErrorRootCauses", "FaultRootCauses", "HasError", "HasFault",
    "HasThrottle", "Http", "Id", "InstanceIds", "IsPartial", "MatchedEventTime", "ResourceARNs", "ResponseTime",
    "ResponseTimeRootCauses", "Revision", "ServiceIds", "StartTime", "Users",
}
SERVICE_MEMBERS = {
    "AccountId", "DurationHistogram", "Edges", "EndTime", "Name", "Names", "ReferenceId", "ResponseTimeHistogram", "Root",
    "StartTime", "State", "SummaryStatistics", "Type",
}
#: CloudPilot's EC2 filters (``rightsizing/pricing.py:_aws_filters`` + ``PriceListClient.get_unit_price``).
CLOUDPILOT_EC2_FILTERS = {
    "regionCode": "us-east-1",
    "productFamily": "Compute Instance",
    "instanceType": "m5.large",
    "operatingSystem": "Linux",
    "tenancy": "Shared",
    "preInstalledSw": "NA",
    "capacitystatus": "Used",
}
CLOUDPILOT_RDS_FILTERS = {
    "regionCode": "us-east-1",
    "productFamily": "Database Instance",
    "instanceType": "db.m5.large",
    "deploymentOption": "Single-AZ",
    "databaseEngine": "PostgreSQL",
}


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


@pytest.fixture(scope="module")
def served() -> Any:
    from aws_sim.api.app import create_app
    from aws_sim.config import load_settings

    app = create_app(load_settings(env={}, SEED="123", PROFILE="small", CURRENCY="USD"))
    port = _free_port()
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 20
    while not server.started and time.monotonic() < deadline:
        time.sleep(0.05)
    assert server.started
    try:
        yield f"http://127.0.0.1:{port}", app.state.estate
    finally:
        server.should_exit = True
        thread.join(timeout=20)


def _client(url: str, service: str, account: str, region: str) -> Any:
    return boto3.client(
        service, endpoint_url=url, region_name=region, aws_access_key_id=sts.access_key_for_account(account), aws_secret_access_key="y"
    )


def _post(url: str, path: str, account: str, region: str, body: dict[str, Any]) -> tuple[int, dict[str, Any], dict[str, str]]:
    """A raw REST-JSON call (to send members botocore would refuse to serialize)."""
    request = urllib.request.Request(
        url + path,
        data=json.dumps(body).encode(),
        method="POST",
        headers={
            "Content-Type": "application/json",
            "Authorization": (
                f"AWS4-HMAC-SHA256 Credential={sts.access_key_for_account(account)}/20260101/{region}/xray/aws4_request, "
                "SignedHeaders=host, Signature=x"
            ),
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as response:  # noqa: S310 - loopback test server
            return response.status, json.loads(response.read()), dict(response.headers)
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read()), dict(exc.headers)


def _entry(estate: CanonicalEstate, failing: bool | None = None) -> model.XrayEntry:
    for entry in model.entries(estate):
        if failing is None or bool(entry.failing_hours) == failing:
            return entry
    raise AssertionError("no matching entry")


def _window(estate: CanonicalEstate, days: int = 7) -> tuple[datetime, datetime]:
    end = observation_instant(estate.sim_now)
    return end - timedelta(days=days), end


def _all_summaries(client: Any, start: datetime, end: datetime, limit: int = 10**9, **extra: Any) -> list[dict[str, Any]]:
    """CloudPilot's ``_xray_summaries_sync`` loop."""
    summaries: list[dict[str, Any]] = []
    token = None
    while len(summaries) < limit:
        kwargs: dict[str, Any] = {"StartTime": start, "EndTime": end, **extra}
        if token:
            kwargs["NextToken"] = token
        response = client.get_trace_summaries(**kwargs)
        summaries.extend(response.get("TraceSummaries") or [])
        token = response.get("NextToken")
        if not token:
            break
    return summaries


# --- X-Ray -------------------------------------------------------------------------------------------------------


def test_trace_summaries_follow_the_documented_shape_and_cloudpilot_parser_inputs(served: Any) -> None:
    url, estate = served
    entry = _entry(estate)
    resource = entry.resource
    client = _client(url, "xray", resource.parent_scope_id, resource.region_id)
    start, end = _window(estate)
    summaries = _all_summaries(client, start, end, limit=50)
    assert len(summaries) >= 50
    for item in summaries:
        assert set(item) <= TRACE_SUMMARY_MEMBERS
        assert TRACE_ID.match(item["Id"])
        assert int(item["Id"].split("-")[1], 16) == int(item["StartTime"].timestamp())  # epoch inside the id = trace start
        assert isinstance(item["Duration"], float) and item["Duration"] > 0
        assert start <= item["StartTime"] <= end
        assert {"HttpURL", "HttpStatus", "HttpMethod"} <= set(item["Http"])
        for service_id in [item["EntryPoint"], *item["ServiceIds"]]:
            assert set(service_id) <= SERVICE_ID_MEMBERS and service_id["Type"] in DOCUMENTED_SERVICE_TYPES
        # parse_xray_trace_summary: service = EntryPoint.Name, status from the three flags.
        assert item["EntryPoint"]["Name"] and item["ServiceIds"][0]["Name"] == item["EntryPoint"]["Name"]
        status = item["Http"]["HttpStatus"]
        assert item["HasFault"] == (status >= 500) and item["HasThrottle"] == (status == 429) and item["HasError"] == (400 <= status < 500)
    starts = [item["StartTime"] for item in summaries]
    assert starts == sorted(starts, reverse=True)  # "the first page contains the most recent results"


def test_paging_by_next_token_walks_every_trace_once_newest_first(served: Any) -> None:
    url, estate = served
    resource = _entry(estate).resource
    client = _client(url, "xray", resource.parent_scope_id, resource.region_id)
    start, end = _window(estate, days=3)
    first = client.get_trace_summaries(StartTime=start, EndTime=end)
    assert len(first["TraceSummaries"]) == 100 and first["NextToken"]
    everything = _all_summaries(client, start, end)
    ids = [item["Id"] for item in everything]
    assert len(ids) == len(set(ids)) and ids[:100] == [i["Id"] for i in first["TraceSummaries"]]
    scoped = tuple(x for x in model.entries(estate) if x.resource.parent_scope_id == resource.parent_scope_id and x.resource.region_id == resource.region_id)
    expected = [t for _e, t in model.traces_between(estate, scoped, start, end)]
    assert len(ids) == len(expected)


def test_flags_derive_from_signals_and_a_quiet_hour_never_fails(served: Any) -> None:
    url, estate = served
    failing_entry = _entry(estate, failing=True)
    resource = failing_entry.resource
    client = _client(url, "xray", resource.parent_scope_id, resource.region_id)
    start, end = _window(estate, days=45)
    failing_ids = {t.trace_id for p in failing_entry.cpu if p.ts in failing_entry.failing_hours for t in model.hour_traces(failing_entry, p)}
    seen_flags = 0
    for item in _all_summaries(client, start, end):
        flagged = item["HasError"] or item["HasFault"] or item["HasThrottle"]
        if item["EntryPoint"]["Name"] != failing_entry.name:
            continue
        if flagged:
            seen_flags += 1
            assert item["Id"] in failing_ids
    assert seen_flags > 0
    # Every entry of the estate: a trace outside a signal hour is a 200.
    for entry in model.entries(estate):
        for point in entry.cpu:
            for trace in model.hour_traces(entry, point):
                if point.ts not in entry.failing_hours:
                    assert trace.status == 200 and not (trace.has_error or trace.has_fault or trace.has_throttle)


def test_other_regions_and_accounts_answer_the_documented_empty_envelope(served: Any) -> None:
    url, estate = served
    resource = _entry(estate).resource
    start, end = _window(estate)
    empty = _client(url, "xray", resource.parent_scope_id, "eu-west-1").get_trace_summaries(StartTime=start, EndTime=end)
    assert empty["TraceSummaries"] == [] and "NextToken" not in empty
    other = next(a for a in {r.parent_scope_id for r in estate.resources if r.identity.provider == "aws"} if a != resource.parent_scope_id)
    mine = {i["Id"] for i in _all_summaries(_client(url, "xray", resource.parent_scope_id, resource.region_id), start, end)}
    theirs = {i["Id"] for i in _all_summaries(_client(url, "xray", other, resource.region_id), start, end)}
    assert mine and theirs and not (mine & theirs)


def test_time_range_type_enum_filter_and_validation(served: Any) -> None:
    url, estate = served
    resource = _entry(estate).resource
    client = _client(url, "xray", resource.parent_scope_id, resource.region_id)
    start, end = _window(estate, days=1)
    for kind in sorted(DOCUMENTED_TIME_RANGE_TYPES):
        assert _all_summaries(client, start, end, limit=1, TimeRangeType=kind)
    with pytest.raises(ClientError) as bad:
        client.get_trace_summaries(StartTime=start, EndTime=end, TimeRangeType="Nope")
    assert bad.value.response["Error"]["Code"] == "InvalidRequestException"
    with pytest.raises(ClientError) as filtered:
        client.get_trace_summaries(StartTime=start, EndTime=end, FilterExpression='service("x")')
    assert filtered.value.response["Error"]["Code"] == "InvalidRequestException"
    with pytest.raises(ClientError) as token:
        client.get_trace_summaries(StartTime=start, EndTime=end, NextToken="bogus")
    assert token.value.response["Error"]["Code"] == "InvalidRequestException"
    status, body, headers = _post(url, "/TraceSummaries", resource.parent_scope_id, resource.region_id, {"EndTime": 1})
    assert status == 400 and headers.get("x-amzn-errortype") == "InvalidRequestException" and "StartTime" in body["message"]
    status, _body, _headers = _post(url, "/TraceSummaries", resource.parent_scope_id, resource.region_id, {"StartTime": 5, "EndTime": 1})
    assert status == 400


def test_batch_get_traces_returns_segment_documents_as_json_strings(served: Any) -> None:
    url, estate = served
    entry = _entry(estate, failing=True)
    resource = entry.resource
    client = _client(url, "xray", resource.parent_scope_id, resource.region_id)
    start, end = _window(estate, days=45)
    summaries = [s for s in _all_summaries(client, start, end) if s["EntryPoint"]["Name"] == entry.name]
    flagged = next(s for s in summaries if s["HasFault"])
    ids = [flagged["Id"], summaries[0]["Id"], "1-5f8a2b11-aaaaaaaaaaaaaaaaaaaaaaaa"]
    response = client.batch_get_traces(TraceIds=ids)
    assert response["UnprocessedTraceIds"] == []
    assert {t["Id"] for t in response["Traces"]} == set(ids[:2])  # the unknown id is simply absent
    for trace in response["Traces"]:
        assert trace["LimitExceeded"] is False
        for segment in trace["Segments"]:
            document = json.loads(segment["Document"])
            assert document["trace_id"] == trace["Id"] and document["id"] == segment["Id"]
            assert re.fullmatch(r"[0-9a-f]{16}", document["id"])
            assert document["origin"] in DOCUMENTED_ORIGINS
            assert document["end_time"] > document["start_time"]
            assert {"instance_id", "instance_size", "availability_zone"} <= set(document["aws"]["ec2"])
            assert document["aws"]["ec2"]["instance_size"] == ec2.INSTANCE_TYPES_BY_SKU[resource.sku_id]
            for sub in document.get("subsegments", []):
                assert sub["namespace"] == "remote" and re.fullmatch(r"[0-9a-f]{16}", sub["id"])
    fault_doc = json.loads(next(t for t in response["Traces"] if t["Id"] == flagged["Id"])["Segments"][0]["Document"])
    assert fault_doc["fault"] is True and fault_doc["http"]["response"]["status"] == 503
    status, body, _ = _post(url, "/Traces", resource.parent_scope_id, resource.region_id, {"TraceIds": ids + ids[:3]})
    assert status == 400 and "TraceIds" in body["message"]


def test_service_graph_nodes_edges_and_counts_agree_with_the_summaries(served: Any) -> None:
    url, estate = served
    resource = _entry(estate).resource
    client = _client(url, "xray", resource.parent_scope_id, resource.region_id)
    start, end = _window(estate, days=2)
    graph = client.get_service_graph(StartTime=start, EndTime=end)
    services = graph["Services"]
    assert services and "NextToken" not in graph
    reference_ids = [s["ReferenceId"] for s in services]
    assert len(reference_ids) == len(set(reference_ids))
    for service in services:
        assert set(service) <= SERVICE_MEMBERS and service["Type"] in DOCUMENTED_SERVICE_TYPES
        for edge in service["Edges"]:
            assert edge["ReferenceId"] in reference_ids
    roots = [s for s in services if s["Root"]]
    summaries = _all_summaries(client, start, end)
    assert sum(r["SummaryStatistics"]["TotalCount"] for r in roots) == len(summaries)
    assert sum(r["SummaryStatistics"]["FaultStatistics"]["TotalCount"] for r in roots) == sum(1 for s in summaries if s["HasFault"])
    assert sum(r["SummaryStatistics"]["ErrorStatistics"]["ThrottleCount"] for r in roots) == sum(1 for s in summaries if s["HasThrottle"])
    empty = _client(url, "xray", resource.parent_scope_id, "eu-west-1").get_service_graph(StartTime=start, EndTime=end)
    assert empty["Services"] == []


def test_traces_are_deterministic_and_never_after_the_observation_instant(served: Any) -> None:
    _url, estate = served
    first = [t.trace_id for e in model.entries(estate) for p in e.cpu for t in model.hour_traces(e, p)]
    again = [t.trace_id for e in model.entries(estate) for p in e.cpu for t in model.hour_traces(e, p)]
    assert first == again and len(first) == len(set(first))
    horizon = observation_instant(estate.sim_now)
    bounded = [t for _e, t in model.traces_between(estate, model.entries(estate), datetime(2000, 1, 1, tzinfo=UTC), horizon + timedelta(days=9))]
    assert bounded and max(t.start for t in bounded) <= horizon
    assert all(TRACE_ID.match(t.trace_id) and len(t.trace_id) <= 35 for t in bounded)


# --- Price List --------------------------------------------------------------------------------------------------


def _pricing(url: str) -> Any:
    return boto3.client(
        "pricing", endpoint_url=url, region_name="us-east-1", aws_access_key_id="AKIAIOSFODNN7EXAMPLE", aws_secret_access_key="y"
    )


def _term_match(filters: dict[str, str]) -> list[dict[str, str]]:
    return [{"Type": "TERM_MATCH", "Field": k, "Value": v} for k, v in filters.items()]


DOCUMENTED_EC2_FILTERS = {key: value for key, value in CLOUDPILOT_EC2_FILTERS.items() if key != "capacitystatus"}


def test_get_products_with_documented_filters_returns_one_json_string_priced_from_the_estate(served: Any) -> None:
    url, estate = served
    response = _pricing(url).get_products(ServiceCode="AmazonEC2", Filters=_term_match(DOCUMENTED_EC2_FILTERS), MaxResults=1)
    assert response["FormatVersion"] == "aws_v1" and len(response["PriceList"]) == 1
    assert isinstance(response["PriceList"][0], str)
    product = json.loads(response["PriceList"][0])
    # PriceListClient._first_price reads exactly these members.
    assert product["sku"] if "sku" in product else product["product"]["sku"]
    assert product["publicationDate"] and product["version"] and product["serviceCode"] == "AmazonEC2"
    attributes = product["product"]["attributes"]
    assert set(attributes) <= set(catalog.ATTRIBUTE_NAMES["AmazonEC2"])
    assert product["product"]["productFamily"] == "Compute Instance"
    (term,) = product["terms"]["OnDemand"].values()
    assert term["effectiveDate"] and term["offerTermCode"] and term["sku"] == product["product"]["sku"]
    (dimension,) = term["priceDimensions"].values()
    assert dimension["unit"] == "Hrs" and dimension["rateCode"].startswith(f"{term['sku']}.{term['offerTermCode']}.")
    list_price = next(p.unit_price for p in estate.list_prices if p.sku_id == "aws-ec2-m5-large")
    assert Decimal(dimension["pricePerUnit"]["USD"]) == list_price
    assert re.fullmatch(r"\d+\.\d{10}", dimension["pricePerUnit"]["USD"])


def test_the_literal_cloudpilot_ec2_filters_return_the_priced_product(served: Any) -> None:
    """The consumer's literal EC2 filters (``_ec2_price_filters``) include ``capacitystatus=Used``.

    The attribute is documented — the CUR data dictionary publishes ``product/capacitystatus`` with the sample
    values ``UnusedCapacityReservation``/``AllocatedCapacityReservation``/``Used`` for Amazon EC2 — and the estate
    bills no Capacity Reservation, so the product carries ``Used`` and the literal filter finds it. This is the
    lookup the node inventory runs: it used to answer an empty ``PriceList`` and leave every node without a price.
    """
    url, _estate = served
    response = _pricing(url).get_products(ServiceCode="AmazonEC2", Filters=_term_match(CLOUDPILOT_EC2_FILTERS), MaxResults=10)
    assert len(response["PriceList"]) == 1
    attributes = json.loads(response["PriceList"][0])["product"]["attributes"]
    assert attributes["capacitystatus"] == "Used"


def test_the_literal_cloudpilot_rds_filters_match_nothing_because_three_attributes_are_unverified(served: Any) -> None:
    """Still blocking, and only for RDS: ``instanceType``/``deploymentOption``/``databaseEngine`` are in no official page."""
    url, _estate = served
    assert _pricing(url).get_products(ServiceCode="AmazonRDS", Filters=_term_match(CLOUDPILOT_RDS_FILTERS), MaxResults=1)["PriceList"] == []
    attributes = {name for names in catalog.ATTRIBUTE_NAMES.values() for name in names}
    assert not attributes & {"databaseEngine", "deploymentOption"}
    assert "instanceType" not in catalog.ATTRIBUTE_NAMES["AmazonRDS"]


def test_unknown_instance_type_returns_an_empty_price_list_and_rds_is_priced_from_documented_attributes(served: Any) -> None:
    url, estate = served
    pricing = _pricing(url)
    unknown = {**DOCUMENTED_EC2_FILTERS, "instanceType": "m99.mega"}
    assert pricing.get_products(ServiceCode="AmazonEC2", Filters=_term_match(unknown), MaxResults=1)["PriceList"] == []
    rds_filters = {"regionCode": "us-east-1", "productFamily": "Database Instance", "vcpu": "2", "memory": "8 GiB"}
    (item,) = pricing.get_products(ServiceCode="AmazonRDS", Filters=_term_match(rds_filters), MaxResults=1)["PriceList"]
    document = json.loads(item)
    (term,) = document["terms"]["OnDemand"].values()
    (dimension,) = term["priceDimensions"].values()
    assert Decimal(dimension["pricePerUnit"]["USD"]) == next(p.unit_price for p in estate.list_prices if p.sku_id == "aws-rds-db-m5-lg")
    assert set(document["product"]["attributes"]) <= set(catalog.ATTRIBUTE_NAMES["AmazonRDS"])
    assert rds.CLASSES_BY_SKU == {sku: cls for sku, (_svc, cls) in catalog.CLASS_BY_SKU.items() if sku.startswith("aws-rds")}
    assert ec2.INSTANCE_TYPES_BY_SKU == {sku: cls for sku, (_svc, cls) in catalog.CLASS_BY_SKU.items() if sku.startswith("aws-ec2")}


def test_filter_types_paging_and_errors(served: Any) -> None:
    url, _estate = served
    pricing = _pricing(url)
    assert DOCUMENTED_FILTER_TYPES == catalog.FILTER_TYPES
    regions = {"Type": "TERM_MATCH", "Field": "ServiceCode", "Value": "AmazonEC2"}
    assert len(pricing.get_products(ServiceCode="AmazonEC2", Filters=[regions])["PriceList"]) >= 1
    for kind, value, expected in (
        ("EQUALS", "m5.large", 1),
        ("CONTAINS", "m5", 1),
        ("ANY_OF", "t2.micro, m5.large", 1),
        ("NONE_OF", "m5.large", 0),
    ):
        got = pricing.get_products(ServiceCode="AmazonEC2", Filters=[{"Type": kind, "Field": "instanceType", "Value": value}])
        assert len(got["PriceList"]) == expected, kind
    with pytest.raises(ClientError) as bad:
        pricing.get_products(ServiceCode="AmazonEC2", Filters=[{"Type": "REGEX", "Field": "instanceType", "Value": "m5"}])
    assert bad.value.response["Error"]["Code"] == "InvalidParameterException"
    with pytest.raises(ClientError) as unknown:
        pricing.get_products(ServiceCode="AmazonS3")
    assert unknown.value.response["Error"]["Code"] == "NotFoundException"
    with pytest.raises(ClientError) as token:
        pricing.get_products(ServiceCode="AmazonEC2", NextToken="bogus")
    assert token.value.response["Error"]["Code"] == "InvalidNextTokenException"
    with pytest.raises(ClientError) as size:
        pricing.get_products(ServiceCode="AmazonEC2", MaxResults=101)
    assert size.value.response["Error"]["Code"] == "InvalidParameterException"
    only = pricing.get_products(ServiceCode="AmazonEC2", MaxResults=1)
    assert len(only["PriceList"]) == 1 and "NextToken" not in only  # one region, one class: one product


def test_describe_services_and_attribute_values_use_only_documented_codes_and_emitted_attributes(served: Any) -> None:
    url, _estate = served
    pricing = _pricing(url)
    services = pricing.describe_services()["Services"]
    assert {s["ServiceCode"] for s in services} <= DOCUMENTED_SERVICE_CODES == {"AmazonEC2", "AmazonRDS"}
    assert {s["ServiceCode"] for s in services} == DOCUMENTED_SERVICE_CODES
    for service in services:
        assert service["AttributeNames"] == list(catalog.ATTRIBUTE_NAMES[service["ServiceCode"]])
    one = pricing.describe_services(ServiceCode="AmazonEC2")["Services"]
    assert len(one) == 1 and "instanceType" in one[0]["AttributeNames"]
    values = pricing.get_attribute_values(ServiceCode="AmazonEC2", AttributeName="operatingSystem")["AttributeValues"]
    assert values == [{"Value": "Linux"}]
    codes = pricing.get_attribute_values(ServiceCode="AmazonEC2", AttributeName="regionCode")["AttributeValues"]
    assert {"Value": "us-east-1"} in codes
    # capacitystatus is now a documented attribute of the EC2 products (CUR data dictionary) and carries the one
    # value the estate can have: no Capacity Reservation, so the capacity is "Used".
    status = pricing.get_attribute_values(ServiceCode="AmazonEC2", AttributeName="capacitystatus")["AttributeValues"]
    assert status == [{"Value": "Used"}]
    # An attribute no product of the service carries still answers NotFoundException.
    with pytest.raises(ClientError) as unknown:
        pricing.get_attribute_values(ServiceCode="AmazonEC2", AttributeName="databaseEngine")
    assert unknown.value.response["Error"]["Code"] == "NotFoundException"
    with pytest.raises(ClientError) as missing:
        pricing.describe_services(ServiceCode="AmazonS3")
    assert missing.value.response["Error"]["Code"] == "NotFoundException"


def test_catalog_price_equals_list_price_equals_the_billed_rate(served: Any) -> None:
    _url, estate = served
    by_uuid = {r.identity.uuid: r for r in estate.resources}
    prices = {(p.service_code, p.attribute("regionCode"), p.attribute("instanceType") or "db.m5.large"): p for p in catalog.products(estate)}
    list_price = {p.sku_id: p.unit_price for p in estate.list_prices}
    checked = 0
    for line in estate.billing_lines:
        resource = by_uuid.get(line.resource_uuid or "")
        if resource is None or resource.sku_id not in catalog.CLASS_BY_SKU or line.charge_category != "Usage" or not line.pricing_quantity:
            continue
        service, instance_type = catalog.CLASS_BY_SKU[resource.sku_id]
        product = prices[(service, resource.region_id, instance_type)]
        rate = line.list_cost / line.pricing_quantity
        assert product.price == list_price[resource.sku_id]
        assert abs(rate - product.price) <= product.price * Decimal("0.0001")
        checked += 1
    assert checked > 100
    assert catalog.products(estate) == catalog.products(estate)
