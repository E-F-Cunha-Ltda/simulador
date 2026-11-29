"""FEAT-002 reads: IAM users, EKS node group / add-on, Savings Plans, S3 location, reservations, CE.

Every answer is parsed with botocore's own parser for the wire the action uses (Query/XML for
IAM, EC2 and RDS; REST-JSON for EKS and Savings Plans; REST-XML for S3; JSON-1.1 for Cost
Explorer), and compared with the records the generator's golden surfaces carry
(``render/_aws_read_api``) -- the emulator and the artifact answer from the same projection.
"""
from __future__ import annotations

import json
from xml.etree import ElementTree

import botocore.session
import pytest
from botocore.parsers import create_parser
from tools.synthetic_clouds.render import _aws_read_api as read_api

from aws_sim import ids
from aws_sim.projections import sts

_SESSION = botocore.session.get_session()


def _auth(account: str, service: str) -> dict[str, str]:
    return {
        "Authorization": (
            "AWS4-HMAC-SHA256 "
            f"Credential={sts.access_key_for_account(account)}/20260101/us-east-1/{service}/aws4_request, "
            "SignedHeaders=host;x-amz-date, Signature=deadbeef"
        )
    }


def _parse(model_name: str, protocol: str, operation: str, response):
    model = _SESSION.get_service_model(model_name)
    raw = {"status_code": response.status_code, "headers": dict(response.headers), "body": response.content}
    shape = model.operation_model(operation).output_shape
    parser = create_parser(protocol)
    if response.status_code != 200:
        return parser._do_error_parse(raw, shape)
    return parser.parse(raw, shape)


def _query(client, service: str, operation: str, account: str | None = None, **params: str):
    model = _SESSION.get_service_model(service)
    headers = _auth(account, service) if account else {}
    form = {"Action": operation, "Version": model.api_version, **params}
    return _parse(service, "query", operation, client.post("/", data=form, headers=headers))


def _first_account_with_users(estate) -> str:
    for account, _user in read_api.iam_users(estate):
        return account
    raise AssertionError("the estate carries AWS IAM users")


# --- IAM -----------------------------------------------------------------------------------


def test_list_users_answers_the_accounts_model_users(api_client) -> None:
    client, app = api_client
    estate = app.state.estate
    account = _first_account_with_users(estate)
    result = _query(client, "iam", "ListUsers", account)
    expected = {u.arn for acct, u in read_api.iam_users(estate) if acct == account}
    assert {u["Arn"] for u in result["Users"]} == expected
    assert result["IsTruncated"] is False
    for user in result["Users"]:
        assert user["UserName"] and user["Path"].startswith("/") and "CreateDate" in user
        assert "UserId" not in user  # unverified in the spec: the model has no unique id


def test_list_users_path_prefix_narrows(api_client) -> None:
    client, app = api_client
    estate = app.state.estate
    account = _first_account_with_users(estate)
    users = [u for acct, u in read_api.iam_users(estate) if acct == account]
    prefixed = [u for u in users if u.path != "/"]
    if not prefixed:
        pytest.skip("no user with a path in this estate")
    result = _query(client, "iam", "ListUsers", account, PathPrefix=prefixed[0].path)
    assert {u["UserName"] for u in result["Users"]} == {u.user_name for u in users if u.path.startswith(prefixed[0].path)}


def test_login_profile_exists_only_for_console_users(api_client) -> None:
    client, app = api_client
    estate = app.state.estate
    checked = {True: 0, False: 0}
    for account, user in read_api.iam_users(estate):
        result = _query(client, "iam", "GetLoginProfile", account, UserName=user.user_name)
        if user.password_enabled:
            assert result["LoginProfile"]["UserName"] == user.user_name
        else:
            assert result["Error"]["Code"] == "NoSuchEntity"
        checked[user.password_enabled] += 1
    assert checked[True] and checked[False], checked


def test_login_profile_of_unknown_user_is_no_such_entity(api_client) -> None:
    client, app = api_client
    account = _first_account_with_users(app.state.estate)
    model = _SESSION.get_service_model("iam")
    form = {"Action": "GetLoginProfile", "Version": model.api_version, "UserName": "nobody-here"}
    response = client.post("/", data=form, headers=_auth(account, "iam"))
    assert response.status_code == 404
    assert _parse("iam", "query", "GetLoginProfile", response)["Error"]["Code"] == "NoSuchEntity"


