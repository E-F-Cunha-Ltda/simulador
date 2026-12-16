"""FEAT-004: the cluster seeded into kwok, as EKS / EC2 / Price List / SSM / STS answer it.

A tiny bundle is written next to the test from a REAL cluster of the estate the app builds (so the
name/account/region match), and a stdlib HTTP server stands in for the kwok apiserver.
"""

from __future__ import annotations

import base64
import json
import re
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from aws_sim import k8s_bundle
from aws_sim.api.app import create_app
from aws_sim.config import load_settings
from aws_sim.projections import sts

CA_PEM = "-----BEGIN CERTIFICATE-----\nTEST-CA\n-----END CERTIFICATE-----\n"
TOKEN = "front-static-token"  # noqa: S105 - a test value
INSTANCE_IDS = ("i-0123456789abcdef0", "i-0fedcba9876543210")

NODEPOOLS = {
    "apiVersion": "karpenter.sh/v1",
    "kind": "NodePoolList",
    "items": [
        {
            "apiVersion": "karpenter.sh/v1",
            "metadata": {"name": "default", "uid": "u1"},
            "spec": {
                "limits": {"cpu": "16"},
                "template": {"spec": {"nodeClassRef": {"kind": "EC2NodeClass", "name": "default", "group": "karpenter.k8s.aws"}}},
            },
            "status": {"conditions": [{"type": "Ready", "status": "True"}]},
        }
    ],
}
NODECLAIMS = {
    "apiVersion": "karpenter.sh/v1",
    "kind": "NodeClaimList",
    "items": [
        {
            "apiVersion": "karpenter.sh/v1",
            "metadata": {"name": "default-abc", "labels": {"karpenter.sh/nodepool": "default", "other": "x"}},
            "status": {"conditions": [{"type": "Ready", "status": "True"}]},
        }
    ],
}
NODECLASSES = {
    "apiVersion": "karpenter.k8s.aws/v1",
    "kind": "EC2NodeClassList",
    "items": [{"apiVersion": "karpenter.k8s.aws/v1", "metadata": {"name": "default", "labels": {"kubernetes.io/os": "linux"}}}],
}
PATHS = {
    "/apis/karpenter.sh/v1/nodepools": NODEPOOLS,
    "/apis/karpenter.sh/v1/nodeclaims": NODECLAIMS,
    "/apis/karpenter.k8s.aws/v1/ec2nodeclasses": NODECLASSES,
}


class _ApiServer(BaseHTTPRequestHandler):
    def do_GET(self) -> None:  # noqa: N802
        path = self.path.split("?", 1)[0]
        if self.headers.get("Authorization") != f"Bearer {TOKEN}" or path not in PATHS:
            self.send_response(403 if path in PATHS else 404)
            self.end_headers()
            return
        body = json.dumps(PATHS[path]).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args: Any) -> None:
        return


@pytest.fixture()
def seeded(tmp_path: Path):
    server = HTTPServer(("127.0.0.1", 0), _ApiServer)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    probe = create_app(load_settings({}))
    estate = probe.state.estate
    from aws_sim.projections import eks

    account = sorted({r.parent_scope_id for r in eks._cluster_resources(estate)})[0]
    cluster = eks._account_clusters(estate, account)[0]

    nodes = []
    for index, instance_id in enumerate(INSTANCE_IDS):
        nodes.append(
            {
                "provider_id": f"aws:///{cluster.region_id}a/{instance_id}",
                "instance_type": "t3.medium",
                "origin": "managed-pool" if index == 0 else "karpenter",
                "pool": "ng-main" if index == 0 else "default",
                "name": f"ip-10-0-0-{index}.ec2.internal",
                "internal_ip": f"10.0.0.{index}",
                "created_at": "2026-02-01T00:00:00Z",
                "labels": [["topology.kubernetes.io/zone", f"{cluster.region_id}a"], ["kubernetes.io/arch", "amd64"]],
            }
        )
    bundle = {
        "content": {
            "identity": {
                "cloud": "aws",
                "name": cluster.resource_name,
                "native_scope": account,
                "region": cluster.region_id,
                "kubernetes_version": "v1.37.1-eks-91f89a9",
            },
            "unit_price_usd_per_node_hour": "0.0416",
            "nodes": nodes,
        }
    }
    (tmp_path / "bundle.json").write_text(json.dumps(bundle), encoding="utf-8")
    (tmp_path / "front-ca.pem").write_text(CA_PEM, encoding="utf-8")
    (tmp_path / "token").write_text(TOKEN + "\n", encoding="utf-8")
    settings = load_settings(
        {},
        aws_sim_k8s_bundle=str(tmp_path / "bundle.json"),
        aws_sim_k8s_front_ca_file=str(tmp_path / "front-ca.pem"),
        aws_sim_k8s_apiserver_url=f"http://127.0.0.1:{server.server_address[1]}",
        aws_sim_k8s_token_file=str(tmp_path / "token"),
    )
    app = create_app(settings)
    yield TestClient(app), cluster, account
    server.shutdown()
    k8s_bundle.configure(None)


