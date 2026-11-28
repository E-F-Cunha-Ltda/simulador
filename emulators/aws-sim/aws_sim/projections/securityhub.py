"""The Security Hub projection: the estate's findings as ``GetFindings`` serves them.

WHAT THIS ROUTE IS
------------------
AWS Security Hub is the service that HOLDS the findings of an account and hands them
back. The shape it hands them back in is the **AWS Security Finding Format (ASFF)**, and
the operation is ``GetFindings`` -- ``POST /findings``, ``Content-type: application/json``
(https://docs.aws.amazon.com/securityhub/1.0/APIReference/API_GetFindings.html, consulted
2026-11-27). This projection builds that answer.

The findings it answers with are the estate's own: the ``NativeFinding`` records of the
canonical estate, projected to ASFF by **the renderer of the ``aws/security-hub-asff``
surface** -- :mod:`tools.synthetic_clouds.render.security_hub`. Reusing that renderer's
own projection functions is deliberate and is the whole reason this module is small:

* **the artifact and the live route cannot drift.** The renderer writes
  ``findings.json``; this route serves the same documents. A second implementation of the
  ASFF projection would be a second answer to "what does a finding look like", and the
  project has already been bitten by that class of drift (the delivery keys are the
  render's, never a rewrite).
* **the field-by-field discipline is the renderer's, not a copy of it.** Every field of
  the document comes from the canonical model or is emitted empty; the renderer's
  ``_require_projection`` guard fails closed on a value the model does not carry, and it
  runs on every document this route serves.

The one thing the renderer does not offer is an in-memory entry point -- its public API
writes files. This module therefore calls its projection functions directly. That is a
known seam: a public ``documents(estate)`` helper on the renderer would be the clean way,
and it is a change in the generator package, which is out of this emulator's write scope.

WHERE THE FINDINGS COME FROM (and where the posture checks live)
----------------------------------------------------------------
A finding here is "a security problem on an evaluated resource", and the estate's
``NativeFinding`` records are exactly that: each one is bound to a resource of the estate
(``resource_uuid``), carries the severity the provider reported, the day it was raised and
the evidence that produced it. The three native categories -- ``NETWORK``, ``IAM``,
``CONFIG`` -- are the three posture domains the FinOps consumer scans, and the ASFF
``Types`` the renderer writes say so in the published vocabulary.

The four AWS posture checks of the consumer keep their OWN surfaces in this emulator, and
they are not touched by this route:

===============  =========================================================
Check            Surface that carries it
===============  =========================================================
AWS Config       ``POST /`` (JSON-1.1, ``configservice``)
Security Groups  ``POST /`` (Query, ``Action=DescribeSecurityGroups``)
S3 public        ``GET /{bucket}?acl`` / ``?policy`` / ``?publicAccessBlock``
IAM without MFA  ``POST /`` (Query, ``Action=GetCredentialReport``)
===============  =========================================================

WHAT THIS ROUTE REFUSES, AND WHY
--------------------------------
Three of the request's documented shapes are refused rather than answered:

* ``Keyword`` -- the page publishes "A value for the keyword" and NOT the set of fields
  the keyword is searched in. Answering it would mean choosing that set by guesswork.
* ``CONTAINS_WORD`` -- the page says the operator "works only in the ``GetFindingsV2``,
  ``GetFindingStatisticsV2``, ``GetResourcesV2`` and ``GetResourcesStatisticsV2`` APIs",
  and this is ``GetFindings``.
* ``MapFilter`` with ``CONTAINS``/``NOT_CONTAINS`` -- the page says those operators "can
  be used only with automation rules".

Everything else the API documents is answered. A filter over an attribute that a finding
does not carry matches nothing -- which is the honest answer, and it is what an empty
``Findings`` list is for.

THE LIMITS ARE THE PUBLISHED ONES
----------------------------------
"You can filter by up to 10 finding attributes. For each attribute, you can provide up to
20 filter values." and ``MaxResults``: "Minimum value of 1. Maximum value of 100." Both
are enforced, because a request that breaks them has no documented answer and answering it
anyway would be a silent success. A request WITHOUT ``MaxResults`` gets the whole
matching set in one page: the page does not publish a default page size, and the estate is
one page.

THE PAGE TOKEN IS OPAQUE AND BOUND TO ITS QUERY
------------------------------------------------
``NextToken`` is documented as "The token that is required for pagination ... set the
value returned from the previous response". This module issues a token that encodes the
offset AND a fingerprint of the query that produced it, so a token replayed against a
different query is refused instead of answering a page of something else. The reference
instant used by the relative date filter (``DateRange``) is the ESTATE's own clock
(``sim_now``), never the host's: the estate is frozen, and two calls must not disagree.

TWO READINGS THE API DOES NOT PUBLISH
--------------------------------------
Two behaviours of this route are readings, not published rules, and both are declared
here rather than buried in the code:

* **the order of several sort criteria.** The ``SortCriterion`` page publishes "A
  collection of finding attributes used to sort findings", a ``Field`` and a
  ``SortOrder`` of ``asc | desc`` -- and does not publish how two criteria combine. The
  reading applied is the one the list's own order gives: the FIRST criterion is the
  primary key and the later ones break ties. A request with ONE criterion -- the only
  shape the page fully determines -- is answered the same way under any reading.
* **the combination of the conditions of a number filter.** The ``NumberFilter`` page
  publishes ``Eq``, ``Gt``, ``Gte``, ``Lt`` and ``Lte`` and calls each one "the
  condition to be applied to a single field", without saying how they combine. The
  reading applied is that they ALL hold.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import ipaddress
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

import botocore.session
from tools.synthetic_clouds.model.estate import CanonicalEstate
from tools.synthetic_clouds.render import security_hub as asff

#: "You can filter by up to 10 finding attributes." -- API_GetFindings.html.
MAX_FILTER_ATTRIBUTES = 10
#: "For each attribute, you can provide up to 20 filter values." -- API_GetFindings.html.
MAX_FILTER_VALUES = 20
#: "Valid Range: Minimum value of 1. Maximum value of 100." -- API_GetFindings.html.
MIN_MAX_RESULTS = 1
MAX_MAX_RESULTS = 100

#: The string comparisons the ``StringFilter`` page publishes.
STRING_COMPARISONS: frozenset[str] = frozenset(
    {"EQUALS", "PREFIX", "NOT_EQUALS", "PREFIX_NOT_EQUALS", "CONTAINS", "NOT_CONTAINS"}
)
#: The comparisons that LOOK FOR the value. On the same field they are joined by OR.
_POSITIVE = frozenset({"EQUALS", "PREFIX", "CONTAINS"})
#: The comparisons that LOOK AWAY from the value. On the same field they are joined by AND.
_NEGATIVE = frozenset({"NOT_EQUALS", "PREFIX_NOT_EQUALS", "NOT_CONTAINS"})
#: The comparisons the ``MapFilter`` page publishes.
MAP_COMPARISONS: frozenset[str] = frozenset({"EQUALS", "NOT_EQUALS", "CONTAINS", "NOT_CONTAINS"})
#: The date-range comparisons the ``DateRange`` page publishes.
DATE_RANGE_COMPARISONS: frozenset[str] = frozenset({"WITHIN", "OLDER_THAN"})
#: The date-range unit the ``DateRange`` page publishes.
DATE_RANGE_UNITS: frozenset[str] = frozenset({"DAYS"})
#: The sort orders the ``SortCriterion`` page publishes (lowercase).
SORT_ORDERS: frozenset[str] = frozenset({"asc", "desc"})


class InvalidInputError(Exception):
    """A request Security Hub refuses with ``InvalidInputException``."""


@dataclass(frozen=True, slots=True)
class _Attribute:
    """One filterable attribute: where its value lives in the document, and its shape.

    ``path`` is the walk into the ASFF document. The segment ``Resources[]`` means the
    specification's own spelling for "the first item of the ``Resources`` array" -- the
    documents carry exactly one, because the model binds one resource to one finding. A
    segment with slashes (``Details/AwsEc2Instance/Type``) is a walk through the nested
    members of the details object.
    """

    path: tuple[str, ...]
    kind: str  # string | number | date | map | boolean | ip


def _resource(path: str) -> tuple[str, ...]:
    """The path of a member of the finding's own ``Resources`` item."""
    return ("Resources[]", path)


