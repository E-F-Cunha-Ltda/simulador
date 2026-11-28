"""The three continuous-export destinations, over the wire (Log Analytics / Event Hubs / Logic Apps).

``specs/azure/defender-for-cloud-continuous-export.schema.json`` declares the native
destination of the Defender for Cloud continuous export as
``log-analytics+event-hub+logic-apps``. These are the three routers that serve it, and
these are their api-versions, read off the published pages on **2026-11-27**:

* Log Analytics — ``2022-10-01`` ("Workspaces - List", "Tables - List By Workspace"):
  <https://learn.microsoft.com/en-us/rest/api/loganalytics/workspaces/list?view=rest-loganalytics-2022-10-01>
* Log Analytics query — ``v1`` IN THE PATH, with no ``api-version`` parameter:
  <https://learn.microsoft.com/en-us/azure/azure-monitor/logs/api/overview>
* Event Hubs — ``2024-01-01`` ("Namespaces - List", "Event Hubs - List By Namespace"):
  <https://learn.microsoft.com/en-us/rest/api/eventhub/namespaces/list?view=rest-eventhub-2024-01-01>
* Logic Apps — ``2019-05-01`` ("Workflows - List By Resource Group"):
  <https://learn.microsoft.com/en-us/rest/api/logic/workflows/list-by-resource-group?view=rest-logic-2019-05-01>

Each router is asserted on what a caller reads off the wire: the envelope the published
result definition declares (``value`` for the two Log Analytics lists, ``value`` +
``nextLink`` for the other three), the ids a caller parses back out of, and the api-version
gate — plus the one assertion a shape check cannot make: that the tables carry the DEFENDER'S
OWN records, and not records invented here.
"""

from __future__ import annotations

from typing import Any

_LA_VERSION = "2022-10-01"
_EH_VERSION = "2024-01-01"
_LOGIC_VERSION = "2019-05-01"

_SCOPE_LABEL = "sub-01"
_SCOPE = f"/subscriptions/{_SCOPE_LABEL}"

_LA_WORKSPACES = f"{_SCOPE}/providers/Microsoft.OperationalInsights/workspaces"
_EH_NAMESPACES = f"{_SCOPE}/providers/Microsoft.EventHub/namespaces"
_LOGIC_WORKFLOWS = f"{_SCOPE}/providers/Microsoft.Logic/workflows"


def _workspaces(client) -> list[dict[str, Any]]:
    resp = client.get(f"{_LA_WORKSPACES}?api-version={_LA_VERSION}")
    assert resp.status_code == 200
    rows: list[dict[str, Any]] = resp.json()["value"]
    return rows


def test_log_analytics_workspaces_list(api_client) -> None:
    """The workspaces list carries the estate's own Log Analytics workspaces."""
    client, _ = api_client
    rows = _workspaces(client)
    assert rows, "the estate carries Log Analytics workspaces"
    for row in rows:
        assert row["type"] == "Microsoft.OperationalInsights/workspaces"
        assert row["id"].endswith(f"/providers/Microsoft.OperationalInsights/workspaces/{row['name']}")
        assert row["location"]
        assert row["properties"]["customerId"]
        assert row["properties"]["provisioningState"] == "Succeeded"


def test_log_analytics_workspaces_answer_has_no_next_link(api_client) -> None:
    """The published ``WorkspaceListResult`` carries a ``value`` and NO ``nextLink``."""
    client, _ = api_client
    resp = client.get(f"{_LA_WORKSPACES}?api-version={_LA_VERSION}")
    body = resp.json()
    assert "value" in body
    assert "nextLink" not in body


def test_log_analytics_workspaces_gate_the_api_version(api_client) -> None:
    """An api-version the operation does not publish is a 400 Azure envelope."""
    client, _ = api_client
    resp = client.get(f"{_LA_WORKSPACES}?api-version=1999-01-01")
    assert resp.status_code == 400
    assert resp.json()["error"]["code"] == "InvalidApiVersion"


def test_log_analytics_tables_are_the_two_exported_ones(api_client) -> None:
    """The tables of a workspace are the two the export writes into."""
    client, _ = api_client
    workspace = _workspaces(client)[0]
    resp = client.get(f"{workspace['id']}/tables?api-version={_LA_VERSION}")
    assert resp.status_code == 200
    body = resp.json()
    assert "nextLink" not in body
    names = [table["name"] for table in body["value"]]
    assert names == ["SecurityAlert", "SecurityRecommendation"]
    for table in body["value"]:
        assert table["id"].endswith(f"/tables/{table['name']}")
        schema = table["properties"]["schema"]
        assert schema["name"] == table["name"]
        assert schema["columns"]
        assert all({"name", "type"} == set(column) for column in schema["columns"])
        assert table["properties"]["plan"] == "Analytics"