def _auth(account: str) -> dict[str, str]:
    key = sts.access_key_for_account(account)
    return {"authorization": f"AWS4-HMAC-SHA256 Credential={key}/20260210/us-east-1/eks/aws4_request, Signature=x"}


def _json_call(client: TestClient, target: str, body: dict[str, Any]) -> Any:
    return client.post(
        "/",
        content=json.dumps(body),
        headers={"x-amz-target": target, "content-type": "application/x-amz-json-1.1", **{}},
    )


def test_describe_cluster_carries_the_front_ca_and_the_apiserver_version(seeded) -> None:
    client, cluster, account = seeded
    document = client.get(f"/clusters/{cluster.resource_name}", headers=_auth(account)).json()["cluster"]
    pem = base64.b64decode(document["certificateAuthority"]["data"]).decode()
    assert pem == CA_PEM
    assert document["version"] == "1.37"


def test_other_clusters_keep_the_constant_version_and_no_ca(seeded) -> None:
    client, cluster, account = seeded
    from aws_sim.projections import eks

    others = [c for c in eks.clusters(client.app.state.estate, account) if c != cluster.resource_name]
    if not others:
        pytest.skip("the account owns one cluster only")
    document = client.get(f"/clusters/{others[0]}", headers=_auth(account)).json()["cluster"]
    assert "certificateAuthority" not in document
    assert document["version"] == eks.KUBERNETES_VERSION


def _instances(client: TestClient, **form: str) -> tuple[list[str], str]:
    body = {"Action": "DescribeInstances", "Version": "2016-11-15", **form}
    response = client.post("/", data=body)
    assert response.status_code == 200, response.text
    return re.findall(r"<instanceId>(i-[0-9a-f]+)</instanceId>", response.text), response.text


def test_describe_instances_carries_the_cluster_tags(seeded) -> None:
    client, cluster, _ = seeded
    ids, text = _instances(client)
    assert set(INSTANCE_IDS) <= set(ids)
    for tag in (
        f"<key>eks:cluster-name</key><value>{cluster.resource_name}</value>",
        f"<key>aws:eks:cluster-name</key><value>{cluster.resource_name}</value>",
        f"<key>kubernetes.io/cluster/{cluster.resource_name}</key><value>owned</value>",
        "<key>eks:nodegroup-name</key><value>ng-main</value>",
        "<key>karpenter.sh/nodepool</key><value>default</value>",
    ):
        assert tag in text


def test_describe_instances_filters_like_cloudpilot(seeded) -> None:
    client, cluster, _ = seeded
    ids, _ = _instances(
        client,
        **{
            "Filter.1.Name": "tag-key",
            "Filter.1.Value.1": f"kubernetes.io/cluster/{cluster.resource_name}",
            "Filter.2.Name": "instance-state-name",
            "Filter.2.Value.1": "running",
        },
    )
    assert sorted(ids) == sorted(INSTANCE_IDS)
    other, _ = _instances(client, **{"Filter.1.Name": "tag:karpenter.sh/nodepool", "Filter.1.Value.1": "default"})
    assert other == [INSTANCE_IDS[1]]


def test_price_list_covers_the_seeded_instance_type(seeded) -> None:
    client, cluster, _ = seeded
    filters = [
        {"Type": "TERM_MATCH", "Field": "regionCode", "Value": cluster.region_id},
        {"Type": "TERM_MATCH", "Field": "instanceType", "Value": "t3.medium"},
        {"Type": "TERM_MATCH", "Field": "operatingSystem", "Value": "Linux"},
        {"Type": "TERM_MATCH", "Field": "tenancy", "Value": "Shared"},
        {"Type": "TERM_MATCH", "Field": "preInstalledSw", "Value": "NA"},
    ]
    response = _json_call(client, "AWSPriceListService.GetProducts", {"ServiceCode": "AmazonEC2", "Filters": filters})
    products = [json.loads(p) for p in response.json()["PriceList"]]
    assert len(products) == 1
    dimension = next(iter(next(iter(products[0]["terms"]["OnDemand"].values()))["priceDimensions"].values()))
    assert dimension["unit"] == "Hrs"
    attributes = products[0]["product"]["attributes"]
    assert attributes["instanceType"] == "t3.medium"
    assert attributes["regionCode"] == cluster.region_id
    assert attributes["operatingSystem"] == "Linux"
    assert attributes["tenancy"] == "Shared"
    assert attributes["preInstalledSw"] == "NA"
    assert attributes["capacitystatus"] == "Used"
    # Official AWS Price List (offer file AmazonEC2, us-east-1): t3.medium
    # Linux / Shared / NA / capacitystatus=Used, OnDemand = USD 0.0416 per Hrs.
    # See specs/k8s-cluster/cluster-content.aws.contract.json (pricing.eks_node).
    assert dimension["pricePerUnit"]["USD"] == "0.0416000000"