#: Where each filterable attribute lives in the ASFF document.
#:
#: A member the finding does not carry resolves to nothing, and a filter over it matches
#: nothing -- which is the honest answer for an attribute the estate has no value for.
#: The names are the ASFF member names; the members the ``aws/security-hub-asff``
#: specification does not enumerate are absent from the document itself.
#:
#: **The set of names is the API's, not a list written by hand.** It is exactly the
#: members of the ``AwsSecurityFindingFilters`` shape of the ``securityhub`` service
#: model, minus ``Keyword`` (refused, see the module docstring). The service model is
#: the machine statement of what ``GetFindings`` accepts, and accepting a name it does
#: not declare would make this route MORE permissive than the real API -- a request the
#: real one rejects with ``InvalidInputException`` would be answered here. A test pins
#: the two sets together so the map cannot drift from the shape.
_ATTRIBUTES: dict[str, _Attribute] = {
    # -- the finding's own members ------------------------------------------------
    "AwsAccountId": _Attribute(("AwsAccountId",), "string"),
    "AwsAccountName": _Attribute(("AwsAccountName",), "string"),
    "CompanyName": _Attribute(("CompanyName",), "string"),
    "Confidence": _Attribute(("Confidence",), "number"),
    "Criticality": _Attribute(("Criticality",), "number"),
    "CreatedAt": _Attribute(("CreatedAt",), "date"),
    "Description": _Attribute(("Description",), "string"),
    "FirstObservedAt": _Attribute(("FirstObservedAt",), "date"),
    "GeneratorId": _Attribute(("GeneratorId",), "string"),
    "Id": _Attribute(("Id",), "string"),
    "LastObservedAt": _Attribute(("LastObservedAt",), "date"),
    "ProductArn": _Attribute(("ProductArn",), "string"),
    "ProductName": _Attribute(("ProductName",), "string"),
    "RecordState": _Attribute(("RecordState",), "string"),
    "Region": _Attribute(("Region",), "string"),
    "SourceUrl": _Attribute(("SourceUrl",), "string"),
    "Title": _Attribute(("Title",), "string"),
    "Type": _Attribute(("Types",), "string"),
    "UpdatedAt": _Attribute(("UpdatedAt",), "date"),
    "VerificationState": _Attribute(("VerificationState",), "string"),
    "Sample": _Attribute(("Sample",), "boolean"),
    "ProductFields": _Attribute(("ProductFields",), "map"),
    "UserDefinedFields": _Attribute(("UserDefinedFields",), "map"),
    # -- the nested members the specification enumerates ---------------------------
    "SeverityLabel": _Attribute(("Severity", "Label"), "string"),
    "SeverityNormalized": _Attribute(("Severity", "Normalized"), "number"),
    "SeverityProduct": _Attribute(("Severity", "Product"), "number"),
    "FindingProviderFieldsConfidence": _Attribute(("FindingProviderFields", "Confidence"), "number"),
    "FindingProviderFieldsCriticality": _Attribute(("FindingProviderFields", "Criticality"), "number"),
    "FindingProviderFieldsSeverityLabel": _Attribute(
        ("FindingProviderFields", "Severity", "Label"), "string"
    ),
    "FindingProviderFieldsSeverityOriginal": _Attribute(
        ("FindingProviderFields", "Severity", "Original"), "string"
    ),
    "FindingProviderFieldsTypes": _Attribute(("FindingProviderFields", "Types"), "string"),
    "ComplianceStatus": _Attribute(("Compliance", "Status"), "string"),
    "ComplianceSecurityControlId": _Attribute(("Compliance", "SecurityControlId"), "string"),
    "ComplianceAssociatedStandardsId": _Attribute(
        ("Compliance", "AssociatedStandards", "StandardsId"), "string"
    ),
    "ComplianceSecurityControlParametersName": _Attribute(
        ("Compliance", "SecurityControlParameters", "Name"), "string"
    ),
    "ComplianceSecurityControlParametersValue": _Attribute(
        ("Compliance", "SecurityControlParameters", "Value"), "string"
    ),
    "WorkflowStatus": _Attribute(("Workflow", "Status"), "string"),
    "WorkflowState": _Attribute(("WorkflowState",), "string"),
    "NoteText": _Attribute(("Note", "Text"), "string"),
    "NoteUpdatedAt": _Attribute(("Note", "UpdatedAt"), "date"),
    "NoteUpdatedBy": _Attribute(("Note", "UpdatedBy"), "string"),
    "RecommendationText": _Attribute(("Remediation", "Recommendation", "Text"), "string"),
    "RelatedFindingsId": _Attribute(("RelatedFindings", "Id"), "string"),
    "RelatedFindingsProductArn": _Attribute(("RelatedFindings", "ProductArn"), "string"),
    "FindingProviderFieldsRelatedFindingsId": _Attribute(
        ("FindingProviderFields", "RelatedFindings", "Id"), "string"
    ),
    "FindingProviderFieldsRelatedFindingsProductArn": _Attribute(
        ("FindingProviderFields", "RelatedFindings", "ProductArn"), "string"
    ),
    # -- the resource's own members ------------------------------------------------
    "ResourceId": _Attribute(_resource("Id"), "string"),
    "ResourceType": _Attribute(_resource("Type"), "string"),
    "ResourceRegion": _Attribute(_resource("Region"), "string"),
    "ResourcePartition": _Attribute(_resource("Partition"), "string"),
    "ResourceProvider": _Attribute(_resource("Provider"), "string"),
    "ResourceTags": _Attribute(_resource("Tags"), "map"),
    "ResourceApplicationArn": _Attribute(_resource("ApplicationArn"), "string"),
    "ResourceApplicationName": _Attribute(_resource("ApplicationName"), "string"),
    "ResourceOwnerAccountId": _Attribute(_resource("Owner/AccountId"), "string"),
    "ResourceOwnerOrgId": _Attribute(_resource("Owner/OrgId"), "string"),
    "ResourceAwsEc2InstanceType": _Attribute(_resource("Details/AwsEc2Instance/Type"), "string"),
    "ResourceAwsEc2InstanceImageId": _Attribute(_resource("Details/AwsEc2Instance/ImageId"), "string"),
    "ResourceAwsEc2InstanceKeyName": _Attribute(_resource("Details/AwsEc2Instance/KeyName"), "string"),
    "ResourceAwsEc2InstanceIamInstanceProfileArn": _Attribute(
        _resource("Details/AwsEc2Instance/IamInstanceProfileArn"), "string"
    ),
    "ResourceAwsEc2InstanceVpcId": _Attribute(_resource("Details/AwsEc2Instance/VpcId"), "string"),
    "ResourceAwsEc2InstanceSubnetId": _Attribute(
        _resource("Details/AwsEc2Instance/SubnetId"), "string"
    ),
    "ResourceAwsEc2InstanceLaunchedAt": _Attribute(
        _resource("Details/AwsEc2Instance/LaunchedAt"), "date"
    ),
    "ResourceAwsEc2InstanceIpV4Addresses": _Attribute(
        _resource("Details/AwsEc2Instance/IpV4Addresses"), "ip"
    ),
    "ResourceAwsEc2InstanceIpV6Addresses": _Attribute(
        _resource("Details/AwsEc2Instance/IpV6Addresses"), "ip"
    ),
    "ResourceAwsS3BucketOwnerId": _Attribute(_resource("Details/AwsS3Bucket/OwnerId"), "string"),
    "ResourceAwsS3BucketOwnerName": _Attribute(_resource("Details/AwsS3Bucket/OwnerName"), "string"),
    "ResourceAwsIamUserUserName": _Attribute(_resource("Details/AwsIamUser/UserName"), "string"),
    "ResourceAwsIamAccessKeyUserName": _Attribute(
        _resource("Details/AwsIamAccessKey/UserName"), "string"
    ),
    "ResourceAwsIamAccessKeyPrincipalName": _Attribute(
        _resource("Details/AwsIamAccessKey/PrincipalName"), "string"
    ),
    "ResourceAwsIamAccessKeyStatus": _Attribute(
        _resource("Details/AwsIamAccessKey/Status"), "string"
    ),
    "ResourceAwsIamAccessKeyCreatedAt": _Attribute(
        _resource("Details/AwsIamAccessKey/CreateDate"), "date"
    ),
    "ResourceContainerName": _Attribute(_resource("Details/Container/Name"), "string"),
    "ResourceContainerImageId": _Attribute(_resource("Details/Container/ImageId"), "string"),
    "ResourceContainerImageName": _Attribute(_resource("Details/Container/ImageName"), "string"),
    "ResourceContainerLaunchedAt": _Attribute(
        _resource("Details/Container/LaunchedAt"), "date"
    ),
    "ResourceDetailsOther": _Attribute(_resource("Details/Other"), "map"),
    # -- the members the estate carries nothing for -------------------------------
    "MalwareName": _Attribute(("Malware", "Name"), "string"),
    "MalwareType": _Attribute(("Malware", "Type"), "string"),
    "MalwarePath": _Attribute(("Malware", "Path"), "string"),
    "MalwareState": _Attribute(("Malware", "State"), "string"),
    "NetworkDirection": _Attribute(("Network", "Direction"), "string"),
    "NetworkProtocol": _Attribute(("Network", "Protocol"), "string"),
    "NetworkSourceIpV4": _Attribute(("Network", "SourceIpV4", "IpAddressV4"), "ip"),
    "NetworkSourceIpV6": _Attribute(("Network", "SourceIpV6", "IpAddressV4"), "ip"),
    "NetworkSourcePort": _Attribute(("Network", "SourcePort"), "number"),
    "NetworkSourceDomain": _Attribute(("Network", "SourceDomain", "Value"), "string"),
    "NetworkSourceMac": _Attribute(("Network", "SourceMac", "Value"), "string"),
    "NetworkDestinationIpV4": _Attribute(("Network", "DestinationIpV4", "IpAddressV4"), "ip"),
    "NetworkDestinationIpV6": _Attribute(("Network", "DestinationIpV6", "IpAddressV4"), "ip"),
    "NetworkDestinationPort": _Attribute(("Network", "DestinationPort"), "number"),
    "NetworkDestinationDomain": _Attribute(("Network", "DestinationDomain", "Value"), "string"),
    "ProcessName": _Attribute(("Process", "Name"), "string"),
    "ProcessPath": _Attribute(("Process", "Path"), "string"),
    "ProcessPid": _Attribute(("Process", "Pid"), "number"),
    "ProcessParentPid": _Attribute(("Process", "ParentPid"), "number"),
    "ProcessLaunchedAt": _Attribute(("Process", "LaunchedAt"), "date"),
    "ProcessTerminatedAt": _Attribute(("Process", "TerminatedAt"), "date"),
    "ThreatIntelIndicatorType": _Attribute(("ThreatIntelIndicators", "Type"), "string"),
    "ThreatIntelIndicatorValue": _Attribute(("ThreatIntelIndicators", "Value"), "string"),
    "ThreatIntelIndicatorCategory": _Attribute(("ThreatIntelIndicators", "Category"), "string"),
    "ThreatIntelIndicatorLastObservedAt": _Attribute(
        ("ThreatIntelIndicators", "LastObservedAt"), "date"
    ),
    "ThreatIntelIndicatorSource": _Attribute(("ThreatIntelIndicators", "Source"), "string"),
    "ThreatIntelIndicatorSourceUrl": _Attribute(("ThreatIntelIndicators", "SourceUrl"), "string"),
    "VulnerabilitiesExploitAvailable": _Attribute(("Vulnerabilities", "ExploitAvailable"), "string"),
    "VulnerabilitiesFixAvailable": _Attribute(("Vulnerabilities", "FixAvailable"), "string"),
}

