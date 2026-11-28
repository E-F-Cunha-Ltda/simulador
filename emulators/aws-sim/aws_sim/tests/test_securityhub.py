"""AWS Security Hub tests: a REAL boto3 client against a served app.

The load-bearing assertion is that the findings are the ESTATE's: the ids, the
severities and the dates of the findings the route serves are the ones the canonical
estate carries, one per AWS native finding. A finding that appeared out of nowhere --
or a date that came from the host's clock instead of the estate's -- would fail there.

The round trip goes through a real socket and a real ``boto3.client("securityhub")``,
so botocore's own serializer, signer and response parser all take part: a transport
error, a content-type mismatch or a body the parser cannot read fails there, and not
only in a shim.
"""

from __future__ import annotations

import json
import socket
import threading
import time
from typing import Any

import boto3
import botocore.session
import pytest
import uvicorn

_AWS_CREDENTIALS = {"aws_access_key_id": "x", "aws_secret_access_key": "y"}
_REGION = "us-east-1"

_MODEL = botocore.session.get_session().get_service_model("securityhub")


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


@pytest.fixture(scope="module")
def endpoint_url() -> Any:
    """Serve the app on a real socket for the module, and hand back its endpoint URL.

    A real server rather than a TestClient shim: the point of these tests is that
    botocore's transport, serializer and parser all agree with what the emulator writes
    on the wire, and a shim would bypass the one part that can disagree.
    """
    from aws_sim.api.app import create_app
    from aws_sim.config import load_settings

    app = create_app(load_settings(env={}, SEED="42", PROFILE="small", CURRENCY="USD"))
    port = _free_port()
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 20
    while not server.started and time.monotonic() < deadline:
        time.sleep(0.05)
    assert server.started, "the app did not start listening"
    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        server.should_exit = True
        thread.join(timeout=20)


@pytest.fixture(scope="module")
def client(endpoint_url: str) -> Any:
    """A real boto3 Security Hub client pointed at the served app."""
    return boto3.client(
        "securityhub",
        endpoint_url=endpoint_url,
        region_name=_REGION,
        **_AWS_CREDENTIALS,
    )


@pytest.fixture(scope="module")
def estate() -> Any:
    """The estate the served app was built from -- the same seed and profile."""
    from aws_sim.api.app import create_app
    from aws_sim.config import load_settings

    return create_app(load_settings(env={}, SEED="42", PROFILE="small", CURRENCY="USD")).state.estate


def _aws_findings(estate: Any) -> list[Any]:
    """The estate's AWS native findings, the ones a Security Hub finding is about."""
    return [finding for finding in estate.findings if finding.provider == "aws"]


# ── the measured wire ─────────────────────────────────────────────────────────


def test_the_operation_is_a_post_on_findings() -> None:
    """The model publishes the form of the call: a ``POST`` on ``/findings``.

    ``GET`` is not a form this API has, and the model is where that is read from.
    """
    operation = _MODEL.operation_model("GetFindings")
    assert operation.http["method"] == "POST"
    assert operation.http["requestUri"] == "/findings"


def test_the_service_is_rest_json() -> None:
    """Security Hub is a REST-JSON service -- it routes by path, not by target header."""
    assert _MODEL.metadata["protocol"] == "rest-json"
    assert _MODEL.resolved_protocol == "rest-json"


def test_the_client_posts_to_findings(client: Any) -> None:
    """The client itself puts the request on ``/findings``."""
    captured: dict[str, Any] = {}

    def _capture(request: Any, **_kwargs: Any) -> None:
        captured["url"] = request.url
        captured["method"] = request.method
        return None

    client.meta.events.register_first("before-send.securityhub.GetFindings", _capture)
    client.get_findings()
    assert captured["url"].endswith("/findings")
    assert captured["method"] == "POST"


# ── the findings are the estate's ─────────────────────────────────────────────


def test_the_findings_are_the_estates_own(client: Any, estate: Any) -> None:
    """One finding per AWS native finding, with the estate's own id."""
    findings = client.get_findings()["Findings"]
    assert findings
    assert {finding["Id"] for finding in findings} == {f.finding_id for f in _aws_findings(estate)}