def test_ssm_registry_lists_every_node_online(seeded) -> None:
    client, _, _ = seeded
    body = {"Filters": [{"Key": "InstanceIds", "Values": list(INSTANCE_IDS)}], "MaxResults": 50}
    result = _json_call(client, "AmazonSSM.DescribeInstanceInformation", body).json()
    assert {i["InstanceId"] for i in result["InstanceInformationList"]} == set(INSTANCE_IDS)
    assert {i["PingStatus"] for i in result["InstanceInformationList"]} == {"Online"}


def test_ssm_describe_document_pins_a_default_version(seeded) -> None:
    client, _, _ = seeded
    arn = "arn:aws:ssm:us-east-1:111122223333:document/cloudpilot-k8s-read"
    assert _json_call(client, "AmazonSSM.DescribeDocument", {"Name": arn}).json()["Document"]["DefaultVersion"] == "1"
    assert _json_call(client, "AmazonSSM.DescribeDocument", {"Name": "nope"}).status_code == 400


def _run(client: TestClient, document: str, parameters: dict[str, list[str]]) -> dict[str, Any]:
    sent = _json_call(
        client,
        "AmazonSSM.SendCommand",
        {"InstanceIds": [INSTANCE_IDS[0]], "DocumentName": document, "Parameters": parameters},
    )
    assert sent.status_code == 200, sent.text
    command = sent.json()["Command"]
    assert command["Status"] == "Pending"
    return _json_call(
        client, "AmazonSSM.GetCommandInvocation", {"CommandId": command["CommandId"], "InstanceId": INSTANCE_IDS[0]}
    ).json()


def test_ssm_karpenter_script_equals_the_direct_apiserver_read(seeded) -> None:
    client, _, _ = seeded
    script = "\n".join(
        f'curl -sS --fail --cacert "$CA_FILE" "https://x.gr7.us-east-1.eks.amazonaws.com{path}" -o "$OUT_DIR/{name}.json"'
        for name, path in (
            ("nodepools", "/apis/karpenter.sh/v1/nodepools"),
            ("nodeclaims", "/apis/karpenter.sh/v1/nodeclaims"),
            ("nodeclasses", "/apis/karpenter.k8s.aws/v1/ec2nodeclasses"),
        )
    )
    invocation = _run(client, "AWS-RunShellScript", {"commands": [script]})
    assert invocation["Status"] == "Success" and invocation["ResponseCode"] == 0
    payload = json.loads(invocation["StandardOutputContent"])
    assert payload["api_version"] == "v1"
    for name, path in (("nodepools", "/apis/karpenter.sh/v1/nodepools"), ("nodeclaims", "/apis/karpenter.sh/v1/nodeclaims")):
        assert payload[name]["items"] == PATHS[path]["items"]
    assert payload["nodeclasses"]["items"] == NODECLASSES["items"]


def test_ssm_document_karpenter_read_set_is_compacted_in_parts(seeded) -> None:
    client, _, _ = seeded
    arn = "arn:aws:ssm:us-east-1:111122223333:document/cloudpilot-k8s-read"
    invocation = _run(
        client,
        arn,
        {"readSet": ["karpenter"], "credential": ["k8s-aws-v1.xxxx"], "maxPartBytes": ["100"], "apiEndpoint": ["https://x"]},
    )
    out = invocation["StandardOutputContent"]
    from re import compile as rc

    assert rc(r"^--- cloudpilot part 1/\d+ ---$", 8).search(out)
    parts = rc(r"^--- cloudpilot part \d+/\d+ ---$", 8).split(out)[1:]
    payload = json.loads("".join(p.strip("\n") for p in parts))
    assert payload["read_set"] == "karpenter" and payload["status"] == "ok"
    claim = payload["nodeclaims"]["items"][0]
    assert claim["metadata"]["labels"] == {"karpenter.sh/nodepool": "default"}  # compacted: "other" is dropped
    assert "token" not in out and "k8s-aws-v1" not in out