#: The attribute the ``Keyword`` filter searches. It is refused, and the reason is in the
#: module docstring: the page publishes the value, not the fields it is searched in.
KEYWORD_ATTRIBUTE = "Keyword"

_MODEL: Any = None
_FILTER_KINDS: dict[str, str] | None = None


def _service_model() -> Any:
    """Security Hub's own model, loaded once: the vocabulary of the request is its."""
    global _MODEL
    if _MODEL is None:
        _MODEL = botocore.session.get_session().get_service_model("securityhub")
    return _MODEL


def _kinds() -> dict[str, str]:
    """Map every documented filter attribute to the shape of the filter it takes.

    The vocabulary comes from the service model rather than from a list typed here: the
    model IS the AWS contract, and a filter attribute whose shape this projection does
    not know would be a filter this projection cannot answer.
    """
    global _FILTER_KINDS
    if _FILTER_KINDS is None:
        shapes = {
            "StringFilterList": "string",
            "NumberFilterList": "number",
            "DateFilterList": "date",
            "MapFilterList": "map",
            "BooleanFilterList": "boolean",
            "IpFilterList": "ip",
            "KeywordFilterList": "keyword",
        }
        resolved: dict[str, str] = {}
        members = _service_model().shape_for("AwsSecurityFindingFilters").members
        for name, shape in members.items():
            kind = shapes.get(shape.name)
            if kind is not None:
                resolved[name] = kind
        _FILTER_KINDS = resolved
    return _FILTER_KINDS


