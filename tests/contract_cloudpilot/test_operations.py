"""Operations tab (``?tab=operations``): nodes, pods, workloads (Deployments only) and events of the cluster, plus
the EKS private path (the SSM collector through aws-sim)."""

from __future__ import annotations

import json
from collections import Counter
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from . import _expected, _stack
from .conftest import CLOUDS, Contract


@pytest.mark.parametrize("cloud", CLOUDS)
def test_nodes_pods_and_deployments(contract: Contract, cloud: str) -> None:
    from app.services.k8s_finops.cluster_api import read_cluster_nodes, read_cluster_pods, read_cluster_workloads

    async def read(api: Any) -> tuple[Any, Any, Any]:
        return await read_cluster_nodes(api), await read_cluster_pods(api), await read_cluster_workloads(api)

    nodes, pods, deployments = contract.read(cloud, read)
    live = _expected.live(cloud)
    node_names = {n["metadata"]["name"] for n in nodes}
    seeded_nodes = {n["name"] for n in contract.bundles[cloud]["content"]["nodes"]}
    assert seeded_nodes <= node_names
    # Only the KWOK lab pool may add nodes (D2), never another pool.
    extra = [n for n in nodes if n["metadata"]["name"] not in seeded_nodes]
    assert all((n["metadata"].get("labels") or {}).get("karpenter.sh/nodepool") == "kwok-lab" for n in extra)
    seeded = {(p["namespace"], p["name"]) for p in live["pods"]}
    got = {(p["metadata"]["namespace"], p["metadata"]["name"]) for p in pods}
    assert seeded <= got
    # Pods not in the seed: the cronjob controller's nightly runs (FEAT-002 finding d) and the KWOK lab only.
    cron = next(w for w in live["workloads"] if w["kind"] == "CronJob")
    for ns, name in got - seeded:
        assert (ns == cron["namespace"] and name.startswith(cron["name"] + "-")) or ns == "default", (ns, name)
    expected_deployments = {(w["namespace"], w["name"]) for w in live["workloads"] if w["kind"] == "Deployment"}
    assert {(d["metadata"]["namespace"], d["metadata"]["name"]) for d in deployments} == expected_deployments


def _tick(cloud: str, at: str) -> None:
    import subprocess

    script = _stack.REPO / "deploy" / "k8s-kwok" / "cluster.ps1"
    subprocess.run(  # noqa: S603, S607
        ["pwsh", "-NoProfile", "-File", str(script), "-Action", "tick", "-Cloud", _stack.CLUSTER_DIR[cloud], "-At", at],
        check=True, capture_output=True,
    )


@pytest.mark.parametrize("cloud", CLOUDS)
def test_events_on_the_tick_clock_dedupe_and_window(contract: Contract, cloud: str) -> None:
    """User decision B (2026-12-04): the tick moves the seeded events to its own clock keeping every age
    (k8s_seed.seed.event_stamp). The product's window (the last hour of the wall clock, dedupe by reason + object)
    then shows exactly the events the estate recorded in the hour before as_of, with the bundle's counts. The tick
    goes back to as_of afterwards (the usage expectations of the other tests are computed at that instant)."""
    from app.services.k8s_finops.cluster_api import read_cluster_events

    events = contract.bundles[cloud]["content"]["events"]
    as_of = datetime.fromisoformat(_stack.AS_OF.replace("Z", "+00:00"))
    now = datetime.now(UTC).replace(microsecond=0)
    _tick(cloud, now.strftime("%Y-%m-%dT%H:%M:%SZ"))
    try:
        windowed = contract.read(cloud, read_cluster_events)
    finally:
        _tick(cloud, _stack.AS_OF)
    recent = Counter(
        (e["reason"], e["involved_kind"], e["namespace"] or "", e["involved_name"])
        for e in events
        if (as_of - datetime.fromisoformat(e["created_at"].replace("Z", "+00:00"))).total_seconds() < 3600 - 120
    )
    old = {(e["reason"], e["involved_kind"], e["namespace"] or "", e["involved_name"]) for e in events} - set(recent)
    got = {(e.reason, e.kind, e.namespace, e.name): e for e in windowed}
    assert recent, "the bundle has no event in the hour before as_of"
    for key, count in recent.items():
        assert key in got and got[key].count >= count, key  # a controller may add an event of the same key
    for key in old:
        # An event older than the window stays out unless a controller recorded the same key just now.
        assert key not in got or datetime.fromisoformat(got[key].last_seen) > now - timedelta(minutes=70), key

def test_eks_private_path_ssm_returns_the_same_karpenter_objects(contract: Contract) -> None:
    """``ssm_collector.collect_karpenter_crds``: SendCommand of the CloudPilot script to a node of the cluster
    (aws-sim, which answers it against the live apiserver). The payload equals the direct read."""
    from sqlalchemy import select

    from app.models.cloud_account import CloudAccount
    from app.services.k8s_finops.addons.karpenter.ssm_collector import collect_karpenter_crds
    from app.services.providers.aws.credential_bridge import get_aws_client_for_account

    token = (_stack.STATE / "eks" / "token").read_text(encoding="utf-8").strip()
    ca = (_stack.STATE / "eks" / "ca.crt").read_text(encoding="utf-8")
    hosts = json.loads((_stack.STATE / "front" / "hosts.json").read_text(encoding="utf-8"))

    async def go(db: Any) -> Any:
        account = (await db.execute(select(CloudAccount).where(CloudAccount.id == contract.seed.accounts["aws"]))).scalar_one()
        aws_client = await get_aws_client_for_account(account, db)
        return await collect_karpenter_crds(
            aws_client=aws_client, cluster_name=contract.seed.names["aws"], endpoint=f"https://{hosts['aws']}",
            ca_pem=ca, token=token, region="us-east-1", timeout_seconds=60, poll_interval_seconds=0.2,
        )

    collection = contract.run(go)
    assert collection.ok, collection.reason
    payload = collection.payload or {}
    names = {item["metadata"]["name"] for item in (payload.get("nodepools") or {}).get("items", [])}
    assert names == {contract.bundles["aws"]["content"]["nodepools"][0]["name"], "kwok-lab"}
    claims = {item["metadata"]["name"] for item in (payload.get("nodeclaims") or {}).get("items", [])}
    assert contract.bundles["aws"]["content"]["nodeclaims"][0]["name"] in claims