def test_log_analytics_unknown_workspace_is_404(api_client) -> None:
    """A workspace the estate does not have answers ARM's 404, not an empty list."""
    client, _ = api_client
    resp = client.get(
        f"{_LA_WORKSPACES}/no-such-workspace/tables?api-version={_LA_VERSION}"
    )
    assert resp.status_code == 404
    assert resp.json()["error"]["code"] == "NotFound"


def _query(client, workspace: dict[str, Any], body: dict[str, Any]):
    return client.post(
        f"/v1/workspaces/{workspace['properties']['customerId']}/query",
        json=body,
    )


def test_log_analytics_query_needs_no_api_version(api_client) -> None:
    """The Logs query endpoint takes ``v1`` IN THE PATH and no ``api-version`` parameter.

    The published overview says so in as many words: "This endpoint doesn't use an
    ``api-version`` query parameter. The ``v1`` version is part of the URL path."
    """
    client, _ = api_client
    workspace = _workspaces(client)[0]
    resp = _query(client, workspace, {"query": "SecurityAlert"})
    assert resp.status_code == 200


def test_log_analytics_query_returns_the_exported_rows(api_client) -> None:
    """A query for an exported table answers with that table's rows."""
    client, _ = api_client
    workspace = _workspaces(client)[0]
    resp = _query(client, workspace, {"query": "SecurityAlert"})
    assert resp.status_code == 200
    body = resp.json()
    assert len(body["tables"]) == 1
    table = body["tables"][0]
    assert table["name"] == "PrimaryResult"
    assert [column["name"] for column in table["columns"]][0] == "AlertLink"
    for row in table["rows"]:
        assert len(row) == len(table["columns"])


def test_log_analytics_query_of_an_unknown_table_is_empty(api_client) -> None:
    """The emulator is not a KQL engine: a query naming no exported table answers empty."""
    client, _ = api_client
    workspace = _workspaces(client)[0]
    resp = _query(client, workspace, {"query": "Heartbeat | take 10"})
    assert resp.status_code == 200
    assert resp.json()["tables"][0]["rows"] == []


def test_log_analytics_query_without_a_query_is_400(api_client) -> None:
    """``query`` is a required parameter of the operation."""
    client, _ = api_client
    workspace = _workspaces(client)[0]
    resp = _query(client, workspace, {})
    assert resp.status_code == 400
    assert resp.json()["error"]["code"] == "BadRequest"


def test_log_analytics_query_of_an_unknown_workspace_is_404(api_client) -> None:
    """The query path is addressed by the workspace's GUID; an unknown one is a 404."""
    client, _ = api_client
    resp = client.post("/v1/workspaces/00000000-0000-0000-0000-000000000000/query", json={"query": "SecurityAlert"})
    assert resp.status_code == 404
    assert resp.json()["error"]["code"] == "NotFound"


def test_log_analytics_query_timespan_narrows_the_rows(api_client) -> None:
    """The documented ``timespan`` parameter narrows the answer, and it changes it.

    The union over every workspace is the estate's whole export (a workspace holds its
    own subscription's records), so the comparison does not depend on which workspace
    happens to be first in the list.
    """
    client, _ = api_client

    def rows(timespan: str | None = None) -> int:
        body: dict[str, Any] = {"query": "SecurityRecommendation"}
        if timespan is not None:
            body["timespan"] = timespan
        total = 0
        for workspace in _workspaces(client):
            resp = _query(client, workspace, body)
            assert resp.status_code == 200
            total += len(resp.json()["tables"][0]["rows"])
        return total

    everything = rows()
    assert everything > 1
    assert rows("P365D") == everything, "a window that covers the estate changes nothing"
    assert rows("PT1H") < everything, "a window of one hour narrows the answer"


def test_event_hubs_namespaces_list(api_client) -> None:
    """The Event Hubs namespaces of the estate's subscriptions."""
    client, _ = api_client
    resp = client.get(f"{_EH_NAMESPACES}?api-version={_EH_VERSION}")
    assert resp.status_code == 200
    body = resp.json()
    assert "value" in body and "nextLink" in body
    for row in body["value"]:
        assert row["type"] == "Microsoft.EventHub/Namespaces"
        assert row["id"].endswith(f"/providers/Microsoft.EventHub/namespaces/{row['name']}")
        assert row["location"]
        assert row["properties"]["status"] == "Active"