def documents(estate: CanonicalEstate) -> tuple[dict[str, Any], ...]:
    """The estate's AWS findings as ASFF documents, in the renderer's own order.

    The documents are the ones the ``aws/security-hub-asff`` renderer writes: the same
    projection, the same guards, the same fields. Nothing here adds, removes or reorders
    a member of the finding.
    """
    model = asff._AsffModel(estate)
    built: list[dict[str, Any]] = []
    for finding in asff._aws_findings(estate):
        resource = model.resource_of(finding)
        built.append(
            asff._finding(
                finding,
                resource,
                account_name=model.account_name.get(resource.parent_scope_id, ""),
                model=model,
            )
        )
    return tuple(built)


def _read(document: Mapping[str, Any], path: Sequence[str]) -> Any:
    """Walk ``path`` into the document; a member the finding does not carry is nothing."""
    current: Any = document
    for segment in path:
        if segment == "Resources[]":
            items = current.get("Resources") if isinstance(current, Mapping) else None
            current = items[0] if items else None
            continue
        if "/" in segment:
            head, _, tail = segment.partition("/")
            if not isinstance(current, Mapping):
                return None
            current = current.get(head)
            for part in tail.split("/"):
                if not isinstance(current, Mapping):
                    return None
                current = current.get(part)
            continue
        if not isinstance(current, Mapping):
            return None
        current = current.get(segment)
    return current