def test_ssm_unserved_read_set_fails_loudly_and_unknown_node_is_refused(seeded) -> None:
    client, _, _ = seeded
    invocation = _run(client, "cloudpilot-k8s-read", {"readSet": ["ops"]})
    assert invocation["Status"] == "Failed" and invocation["ResponseCode"] == 2
    refused = _json_call(
        client, "AmazonSSM.SendCommand", {"InstanceIds": ["i-00000000000000000"], "DocumentName": "AWS-RunShellScript"}
    )
    assert refused.status_code == 400 and "InvalidInstanceId" in refused.text


def test_presigned_get_caller_identity_validates_the_token_account(seeded) -> None:
    client, _, account = seeded
    key = sts.access_key_for_account(account)
    response = client.get(
        "/",
        params={
            "Action": "GetCallerIdentity",
            "Version": "2011-06-15",
            "X-Amz-Credential": f"{key}/20260210/us-east-1/sts/aws4_request",
        },
    )
    assert response.status_code == 200 and f"<Account>{account}</Account>" in response.text


def test_get_root_still_lists_s3_buckets(seeded) -> None:
    client, _, _ = seeded
    assert "ListAllMyBucketsResult" in client.get("/", headers=_auth("000000000000")).text


def test_the_service_is_inert_without_a_bundle() -> None:
    k8s_bundle.configure(None)
    client = TestClient(create_app(load_settings({})))
    assert client.get("/clusters").status_code == 200
    refused = _json_call(client, "AmazonSSM.SendCommand", {"InstanceIds": [INSTANCE_IDS[0]], "DocumentName": "AWS-RunShellScript"})
    assert refused.status_code == 400


# ── FEAT-006: the managed node runs the configured document's own program ────────────────────────────────────────

_PROGRAM_DOCUMENT = """mainSteps:
  - action: aws:runShellScript
    inputs:
      runCommand:
        - |
          CLOUDPILOT_READ_SET='{{ readSet }}'
          python3 - "$WORK_DIR" "$CLOUDPILOT_READ_SET" <<'CLOUDPILOT_PROGRAM'
          import json, os, sys, urllib.request
          work, read_set = sys.argv[1], sys.argv[2]
          credential = open(os.path.join(work, "credential"), encoding="utf-8").read().strip()
          request = urllib.request.Request(os.environ["CLOUDPILOT_API_ENDPOINT"] + "/apis/karpenter.sh/v1/nodepools")
          request.add_header("Authorization", "Bearer " + credential)
          items = json.loads(urllib.request.urlopen(request).read())["items"]
          print("--- cloudpilot part 1/1 ---")
          print(json.dumps({"read_set": read_set, "status": "ok", "count": len(items)}))
          CLOUDPILOT_PROGRAM
"""


def test_ssm_node_runs_the_configured_program_through_the_relay(seeded, tmp_path: Path) -> None:
    from aws_sim import ssm_node

    client, _, _ = seeded
    document = tmp_path / "cloudpilot-k8s-read.yaml"
    document.write_text(_PROGRAM_DOCUMENT, encoding="utf-8")
    ssm_node.configure(str(document))
    try:
        for read_set in ("ops", "nodes", "metrics", "consolidation"):
            invocation = _run(client, "cloudpilot-k8s-read", {"readSet": [read_set], "credential": ["k8s-aws-v1.xxxx"]})
            assert invocation["Status"] == "Success", invocation["StandardErrorContent"]
            payload = json.loads(invocation["StandardOutputContent"].split("---\n", 1)[1])
            # The relay replaced the caller's token: the fake apiserver only answers its own static token.
            assert payload == {"read_set": read_set, "status": "ok", "count": len(PATHS["/apis/karpenter.sh/v1/nodepools"]["items"])}
        program = ssm_node.extract_program(_PROGRAM_DOCUMENT)
        assert program is not None and ssm_node.is_document_program(_PROGRAM_DOCUMENT.replace("{{ readSet }}", "ops"))
        assert not ssm_node.is_document_program(_PROGRAM_DOCUMENT.replace("len(items)", "0"))
    finally:
        ssm_node.configure("")


def test_seeded_cluster_lists_its_own_node_group_with_the_captured_ami_type(seeded) -> None:
    client, cluster, account = seeded
    headers = _auth(account)
    listed = client.get(f"/clusters/{cluster.resource_name}/node-groups", headers=headers)
    assert listed.status_code == 200 and listed.json()["nodegroups"] == ["ng-main"]  # the managed pool of the bundle
    described = client.get(f"/clusters/{cluster.resource_name}/node-groups/ng-main", headers=headers).json()["nodegroup"]
    assert described["nodegroupName"] == "ng-main" and described["amiType"] == k8s_bundle.SEEDED_NODEGROUP_AMI_TYPE
