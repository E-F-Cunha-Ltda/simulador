"""Operations tab (``?tab=operations``): nodes, pods, workloads (Deployments only) and events of the cluster, plus
the EKS private path (the SSM collector through aws-sim)."""

from __future__ import annotations

import json
from collections import Counter
from datetime import UTC, datetime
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


@pytest.mark.parametrize("cloud", CLOUDS)
def test_events_dedupe_and_window(contract: Contract, cloud: str) -> None:
    """The product dedupes by reason + object (cluster_api.dedupe_cluster_events) and keeps only the last hour of
    the WALL clock (EVENT_WINDOW_SECONDS = 3600). The seeded events carry the estate's clock (the bundle's
    ``created_at``), so through the product's own window they are not shown: asserted as a documented limit. The
    dedupe itself is proven over the same raw events with the window opened to the bundle's oldest event."""
    from kubernetes import client

    from app.services.k8s_finops.cluster_api import _raw_items, dedupe_cluster_events, read_cluster_events

    async def read(api: Any) -> tuple[Any, Any]:
        import asyncio

        raw = await asyncio.to_thread(client.CoreV1Api(api).list_event_for_all_namespaces, _preload_content=False)
        return await read_cluster_events(api), _raw_items(raw)

    windowed, raw = contract.read(cloud, read)
    events = contract.bundles[cloud]["content"]["events"]
    seeded_keys = Counter((e["reason"], e["involved_kind"], e["namespace"] or "", e["involved_name"]) for e in events)
    now = datetime.now(UTC)
    seeded_stamps = {datetime.fromisoformat(e["created_at"].replace("Z", "+00:00")) for e in events}
    newest_seeded = max(seeded_stamps)
    # Everything the product shows is from the last wall-clock hour (the controllers' own events); no seeded
    # event (estate clock, at most as_of) passes the window.
    assert all(datetime.fromisoformat(e.last_seen) > newest_seeded for e in windowed)
    assert all((now - datetime.fromisoformat(e.last_seen)).total_seconds() <= 3600 + 60 for e in windowed)
    oldest = min(seeded_stamps)
    opened = dedupe_cluster_events(raw, window_seconds=int((now - oldest).total_seconds()) + 60, limit=10_000, now=now)
    got = {(e.reason, e.kind, e.namespace, e.name): e.count for e in opened}
    for key, count in seeded_keys.items():
        assert got.get(key, 0) >= count, key  # controllers may add events of the same key after a write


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