def _value(document: Mapping[str, Any], attribute: _Attribute) -> Any:
    """The value of one attribute in one finding, or ``None`` when it has none."""
    return _read(document, attribute.path)


def _as_text(value: Any) -> str | None:
    """A comparable text for a string attribute, or ``None``.

    A multi-valued attribute (``Types``) is read by its FIRST member, which is what an
    ordering needs; the comparisons read the whole list (see :func:`_string_filter_matches`).
    """
    if value is None:
        return None
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        parts = [item for item in value if isinstance(item, str)]
        return parts[0] if parts else None
    return str(value)


def _as_number(value: Any) -> float | None:
    """A comparable number for a numeric attribute, or ``None``."""
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    return None


def _as_instant(value: Any) -> datetime | None:
    """A comparable instant for a date attribute, or ``None``.

    The ASFF instants are ISO 8601 UTC with milliseconds (``2017-03-22T13:22:13.933Z``),
    which is what the documents carry and what the filter's ``Start``/``End`` must be
    compared against.
    """
    if not isinstance(value, str) or not value:
        return None
    try:
        moment = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return moment if moment.tzinfo is not None else moment.replace(tzinfo=UTC)


def _string_matches(value: str | None, comparison: str, needle: str) -> bool:
    """Whether one string comparison holds for one value.

    The comparisons are the ``StringFilter`` page's, and the page says the values are
    case sensitive. A value the finding does not carry satisfies the NEGATIVE
    comparisons (it is not equal to the needle, it does not start with it, it does not
    contain it) and satisfies none of the positive ones.
    """
    if comparison == "EQUALS":
        return value == needle
    if comparison == "PREFIX":
        return value is not None and value.startswith(needle)
    if comparison == "CONTAINS":
        return value is not None and needle in value
    if comparison == "NOT_EQUALS":
        return value != needle
    if comparison == "PREFIX_NOT_EQUALS":
        return value is None or not value.startswith(needle)
    if comparison == "NOT_CONTAINS":
        return value is None or needle not in value
    raise InvalidInputError(f"Comparison {comparison!r} is not a string comparison.")


def _number_matches(value: float | None, conditions: Mapping[str, Any]) -> bool:
    """Whether a numeric attribute satisfies the conditions of one number filter.

    The page publishes the five conditions without saying how several of them combine;
    they are read as conditions that ALL hold, which is the reading of "the condition to
    be applied to a single field".
    """
    if value is None:
        return False
    if "Eq" in conditions and value != float(conditions["Eq"]):
        return False
    if "Gt" in conditions and not value > float(conditions["Gt"]):
        return False
    if "Gte" in conditions and not value >= float(conditions["Gte"]):
        return False
    if "Lt" in conditions and not value < float(conditions["Lt"]):
        return False
    if "Lte" in conditions and not value <= float(conditions["Lte"]):
        return False
    return True


