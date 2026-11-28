"""Fidelity of the continuous export: the tables carry the DEFENDER'S OWN records.

The three routers of ``test_api_continuous_export.py`` answer over the wire. This module
answers the question a shape check cannot: **are those values the estate's, or were they
written here?**

Four claims, each proved:

1. **The columns are the published ones.** The ``SecurityAlert`` and
   ``SecurityRecommendation`` column sets the emulator serves are the ones
   ``specs/azure/defender-for-cloud-continuous-export.schema.json`` declares — same names,
   same order, same types. The emulator carries its own copy (it must answer without
   reading a file), and THIS is what stops that copy from drifting: the spec is the source
   of truth, and a divergence fails here.
2. **The records are the Defender's.** The rows the Log Analytics tables carry are the
   records ``api/defender.py`` serves — the same ids, the same resource ids, the same
   severities. The export writes the Defender's own records, not records invented for a
   table.
3. **Nothing is invented.** Every severity is a severity the estate carries; no row
   carries a column the published table does not declare.
4. **The destinations are the estate's.** There is one Event Hubs namespace and one Logic
   App per Azure subscription — the estate's own subscription list — and they are placed
   in the region of that subscription's Log Analytics workspaces.
"""

from __future__ import annotations

from tools.synthetic_clouds.fidelity.spec import DEFAULT_SPECS_ROOT, SpecError, load_spec

from azure_sim.estate import build_simulated_estate
from azure_sim.projections import arm, continuous_export, eventhubs, loganalytics, logicapps
from azure_sim.projections.findings import project_alerts, project_assessments
from azure_sim.projections.scope import findings, resources

#: The spec of the surface, in the repository.
_SPEC_FILE = "azure/defender-for-cloud-continuous-export.schema.json"

#: The spec's column type -> the ARM ``ColumnTypeEnum`` spelling the ``tables`` operation
#: publishes (``boolean``/``dateTime``).
_ARM_TYPE: dict[str, str] = {
    "string": "string",
    "real": "real",
    "bool": "boolean",
    "datetime": "dateTime",
    "dynamic": "dynamic",
}


def _spec():
    return load_spec(DEFAULT_SPECS_ROOT / _SPEC_FILE)


def _estate():
    return build_simulated_estate(seed=42, profile="small", currency="USD", window_days=30)


def test_the_served_columns_are_the_specs_columns() -> None:
    """The emulator's column sets are the spec's — same names, same order, same types."""
    spec = _spec()
    for table in continuous_export.EXPORTED_TABLES:
        declared = spec.columns_for(table)
        served = continuous_export.table_columns(table)
        assert [name for name, _ in served] == [column.name for column in declared], (
            f"{table}: the served column set drifted from the spec"
        )
        for (name, served_type), column in zip(served, declared, strict=True):
            assert served_type == _ARM_TYPE[column.type], (
                f"{table}.{name}: the served type drifted from the spec's {column.type!r}"
            )


def test_the_served_columns_are_the_published_ones() -> None:
    """No column outside the two published tables is served, and both tables are served.

    The Azure Monitor table references publish exactly these two tables for the Defender
    continuous export; the spec's own notes record that no other destination table is
    documented.
    """
    assert set(continuous_export.TABLE_COLUMNS) == {"SecurityAlert", "SecurityRecommendation"}
    for table in continuous_export.EXPORTED_TABLES:
        assert continuous_export.table_columns(table)
        assert continuous_export.table_solutions(table)


def test_the_table_rows_are_the_defender_records() -> None:
    """The exported rows are the records the Defender endpoint serves, field for field."""
    estate = _estate()
    alerts = {str(row["id"]): row for row in project_alerts(estate)}
    exported = {str(row["SystemAlertId"]): row for row in continuous_export.exported_alerts(estate)}
    assert set(exported) == set(alerts)
    for alert_id, row in exported.items():
        assert row["ResourceId"] == alerts[alert_id]["resourceId"]
        assert row["AlertSeverity"] == alerts[alert_id]["alertSeverity"]

    assessments = {str(row["id"]): row for row in project_assessments(estate)}
    exported = {
        str(row["RecommendationId"]): row
        for row in continuous_export.exported_recommendations(estate)
    }
    assert set(exported) == set(assessments)
    for assessment_id, row in exported.items():
        assert row["AssessedResourceId"] == assessments[assessment_id]["resourceId"]
        assert row["RecommendationSeverity"] == assessments[assessment_id]["severity"]


def test_the_alerts_are_the_assessments_subset_the_estate_defines() -> None:
    """The alerts are the CRITICAL/HIGH slice of the assessments — the estate's own cut.

    The estate models ONE record type, so an alert IS an assessment; the relation between
    the two tables is the estate's, and it is asserted rather than smoothed over.
    """
    estate = _estate()
    alert_ids = {str(row["SystemAlertId"]) for row in continuous_export.exported_alerts(estate)}
    assessment_ids = {
        str(row["RecommendationId"]) for row in continuous_export.exported_recommendations(estate)
    }
    assert alert_ids < assessment_ids
    severities = {
        finding.severity for finding in findings(estate) if finding.severity in {"CRITICAL", "HIGH"}
    }
    assert alert_ids == {
        str(finding.finding_id)
        for finding in findings(estate)
        if finding.severity in {"CRITICAL", "HIGH"}
    }
    assert severities


