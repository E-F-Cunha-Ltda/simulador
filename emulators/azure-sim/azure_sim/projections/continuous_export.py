"""Microsoft Defender for Cloud — continuous export: the exported records and their destinations.

WHAT THIS MODULE IS
-------------------
``specs/azure/defender-for-cloud-continuous-export.schema.json`` declares the native
destination of the Defender for Cloud continuous export as
``log-analytics+event-hub+logic-apps``: a Log Analytics workspace, an Azure Event Hubs
namespace and an Azure Logic App. This module owns the part of that surface the three
service routers share — **the records the export carries** and **the destinations it
carries them to**. ``projections/loganalytics.py``, ``projections/eventhubs.py`` and
``projections/logicapps.py`` render the same facts into each service's own resource shape.

Official documentation consulted on **2026-11-27**:

* "Export alerts and recommendations with continuous export" —
  <https://learn.microsoft.com/en-us/azure/defender-for-cloud/benefits-of-continuous-export>
* "Set up continuous export with REST API" (Automations - Get, api-version
  ``2023-12-01-preview``) —
  <https://learn.microsoft.com/en-us/rest/api/defenderforcloud-composite/automations/get?view=rest-defenderforcloud-composite-latest&tabs=HTTP>
* "Alerts schemas" — <https://learn.microsoft.com/en-us/azure/defender-for-cloud/alerts-schemas>
* "Azure Monitor Logs reference — SecurityAlert" —
  <https://learn.microsoft.com/en-us/azure/azure-monitor/reference/tables/securityalert>
* "Azure Monitor Logs reference — SecurityRecommendation" —
  <https://learn.microsoft.com/en-us/azure/azure-monitor/reference/tables/securityrecommendation>
* "View exported data in Azure Monitor" —
  <https://learn.microsoft.com/en-us/azure/defender-for-cloud/continuous-export-view-data>

THE RECORDS ARE THE DEFENDER'S OWN
----------------------------------
The continuous export writes **the Defender's assessments and alerts** into the two
published tables, and the Automations - Get reference says so in as many words:
*"Security alerts data will reside in the 'SecurityAlert' table and the assessments data
will reside in the 'SecurityRecommendation' table (under the 'Security'/'SecurityCenterFree'
solutions)."* (same URL as above).

So the records here are **the very records the Defender router already serves**
(``api/defender.py`` → ``projections/findings.py``): the *assessments* fill
``SecurityRecommendation`` and the *alerts* fill ``SecurityAlert``. The identifiers,
resource ids and severities are read off those projections rather than re-derived, so the
table and the endpoint cannot say two different things about the same record.

The estate models ONE record type (a native finding), so the alerts are a SUBSET of the
assessments — the CRITICAL/HIGH slice (``projections/findings.py::project_alerts``). That
relation is the estate's, not this module's, and it is declared rather than smoothed over.

WHAT IS **NOT** PUBLISHED, AND WHY
----------------------------------
Every value below comes from the estate or from a documented constant. The gaps are named:

* ``AlertType``, ``ConfidenceLevel``, ``ConfidenceScore`` — the Azure publishes no
  enumeration for the alert type and no scale for the confidence, so the model's own
  numbers are not mapped onto them by analogy (the same rule
  ``render/azure_defender.py`` applies to the published artifact).
* ``Status`` (alert) and ``RecommendationState`` — the Azure Monitor table reference
  publishes both columns as plain ``string`` with no vocabulary; the estate carries no
  alert state and no recommendation state, and the Defender assessment's
  ``status.code`` (``Healthy``/``Unhealthy``/``NotApplicable``) is the health of a
  *check*, which is not the state of a recommendation.
* ``IsIncident``, ``StartTime``, ``EndTime``, ``ProcessingEndTime`` — no field in the estate.
* ``FirstEvaluationDate``, ``StatusChangeDate``, ``ResolvedTimeUTC`` — the estate's finding
  carries ONE instant (the first observation). The estate's *segment-level* assessment
  collection (``AzureDefenderAssessment``) carries its own ``first_evaluated_at`` /
  ``status_changed_at``, but that is a DIFFERENT record — it is not what the assessments
  endpoint serves — so its instants are not borrowed here.
* ``Environment`` — the estate has no environment field; the ``env`` TAG is a FinOps
  cost-centre attribute, not the Azure environment the column names.
* ``PolicyDefinitionId``, ``DeviceId``, ``ProviderName``, ``RecommendationName`` — no
  field in the estate (and the documentation itself describes ``ProviderName`` as unused).
* ``Properties`` / ``RecommendationAdditionalData`` — dynamic columns; the estate's
  ``evidence_json`` / ``detail_json`` are FinOps-side marker bags that exist in no
  Defender schema, so they are not spread into them.
* ``_BilledSize`` / ``_IsBillable`` — the Log Analytics service's own ingestion accounting.

The severities are carried **verbatim**, in the estate's own UPPERCASE vocabulary
(``CRITICAL|HIGH|MEDIUM|LOW`` — ``model/native.py``'s Finding-7: *"severity stays
UPPERCASE exactly as the estate models it — never lowercased"*). The Azure Monitor table
reference publishes ``AlertSeverity | string`` and ``RecommendationSeverity | string``
**without an enumeration**, so the estate's value is a legitimate value of a published
``string`` column — and carrying it unchanged is what makes the table and the assessments
endpoint say the SAME thing about the same record. (The published artifact,
``render/azure_defender.py``, normalises ``AlertSeverity`` onto the ``High``/``Medium``/
``Low`` literals of the *alerts-schemas* domain and leaves ``CRITICAL`` empty; that
divergence is declared here rather than hidden: the artifact is a different delivery with
its own gate, and this one is the live route.)

THE DESTINATIONS
----------------
The Automations - Get reference enumerates the destinations exhaustively: a Log Analytics
workspace (``actionType`` ``Workspace``), an Event Hub (``EventHub``) and a Logic App
(``LogicApp``) — and the spec's own note says the list is exhaustive and that **Azure
Storage is not among them**.

* The **workspace** is an estate resource: the estate carries ``log_analytics`` resources,
  and each one is served as a Log Analytics workspace with the two exported tables.
* The **Event Hubs namespace** and the **Logic App workflow** are NOT estate resources:
  the estate models no Event Hubs namespace and no Logic App workflow. The emulator
  therefore derives ONE destination per Azure subscription — the subscription list is the
  estate's own — and names it after the export it belongs to. What the namespace and the
  workflow carry is the estate's records; what they *are* is the documented destination of
  the continuous export.

The Event Hubs management API publishes **no read operation for the events** (they are
read from the runtime endpoint, over AMQP), so the emulator does not invent one: the
records are observable through the other two destinations, which is where Azure keeps them
too.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from tools.synthetic_clouds.model.estate import CanonicalEstate
from tools.synthetic_clouds.model.native import NativeFinding

from azure_sim.projections import arm, scope
from azure_sim.projections.findings import project_alerts, project_assessments

#: The two destination tables the continuous export writes. The names are the ones the
#: Automations - Get reference publishes for the exported records.
ALERT_TABLE = "SecurityAlert"
RECOMMENDATION_TABLE = "SecurityRecommendation"

#: The CONSTANT the alerts-schemas page publishes for the alert's ``ProductName``
#: ("constant ('Azure Security Center')"). A constant column only has that value.
_PRODUCT_NAME = "Azure Security Center"

#: The estate's ``resource_type`` for a Log Analytics workspace.
LOG_ANALYTICS_RESOURCE_TYPE = "log_analytics"

#: The ARM type a Log Analytics workspace is served under.
WORKSPACE_TYPE = "Microsoft.OperationalInsights/workspaces"

#: The solutions the table reference publishes for each exported table ("Solutions"
#: row of the "Table attributes" block on the two Azure Monitor pages).
ALERT_TABLE_SOLUTIONS = (
    "AzureSecurityOfThings",
    "Security",
    "SecurityCenter",
    "SecurityCenterFree",
    "SecurityInsights",
)
RECOMMENDATION_TABLE_SOLUTIONS = ("AzureSecurityOfThings", "Security", "SecurityCenterFree")

#: The published column set of the ``SecurityAlert`` table, in the order the Azure Monitor
#: table reference lists it. The type is the ARM ``ColumnTypeEnum`` spelling
#: (``boolean``/``dateTime``), which is what the ``tables`` operation publishes.
#:
#: Source: https://learn.microsoft.com/en-us/azure/azure-monitor/reference/tables/securityalert
SECURITY_ALERT_COLUMNS: tuple[tuple[str, str], ...] = (
    ("AlertLink", "string"),
    ("AlertName", "string"),
    ("AlertSeverity", "string"),
    ("AlertType", "string"),
    ("_BilledSize", "real"),
    ("CompromisedEntity", "string"),
    ("ConfidenceLevel", "string"),
    ("ConfidenceScore", "real"),
    ("Description", "string"),
    ("DisplayName", "string"),
    ("EndTime", "dateTime"),
    ("Entities", "string"),
    ("ExtendedLinks", "string"),
    ("ExtendedProperties", "string"),
    ("_IsBillable", "string"),
    ("IsIncident", "boolean"),
    ("ProcessingEndTime", "dateTime"),
    ("ProductComponentName", "string"),
    ("ProductName", "string"),
    ("ProviderName", "string"),
    ("RemediationSteps", "string"),
    ("ResourceId", "string"),
    ("SourceComputerId", "string"),
    ("StartTime", "dateTime"),
    ("Status", "string"),
    ("SubTechniques", "string"),
    ("SystemAlertId", "string"),
    ("Tactics", "string"),
    ("Techniques", "string"),
    ("TimeGenerated", "dateTime"),
    ("Type", "string"),
    ("VendorName", "string"),
    ("VendorOriginalId", "string"),
    ("WorkspaceResourceGroup", "string"),
    ("WorkspaceSubscriptionId", "string"),
)

#: The published column set of the ``SecurityRecommendation`` table, in the order the
#: Azure Monitor table reference lists it.
#:
#: Source: https://learn.microsoft.com/en-us/azure/azure-monitor/reference/tables/securityrecommendation
SECURITY_RECOMMENDATION_COLUMNS: tuple[tuple[str, str], ...] = (
    ("AssessedResourceId", "string"),
    ("_BilledSize", "real"),
    ("Description", "string"),
    ("DeviceId", "string"),
    ("DiscoveredTimeUTC", "dateTime"),
    ("Environment", "string"),
    ("FirstEvaluationDate", "dateTime"),
    ("_IsBillable", "string"),
    ("IsSnapshot", "boolean"),
    ("PolicyDefinitionId", "string"),
    ("Properties", "dynamic"),
    ("ProviderName", "string"),
    ("RecommendationAdditionalData", "dynamic"),
    ("RecommendationDisplayName", "string"),
    ("RecommendationId", "string"),
    ("RecommendationName", "string"),
    ("RecommendationSeverity", "string"),
    ("RecommendationState", "string"),
    ("ResolvedTimeUTC", "dateTime"),
    ("ResourceRegion", "string"),
    ("StatusChangeDate", "dateTime"),
    ("TimeGenerated", "dateTime"),
    ("Type", "string"),
)

#: The published columns of each exported table, by table name.
TABLE_COLUMNS: dict[str, tuple[tuple[str, str], ...]] = {
    ALERT_TABLE: SECURITY_ALERT_COLUMNS,
    RECOMMENDATION_TABLE: SECURITY_RECOMMENDATION_COLUMNS,
}

#: The table names the export writes, in the order the Automations reference enumerates
#: its ``EventSource`` values (``Alerts`` and ``Assessments``).
EXPORTED_TABLES: tuple[str, ...] = (ALERT_TABLE, RECOMMENDATION_TABLE)


@dataclass(frozen=True, slots=True)
class ExportDestination:
    """The three continuous-export destinations of ONE Azure subscription.

    The subscription is the unit: the Automations - Get reference declares one export
    configuration per scope, and the estate's Azure scopes are its subscriptions.
    """

    #: The estate's scope label (``sub-01``), which is also the resource-group segment of
    #: the ARM id, per ``projections/arm.py``.
    scope_id: str
    #: The subscription GUID the served ids carry.
    subscription_id: str
    #: The region the subscription's Log Analytics workspaces share — the region the
    #: namespace and the workflow are placed in.
    region: str
    #: The name of the Event Hubs namespace (the export's ``EventHub`` destination).
    namespace_name: str
    #: The name of the event hub inside that namespace.
    event_hub_name: str
    #: The name of the Logic App (the export's ``LogicApp`` destination).
    workflow_name: str


def _namespace_name(scope_id: str) -> str:
    """The Event Hubs namespace name of one subscription's export destination.

    The estate models no Event Hubs namespace, so the NAME is the emulator's own naming
    convention (deterministic, derived from the estate's scope label) — the same kind of
    name the estate itself gives its resources (``log_analytics-0005``). It is not a claim
    about the provider: what the namespace IS is the documented destination of the export.
    """
    return f"defender-export-{scope_id}"


def _event_hub_name() -> str:
    """The event hub name inside the namespace: the stream the export writes to."""
    return "defender-export"


def _workflow_name(scope_id: str) -> str:
    """The Logic App name of one subscription's export destination."""
    return f"defender-export-{scope_id}"


def _finding_scope(estate: CanonicalEstate, finding: NativeFinding) -> str | None:
    """The Azure subscription a finding belongs to, or ``None`` when it has no resource.

    A finding names its resource by the canonical model's uuid; the resource is what
    carries the scope. A finding whose resource this provider does not own has no scope,
    and therefore no export destination — it is not attributed to a subscription it does
    not belong to.
    """
    resource = scope.resource_index(estate).get(finding.resource_uuid)
    return resource.parent_scope_id if resource is not None else None


def _scope_region(estate: CanonicalEstate, scope_id: str) -> str:
    """The region the scope's Log Analytics workspaces share.

    The workspace is the export's ``Workspace`` destination, so the region of the
    destination is the region of the destination. Every Log Analytics workspace of a
    subscription is placed in the same region by the estate, so the region is a fact and
    not a choice; the first workspace in estate order names it.
    """
    for resource in scope.resources(estate):
        if (
            resource.resource_type == LOG_ANALYTICS_RESOURCE_TYPE
            and resource.parent_scope_id == scope_id
        ):
            return resource.region_id
    return ""


def destinations(estate: CanonicalEstate) -> tuple[ExportDestination, ...]:
    """The continuous-export destination of every Azure subscription the estate carries.

    A subscription with no Log Analytics workspace has no export: the workspace is the
    destination the Automations reference names first, and without it there is nothing to
    export INTO. Such a subscription is skipped rather than given an invented workspace.
    """
    rows: list[ExportDestination] = []
    for scope_id in sorted({r.parent_scope_id for r in scope.resources(estate)}):
        region = _scope_region(estate, scope_id)
        if not region:
            continue
        rows.append(
            ExportDestination(
                scope_id=scope_id,
                subscription_id=arm.subscription_id(estate, scope_id),
                region=region,
                namespace_name=_namespace_name(scope_id),
                event_hub_name=_event_hub_name(),
                workflow_name=_workflow_name(scope_id),
            )
        )
    return tuple(rows)


def destination_for(estate: CanonicalEstate, scope_id: str) -> ExportDestination | None:
    """The export destination of one Azure subscription, or ``None`` when it has none."""
    for destination in destinations(estate):
        if destination.scope_id == scope_id:
            return destination
    return None


def _observation_instant(finding: NativeFinding) -> str | None:
    """The instant the assessment took place: ``first_observed_at``, or the day.

    The alerts-schemas page documents ``TimeGenerated`` as the *"UTC timestamp on which the
    assessment took place (Security Center's scan time)"* and states that it is *"identical
    to DiscoveredTimeUTC"*. The model carries the instant within the day (``first_observed_at``)
    and the day itself (``raised_on``); a finding built without the instant falls on the
    midnight of its day — the granularity it really has, and never an hour invented.
    """
    if finding.first_observed_at is not None:
        return finding.first_observed_at.astimezone(UTC).isoformat().replace("+00:00", "Z")
    if finding.raised_on is not None:
        return f"{finding.raised_on.isoformat()}T00:00:00Z"
    return None


def _alert_row(
    finding: NativeFinding,
    alert: dict[str, Any],
) -> dict[str, Any]:
    """One ``SecurityAlert`` row, built ON the Defender alert row.

    ``SystemAlertId``, ``ResourceId`` and ``AlertSeverity`` are read off ``alert`` — the row
    ``api/defender.py`` serves — rather than re-derived, so the table and the endpoint
    cannot disagree about the same record.
    """
    return {
        "SystemAlertId": alert["id"],
        "ResourceId": alert["resourceId"],
        "AlertSeverity": alert["alertSeverity"],
        "AlertName": finding.title or None,
        "DisplayName": finding.title or None,
        "Description": finding.description or None,
        "VendorName": finding.company_name or None,
        "TimeGenerated": _observation_instant(finding),
        "Type": ALERT_TABLE,
        "ProductName": _PRODUCT_NAME,
    }


def _recommendation_row(
    finding: NativeFinding,
    assessment: dict[str, Any],
    *,
    region: str,
) -> dict[str, Any]:
    """One ``SecurityRecommendation`` row, built ON the Defender assessment row.

    ``RecommendationId``, ``AssessedResourceId`` and ``RecommendationSeverity`` come from
    ``assessment`` — the row ``api/defender.py`` serves — so the two agree by construction.
    ``IsSnapshot`` is ``False``: the estate carries the LIVE evaluations, and the export's
    weekly snapshot is a different record that the estate does not model (the continuous
    export page documents the snapshot as the one marked by ``IsSnapshot``).
    """
    instant = _observation_instant(finding)
    return {
        "RecommendationId": assessment["id"],
        "AssessedResourceId": assessment["resourceId"],
        "RecommendationSeverity": assessment["severity"],
        "RecommendationDisplayName": finding.title or None,
        "Description": finding.description or None,
        "ResourceRegion": region or None,
        "DiscoveredTimeUTC": instant,
        "TimeGenerated": instant,
        "IsSnapshot": False,
        "Type": RECOMMENDATION_TABLE,
    }


def exported_alerts(estate: CanonicalEstate) -> list[dict[str, Any]]:
    """The ``SecurityAlert`` rows of the whole estate, ordered by alert id.

    These are the records the Defender ALERTS endpoint serves (``api/defender.py``): the
    CRITICAL/HIGH slice of the estate's Azure findings.
    """
    findings = {f.finding_id: f for f in scope.findings(estate)}
    rows: list[dict[str, Any]] = []
    for alert in project_alerts(estate):
        finding = findings.get(str(alert["id"]))
        if finding is None:  # pragma: no cover - the projection is built from them
            continue
        rows.append(_alert_row(finding, alert))
    return sorted(rows, key=lambda row: str(row["SystemAlertId"]))


def exported_recommendations(estate: CanonicalEstate) -> list[dict[str, Any]]:
    """The ``SecurityRecommendation`` rows of the whole estate, ordered by recommendation id.

    These are the records the Defender ASSESSMENTS endpoint serves (``api/defender.py``):
    the estate's Azure findings, which the continuous export writes as the assessments.
    """
    findings = {f.finding_id: f for f in scope.findings(estate)}
    resources = scope.resource_index(estate)
    rows: list[dict[str, Any]] = []
    for assessment in project_assessments(estate):
        finding = findings.get(str(assessment["id"]))
        if finding is None:  # pragma: no cover - the projection is built from them
            continue
        resource = resources.get(finding.resource_uuid)
        rows.append(
            _recommendation_row(
                finding,
                assessment,
                region=resource.region_id if resource is not None else "",
            )
        )
    return sorted(rows, key=lambda row: str(row["RecommendationId"]))


def exported_rows(estate: CanonicalEstate, table: str) -> list[dict[str, Any]]:
    """The rows of one exported table, or an empty list for a table the export does not write.

    ``table`` is the TABLE NAME (``SecurityAlert`` / ``SecurityRecommendation``), which is
    how the export names its destination ("Security alerts data will reside in the
    'SecurityAlert' table and the assessments data will reside in the 'SecurityRecommendation'
    table").
    """
    if table == ALERT_TABLE:
        return exported_alerts(estate)
    if table == RECOMMENDATION_TABLE:
        return exported_recommendations(estate)
    return []


def exported_rows_for_scope(
    estate: CanonicalEstate,
    table: str,
    scope_id: str,
) -> list[dict[str, Any]]:
    """The rows of one exported table **for one Azure subscription**.

    A workspace belongs to a subscription, so the table it holds carries that
    subscription's export — not the estate's. The subscription is read off the resource
    the record sits on, which is the same resource the assessment names.
    """
    findings_by_id = {f.finding_id: f for f in scope.findings(estate)}
    rows: list[dict[str, Any]] = []
    for row in exported_rows(estate, table):
        record_id = str(row.get("SystemAlertId") or row.get("RecommendationId") or "")
        finding = findings_by_id.get(record_id)
        if finding is None:  # pragma: no cover - the rows are built from them
            continue
        if _finding_scope(estate, finding) != scope_id:
            continue
        rows.append(row)
    return rows


def table_columns(table: str) -> tuple[tuple[str, str], ...]:
    """The published columns of one exported table, or an empty tuple for an unknown one."""
    return TABLE_COLUMNS.get(table, ())


def table_solutions(table: str) -> tuple[str, ...]:
    """The solutions the table reference publishes for one exported table."""
    if table == ALERT_TABLE:
        return ALERT_TABLE_SOLUTIONS
    if table == RECOMMENDATION_TABLE:
        return RECOMMENDATION_TABLE_SOLUTIONS
    return ()


def parse_instant(value: str) -> datetime | None:
    """Parse an ISO 8601 instant, or ``None`` when the text is not one.

    Used by the ``timespan`` filter of the Logs query endpoint: the endpoint's
    ``timespan`` is documented as an ISO 8601 duration ("PT12H") or a ``start/end`` pair,
    and the records carry ISO 8601 instants.
    """
    text = value.strip()
    if not text:
        return None
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)