def test_the_severity_and_the_dates_are_the_estates(client: Any, estate: Any) -> None:
    """The severity and the day of each finding are the native finding's own.

    The date is the ESTATE's: the native finding carries the DAY it was raised, and the
    ASFF instant is that day at its boundary. A date taken from the host's clock would
    move every time the emulator was restarted.
    """
    by_id = {finding.finding_id: finding for finding in _aws_findings(estate)}
    for document in client.get_findings()["Findings"]:
        native = by_id[document["Id"]]
        assert document["Severity"]["Label"] == native.severity
        assert document["Severity"]["Normalized"] in (0, 1, 40, 70, 90)
        stamp = f"{native.raised_on.isoformat()}T00:00:00.000Z"
        assert document["CreatedAt"] == stamp
        assert document["UpdatedAt"] == stamp


def test_the_documents_carry_the_members_the_asff_requires(client: Any) -> None:
    """Every finding carries the members the ASFF requires of all findings."""
    for document in client.get_findings()["Findings"]:
        assert document["SchemaVersion"] == "2018-10-08"
        assert document["Title"]
        assert document["Description"]
        assert document["GeneratorId"]
        assert document["AwsAccountId"]
        assert document["Resources"]
        assert document["Resources"][0]["Type"]


def test_the_resource_of_a_finding_is_the_one_the_estate_names(client: Any, estate: Any) -> None:
    """The resource of each finding is the resource the native finding is bound to.

    The ASFF ``Resources[].Id`` is null for the one AWS type the estate models as a
    cost line (``data_transfer``), because a cost line has no object id to publish --
    and that null is the renderer's declared gap, not a value invented here.
    """
    from tools.synthetic_clouds.model.identity import AWS_ID_PREFIXES, aws_resource_id

    resources = {r.identity.uuid: r for r in estate.resources if r.identity.provider == "aws"}
    expected = {}
    for finding in _aws_findings(estate):
        resource = resources[finding.resource_uuid]
        expected[finding.finding_id] = (
            aws_resource_id(resource.resource_type, resource.identity.uuid)
            if resource.resource_type in AWS_ID_PREFIXES
            else None
        )
    for document in client.get_findings()["Findings"]:
        assert document["Resources"][0].get("Id") == expected[document["Id"]]
    assert any(expected.values())


def test_the_types_say_which_posture_domain_the_finding_is_in(client: Any) -> None:
    """Every finding is classified in the published ASFF ``namespace/category/classifier``."""
    for document in client.get_findings()["Findings"]:
        for finding_type in document["Types"]:
            assert finding_type.startswith("Software and Configuration Checks/")
            assert len(finding_type.split("/")) == 3


# ── the filters ───────────────────────────────────────────────────────────────


def test_a_filter_over_the_severity_narrows_the_answer(client: Any) -> None:
    """``SeverityLabel EQUALS`` keeps the findings of that severity and drops the rest."""
    everything = client.get_findings()["Findings"]
    wanted = everything[0]["Severity"]["Label"]
    kept = client.get_findings(Filters={"SeverityLabel": [{"Value": wanted, "Comparison": "EQUALS"}]})
    assert kept["Findings"]
    assert {finding["Severity"]["Label"] for finding in kept["Findings"]} == {wanted}


def test_a_filter_over_an_attribute_the_findings_do_not_carry_is_empty(client: Any) -> None:
    """No finding carries malware, so a malware filter selects nothing.

    That is the honest answer: the attribute is absent, and an absent attribute does
    not match. It is NOT a filter that was ignored.
    """
    answer = client.get_findings(Filters={"MalwareName": [{"Value": "anything", "Comparison": "EQUALS"}]})
    assert answer["Findings"] == []


def test_a_filter_over_the_resource_narrows_the_answer(client: Any) -> None:
    """``ResourceId`` selects the finding of that resource and no other."""
    everything = client.get_findings()["Findings"]
    resource_id = next(
        finding["Resources"][0]["Id"]
        for finding in everything
        if finding["Resources"][0].get("Id")
    )
    kept = client.get_findings(Filters={"ResourceId": [{"Value": resource_id, "Comparison": "EQUALS"}]})
    assert len(kept["Findings"]) == 1
    assert kept["Findings"][0]["Resources"][0]["Id"] == resource_id


def test_a_negative_filter_keeps_the_others(client: Any) -> None:
    """``NOT_EQUALS`` on the account keeps the findings of the other accounts."""
    everything = client.get_findings()["Findings"]
    account = everything[0]["AwsAccountId"]
    kept = client.get_findings(
        Filters={"AwsAccountId": [{"Value": account, "Comparison": "NOT_EQUALS"}]},
    )
    assert kept["Findings"]
    assert account not in {finding["AwsAccountId"] for finding in kept["Findings"]}