def test_no_severity_is_invented() -> None:
    """Every severity the tables carry is a severity the estate carries."""
    estate = _estate()
    estate_severities = {finding.severity for finding in findings(estate)}
    for row in continuous_export.exported_alerts(estate):
        assert row["AlertSeverity"] in estate_severities
    for row in continuous_export.exported_recommendations(estate):
        assert row["RecommendationSeverity"] in estate_severities


def test_no_row_carries_a_column_outside_the_published_table() -> None:
    """A row's columns are a subset of the table's published columns."""
    estate = _estate()
    for table, rows in (
        ("SecurityAlert", continuous_export.exported_alerts(estate)),
        ("SecurityRecommendation", continuous_export.exported_recommendations(estate)),
    ):
        published = {name for name, _ in continuous_export.table_columns(table)}
        for row in rows:
            assert set(row) <= published, f"{table}: a row carries a column the table does not declare"


def test_the_records_carry_an_instant_from_the_estate() -> None:
    """Every exported record carries the estate's own instant — never ``now()``."""
    estate = _estate()
    instants = {
        finding.first_observed_at.isoformat()
        for finding in findings(estate)
        if finding.first_observed_at is not None
    }
    for row in continuous_export.exported_alerts(estate):
        assert row["TimeGenerated"] is not None
        assert any(row["TimeGenerated"].startswith(instant[:10]) for instant in instants)


def test_the_tables_of_a_workspace_carry_its_own_subscription() -> None:
    """A workspace's tables carry its subscription's records, not the whole estate's."""
    estate = _estate()
    workspaces = loganalytics.project_workspaces(estate)
    assert workspaces
    workspace = workspaces[0]
    scope_id = "sub-01"
    rows = continuous_export.exported_rows_for_scope(estate, "SecurityAlert", scope_id)
    assert rows
    assert len(rows) < len(continuous_export.exported_alerts(estate))
    for row in rows:
        finding_id = str(row["SystemAlertId"])
        finding = next(f for f in findings(estate) if f.finding_id == finding_id)
        resource = next(r for r in resources(estate) if r.identity.uuid == finding.resource_uuid)
        assert resource.parent_scope_id == scope_id


def test_the_destinations_are_one_per_azure_subscription() -> None:
    """One Event Hubs namespace and one Logic App per Azure subscription of the estate."""
    estate = _estate()
    estate_scopes = {r.parent_scope_id for r in resources(estate)}
    destinations = continuous_export.destinations(estate)
    assert {destination.scope_id for destination in destinations} == estate_scopes

    namespaces = eventhubs.project_namespaces(estate)
    workflows = logicapps.project_workflows(estate)
    assert len(namespaces) == len(destinations)
    assert len(workflows) == len(destinations)

    for destination in destinations:
        workspace_region = {
            r.region_id
            for r in resources(estate)
            if r.resource_type == continuous_export.LOG_ANALYTICS_RESOURCE_TYPE
            and r.parent_scope_id == destination.scope_id
        }
        assert workspace_region == {destination.region}, (
            "the destination's region is the one its subscription's workspaces share"
        )


def test_the_served_rows_are_azure_rows() -> None:
    """The provider boundary holds: every served row names an Azure resource.

    A finding names its resource by the estate's uuid, and the assessment publishes that
    resource's ARM id — except for the resource types this package serves no ARM path
    for, where the estate's own uuid is published instead
    (``projections/findings.py::_resource_id``). Both are Azure rows; what the boundary
    forbids is a row that names a GCP or an AWS resource.
    """
    estate = _estate()
    azure_resources = list(resources(estate))
    azure_uuids = {r.identity.uuid for r in azure_resources}
    arm_ids = {
        arm.resource_id_for(estate, r)
        for r in azure_resources
    }
    known = {value for value in arm_ids if value} | azure_uuids

    for row in continuous_export.exported_alerts(estate):
        assert row["ResourceId"] in known
    for row in continuous_export.exported_recommendations(estate):
        assert row["AssessedResourceId"] in known
    for workspace in loganalytics.project_workspaces(estate):
        assert workspace["id"].startswith("/subscriptions/")
        assert workspace["properties"]["customerId"] in azure_uuids


def test_the_spec_of_the_surface_still_loads() -> None:
    """The spec this module reads is loadable — the fail-closed gate is exercised here."""
    try:
        spec = _spec()
    except SpecError as exc:  # pragma: no cover - a broken spec must fail loudly
        raise AssertionError(f"{_SPEC_FILE} no longer loads: {exc}") from exc
    assert spec.surface == "azure/defender-for-cloud-continuous-export"
    assert spec.delivery.get("kind") == "log-analytics+event-hub+logic-apps"