def _ssm_collect(contract: Contract, collector_name: str, **extra: Any) -> Any:
    """One CloudPilot SSM collector of the private-cluster path (addons/ops), through aws-sim's managed node."""
    import importlib

    from sqlalchemy import select

    from app.models.cloud_account import CloudAccount
    from app.services.providers.aws.credential_bridge import get_aws_client_for_account

    module, function = collector_name.rsplit(".", 1)
    collect = getattr(importlib.import_module(f"app.services.k8s_finops.addons.ops.{module}"), function)
    hosts = json.loads((_stack.STATE / "front" / "hosts.json").read_text(encoding="utf-8"))

    async def go(db: Any) -> Any:
        account = (await db.execute(select(CloudAccount).where(CloudAccount.id == contract.seed.accounts["aws"]))).scalar_one()
        return await collect(
            aws_client=await get_aws_client_for_account(account, db), cluster_name=contract.seed.names["aws"],
            endpoint=f"https://{hosts['aws']}", ca_pem=(_stack.TLS / "ca.crt").read_text(encoding="utf-8"),
            credential="k8s-aws-v1.contract", region="us-east-1", timeout_seconds=90, poll_interval_seconds=0.2, **extra,
        )

    return contract.run(go)


def test_eks_private_path_ssm_ops_nodes_metrics_consolidation(contract: Contract) -> None:
    """Decision 6 (2026-12-04): the four other read sets of the CloudPilot document, answered by aws-sim's managed node
    running the document's OWN program (aws_sim.ssm_node), read back by CloudPilot's own collectors. Each payload is
    checked against the estate and against the product's direct read of the same apiserver."""
    from app.services.k8s_finops.addons.karpenter.reader import KarpenterReader
    from app.services.k8s_finops.addons.nodes.inventory import aggregate_pod_requests, normalize_node
    from app.services.k8s_finops.cluster_api import read_cluster_nodes, read_cluster_pods

    content = contract.bundles["aws"]["content"]
    live = _expected.live("aws")

    async def direct(api: Any) -> tuple[Any, Any, Any]:
        return await read_cluster_nodes(api), await read_cluster_pods(api), await KarpenterReader(api, namespace="kube-system").list_nodepools()

    nodes, pods, pools = contract.read("aws", direct)

    ops = _ssm_collect(contract, "ssm_ops_collector.collect_ops_snapshot")
    assert ops.status == "ok", ops.reason
    assert ops.payload["nodes"] == {"total": len(nodes), "ready": len(nodes), "not_ready": 0}
    assert ops.payload["pods"]["total"] == len(pods) and ops.payload["pods"]["running"] == sum(1 for p in live["pods"] if p["usage"] is not None)
    assert ops.payload["workloads"]["total"] == sum(1 for w in live["workloads"] if w["kind"] == "Deployment")

    inventory = _ssm_collect(contract, "ssm_nodes_collector.collect_nodes_snapshot")
    assert inventory.status == "ok", inventory.reason
    requests = aggregate_pod_requests(pods)
    expected_rows = {n["metadata"]["name"]: normalize_node(n, requested=requests.get(n["metadata"]["name"])) for n in nodes}
    for row in inventory.payload["nodes"]:
        want = expected_rows[row["name"]]
        assert (row["pool"], row["instance_type"], row["zone"], row["provider_id"]) == (want.node_pool, want.instance_type, want.zone, want.provider_id)
        assert (row["cpu_req"], row["mem_req"]) == (want.cpu_requested_millicores, want.memory_requested_bytes)
    assert {r["name"] for r in inventory.payload["nodes"]} == {n["name"] for n in content["nodes"]}

    metrics = _ssm_collect(contract, "ssm_metrics_collector.collect_metrics_snapshot", service_ref="kube-system/karpenter")
    assert metrics.status == "ok", metrics.reason
    pool = content["nodepools"][0]
    limit = {(s["labels"].get("nodepool"), s["labels"].get("resource_type")): s["value"] for s in metrics.payload["series"] if s["name"] == "karpenter_nodepools_limit"}
    assert limit[(pool["name"], "cpu")] == float(dict(pool["limits"])["cpu"])

    consolidation = _ssm_collect(contract, "ssm_consolidation_collector.collect_consolidation_snapshot")
    assert consolidation.status == "ok", consolidation.reason
    got = {p["name"]: p for p in consolidation.payload["node_pools"]}
    assert set(got) == {p.name for p in pools}
    for view in pools:
        assert got[view.name]["nodeclass_kind"] == view.node_class_kind
        assert got[view.name]["policy"] == view.disruption.consolidation_policy
    assert got[pool["name"]]["nodes_total"] == pool["nodes"]