def test_a_date_filter_uses_the_estates_clock(client: Any, estate: Any) -> None:
    """``DateRange`` counts back from the ESTATE's day, not from the host's.

    The relative window is measured against ``sim_now``. The estate is frozen and its
    findings are days old; a window measured from the wall clock would have moved on
    since the estate was generated, and the same question would have two answers.
    """
    everything = client.get_findings()["Findings"]
    assert everything
    # The estate's clock is the SIM's day; the findings were raised days before it.
    age = (estate.sim_now - estate.sim_start).days
    within = client.get_findings(
        Filters={"CreatedAt": [{"DateRange": {"Value": age + 1, "Unit": "DAYS"}}]},
    )
    assert len(within["Findings"]) == len(everything)
    # One day back from the estate's day is after every finding was raised.
    narrow = client.get_findings(
        Filters={"CreatedAt": [{"DateRange": {"Value": 1, "Unit": "DAYS", "Comparison": "WITHIN"}}]},
    )
    assert narrow["Findings"] == []


# ── the refusals ──────────────────────────────────────────────────────────────


def test_the_keyword_filter_is_refused(client: Any) -> None:
    """``Keyword`` is refused: the page publishes the value, not the fields it searches."""
    with pytest.raises(client.exceptions.InvalidInputException):
        client.get_findings(Filters={"Keyword": [{"Value": "lambda"}]})


def test_the_contains_word_comparison_is_refused(client: Any) -> None:
    """``CONTAINS_WORD`` belongs to ``GetFindingsV2``, not to this operation."""
    with pytest.raises(client.exceptions.InvalidInputException):
        client.get_findings(Filters={"Title": [{"Value": "x", "Comparison": "CONTAINS_WORD"}]})


def test_the_filterable_attributes_are_the_ones_the_api_declares() -> None:
    """The attributes the route filters on are EXACTLY the API's own filter shape.

    The service model is the machine statement of what ``GetFindings`` accepts. An
    emulator that filters on a name the real API rejects would answer a request the
    real one refuses with ``InvalidInputException`` -- and one that filters on fewer
    names than the API declares would refuse a request the real one answers. The two
    sets have to be the same set, minus ``Keyword``, which this route refuses on
    purpose (see the projection's module docstring).
    """
    from aws_sim.projections import securityhub as projection

    declared = set(_MODEL.shape_for("AwsSecurityFindingFilters").members)
    served = set(projection._ATTRIBUTES)
    assert served == declared - {"Keyword"}
    assert "ProcessedAt" not in served, (
        "the ASFF document has a ProcessedAt member, but the GetFindings filter shape "
        "does not declare it -- serving it would be more permissive than the API"
    )


def test_an_attribute_the_findings_do_not_carry_matches_nothing(client: Any) -> None:
    """A filter over an attribute no finding carries answers an empty list.

    The estate has no ``Malware`` finding, so filtering on ``MalwareName`` cannot
    answer with anything: an empty list is the honest answer, not an error.
    """
    answer = client.get_findings(Filters={"MalwareName": [{"Value": "x", "Comparison": "EQUALS"}]})
    assert answer["Findings"] == []


def _raw(http: Any, body: dict[str, Any]) -> Any:
    """A raw request to the route, for the requests botocore refuses to send.

    botocore validates the request against the service model BEFORE it goes on the
    wire -- it refuses an unknown filter attribute and a ``MaxResults`` out of the
    published range -- so those requests have to be written by hand to reach the
    emulator's own check.
    """
    return http.post("/findings", content=json.dumps(body), headers={"Content-Type": "application/json"})


def _assert_refused(response: Any) -> None:
    """The refusal is the one the service model declares, in the REST-JSON shape."""
    assert response.status_code == 400
    assert response.headers["x-amzn-errortype"] == "InvalidInputException"
    assert response.json()["message"]


def test_too_many_filter_attributes_are_refused(api_client: Any) -> None:
    """The page publishes the ceiling: ten finding attributes."""
    http, _ = api_client
    names = (
        "Title",
        "Description",
        "Id",
        "GeneratorId",
        "Region",
        "ProductName",
        "CompanyName",
        "SourceUrl",
        "RecordState",
        "WorkflowState",
        "VerificationState",
    )
    filters = {name: [{"Value": "x", "Comparison": "EQUALS"}] for name in names}
    _assert_refused(_raw(http, {"Filters": filters}))