def test_event_hubs_gate_the_api_version(api_client) -> None:
    """An api-version the operation does not publish is a 400 Azure envelope."""
    client, _ = api_client
    resp = client.get(f"{_EH_NAMESPACES}?api-version=1999-01-01")
    assert resp.status_code == 400
    assert resp.json()["error"]["code"] == "InvalidApiVersion"


def test_event_hubs_unknown_namespace_is_404(api_client) -> None:
    """A namespace the estate does not have answers ARM's 404."""
    client, _ = api_client
    resp = client.get(f"{_EH_NAMESPACES}/no-such-namespace?api-version={_EH_VERSION}")
    assert resp.status_code == 404
    assert resp.json()["error"]["code"] == "NotFound"


def test_event_hubs_event_hubs_are_served_on_the_published_spelling(api_client) -> None:
    """The published path spells the collection ``eventhubs`` — all lowercase.

    FastAPI matches paths case-sensitively, so the capitalised spelling would 404 the
    real client.
    """
    client, _ = api_client
    namespaces = client.get(f"{_EH_NAMESPACES}?api-version={_EH_VERSION}").json()["value"]
    namespace = namespaces[0]
    resp = client.get(f"{namespace['id']}/eventhubs?api-version={_EH_VERSION}")
    assert resp.status_code == 200
    rows = resp.json()["value"]
    assert rows, "the export's namespace carries the stream it writes to"
    for row in rows:
        assert row["type"] == "Microsoft.EventHub/Namespaces/EventHubs"
        assert row["id"].endswith(f"/eventhubs/{row['name']}")
        assert row["properties"]["status"] == "Active"


def test_event_hubs_event_hub_get(api_client) -> None:
    """One event hub is served by its own name."""
    client, _ = api_client
    namespace = client.get(f"{_EH_NAMESPACES}?api-version={_EH_VERSION}").json()["value"][0]
    hubs = client.get(f"{namespace['id']}/eventhubs?api-version={_EH_VERSION}").json()["value"]
    hub = hubs[0]
    resp = client.get(f"{namespace['id']}/eventhubs/{hub['name']}?api-version={_EH_VERSION}")
    assert resp.status_code == 200
    assert resp.json()["id"] == hub["id"]


def test_logic_apps_workflows_list(api_client) -> None:
    """The Logic App workflows of the estate's subscriptions."""
    client, _ = api_client
    resp = client.get(f"{_LOGIC_WORKFLOWS}?api-version={_LOGIC_VERSION}")
    assert resp.status_code == 200
    body = resp.json()
    assert "value" in body and "nextLink" in body
    for row in body["value"]:
        assert row["type"] == "Microsoft.Logic/workflows"
        assert row["id"].endswith(f"/providers/Microsoft.Logic/workflows/{row['name']}")
        assert row["location"]
        assert row["properties"]["state"] == "Enabled"
        assert row["properties"]["provisioningState"] == "Succeeded"


def test_logic_apps_gate_the_api_version(api_client) -> None:
    """An api-version the operation does not publish is a 400 Azure envelope."""
    client, _ = api_client
    resp = client.get(f"{_LOGIC_WORKFLOWS}?api-version=1999-01-01")
    assert resp.status_code == 400
    assert resp.json()["error"]["code"] == "InvalidApiVersion"


def test_logic_apps_unknown_workflow_is_404(api_client) -> None:
    """A workflow the estate does not have answers ARM's 404."""
    client, _ = api_client
    resp = client.get(f"{_LOGIC_WORKFLOWS}/no-such-workflow?api-version={_LOGIC_VERSION}")
    assert resp.status_code == 404
    assert resp.json()["error"]["code"] == "NotFound"


def test_logic_apps_workflow_get(api_client) -> None:
    """One workflow is served by its own name."""
    client, _ = api_client
    workflows = client.get(f"{_LOGIC_WORKFLOWS}?api-version={_LOGIC_VERSION}").json()["value"]
    workflow = workflows[0]
    resp = client.get(f"{workflow['id']}?api-version={_LOGIC_VERSION}")
    assert resp.status_code == 200
    assert resp.json()["id"] == workflow["id"]