def _ip_matches(value: Any, cidr: str) -> bool:
    """Whether one of the finding's addresses falls inside the filter's CIDR.

    The ``IpFilter`` page publishes the filter's ``Cidr`` and nothing else; the reading
    is the only one the shape allows -- the address is inside the range. An address the
    finding does not carry is not inside any range.
    """
    try:
        network = ipaddress.ip_network(cidr, strict=False)
    except ValueError as exc:
        raise InvalidInputError(f"Cidr {cidr!r} is not a valid CIDR range.") from exc
    addresses = value if isinstance(value, list) else [value]
    for address in addresses:
        if not isinstance(address, str):
            continue
        try:
            if ipaddress.ip_address(address) in network:
                return True
        except ValueError:
            continue
    return False


def _map_value(document: Mapping[str, Any], attribute: _Attribute, key: str) -> str | None:
    """The value a map filter names, or ``None`` when the finding has no such entry."""
    mapping = _value(document, attribute)
    if not isinstance(mapping, Mapping):
        return None
    found = mapping.get(key)
    return found if isinstance(found, str) else None


def _date_matches(
    value: datetime | None,
    conditions: Mapping[str, Any],
    reference: datetime,
) -> bool:
    """Whether a date attribute satisfies one date filter.

    ``Start``/``End`` are absolute instants. ``DateRange`` is RELATIVE -- the page
    publishes a number of ``DAYS`` and a comparison (``WITHIN`` by default, or
    ``OLDER_THAN``) -- and the instant it is relative to is the ESTATE's clock, not the
    host's: the estate is frozen and two calls must not disagree.
    """
    if value is None:
        return False
    start = conditions.get("Start")
    end = conditions.get("End")
    if start is not None:
        bound = _as_instant(start)
        if bound is None:
            raise InvalidInputError(f"Start {start!r} is not a valid timestamp.")
        if value < bound:
            return False
    if end is not None:
        bound = _as_instant(end)
        if bound is None:
            raise InvalidInputError(f"End {end!r} is not a valid timestamp.")
        if value > bound:
            return False
    date_range = conditions.get("DateRange")
    if isinstance(date_range, Mapping):
        comparison = str(date_range.get("Comparison") or "WITHIN")
        if comparison not in DATE_RANGE_COMPARISONS:
            raise InvalidInputError(f"Comparison {comparison!r} is not a date range comparison.")
        unit = str(date_range.get("Unit") or "DAYS")
        if unit not in DATE_RANGE_UNITS:
            raise InvalidInputError(f"Unit {unit!r} is not a date range unit.")
        try:
            days = int(date_range.get("Value") or 0)
        except (TypeError, ValueError) as exc:
            raise InvalidInputError("DateRange.Value must be an integer.") from exc
        window = reference - timedelta(days=days)
        if comparison == "WITHIN" and value < window:
            return False
        if comparison == "OLDER_THAN" and value >= window:
            return False
    return True


def _split_filters(
    filters: Sequence[Mapping[str, Any]],
    allowed: frozenset[str],
) -> tuple[list[Mapping[str, Any]], list[Mapping[str, Any]]]:
    """Split one attribute's filters into the ones that look for and the ones that don't.

    The ``StringFilter`` page publishes the two groups and says how each group combines
    on the same field: the positive ones are joined by OR, the negative ones by AND.
    """
    positive: list[Mapping[str, Any]] = []
    negative: list[Mapping[str, Any]] = []
    for entry in filters:
        comparison = str(entry.get("Comparison") or "EQUALS")
        if comparison not in allowed:
            raise InvalidInputError(f"Comparison {comparison!r} is not a supported comparison.")
        (positive if comparison in _POSITIVE else negative).append(entry)
    return positive, negative


def _string_filter_matches(
    document: Mapping[str, Any],
    attribute: _Attribute,
    filters: Sequence[Mapping[str, Any]],
) -> bool:
    """Whether one finding satisfies one attribute's string filters.

    The page's rules, applied as written: the comparisons that look FOR the value are
    joined by OR, the ones that look AWAY from it are joined by AND, and the two
    combinations the page forbids are refused.

    A multi-valued attribute (``Types``) is read member by member: the positive
    comparisons hold when ANY member matches, and the negative ones when NO member
    matches -- "the finding's types include none equal to the needle".
    """
    for entry in filters:
        if str(entry.get("Comparison") or "") == "CONTAINS_WORD":
            raise InvalidInputError(
                "Comparison 'CONTAINS_WORD' is not served by GetFindings; the AWS page "
                "publishes it for GetFindingsV2, GetFindingStatisticsV2, GetResourcesV2 "
                "and GetResourcesStatisticsV2 only."
            )
    positive, negative = _split_filters(filters, STRING_COMPARISONS)
    comparisons = {str(entry.get("Comparison") or "EQUALS") for entry in filters}
    if "CONTAINS" in comparisons and "NOT_CONTAINS" in comparisons:
        raise InvalidInputError(
            "A CONTAINS filter cannot be combined with a NOT_CONTAINS filter on the "
            "same attribute."
        )
    if "EQUALS" in comparisons and comparisons & {"NOT_EQUALS", "PREFIX_NOT_EQUALS"}:
        raise InvalidInputError(
            "An EQUALS filter cannot be combined with a NOT_EQUALS or PREFIX_NOT_EQUALS "
            "filter on the same attribute."
        )

    raw = _value(document, attribute)
    values = [item for item in raw if isinstance(item, str)] if isinstance(raw, list) else [raw]
    if not isinstance(raw, list) and raw is not None and not isinstance(raw, str):
        values = []
    if positive and not any(
        _string_matches(item, str(entry.get("Comparison") or "EQUALS"), str(entry.get("Value") or ""))
        for entry in positive
        for item in values
    ):
        return False
    if negative and not all(
        _string_matches(item, str(entry.get("Comparison") or "EQUALS"), str(entry.get("Value") or ""))
        for entry in negative
        for item in values
    ):
        return False
    return True


