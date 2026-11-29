"""Consumer contract (FEAT-004): every aws-sim read CloudPilot makes, as a PINNED FIXTURE.

For each ``covered``/``partial`` AWS row of ``fidelity/cloudpilot_reads.py`` the request is the one
boto3 serializes (botocore's own serializer for the service protocol), the answer is parsed with
botocore's own parser, and ``tools.synthetic_clouds.tests._cloudpilot_contract.check`` asserts the
keys CloudPilot reads (pinned from the file:line in ``READS[i].cloudpilot_ref``) are present, or --
for ``partial`` rows -- that the declared gap is really a gap. ``check_pins`` fails when a pinned
key no longer occurs in the cited CloudPilot file (drift). Real CloudPilot code is not importable
here (boto3/sqlalchemy stack); that is why the approach is a pinned fixture.

Runs from ``emulators/aws-sim`` in an environment with ``botocore`` (see AGENTS.md "Armadilhas").
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

import botocore.session
import pytest
from botocore.parsers import create_parser
from botocore.serialize import create_serializer

from aws_sim import scope
from aws_sim.projections import sts
from tools.synthetic_clouds.render import _aws_read_api as read_api
from tools.synthetic_clouds.tests import _cloudpilot_contract as contract
from tools.synthetic_clouds.tests._cloudpilot_contract import Contract

_SESSION = botocore.session.get_session()


@dataclass
class Ctx:
    client: Any
    app: Any

    def auth(self, account: str, service: str, region: str = "us-east-1") -> dict[str, str]:
        return {
            "Authorization": (
                "AWS4-HMAC-SHA256 "
                f"Credential={sts.access_key_for_account(account)}/20260101/{region}/{service}/aws4_request, "
                "SignedHeaders=host;x-amz-date, Signature=deadbeef"
            )
        }

    def call(
        self, service: str, operation: str, account: str | None = None, region: str = "us-east-1", **params: Any
    ) -> dict[str, Any]:
        """The request botocore serializes for ``operation``; the answer botocore parses."""
        model = _SESSION.get_service_model(service)
        protocol = "json" if model.protocol == "smithy-rpc-v2-cbor" else model.protocol
        operation_model = model.operation_model(operation)
        request = create_serializer(protocol).serialize_to_request(params, operation_model)
        headers = dict(request["headers"])
        headers.pop("User-Agent", None)
        if model.protocol == "smithy-rpc-v2-cbor":
            # botocore >= 1.40 prefers RPC-v2 CBOR; the emulator serves the documented JSON wire.
            version = "1.0" if service == "cloudwatch" else model.metadata.get("jsonVersion", "1.1")
            prefix = "GraniteServiceVersion20100801" if service == "cloudwatch" else model.metadata["targetPrefix"]
            headers = {"X-Amz-Target": f"{prefix}.{operation}", "Content-Type": f"application/x-amz-json-{version}"}
        if account:
            headers.update(self.auth(account, model.endpoint_prefix, region))
        response = self.client.request(
            request["method"],
            request["url_path"],
            params=request["query_string"] or None,
            headers=headers,
            **({"data": request["body"]} if isinstance(request["body"], dict) else {"content": request["body"] or None}),
        )
        raw = {"status_code": response.status_code, "headers": dict(response.headers), "body": response.content}
        parser = create_parser(protocol)
        if response.status_code != 200:
            return parser._do_error_parse(raw, operation_model.output_shape)  # type: ignore[no-any-return]
        return parser.parse(raw, operation_model.output_shape)  # type: ignore[no-any-return]

    @property
    def estate(self) -> Any:
        return self.app.state.estate


@pytest.fixture(scope="module")
def ctx(api_client: Any) -> Ctx:
    client, app = api_client
    return Ctx(client, app)


# --- request builders (one per row; the first useful answer the estate serves) ---------------


def _attached_volumes(c: Ctx) -> dict[str, Any]:
    """DescribeVolumes narrowed to the volumes the estate attaches (the consumer reads ``Attachments``)."""
    volumes = c.call("ec2", "DescribeVolumes")["Volumes"]
    return {"Volumes": [volume for volume in volumes if volume.get("Attachments")]}


def _vpc_attribute(c: Ctx) -> dict[str, Any]:
    vpc = c.call("ec2", "DescribeVpcs")["Vpcs"][0]["VpcId"]
    return c.call("ec2", "DescribeVpcAttribute", VpcId=vpc, Attribute="enableDnsSupport")


def _estate_bucket(c: Ctx) -> str:
    for bucket in c.call("s3", "ListBuckets")["Buckets"]:
        if "Error" not in c.call("s3", "GetBucketAcl", Bucket=bucket["Name"]):
            return str(bucket["Name"])
    raise AssertionError("no estate bucket answers GetBucketAcl")


def _nat_route_tables(c: Ctx) -> dict[str, Any]:
    """The call ``_collect_nat_gateway`` makes (resources.py:564): the route tables naming one NAT gateway."""
    for gateway in c.call("ec2", "DescribeNatGateways")["NatGateways"]:
        answer = c.call(
            "ec2",
            "DescribeRouteTables",
            Filters=[{"Name": "route.nat-gateway-id", "Values": [gateway["NatGatewayId"]]}],
        )
        if answer["RouteTables"]:
            return answer
    raise AssertionError("no NAT gateway of the estate is the target of a route table")


def _s3(operation: str) -> Any:
    return lambda c: c.call("s3", operation, Bucket=_estate_bucket(c))


def _s3_with_setting(operation: str) -> Any:
    """The first estate bucket that carries the setting; the others answer the documented NoSuch* code."""

    def build(c: Ctx) -> dict[str, Any]:
        answers = [c.call("s3", operation, Bucket=b["Name"]) for b in c.call("s3", "ListBuckets")["Buckets"]]
        served = [a for a in answers if "Error" not in a]
        assert served, f"{operation}: no estate bucket carries the setting"
        assert {a["Error"]["Code"] for a in answers if "Error" in a} <= {
            "NoSuchPublicAccessBlockConfiguration",
            "NoSuchBucketPolicy",
        }
        return served[0]

    return build

def _s3_ok(operation: str) -> Any:
    def build(c: Ctx) -> dict[str, Any]:
        answer = c.call("s3", operation, Bucket=_estate_bucket(c))
        assert "Error" not in answer
        return answer

    return build


def _elb_tags(c: Ctx) -> dict[str, Any]:
    arns = [lb["LoadBalancerArn"] for lb in c.call("elbv2", "DescribeLoadBalancers")["LoadBalancers"][:5]]
    return c.call("elbv2", "DescribeTags", ResourceArns=arns)


def _target_health(c: Ctx) -> dict[str, Any]:
    group = c.call("elbv2", "DescribeTargetGroups")["TargetGroups"][0]
    return c.call("elbv2", "DescribeTargetHealth", TargetGroupArn=group["TargetGroupArn"])


def _sso_accounts(c: Ctx) -> dict[str, Any]:
    return c.client.get("/assignment/accounts").json()  # type: ignore[no-any-return]


def _sso_roles(c: Ctx) -> dict[str, Any]:
    account = c.client.get("/assignment/accounts").json()["accountList"][0]["accountId"]
    return c.client.get("/assignment/roles", params={"account_id": account}).json()  # type: ignore[no-any-return]


def _eks_account(c: Ctx) -> tuple[str, str]:
    for resource in c.estate.resources:
        if resource.resource_type == "eks_cluster" or "eks" in str(resource.resource_type).lower():
            return str(resource.parent_scope_id), str(resource.resource_name)
    raise AssertionError("no EKS cluster in the estate")


def _eks_cluster(c: Ctx) -> dict[str, Any]:
    account, name = _eks_account(c)
    listed = c.call("eks", "ListClusters", account)["clusters"]
    assert name in listed
    return c.call("eks", "DescribeCluster", account, name=name)


def _eks_nodegroup(c: Ctx) -> dict[str, Any]:
    account, name = _eks_account(c)
    group = c.call("eks", "ListNodegroups", account, clusterName=name)["nodegroups"][0]
    return c.call("eks", "DescribeNodegroup", account, clusterName=name, nodegroupName=group)


def _eks_addon(c: Ctx) -> dict[str, Any]:
    account, name = _eks_account(c)
    addon = c.call("eks", "ListAddons", account, clusterName=name)["addons"][0]
    return c.call("eks", "DescribeAddon", account, clusterName=name, addonName=addon)


def _iam_account(c: Ctx) -> str:
    for account, _user in read_api.iam_users(c.estate):
        return str(account)
    raise AssertionError("the estate carries AWS IAM users")


def _credential_report(c: Ctx) -> dict[str, Any]:
    account = _iam_account(c)
    c.call("iam", "GenerateCredentialReport", account)
    return c.call("iam", "GetCredentialReport", account)


def _login_profile(c: Ctx) -> dict[str, Any]:
    account = _iam_account(c)
    for user in c.call("iam", "ListUsers", account)["Users"]:
        answer = c.call("iam", "GetLoginProfile", account, UserName=user["UserName"])
        if "Error" not in answer:
            return answer
    raise AssertionError("no IAM user with a login profile")


def _mfa_devices(c: Ctx) -> dict[str, Any]:
    account = _iam_account(c)
    answers = [
        c.call("iam", "ListMFADevices", account, UserName=user["UserName"])
        for user in c.call("iam", "ListUsers", account)["Users"]
    ]
    return next((a for a in answers if a.get("MFADevices")), answers[0])


def _config_details(c: Ctx) -> dict[str, Any]:
    rules = c.call("config", "DescribeComplianceByConfigRule", ComplianceTypes=["NON_COMPLIANT"])
    for rule in rules["ComplianceByConfigRules"]:
        answer = c.call("config", "GetComplianceDetailsByConfigRule", ConfigRuleName=rule["ConfigRuleName"])
        if answer.get("EvaluationResults"):
            return answer
    raise AssertionError("no rule with evaluation results")


def _sts(c: Ctx) -> dict[str, Any]:
    account = sorted(_scope_ids(c.estate))[0]
    role = c.call("sts", "AssumeRole", RoleArn=f"arn:aws:iam::{account}:role/finops", RoleSessionName="contract")
    who = c.call("sts", "GetCallerIdentity", account)
    return {**role, **who}


def _scope_ids(estate: Any) -> Any:
    return scope.scope_ids(estate)


def _sso_credentials(c: Ctx) -> dict[str, Any]:
    account = sorted(_scope_ids(c.estate))[0]
    response = c.client.get("/federation/credentials", params={"account_id": account, "role_name": "readonly-consumer"})
    return response.json()  # type: ignore[no-any-return]


def _sso_register(c: Ctx) -> dict[str, Any]:
    return c.client.post("/client/register", json={"clientName": "FinOps", "clientType": "public"}).json()  # type: ignore[no-any-return]


def _cloudwatch_json(operation: str) -> Any:
    return lambda c: json.loads(
        c.client.post(
            "/",
            content="{}",
            headers={
                "X-Amz-Target": f"GraniteServiceVersion20100801.{operation}",
                "Content-Type": "application/x-amz-json-1.0",
            },
        ).content
    )


def _cfn_drifts(c: Ctx) -> dict[str, Any]:
    for stack in c.call("cloudformation", "ListStacks")["StackSummaries"]:
        c.call("cloudformation", "DetectStackDrift", StackName=stack["StackName"])
        answer = c.call("cloudformation", "DescribeStackResourceDrifts", StackName=stack["StackName"])
        if answer.get("StackResourceDrifts"):
            return answer
    raise AssertionError("no stack with resource drifts")


def _ecs(c: Ctx) -> dict[str, Any]:
    clusters = c.call("ecs", "ListClusters")
    services = c.call("ecs", "ListServices")
    return {"clusterArns": clusters["clusterArns"], "serviceArns": services["serviceArns"]}


def _ce_window(c: Ctx) -> dict[str, str]:
    estate = c.estate
    from datetime import timedelta

    return {"Start": estate.sim_start.isoformat(), "End": (estate.sim_now + timedelta(days=1)).isoformat()}


def _ce(operation: str, **extra: Any) -> Any:
    return lambda c: c.call("ce", operation, TimePeriod=_ce_window(c), **extra)


def _sp_account(c: Ctx) -> str:
    return str(sorted(_scope_ids(c.estate))[0])


def _savings_plans(c: Ctx) -> dict[str, Any]:
    for account in sorted(_scope_ids(c.estate)):
        answer = c.call("savingsplans", "DescribeSavingsPlans", account)
        if answer.get("savingsPlans"):
            return answer
    return c.call("savingsplans", "DescribeSavingsPlans", _sp_account(c))


def _extension_scope(c: Ctx, profiles: Any) -> tuple[str, str]:
    """``(account, region)`` of the first Block 2 resource of a kind: the scope a real caller signs with."""
    index = {r.identity.uuid: r for r in c.estate.resources}
    resource = index[sorted(profiles, key=lambda p: p.resource_uuid)[0].resource_uuid]
    return resource.parent_scope_id, resource.region_id


def _elasticache(c: Ctx) -> dict[str, Any]:
    account, region = _extension_scope(c, c.estate.aws_cache_clusters)
    return c.call("elasticache", "DescribeCacheClusters", account, region, ShowCacheNodeInfo=True)


def _mq_brokers(c: Ctx) -> dict[str, Any]:
    account, region = _extension_scope(c, c.estate.aws_mq_brokers)
    return c.call("mq", "ListBrokers", account, region)


def _sns_topics(c: Ctx) -> dict[str, Any]:
    account, region = _extension_scope(c, c.estate.aws_sns_topics)
    return c.call("sns", "ListTopics", account, region)


_DI = "backend/app/services/database_insights"


def _pi_case(c: Ctx) -> tuple[Any, str, str, str]:
    """``(telemetry, DbiResourceId, account, region)`` of the first RDS instance with Performance Insights telemetry."""
    index = {r.identity.uuid: r for r in c.estate.resources}
    item = sorted(c.estate.aws_rds_telemetry, key=lambda t: t.resource_uuid)[0]
    resource = index[item.resource_uuid]
    return item, item.dbi_resource_id, resource.parent_scope_id, resource.region_id


def _pi_window(item: Any) -> dict[str, Any]:
    return {"StartTime": item.load[30].ts, "EndTime": item.load[36].ts}


def _pi_metrics(c: Ctx) -> dict[str, Any]:
    """``pi_get_resource_metrics`` (client.py:303-326): db.load.avg grouped by wait event, MaxResults 25."""
    item, dbi, account, region = _pi_case(c)
    return c.call(
        "pi", "GetResourceMetrics", account, region, ServiceType="RDS", Identifier=dbi, **_pi_window(item),
        MetricQueries=[{"Metric": "db.load.avg", "GroupBy": {"Group": "db.wait_event", "Limit": 10}}], PeriodInSeconds=3600, MaxResults=25,
    )


def _pi_dimensions(c: Ctx) -> dict[str, Any]:
    _item, dbi, account, region = _pi_case(c)
    return c.call("pi", "ListAvailableResourceDimensions", account, region, ServiceType="RDS", Identifier=dbi, Metrics=["db.load"])


def _pi_metric_names(c: Ctx) -> dict[str, Any]:
    _item, dbi, account, region = _pi_case(c)
    return c.call("pi", "ListAvailableResourceMetrics", account, region, ServiceType="RDS", Identifier=dbi, MetricTypes=["db.sql_tokenized.stats"])


def _pi_key_details(c: Ctx) -> dict[str, Any]:
    """``pi_get_dimension_key_details`` (db_load.py:703) with the TOKENIZED id of a Top SQL row, group db.sql."""
    item, dbi, account, region = _pi_case(c)
    tokenized_id = dict(item.keys_of("db.sql_tokenized")[0].dimensions)["db.sql_tokenized.id"]
    return c.call(
        "pi", "GetDimensionKeyDetails", account, region, ServiceType="RDS", Identifier=dbi, Group="db.sql",
        GroupIdentifier=tokenized_id, RequestedDimensions=["db.sql.statement"],
    )


def _pi_reports(c: Ctx) -> dict[str, Any]:
    _item, dbi, account, region = _pi_case(c)
    return c.call("pi", "ListPerformanceAnalysisReports", account, region, ServiceType="RDS", Identifier=dbi, MaxResults=25)


def _log_scope(c: Ctx) -> tuple[Any, str, str]:
    index = {r.identity.uuid: r for r in c.estate.resources}
    group = sorted(c.estate.aws_log_groups, key=lambda g: g.resource_uuid)[0]
    resource = index[group.resource_uuid]
    return group, resource.parent_scope_id, resource.region_id


def _log_events(c: Ctx) -> dict[str, Any]:
    """``logs_filter_events`` (client.py:573-609): window in ms, ``limit`` <= 10000, ``interleaved``, ``nextToken`` loop."""
    group, account, region = _log_scope(c)
    cpu = next(m for m in c.estate.metrics if m.resource_uuid == group.source_uuid and m.metric_name == "cpu_utilization")
    return c.call(
        "logs", "FilterLogEvents", account, region, logGroupName=group.log_group_name,
        startTime=int(cpu.points[48].ts.timestamp() * 1000), endTime=int(cpu.points[96].ts.timestamp() * 1000), limit=200, interleaved=True,
    )


def _rds_prefix_log_groups(c: Ctx) -> dict[str, Any]:
    """``logs_describe_log_groups`` (client.py:563) with the prefix ``_log_bases`` builds for an estate RDS instance."""
    item, _dbi, account, region = _pi_case(c)
    index = {r.identity.uuid: r for r in c.estate.resources}
    from aws_sim import ids

    return c.call("logs", "DescribeLogGroups", account, region, logGroupNamePrefix=f"/aws/rds/instance/{ids.resource_id(index[item.resource_uuid])}/")


def _rds_clusters(c: Ctx) -> dict[str, Any]:
    _item, _dbi, account, region = _pi_case(c)
    return c.call("rds", "DescribeDBClusters", account, region)


def _rds_events(c: Ctx) -> dict[str, Any]:
    """``describe_events`` (client.py:615-649): SourceType db-instance + SourceIdentifier with StartTime/EndTime."""
    item, _dbi, account, region = _pi_case(c)
    index = {r.identity.uuid: r for r in c.estate.resources}
    from aws_sim import ids
    from datetime import UTC, datetime, timedelta

    end = datetime.combine(c.estate.sim_now, datetime.min.time(), tzinfo=UTC) + timedelta(hours=12)
    return c.call(
        "rds", "DescribeEvents", account, region, SourceType="db-instance", SourceIdentifier=ids.resource_id(index[item.resource_uuid]),
        StartTime=end - timedelta(days=1), EndTime=end, MaxRecords=100,
    )


def _db_load(c: Ctx) -> dict[str, Any]:
    """``get_db_load`` (client.py:158-232): DBLoad and DBLoadRelativeToNumVCPUs, Average, ``DBInstanceIdentifier`` dimension."""
    item, _dbi, account, region = _pi_case(c)
    index = {r.identity.uuid: r for r in c.estate.resources}
    from aws_sim import ids

    identifier = ids.resource_id(index[item.resource_uuid])
    queries = [
        {"Id": f"{prefix}0", "MetricStat": {"Metric": {"Namespace": "AWS/RDS", "MetricName": name, "Dimensions": [{"Name": "DBInstanceIdentifier", "Value": identifier}]}, "Period": 300, "Stat": "Average"}, "ReturnData": True}
        for prefix, name in (("a", "DBLoad"), ("r", "DBLoadRelativeToNumVCPUs"))
    ]
    return c.call("cloudwatch", "GetMetricData", account, region, MetricDataQueries=queries, **_pi_window(item), ScanBy="TimestampAscending")

# (contract, request builder). Keys are pinned from READS[row].cloudpilot_ref (see module docstring).
_AWS_COMMIT_MAPPER = "backend/app/services/providers/aws/commitment_mapper.py"  # map_savings_plan :454
_AWS_COMMIT_MAPPER_RI = _AWS_COMMIT_MAPPER  # map_ec2_reserved_instance :295 / map_rds_reserved_db_instance :375
_INSTANCE = ("InstanceId", "InstanceType", "State", "LaunchTime")
def _xray_summaries(c: Ctx) -> dict[str, Any]:
    """``_xray_summaries_sync`` (cloud_traces.py:205): ``StartTime``/``EndTime`` of the 7-day cap, in a region of an estate EC2 instance."""
    from datetime import timedelta

    from tools.synthetic_clouds.model import xray as xray_model
    from tools.synthetic_clouds.model.signals import observation_instant

    resource = xray_model.entries(c.estate)[0].resource
    end = observation_instant(c.estate.sim_now)
    return c.call("xray", "GetTraceSummaries", resource.parent_scope_id, resource.region_id, StartTime=end - timedelta(days=7), EndTime=end)


def _price_list(c: Ctx) -> dict[str, Any]:
    """``PriceListClient._get_products`` (iac/plan_estimate/pricing.py:193): the LITERAL EC2 filters, ``MaxResults=1``."""
    fields = {
        "regionCode": "us-east-1", "productFamily": "Compute Instance", "instanceType": "m5.large", "operatingSystem": "Linux",
        "tenancy": "Shared", "preInstalledSw": "NA", "capacitystatus": "Used",
    }
    return c.call(
        "pricing", "GetProducts", ServiceCode="AmazonEC2",
        Filters=[{"Type": "TERM_MATCH", "Field": k, "Value": v} for k, v in fields.items()], MaxResults=1,
    )

CASES: tuple[tuple[Contract, Any], ...] = (
    (Contract("aws-ec2-regions", "Regions", ("RegionName",)), lambda c: c.call("ec2", "DescribeRegions")),
    (Contract("aws-ec2-instances", "Reservations", (*_INSTANCE, "VpcId", "SubnetId"), flatten=("Instances",)), lambda c: c.call("ec2", "DescribeInstances")),
    (Contract("aws-ec2-vpcs", "Vpcs", ("VpcId", "CidrBlock", "IsDefault", "State")), lambda c: c.call("ec2", "DescribeVpcs")),
    (Contract("aws-ec2-vpc-attribute", "", ("VpcId", "EnableDnsSupport")), _vpc_attribute),
    (Contract("aws-ec2-security-groups", "SecurityGroups", ("GroupId", "GroupName", "Description", "VpcId")), lambda c: c.call("ec2", "DescribeSecurityGroups")),
    (Contract("aws-ec2-addresses", "Addresses", ("AllocationId", "PublicIp", "Domain")), lambda c: c.call("ec2", "DescribeAddresses")),
    (Contract("aws-ec2-volumes", "Volumes", ("VolumeId", "State", "VolumeType", "Size", "AvailabilityZone", "Encrypted", "Attachments")), _attached_volumes),
    (Contract("aws-ec2-nat-gateways", "NatGateways", ("NatGatewayId", "State", "VpcId", "SubnetId", "NatGatewayAddresses"), absent=("NatGatewayAddresses.AllocationId", "NatGatewayAddresses.PublicIp"), pins=("VpcId", "SubnetId", "NatGatewayAddresses", "AllocationId", "PublicIp", "PrivateIp")), lambda c: c.call("ec2", "DescribeNatGateways")),
    (Contract("aws-ec2-route-tables", "RouteTables", ("RouteTableId", "VpcId", "Routes"), pins=("RouteTableId", "VpcId", "Routes", "DestinationCidrBlock", "NatGatewayId", "State", "describe_route_tables")), _nat_route_tables),
    (Contract("aws-ec2-instance-status", "InstanceStatuses", ("InstanceId",)), lambda c: c.call("ec2", "DescribeInstanceStatus")),
    (Contract("aws-eks-nodes-ec2", "Reservations", ("InstanceId",), flatten=("Instances",)), lambda c: c.call("ec2", "DescribeInstances")),
    (Contract("aws-s3-list-buckets", "Buckets", ("Name", "CreationDate")), lambda c: c.call("s3", "ListBuckets")),
    (Contract("aws-s3-public-access-block", "PublicAccessBlockConfiguration", ("BlockPublicAcls", "IgnorePublicAcls", "BlockPublicPolicy", "RestrictPublicBuckets")), _s3_with_setting("GetPublicAccessBlock")),
    (Contract("aws-s3-acl", "", ("Grants", "Owner")), _s3("GetBucketAcl")),
    (Contract("aws-s3-policy", "", ("Policy",)), _s3_with_setting("GetBucketPolicy")),
    (Contract("aws-s3-location", "", ()), _s3_ok("GetBucketLocation")),
    (Contract("aws-rds-instances", "DBInstances", ("DBInstanceIdentifier", "DBInstanceStatus", "Engine", "DBInstanceClass", "MultiAZ")), lambda c: c.call("rds", "DescribeDBInstances")),
    (Contract("aws-rds-instances-obs", "DBInstances", ("DBInstanceIdentifier", "AvailabilityZone")), lambda c: c.call("rds", "DescribeDBInstances")),
    (Contract("aws-lambda-functions", "Functions", ("FunctionName", "Runtime", "MemorySize", "State", "LastModified")), lambda c: c.call("lambda", "ListFunctions")),
    (Contract("aws-elbv2-load-balancers", "LoadBalancers", ("LoadBalancerArn", "LoadBalancerName", "Type", "Scheme", "DNSName", "State", "AvailabilityZones", "VpcId")), lambda c: c.call("elbv2", "DescribeLoadBalancers")),
    (Contract("aws-elbv2-tags", "TagDescriptions", ("ResourceArn", "Tags")), _elb_tags),
    (Contract("aws-elbv2-target-groups", "TargetGroups", ("TargetGroupArn", "TargetGroupName", "VpcId"), absent=("Protocol",), pins=("TargetGroupArn", "TargetGroupName", "Protocol")), lambda c: c.call("elbv2", "DescribeTargetGroups")),
    (Contract("aws-elbv2-target-health", "TargetHealthDescriptions", ("Target.Id", "TargetHealth.State"), pins=("TargetHealthDescriptions", "TargetHealth", "State")), _target_health),
    (Contract("aws-sso-list-accounts", "accountList", ("accountId", "accountName", "emailAddress"), source="backend/app/services/sso/aws_sso_service.py"), _sso_accounts),
    (Contract("aws-sso-list-roles", "roleList", empty=True, pins=("roleList", "roleName")), _sso_roles),
    (Contract("aws-eks-clusters", "cluster", ("name", "arn", "endpoint", "version", "status")), _eks_cluster),
    (Contract("aws-eks-nodegroup", "nodegroup", ("nodegroupName", "clusterName", "status", "subnets", "scalingConfig", "nodeRole", "instanceTypes", "capacityType"), absent=("diskSize", "amiType")), _eks_nodegroup),
    (Contract("aws-eks-addon", "addon", ("addonName", "clusterName", "status", "addonVersion"), pins=("addonVersion", "serviceAccountRoleArn")), _eks_addon),
    (Contract("aws-iam-credential-report", "", ("Content",)), _credential_report),
    (Contract("aws-iam-list-users", "Users", ("UserName", "Arn")), lambda c: c.call("iam", "ListUsers", _iam_account(c))),
    (Contract("aws-iam-login-profile", "LoginProfile", ("UserName",)), _login_profile),
    (Contract("aws-iam-mfa-devices", "MFADevices", ("UserName",)), _mfa_devices),
    (Contract("aws-config-compliance", "ComplianceByConfigRules", ("ConfigRuleName",)), lambda c: c.call("config", "DescribeComplianceByConfigRule", ComplianceTypes=["NON_COMPLIANT"])),
    (Contract("aws-config-details", "EvaluationResults", ("EvaluationResultIdentifier",)), _config_details),
    (Contract("aws-organizations", "Accounts", ("Id", "Name", "Status")), lambda c: c.call("organizations", "ListAccounts")),
    (Contract("aws-sts", "", ("Account", "Arn", "Credentials")), _sts),
    (Contract("aws-sso-role-credentials", "roleCredentials", ("accessKeyId", "secretAccessKey", "sessionToken")), _sso_credentials),
    (Contract("aws-sso-oidc", "", ("clientId", "clientSecret")), _sso_register),
    (Contract("aws-elasticache", "CacheClusters", ("CacheClusterId", "Engine", "CacheNodes"), pins=("CacheClusters", "CacheClusterId", "Engine", "CacheNodes", "CacheNodeId", "describe_cache_clusters", "ShowCacheNodeInfo")), _elasticache),
    (Contract("aws-mq", "BrokerSummaries", ("BrokerId", "BrokerName", "EngineType"), pins=("BrokerSummaries", "BrokerId", "BrokerName", "EngineType", "list_brokers")), _mq_brokers),
    (Contract("aws-sns", "Topics", ("TopicArn",), pins=("Topics", "TopicArn", "list_topics")), _sns_topics),
    (Contract("aws-cw-alarms", "MetricAlarms", ("AlarmName", "StateReason", "MetricName", "Namespace", "Dimensions", "Threshold", "ComparisonOperator", "EvaluationPeriods")), _cloudwatch_json("DescribeAlarms")),
    (Contract("aws-cw-metrics", "Metrics", ("MetricName", "Dimensions")), _cloudwatch_json("ListMetrics")),
    (Contract("aws-health-events", "events", empty=True), lambda c: c.call("health", "DescribeEvents")),
    (Contract("aws-cfn-drift", "StackResourceDrifts", ("ResourceType", "PhysicalResourceId", "LogicalResourceId", "StackResourceDriftStatus")), _cfn_drifts),
    (Contract("aws-tagging", "ResourceTagMappingList", ("Tags",)), lambda c: c.call("resourcegroupstaggingapi", "GetResources")),
    (Contract("aws-ecs", "", ("clusterArns", "serviceArns")), _ecs),
    (Contract("aws-dynamodb", "", ("TableNames",)), lambda c: c.call("dynamodb", "ListTables")),
    (Contract("aws-commit-ri", "ReservedInstances", ("ReservedInstancesId", "Scope", "InstanceType", "InstanceCount", "Start", "End", "State", "Duration", "FixedPrice", "UsagePrice", "CurrencyCode", "ProductDescription", "InstanceTenancy"), pins=("ReservedInstancesId", "Scope", "AvailabilityZone", "InstanceType", "InstanceCount", "Start", "End", "State", "FixedPrice", "UsagePrice", "Duration", "CurrencyCode", "ProductDescription", "InstanceTenancy"), source=_AWS_COMMIT_MAPPER_RI), lambda c: c.call("ec2", "DescribeReservedInstances")),
    (Contract("aws-commit-rds-ri", "ReservedDBInstances", ("ReservedDBInstanceId", "DBInstanceClass", "MultiAZ", "ProductDescription", "DBInstanceCount", "StartTime", "Duration", "FixedPrice", "UsagePrice", "CurrencyCode", "State"), pins=("ReservedDBInstanceId", "DBInstanceClass", "MultiAZ", "ProductDescription", "DBInstanceCount", "StartTime", "Duration", "FixedPrice", "UsagePrice", "CurrencyCode", "State"), source=_AWS_COMMIT_MAPPER_RI), lambda c: c.call("rds", "DescribeReservedDBInstances")),
    (Contract("aws-commit-sp", "savingsPlans", ("savingsPlanId", "state", "currency", "savingsPlanType"), absent=("region", "termDurationInSeconds", "ec2InstanceFamily", "end"), source=_AWS_COMMIT_MAPPER), _savings_plans),
    (Contract("aws-ce-sp-coverage", "", ("Error",), absent=("SavingsPlansCoverages",)), _ce("GetSavingsPlansCoverage")),
    (Contract("aws-ce-sp-utilization", "", ("Error",), absent=("SavingsPlansUtilization",)), _ce("GetSavingsPlansUtilization")),
    (Contract("aws-ce-ri-utilization", "", ("Error",), absent=("UtilizationsByTime",)), _ce("GetReservationUtilization")),
    (Contract("aws-ce-sp-recommendation", "", absent=("SavingsPlansPurchaseRecommendation",)), lambda c: c.call("ce", "GetSavingsPlansPurchaseRecommendation", SavingsPlansType="COMPUTE_SP", TermInYears="ONE_YEAR", PaymentOption="NO_UPFRONT", LookbackPeriodInDays="THIRTY_DAYS")),
    (Contract("aws-ce-ri-recommendation", "Recommendations", empty=True), lambda c: c.call("ce", "GetReservationPurchaseRecommendation", Service="Amazon Relational Database Service")),
    (Contract("aws-rds-pi", "MetricList", ("Key", "DataPoints", "Key.Metric"), pins=("DataPoints", "Key", "Dimensions", "Timestamp", "Value", "db.load.avg"), source=f"{_DI}/db_load.py"), _pi_metrics),
    (Contract("aws-rds-pi-dimensions", "MetricDimensions", ("Groups", "Metric"), pins=("MetricDimensions",)), _pi_dimensions),
    (Contract("aws-rds-pi-metrics", "Metrics", ("Metric",), pins=("Metric", "Unit"), source=f"{_DI}/db_load.py"), _pi_metric_names),
    (Contract("aws-rds-pi-key-details", "Dimensions", ("Dimension", "Status"), absent=("Value",), pins=("Dimensions", "Value"), source=f"{_DI}/db_load.py"), _pi_key_details),
    (Contract("aws-rds-pi-reports", "AnalysisReports", empty=True, pins=("list_performance_analysis_reports",)), _pi_reports),
    (Contract("aws-cw-logs", "events", ("timestamp", "message", "logStreamName", "eventId"), pins=("timestamp", "message", "logStreamName", "eventId"), source=f"{_DI}/telemetry.py"), _log_events),
    (Contract("aws-cw-log-groups", "logGroups", empty=True, pins=("logGroupName",), source=f"{_DI}/telemetry.py"), _rds_prefix_log_groups),
    (Contract("aws-rds-clusters", "DBClusters", empty=True, pins=("DBClusters", "describe_db_clusters")), _rds_clusters),
    (Contract("aws-rds-events", "Events", empty=True, pins=("Events", "describe_events")), _rds_events),
    (Contract("aws-cw-db-load", "MetricDataResults", ("Id", "Timestamps", "Values"), pins=("MetricDataResults", "Timestamps", "Values", "DBLoad", "DBLoadRelativeToNumVCPUs")), _db_load),
    (Contract("aws-xray", "TraceSummaries", ("Id", "StartTime", "Duration", "Http", "EntryPoint", "ServiceIds", "HasError", "HasFault", "HasThrottle"), pins=("TraceSummaries", "Id", "StartTime", "Duration", "HttpURL", "EntryPoint", "ServiceIds", "HasError", "HasFault", "HasThrottle")), _xray_summaries),
    (Contract("aws-pricing", "PriceList", empty=True, pins=("PriceList", "get_products", "pricePerUnit")), _price_list),    (Contract("cost-aws-ce-costs", "ResultsByTime", ("TimePeriod", "Total")), _ce("GetCostAndUsage", Granularity="DAILY", Metrics=["UnblendedCost"])),
    (Contract("cost-aws-ce-health", "ResultsByTime", ("TimePeriod", "Total")), _ce("GetCostAndUsage", Granularity="MONTHLY", Metrics=["UnblendedCost"])),
)


@pytest.mark.parametrize("case", CASES, ids=lambda case: case[0].row)
def test_aws_live_read_contract(ctx: Ctx, case: tuple[Contract, Any]) -> None:
    """PINNED FIXTURE: the aws-sim answer carries what CloudPilot reads (cited file:line in READS)."""
    spec, build = case
    contract.check(spec, build(ctx))


@pytest.mark.parametrize("case", CASES, ids=lambda case: case[0].row)
def test_aws_live_read_pins_have_not_drifted(case: tuple[Contract, Any]) -> None:
    """DRIFT: every pinned key still occurs in the CloudPilot file cited by the row."""
    contract.check_pins(case[0])


def test_every_aws_live_row_has_a_contract() -> None:
    """The table cannot grow a covered/partial AWS row without a contract case."""
    declared = {case[0].row for case in CASES}
    assert contract.covered_or_partial("aws") <= declared