def test_too_many_filter_values_are_refused(client: Any) -> None:
    """The page publishes the ceiling: twenty values per attribute."""
    values = [{"Value": f"v{index}", "Comparison": "EQUALS"} for index in range(21)]
    with pytest.raises(client.exceptions.InvalidInputException):
        client.get_findings(Filters={"Title": values})


def test_max_results_outside_the_published_range_is_refused(api_client: Any) -> None:
    """``MaxResults`` is "Minimum value of 1. Maximum value of 100"."""
    http, _ = api_client
    _assert_refused(_raw(http, {"MaxResults": 0}))
    _assert_refused(_raw(http, {"MaxResults": 101}))


def test_an_unknown_filter_attribute_is_refused(api_client: Any) -> None:
    """An attribute the API does not publish is refused, not ignored."""
    http, _ = api_client
    _assert_refused(_raw(http, {"Filters": {"NotAField": [{"Value": "x", "Comparison": "EQUALS"}]}}))


def test_a_get_on_findings_is_not_a_form_of_this_api(api_client: Any) -> None:
    """``GET /findings`` is not a form of this API: the operation is a ``POST``.

    The GET is not answered with findings -- the S3 router, which is registered last,
    takes any ``GET /{bucket}`` -- and what matters here is that the Security Hub
    answer is not on it.
    """
    http, _ = api_client
    response = http.get("/findings")
    assert "Findings" not in response.text


# ── the paginator and the sort ────────────────────────────────────────────────


def test_the_pages_together_are_the_whole_answer(client: Any) -> None:
    """The page token walks the whole answer, and the last page carries no token."""
    everything = client.get_findings()["Findings"]
    page = client.get_findings(MaxResults=10)
    assert len(page["Findings"]) == 10
    assert "NextToken" in page

    walked = [finding["Id"] for finding in page["Findings"]]
    token = page.get("NextToken")
    while token is not None:
        page = client.get_findings(MaxResults=10, NextToken=token)
        walked.extend(finding["Id"] for finding in page["Findings"])
        token = page.get("NextToken")
    assert walked == [finding["Id"] for finding in everything]


def test_a_token_from_another_query_is_refused(client: Any) -> None:
    """A page token belongs to the query that issued it."""
    page = client.get_findings(MaxResults=5, Filters={"SeverityLabel": [{"Value": "LOW"}]})
    if "NextToken" not in page:
        pytest.skip("this estate has one page for that filter")
    with pytest.raises(client.exceptions.InvalidInputException):
        client.get_findings(MaxResults=5, NextToken=page["NextToken"])


def test_the_sort_orders_the_answer(client: Any) -> None:
    """``SortCriteria`` orders the findings by the attribute it names."""
    ascending = client.get_findings(SortCriteria=[{"Field": "CreatedAt", "SortOrder": "asc"}])["Findings"]
    descending = client.get_findings(SortCriteria=[{"Field": "CreatedAt", "SortOrder": "desc"}])["Findings"]
    stamps = [finding["CreatedAt"] for finding in ascending]
    assert stamps == sorted(stamps)
    assert [finding["CreatedAt"] for finding in descending] == sorted(stamps, reverse=True)
    assert {finding["Id"] for finding in descending} == {finding["Id"] for finding in ascending}


def test_an_unknown_sort_field_is_refused(client: Any) -> None:
    """A field the API does not publish is refused, not ignored."""
    with pytest.raises(client.exceptions.InvalidInputException):
        client.get_findings(SortCriteria=[{"Field": "NotAField", "SortOrder": "asc"}])


def test_the_first_sort_criterion_is_the_primary_key(client: Any) -> None:
    """Two criteria: the FIRST one orders the findings, the second breaks the ties.

    The ``SortCriterion`` page publishes the collection and the two members, and does
    not publish how two criteria combine. The reading this route applies is the one the
    list's own order gives -- the first attribute named is the one the findings are
    ordered by -- and this test pins that reading so it cannot drift silently.
    """
    criteria = [
        {"Field": "SeverityLabel", "SortOrder": "asc"},
        {"Field": "CreatedAt", "SortOrder": "asc"},
    ]
    ordered = client.get_findings(SortCriteria=criteria)["Findings"]
    labels = [finding["Severity"]["Label"] for finding in ordered]
    assert labels == sorted(labels)
    for label in set(labels):
        stamps = [f["CreatedAt"] for f in ordered if f["Severity"]["Label"] == label]
        assert stamps == sorted(stamps), "the second criterion did not break the ties"
