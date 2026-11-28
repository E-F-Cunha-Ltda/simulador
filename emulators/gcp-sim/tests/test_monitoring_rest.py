"""Cloud Monitoring REST ``projects.alertPolicies.list`` (Phase 2 / Block 3).

The same fixture the gRPC ``ListAlertPolicies`` serves; the policies are DERIVED per series, with an
absence condition and no invented threshold (``specs/gcp/monitoring-alert-policies.schema.json``).
"""

from __future__ import annotations

from fastapi.testclient import TestClient

_AUTH = {"Authorization": "Bearer synthetic-token"}


def test_alert_policies_list_serves_the_derived_policies(client: TestClient) -> None:
    project = client.get("/v1/projects", headers=_AUTH).json()["projects"][0]["projectId"]
    body = client.get(f"/v3/projects/{project}/alertPolicies", headers=_AUTH).json()
    assert set(body) <= {"alertPolicies", "nextPageToken"}
    policies = body["alertPolicies"]
    assert policies
    for policy in policies:
        assert policy["name"].startswith("projects/") and "/alertPolicies/" in policy["name"]
        assert policy["displayName"]
        assert all("conditionAbsent" in c for c in policy["conditions"]), "no threshold is invented"


def test_alert_policies_need_a_bearer_and_a_project_scope(client: TestClient) -> None:
    assert client.get("/v3/projects/p/alertPolicies").status_code in (401, 403)
    assert client.get("/v3/folders/1/alertPolicies", headers=_AUTH).status_code == 400