def test_mfa_devices_follow_mfa_active(api_client) -> None:
    client, app = api_client
    seen = {True: 0, False: 0}
    for account, user in read_api.iam_users(app.state.estate):
        result = _query(client, "iam", "ListMFADevices", account, UserName=user.user_name)
        devices = result["MFADevices"]
        assert bool(devices) is user.mfa_active
        assert all(d["UserName"] == user.user_name for d in devices)
        seen[user.mfa_active] += 1
    assert seen[True], seen


def test_iam_user_name_is_required(api_client) -> None:
    client, app = api_client
    account = _first_account_with_users(app.state.estate)
    result = _query(client, "iam", "ListMFADevices", account)
    assert result["Error"]["Code"] == "MissingParameter"


# --- EKS -----------------------------------------------------------------------------------


def _eks_get(client, account: str, path: str, operation: str):
    response = client.get(path, headers=_auth(account, "eks"))
    return _parse("eks", "rest-json", operation, response)


def test_describe_nodegroup_matches_the_listed_node_group(api_client) -> None:
    client, app = api_client
    cluster = read_api.eks_clusters(app.state.estate)[0]
    account = cluster.parent_scope_id
    listed = _eks_get(client, account, f"/clusters/{cluster.resource_name}/node-groups", "ListNodegroups")["nodegroups"]
    assert listed == [read_api.nodegroup_name(cluster)]
    result = _eks_get(client, account, f"/clusters/{cluster.resource_name}/node-groups/{listed[0]}", "DescribeNodegroup")
    group = result["nodegroup"]
    assert group["nodegroupName"] == listed[0]
    assert group["clusterName"] == cluster.resource_name
    assert group["status"] == "ACTIVE"
    profile = read_api.nodegroup_profiles(app.state.estate)[cluster.identity.uuid]
    assert group["instanceTypes"] == list(profile.instance_types) and profile.instance_types
    assert group["scalingConfig"] == {"minSize": profile.size, "maxSize": profile.size, "desiredSize": profile.size}
    assert profile.size > 0
    assert group["capacityType"] == "ON_DEMAND"
    assert group["nodeRole"].startswith(f"arn:aws:iam::{account}:role/") and group["nodeRole"].endswith("-node-role")
    assert "diskSize" not in group and "amiType" not in group  # unverified: no source
    # The size is the count of EC2 instances of the cluster's own account and region.
    instances = [
        r
        for r in app.state.estate.resources
        if r.resource_type == "ec2_instance"
        and (r.parent_scope_id, r.region_id) == (cluster.parent_scope_id, cluster.region_id)
    ]
    assert len(instances) == profile.size


def test_describe_addon_for_each_listed_addon(api_client) -> None:
    client, app = api_client
    cluster = read_api.eks_clusters(app.state.estate)[0]
    account = cluster.parent_scope_id
    listed = _eks_get(client, account, f"/clusters/{cluster.resource_name}/addons", "ListAddons")["addons"]
    assert listed
    for name in listed:
        addon = _eks_get(client, account, f"/clusters/{cluster.resource_name}/addons/{name}", "DescribeAddon")["addon"]
        assert addon == {
            "addonName": name,
            "clusterName": cluster.resource_name,
            "status": "ACTIVE",
            "addonVersion": read_api.EKS_ADDON_VERSIONS[name],
        }
        assert "serviceAccountRoleArn" not in addon  # the estate binds no role


def test_describe_children_of_unknown_names_are_resource_not_found(api_client) -> None:
    client, app = api_client
    cluster = read_api.eks_clusters(app.state.estate)[0]
    account = cluster.parent_scope_id
    for path, op in (
        (f"/clusters/{cluster.resource_name}/node-groups/missing", "DescribeNodegroup"),
        (f"/clusters/{cluster.resource_name}/addons/missing", "DescribeAddon"),
        ("/clusters/missing/node-groups/x", "DescribeNodegroup"),
        ("/clusters/missing/addons/x", "DescribeAddon"),
    ):
        result = _eks_get(client, account, path, op)
        assert result["Error"]["Code"] == "ResourceNotFoundException", path


# --- Savings Plans -------------------------------------------------------------------------


def _describe_plans(client, account: str, body: dict | None = None):
    response = client.post("/DescribeSavingsPlans", content=json.dumps(body or {}), headers=_auth(account, "savingsplans"))
    return _parse("savingsplans", "rest-json", "DescribeSavingsPlans", response)