def _map_filter_matches(
    document: Mapping[str, Any],
    attribute: _Attribute,
    filters: Sequence[Mapping[str, Any]],
) -> bool:
    """Whether one finding satisfies one attribute's map filters.

    The page publishes the same OR/AND grouping as the string filters, and two refusals
    of its own: ``CONTAINS``/``NOT_CONTAINS`` "can be used only with automation rules",
    and the two combinations the page forbids.
    """
    for entry in filters:
        comparison = str(entry.get("Comparison") or "EQUALS")
        if comparison in {"CONTAINS", "NOT_CONTAINS"}:
            raise InvalidInputError(
                f"Comparison {comparison!r} is not served by GetFindings; the AWS page "
                "publishes it for automation rules only."
            )
    positive, negative = _split_filters(filters, MAP_COMPARISONS)
    comparisons = {str(entry.get("Comparison") or "EQUALS") for entry in filters}
    if "EQUALS" in comparisons and "NOT_EQUALS" in comparisons:
        raise InvalidInputError(
            "An EQUALS filter cannot be combined with a NOT_EQUALS filter on the same "
            "attribute."
        )

    if positive and not any(
        _string_matches(
            _map_value(document, attribute, str(entry.get("Key") or "")),
            str(entry.get("Comparison") or "EQUALS"),
            str(entry.get("Value") or ""),
        )
        for entry in positive
    ):
        return False
    if negative and not all(
        _string_matches(
            _map_value(document, attribute, str(entry.get("Key") or "")),
            str(entry.get("Comparison") or "EQUALS"),
            str(entry.get("Value") or ""),
        )
        for entry in negative
    ):
        return False
    return True


def _matches(
    document: Mapping[str, Any],
    name: str,
    kind: str,
    filters: Sequence[Mapping[str, Any]],
    reference: datetime,
) -> bool:
    """Whether one finding satisfies one attribute's filters."""
    attribute = _ATTRIBUTES.get(name)
    if attribute is None:
        raise InvalidInputError(f"Filter attribute {name!r} is not served by this simulator.")
    if kind == "string":
        return _string_filter_matches(document, attribute, filters)
    if kind == "map":
        return _map_filter_matches(document, attribute, filters)
    if kind == "number":
        number = _as_number(_value(document, attribute))
        return all(_number_matches(number, entry) for entry in filters)
    if kind == "boolean":
        flag = _value(document, attribute)
        if not isinstance(flag, bool):
            return False
        return any(flag is bool(entry.get("Value")) for entry in filters)
    if kind == "ip":
        addresses = _value(document, attribute)
        return any(_ip_matches(addresses, str(entry.get("Cidr") or "")) for entry in filters)
    if kind == "date":
        instant = _as_instant(_value(document, attribute))
        return all(_date_matches(instant, entry, reference) for entry in filters)
    raise InvalidInputError(f"Filter attribute {name!r} has a filter shape this simulator cannot read.")


def _sort_key(document: Mapping[str, Any], name: str) -> tuple[int, Any]:
    """The sort key of one finding for one attribute.

    A finding that does not carry the attribute sorts AFTER the ones that do, in
    ascending order -- and, the comparison being reversed, before them in descending
    order.
    """
    attribute = _ATTRIBUTES.get(name)
    if attribute is None:
        raise InvalidInputError(f"Sort field {name!r} is not served by this simulator.")
    value = _value(document, attribute)
    if attribute.kind == "number":
        number = _as_number(value)
        return (0, number) if number is not None else (1, 0.0)
    if attribute.kind == "date":
        instant = _as_instant(value)
        return (0, instant.timestamp()) if instant is not None else (1, 0.0)
    if attribute.kind == "boolean":
        return (0, bool(value)) if isinstance(value, bool) else (1, False)
    if attribute.kind == "map":
        return (0, "") if isinstance(value, Mapping) else (1, "")
    text = _as_text(value)
    return (0, text) if text is not None else (1, "")


def _fingerprint(filters: Mapping[str, Any], sort: Sequence[Mapping[str, Any]]) -> str:
    """The fingerprint of a query: what a page token is bound to."""
    payload = json.dumps(
        {"filters": filters, "sort": list(sort)},
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    )
    return hashlib.sha256(payload.encode()).hexdigest()[:16]


