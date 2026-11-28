"""Log Analytics workspaces, their exported tables, and the Logs query (2026-11-27).

Official documentation consulted on **2026-11-27**:

* "Workspaces - List" (api-version ``2022-10-01``) —
  <https://learn.microsoft.com/en-us/rest/api/loganalytics/workspaces/list?view=rest-loganalytics-2022-10-01>
* "Tables - List By Workspace" (api-version ``2022-10-01``) —
  <https://learn.microsoft.com/en-us/rest/api/loganalytics/tables/list-by-workspace?view=rest-loganalytics-2022-10-01>
* "Azure Monitor Logs query API overview" and "Request format for the Azure Monitor Logs
  Query API" —
  <https://learn.microsoft.com/en-us/azure/azure-monitor/logs/api/overview> and
  <https://learn.microsoft.com/en-us/azure/azure-monitor/logs/api/request-format>

THE WORKSPACES ARE ESTATE RESOURCES
-----------------------------------
The estate carries ``log_analytics`` resources (``generate/constants.py``'s service
catalogue), so a workspace is a REAL resource here: its name, its region, its tags and
its ARM id are the estate's. ``customerId`` is the estate's own immutable GUID for that
resource — which is exactly what the Logs query endpoint is addressed by ("workspaceId —
the Log Analytics workspace's GUID"), so the GUID is not decoration but the key the
documented query path takes.

WHAT IS NOT PUBLISHED, AND WHY
------------------------------
The ``Workspaces`` resource publishes far more than the estate carries — ``sku``,
``retentionInDays``, ``workspaceCapping``, ``publicNetworkAccessForQuery`` /
``ForIngestion``, ``createdDate`` / ``modifiedDate``, the data-collection-rule id, the
private-link scope list and the managed identity. None of those is a fact the estate
carries, so none of them is published: a plausible value there would be read as the
workspace's configuration. Only ``customerId`` and ``provisioningState`` are served.

The same rule applies to the tables: ``retentionInDays`` / ``totalRetentionInDays`` /
``archiveRetentionInDays`` and the two ``*AsDefault`` flags are the workspace's retention
configuration, which the estate does not model.

THE COLUMNS ARE THE PUBLISHED ONES
----------------------------------
The ``tables`` operation publishes the table's schema. The columns served here are the
ones the Azure Monitor table reference publishes for the two tables the continuous export
writes — ``SecurityAlert`` and ``SecurityRecommendation`` — with the ARM
``ColumnTypeEnum`` spelling (``boolean``, ``dateTime``) that the operation's own
documentation lists.

They are served under ``properties.schema.columns``, and ``standardColumns`` is ABSENT:
the published sample puts the Log Analytics *platform* columns there (``TenantId``,
``SourceSystem``, ``TimeGenerated``, ``AgentID`` …), a set this estate does not model —
and the spec itself registers ``TenantId`` and ``SourceSystem`` as UNVERIFIED for these
two tables. The table reference publishes ONE column list per table, and that is the list
served here.

THE QUERY IS NOT A KQL ENGINE
-----------------------------
The Logs query API runs Kusto Query Language. This emulator is not a query engine: it
resolves the TABLE a query names and answers with that table's rows, honouring the
documented ``timespan`` (an ISO 8601 duration, or a ``start/end`` pair). Every operator
after the table name is ignored, and a query that names no exported table answers ``200``
with an empty result. That is stated rather than hidden: a KQL engine that half works
would be worse than one that says what it does.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from tools.synthetic_clouds.model.estate import CanonicalEstate
from tools.synthetic_clouds.model.resource import Resource

from azure_sim.projections import arm, continuous_export, scope

#: The ARM ``WorkspaceEntityStatus`` value for a resource the estate carries: the estate
#: bills a resource only while it is owned, so "present in the estate" IS "provisioned"
#: (``projections/arm.py::PROVISIONING_SUCCEEDED`` says the same about resource-plane
#: rows).
PROVISIONING_SUCCEEDED = "Succeeded"

#: The ARM ``TablePlanEnum`` value of the two exported tables. ``Analytics`` is the
#: documented plan whose description is *"Logs that allow monitoring and analytics"*, and
#: the two tables are the Defender solution tables the export writes into.
TABLE_PLAN = "Analytics"

#: The ARM ``TableSubTypeEnum`` value of the two exported tables: ``Any`` is the
#: documented *"default subtype with which built-in tables are created"*, and these two
#: are built-in tables (not ``CustomLog``, not ``RestoredLogs``).
TABLE_SUBTYPE = "Any"

#: The ARM ``TableTypeEnum`` value of the two exported tables: ``Microsoft`` is the
#: documented *"Standard data collected by Azure Monitor"*, which is what the Defender
#: solution tables are.
TABLE_TYPE = "Microsoft"

#: The name of the result table a Logs query answers with. The published response example
#: (``logs/api/overview``) names it ``PrimaryResult``.
PRIMARY_RESULT = "PrimaryResult"


def workspace_id(estate: CanonicalEstate, resource: Resource) -> str:
    """The ARM id of a Log Analytics workspace."""
    return arm.resource_id(estate, resource, arm_type=continuous_export.WORKSPACE_TYPE)


def project_workspaces(estate: CanonicalEstate) -> list[dict[str, Any]]:
    """The Log Analytics workspaces the estate carries, ordered by id.

    The rows are the ``Workspaces`` resource the "Workspaces - List" operation publishes:
    ``id`` / ``name`` / ``type`` / ``location`` / ``tags`` and a ``properties`` block.
    """
    rows: list[dict[str, Any]] = []
    for resource in scope.resources(estate):
        if resource.resource_type != continuous_export.LOG_ANALYTICS_RESOURCE_TYPE:
            continue
        rows.append(
            {
                "id": workspace_id(estate, resource),
                "name": resource.resource_name,
                "type": continuous_export.WORKSPACE_TYPE,
                "location": resource.region_id,
                "tags": dict(resource.tags),
                "properties": {
                    # The workspace's own GUID — the key the Logs query path takes.
                    "customerId": resource.identity.uuid,
                    "provisioningState": PROVISIONING_SUCCEEDED,
                },
            }
        )
    return sorted(rows, key=lambda row: str(row["id"]))


def find_workspace(estate: CanonicalEstate, name: str) -> dict[str, Any] | None:
    """The workspace ``name`` is, or ``None`` when the estate carries none by that name.

    ``name`` is the workspace NAME. The Logs query path is addressed by the workspace's
    GUID, so that lookup lives in :func:`find_workspace_by_customer_id`.
    """
    for row in project_workspaces(estate):
        if str(row["name"]) == name:
            return row
    return None


def find_workspace_by_customer_id(estate: CanonicalEstate, customer_id: str) -> dict[str, Any] | None:
    """The workspace whose ``customerId`` is ``customer_id``, or ``None``.

    This is the lookup the Logs query endpoint needs: its path carries the workspace's
    GUID ("workspaceId — the Log Analytics workspace's GUID"), not its name.
    """
    for row in project_workspaces(estate):
        properties = row.get("properties")
        if isinstance(properties, dict) and properties.get("customerId") == customer_id:
            return row
    return None


def _schema_columns(table: str) -> list[dict[str, str]]:
    """The published columns of one exported table, as the ARM ``Column`` rows."""
    return [
        {"name": name, "type": column_type}
        for name, column_type in continuous_export.table_columns(table)
    ]


def project_tables(estate: CanonicalEstate, workspace: dict[str, Any]) -> list[dict[str, Any]]:
    """The tables of one workspace: the two the continuous export writes into.

    The ``Tables`` resource the "Tables - List By Workspace" operation publishes:
    ``id`` / ``name`` and a ``properties`` block with the table's ``schema``,
    ``provisioningState`` and ``plan``.
    """
    workspace_resource_id = str(workspace["id"])
    rows: list[dict[str, Any]] = []
    for table in continuous_export.EXPORTED_TABLES:
        rows.append(
            {
                "id": f"{workspace_resource_id}/tables/{table}",
                "name": table,
                "properties": {
                    "schema": {
                        "name": table,
                        "tableSubType": TABLE_SUBTYPE,
                        "tableType": TABLE_TYPE,
                        "columns": _schema_columns(table),
                        "solutions": list(continuous_export.table_solutions(table)),
                    },
                    "provisioningState": PROVISIONING_SUCCEEDED,
                    "plan": TABLE_PLAN,
                },
            }
        )
    return rows


def _workspace_scope_id(estate: CanonicalEstate, workspace: dict[str, Any]) -> str:
    """The Azure subscription a workspace belongs to.

    The workspace's ARM id carries the resource-group segment, and the resource group IS
    the estate's scope label (``projections/arm.py``) — so the scope is read straight back
    out of the id the emulator itself published, with the ONE helper that owns that
    reading (``projections/scope.py::resource_group_in_scope``).
    """
    return scope.resource_group_in_scope(str(workspace["id"])) or ""


def _parse_duration(text: str) -> timedelta | None:
    """Parse the ISO 8601 durations the ``timespan`` parameter documents (``PT12H``).

    ``P<n>D``, ``PT<n>H``, ``PT<n>M`` and ``PT<n>S`` are the forms a relative timespan
    takes; anything else is not a duration this emulator reads.
    """
    body = text.strip().upper()
    if not body.startswith("P"):
        return None
    body = body[1:]
    days = 0.0
    hours = 0.0
    minutes = 0.0
    seconds = 0.0
    in_time = False
    number = ""
    for char in body:
        if char == "T":
            in_time = True
            continue
        if char.isdigit() or char == ".":
            number += char
            continue
        if not number:
            return None
        value = float(number)
        number = ""
        if char == "D" and not in_time:
            days = value
        elif char == "H" and in_time:
            hours = value
        elif char == "M" and in_time:
            minutes = value
        elif char == "S" and in_time:
            seconds = value
        else:
            return None
    if number:
        return None
    return timedelta(days=days, hours=hours, minutes=minutes, seconds=seconds)


def _window(
    estate: CanonicalEstate,
    timespan: str | None,
) -> tuple[datetime | None, datetime | None]:
    """The ``[start, end]`` instants a ``timespan`` selects, or ``(None, None)`` for all.

    The parameter is documented as an ISO 8601 duration ("PT12H") or a ``start/end`` pair
    of instants. "Now" is the END of the estate's simulated window — ``sim_now`` is a DAY,
    and the last day the estate holds runs to its end — so the relative window is measured
    from the end of the simulation, not from the wall clock, which would make the answer
    depend on when the request was made.
    """
    if not timespan or not timespan.strip():
        return None, None
    text = timespan.strip()
    if "/" in text:
        raw_start, _, raw_end = text.partition("/")
        start = continuous_export.parse_instant(raw_start)
        end = continuous_export.parse_instant(raw_end)
        return start, end
    duration = _parse_duration(text)
    if duration is None:
        return None, None
    end = datetime.combine(estate.sim_now + timedelta(days=1), datetime.min.time(), tzinfo=UTC)
    return end - duration, end


def _row_instant(row: dict[str, Any]) -> datetime | None:
    """The instant a row carries in ``TimeGenerated``, parsed."""
    value = row.get("TimeGenerated")
    if not isinstance(value, str):
        return None
    return continuous_export.parse_instant(value)


def resolve_table(query: str) -> str | None:
    """The exported table a query names, or ``None``.

    The query is read for its FIRST token — the table a KQL query starts from — and that
    token is matched against the two tables the export writes. The match is
    case-insensitive because the Log Analytics table names are matched that way by the
    service; every operator after the table name is ignored (see the module docstring).
    """
    token = query.strip().split(None, 1)
    if not token:
        return None
    named = token[0].strip('"').casefold()
    for table in continuous_export.EXPORTED_TABLES:
        if named == table.casefold():
            return table
    return None


def run_query(
    estate: CanonicalEstate,
    workspace: dict[str, Any],
    query: str,
    timespan: str | None = None,
) -> dict[str, Any]:
    """Run one query against the exported tables of ``workspace``.

    The answer has the shape the Logs query API publishes: ``{"tables": [{"name",
    "columns", "rows"}]}`` — the columns are the table's schema, the rows the table's
    values in that order.
    """
    table = resolve_table(query)
    if table is None:
        return {"tables": [{"name": PRIMARY_RESULT, "columns": [], "rows": []}]}

    scope_id = _workspace_scope_id(estate, workspace)
    rows = continuous_export.exported_rows_for_scope(estate, table, scope_id)
    start, end = _window(estate, timespan)
    if start is not None or end is not None:
        rows = [
            row
            for row in rows
            if _in_window(_row_instant(row), start, end)
        ]

    columns = [{"name": name, "type": column_type} for name, column_type in continuous_export.table_columns(table)]
    return {
        "tables": [
            {
                "name": PRIMARY_RESULT,
                "columns": columns,
                "rows": [[row.get(name) for name, _ in continuous_export.table_columns(table)] for row in rows],
            }
        ]
    }


def _in_window(
    instant: datetime | None,
    start: datetime | None,
    end: datetime | None,
) -> bool:
    """Whether a record's instant falls inside the selected window."""
    if instant is None:
        return False
    if start is not None and instant < start:
        return False
    if end is not None and instant >= end:
        return False
    return True