def test_describe_savings_plans_is_scoped_to_the_callers_account(api_client) -> None:
    client, app = api_client
    estate = app.state.estate
    plans = read_api.aws_savings_plans(estate)
    assert plans
    for plan in plans:
        result = _describe_plans(client, plan.scope_id)["savingsPlans"]
        assert result == [read_api.savings_plan_record(plan, estate.sim_now, estate.currency)]
        assert result[0]["state"] == "active"
        # ``Compute``: the estate's plan is a spend commitment with no family and no region, the two
        # members an ``EC2Instance`` plan must name (``Commitment.plan_type``).
        assert result[0]["savingsPlanType"] == "Compute"
        assert plan.plan_type == "Compute"


def test_describe_savings_plans_narrows_by_state_and_refuses_filters(api_client) -> None:
    client, app = api_client
    account = read_api.aws_savings_plans(app.state.estate)[0].scope_id
    assert _describe_plans(client, account, {"states": ["retired"]})["savingsPlans"] == []
    refused = _describe_plans(client, account, {"filters": [{"name": "region", "values": ["us-east-1"]}]})
    assert refused["Error"]["Code"] == "ValidationException"


# --- S3 ------------------------------------------------------------------------------------


def test_get_bucket_location_returns_the_estate_region(api_client) -> None:
    client, app = api_client
    from aws_sim.projections import s3 as s3_projection

    resources = s3_projection.buckets(app.state.estate)
    assert resources
    for resource in resources:
        name = s3_projection.bucket_name(resource)
        response = client.get(f"/{name}?location")
        assert response.status_code == 200
        # botocore parses this one with a handler of its own (the root element IS the value),
        # so the document is read directly: the root is LocationConstraint, empty for us-east-1.
        root = ElementTree.fromstring(response.text)
        assert root.tag.endswith("LocationConstraint")
        expected = read_api.location_constraint(resource.region_id)
        assert ((root.text or "").strip() or None) == expected


def test_get_bucket_location_unknown_bucket_is_no_such_bucket(api_client) -> None:
    client, _app = api_client
    response = client.get("/definitely-not-a-bucket?location")
    assert response.status_code == 404
    assert "NoSuchBucket" in response.text


# --- Reserved instances ---------------------------------------------------------------------


def test_estate_has_no_aws_reservations_so_the_sets_are_empty(api_client) -> None:
    client, app = api_client
    assert read_api.aws_reservations(app.state.estate) == ()
    ec2 = _query(client, "ec2", "DescribeReservedInstances")
    assert ec2["ReservedInstances"] == []
    rds = _query(client, "rds", "DescribeReservedDBInstances")
    assert rds["ReservedDBInstances"] == []


# --- Cost Explorer ------------------------------------------------------------------------


def _ce(client, operation: str, body: dict):
    model = _SESSION.get_service_model("ce")
    response = client.post(
        "/",
        content=json.dumps(body),
        headers={
            "X-Amz-Target": f"{model.metadata['targetPrefix']}.{operation}",
            "Content-Type": "application/x-amz-json-1.1",
        },
    )
    return response, _parse("ce", "json", operation, response)


@pytest.mark.parametrize("operation", ["GetSavingsPlansCoverage", "GetSavingsPlansUtilization", "GetReservationUtilization"])
def test_commitment_reads_answer_the_documented_data_unavailable(api_client, operation: str) -> None:
    client, _app = api_client
    response, parsed = _ce(client, operation, {"TimePeriod": {"Start": "2026-01-01", "End": "2026-02-01"}})
    assert response.status_code == 400
    assert parsed["Error"]["Code"] == "DataUnavailableException"


def test_purchase_recommendations_are_empty_documents(api_client) -> None:
    client, _app = api_client
    response, parsed = _ce(
        client,
        "GetSavingsPlansPurchaseRecommendation",
        {"SavingsPlansType": "COMPUTE_SP", "TermInYears": "ONE_YEAR", "PaymentOption": "NO_UPFRONT", "LookbackPeriodInDays": "THIRTY_DAYS"},
    )
    assert response.status_code == 200
    assert "SavingsPlansPurchaseRecommendation" not in parsed
    response, parsed = _ce(
        client,
        "GetReservationPurchaseRecommendation",
        {"Service": "Amazon Relational Database Service"},
    )
    assert response.status_code == 200
    assert parsed["Recommendations"] == []


def test_container_ids_helper_still_importable() -> None:
    """Guards the import wiring the other FEAT-002 tests rely on (``aws_sim.ids``)."""
    assert callable(ids.resource_id)