def _encode_token(offset: int, fingerprint: str) -> str:
    """The opaque page token: the offset and the fingerprint of its query."""
    raw = f"{offset}:{fingerprint}".encode()
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def _decode_token(token: str) -> tuple[int, str]:
    """Read a page token back into its offset and fingerprint."""
    padded = token + "=" * (-len(token) % 4)
    try:
        raw = base64.urlsafe_b64decode(padded.encode()).decode()
    except (binascii.Error, UnicodeDecodeError) as exc:
        raise InvalidInputError("NextToken is not a token this simulator issued.") from exc
    offset, _, fingerprint = raw.partition(":")
    if not offset.isdigit():
        raise InvalidInputError("NextToken is not a token this simulator issued.")
    return int(offset), fingerprint


def _reference_instant(estate: CanonicalEstate) -> datetime:
    """The instant the relative date filter counts back from: the estate's own clock.

    The estate is frozen at ``sim_now``; a relative window measured from the host's
    clock would make two calls for the same estate disagree, and would make the answer
    depend on when the question was asked.
    """
    day = estate.sim_now
    return datetime(day.year, day.month, day.day, tzinfo=UTC)


def query(estate: CanonicalEstate, body: Mapping[str, Any]) -> dict[str, Any]:
    """Answer one ``GetFindings`` request with the response the API documents.

    The answer is ``Findings`` (the list the page requires) and, when there is another
    page, ``NextToken``.
    """
    kinds = _kinds()
    filters = body.get("Filters") or {}
    if not isinstance(filters, Mapping):
        raise InvalidInputError("Filters must be an object.")
    if len(filters) > MAX_FILTER_ATTRIBUTES:
        raise InvalidInputError(
            f"A request may filter by at most {MAX_FILTER_ATTRIBUTES} finding attributes; "
            f"this one names {len(filters)}."
        )
    sort = body.get("SortCriteria") or []
    if not isinstance(sort, Sequence) or isinstance(sort, (str, bytes)):
        raise InvalidInputError("SortCriteria must be a list.")

    max_results = body.get("MaxResults")
    if max_results is not None:
        if not isinstance(max_results, int) or isinstance(max_results, bool):
            raise InvalidInputError("MaxResults must be an integer.")
        if not MIN_MAX_RESULTS <= max_results <= MAX_MAX_RESULTS:
            raise InvalidInputError(
                f"MaxResults must be between {MIN_MAX_RESULTS} and {MAX_MAX_RESULTS}; got {max_results}."
            )

    reference = _reference_instant(estate)
    found = list(documents(estate))

    for name, entries in filters.items():
        if name == KEYWORD_ATTRIBUTE:
            raise InvalidInputError(
                "The Keyword filter is not served by this simulator; the AWS page "
                "publishes the keyword's value but not the set of fields it is searched "
                "in."
            )
        kind = kinds.get(name)
        if kind is None:
            raise InvalidInputError(f"Filter attribute {name!r} is not served by this simulator.")
        if not isinstance(entries, Sequence) or isinstance(entries, (str, bytes)):
            raise InvalidInputError(f"Filter {name!r} must be a list of filter values.")
        if len(entries) > MAX_FILTER_VALUES:
            raise InvalidInputError(
                f"Filter {name!r} has {len(entries)} values; at most {MAX_FILTER_VALUES} "
                "are allowed per attribute."
            )
        found = [
            document for document in found if _matches(document, name, kind, list(entries), reference)
        ]

    for criterion in reversed(list(sort)):
        if not isinstance(criterion, Mapping):
            raise InvalidInputError("Each SortCriteria entry must be an object.")
        field = str(criterion.get("Field") or "")
        if not field:
            raise InvalidInputError("SortCriteria.Field is required.")
        order = str(criterion.get("SortOrder") or "asc").lower()
        if order not in SORT_ORDERS:
            raise InvalidInputError(f"SortOrder {order!r} is not 'asc' or 'desc'.")
        if field not in _ATTRIBUTES:
            raise InvalidInputError(f"Sort field {field!r} is not served by this simulator.")
        # The criteria are applied in REVERSE order because the sort is stable: sorting
        # by the last criterion first and by the first criterion last leaves the FIRST
        # criterion as the primary key. The page publishes the list and does not publish
        # how several criteria combine, so this is the reading the list's own order
        # gives -- the first attribute named is the one the findings are ordered by.
        found.sort(key=lambda document: _sort_key(document, field), reverse=order == "desc")

    fingerprint = _fingerprint(dict(filters), list(sort))
    offset = 0
    token = body.get("NextToken")
    if token is not None:
        if not isinstance(token, str) or not token:
            raise InvalidInputError("NextToken must be a non-empty string.")
        offset, token_fingerprint = _decode_token(token)
        if token_fingerprint != fingerprint:
            raise InvalidInputError("NextToken belongs to a different query.")
        if offset > len(found):
            raise InvalidInputError("NextToken points past the end of the result set.")

    if max_results is None:
        return {"Findings": found[offset:]}
    page = found[offset : offset + max_results]
    following = offset + len(page)
    answer: dict[str, Any] = {"Findings": page}
    if following < len(found):
        answer["NextToken"] = _encode_token(following, fingerprint)
    return answer
