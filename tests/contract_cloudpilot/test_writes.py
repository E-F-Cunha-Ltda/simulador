"""Governed writes (EKS only, as the product): management/executor.py + patches.py through the product's WRITE
client (write role assumed with STS, EKS token minted from it), server-side apply with field manager ``cloudpilot``,
``dryRun=All`` first, then the apply, the pods following through the kube-controller-manager and KWOK, and the
rollback. AKS and GKE writes are refused with ``unsupported_provider`` (cluster_api.py ``_resolve_write_connection``).

The test arranges and cleans up with the harness identity (``deploy/k8s-kwok/.state/eks/kubeconfig``): it adds the
power-schedule opt-in label the product requires and removes the ReplicaSets the rollouts leave behind.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Callable
from typing import Any

import pytest

from . import _stack
from .conftest import Contract

NODEPOOL = {"api_version": "v1", "group": "karpenter.sh", "plural": "nodepools"}
#: (action, kind, name) refused by the product with ``field_owned_by_other_manager`` before the arrangement.
CONFLICTS: list[tuple[str, str, str]] = []
#: (action, kind, name, drafts needed) of every governed write.
DRAFTS: list[tuple[str, str, str, int]] = []


def _current_changes(action: str, obj: dict[str, Any]) -> dict[str, Any] | None:
    """The CURRENT values of the fields an action touches, in the action's own change shape."""
    spec = obj.get("spec") or {}
    if action == "nodepool.set_limits":
        return dict(spec.get("limits") or {}) or None
    if action == "nodepool.set_consolidation":
        d = spec.get("disruption") or {}
        return {"consolidation_policy": d["consolidationPolicy"], "consolidate_after": d["consolidateAfter"]}
    if action == "nodepool.set_disruption_budgets":
        budgets = (spec.get("disruption") or {}).get("budgets") or []
        return {"budgets": [{k: v for k, v in b.items() if k in ("nodes", "reasons", "schedule", "duration")} for b in budgets]} or None
    if action == "workload.apply_requests":
        containers = spec["template"]["spec"]["containers"]
        return {"containers": [{"name": c["name"], "requests": dict((c.get("resources") or {}).get("requests") or {})} for c in containers]}
    return None


async def _take_ownership(target: Any, action: str, patches: Any) -> None:
    """Arrangement: make ``cloudpilot`` the owner of the action's fields at their CURRENT values (a forced apply
    with the product's own body builder), as after an earlier governed change. Nothing changes value."""
    current = await target.read()
    changes = _current_changes(action, current)
    if not changes:
        return
    # A forced apply of the SAME value only shares the field (sim-seed stays a co-owner, and the product's
    # pre-check still refuses); a forced apply of a different value moves the ownership, then the current value
    # is applied back by the new sole owner.
    for values in (_perturbed(action, changes), changes):
        await target.patch(patches.build_patch(action, target.patch_target, values), dry_run=False, field_manager="cloudpilot", force=True)


def _perturbed(action: str, changes: dict[str, Any]) -> dict[str, Any]:
    if action == "nodepool.set_limits":
        return {k: ("1" if k == "cpu" else "1Gi") for k in changes}
    if action == "nodepool.set_consolidation":
        flipped = "WhenEmpty" if changes["consolidation_policy"] != "WhenEmpty" else "WhenEmptyOrUnderutilized"
        return {"consolidation_policy": flipped, "consolidate_after": "1s"}
    if action == "nodepool.set_disruption_budgets":
        return {"budgets": [{**b, "nodes": "1"} for b in changes["budgets"]]}
    return {"containers": [{"name": c["name"], "requests": {**c["requests"], "cpu": "1m"}} for c in changes["containers"]]}


@pytest.fixture(scope="module", autouse=True)
def back_to_the_seed() -> Any:
    """The governed writes leave rollout pods and moved field ownership: the cluster goes back to the seed after."""
    from . import _expected

    yield
    _stack.reseed("eks", {(p["namespace"], p["name"]) for p in _expected.live("aws")["pods"]})


@pytest.fixture(scope="module")
def admin() -> Any:
    from kubernetes import client, config

    return client.ApiClient(config.new_client_from_config(str(_stack.STATE / "eks" / "kubeconfig")).configuration)


def _wait(check: Callable[[], bool], what: str, timeout: float = 120) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if check():
            return
        time.sleep(1)
    pytest.fail(f"timed out waiting for {what}")


def _governed(contract: Contract, kind: str, name: str, namespace: str | None, action: str, changes: dict[str, Any] | None,
              extra: dict[str, str] | None = None) -> tuple[Any, Any, Any]:
    """dry-run -> execute -> (returns outcome, result, rollback patch) through the product's WRITE client."""
    from app.services.k8s_finops.management import executor, patches

    async def go(db: Any) -> tuple[Any, Any, Any]:
        async with contract.api_client(db, "aws", write=True) as api:
            target = executor.KubernetesTarget(api_client=api, kind=kind, name=name, namespace=namespace, **(extra or {}))
            patch = changes if action == patches.POWER_ACTION_TYPE else patches.build_patch(action, target.patch_target, changes)
            outcome = await executor.dry_run(target, action_type=action, patch=patch)
            if not outcome.ok and outcome.result.get("code") == "conflict":
                # The seeded field belongs to the seeder's apply (manager ``sim-seed``): the product refuses with the
                # owner named (F4-FIX-3), as it would for a Helm/kubectl-owned field in a real cluster.
                assert {d.get("manager") for d in outcome.result.get("details") or []} == {"sim-seed"}, outcome.result
                CONFLICTS.append((action, kind, name))
                await _take_ownership(target, action, patches)
            # The product revalidates the resourceVersion between the dry-run and the apply (executor.execute), and
            # a controller writing the status in between (Karpenter on a NodePool, the deployment controller during a
            # rollout) moves it: the caller drafts again. Up to 3 drafts; the count is recorded (finding).
            for attempt in range(1, 4):
                outcome = await executor.dry_run(target, action_type=action, patch=patch)
                assert outcome.ok, outcome.result
                try:
                    result = await executor.execute(target, action_type=action, patch=patch, base_resource_version=outcome.base_resource_version)
                except executor.ResourceVersionConflictError:
                    await asyncio.sleep(2)
                    continue
                DRAFTS.append((action, kind, name, attempt))
                return outcome, result, patch
            pytest.fail(f"{action} on {kind}/{name}: resourceVersion moved on every draft")

    return contract.run(go)


def _rollback(contract: Contract, kind: str, name: str, namespace: str | None, rollback_patch: Any, action_patch: Any,
              extra: dict[str, str] | None = None) -> Any:
    from app.services.k8s_finops.management import executor

    async def go(db: Any) -> Any:
        async with contract.api_client(db, "aws", write=True) as api:
            target = executor.KubernetesTarget(api_client=api, kind=kind, name=name, namespace=namespace, **(extra or {}))
            return await executor.rollback(target, rollback_patch=rollback_patch, action_patch=action_patch)

    return contract.run(go)


def _managers(obj: dict[str, Any]) -> set[str]:
    return {m.get("manager") for m in (obj.get("metadata") or {}).get("managedFields") or []}


@pytest.mark.parametrize("pool", ["default", "kwok-lab"])
def test_nodepool_actions_apply_and_roll_back(contract: Contract, admin: Any, pool: str) -> None:
    """The four NodePool actions on the fidelity pool and on the KWOK lab pool."""
    from kubernetes import client

    custom = client.CustomObjectsApi(admin)

    def read() -> dict[str, Any]:
        return custom.get_cluster_custom_object("karpenter.sh", "v1", "nodepools", pool)

    before = read()
    cases = [
        ("nodepool.set_limits", {"cpu": "12", "memory": "48Gi"}, lambda o: o["spec"]["limits"] == {"cpu": "12", "memory": "48Gi"}),
        ("nodepool.set_weight", {"weight": 7}, lambda o: o["spec"].get("weight") == 7),
        ("nodepool.set_consolidation", {"consolidation_policy": "WhenEmpty", "consolidate_after": "45s"},
         lambda o: (o["spec"]["disruption"]["consolidationPolicy"], o["spec"]["disruption"]["consolidateAfter"]) == ("WhenEmpty", "45s")),
        ("nodepool.set_disruption_budgets", {"budgets": [{"nodes": "20%"}]},
         lambda o: [b.get("nodes") for b in o["spec"]["disruption"].get("budgets") or []] == ["20%"]),
    ]
    fields = {
        "nodepool.set_limits": lambda o: o["spec"].get("limits"),
        "nodepool.set_weight": lambda o: o["spec"].get("weight"),
        "nodepool.set_consolidation": lambda o: (o["spec"]["disruption"].get("consolidationPolicy"), o["spec"]["disruption"].get("consolidateAfter")),
        "nodepool.set_disruption_budgets": lambda o: o["spec"]["disruption"].get("budgets"),
    }
    for action, changes, applied in cases:
        value_before = fields[action](read())
        outcome, _result, patch = _governed(contract, "NodePool", pool, None, action, changes, NODEPOOL)
        after = read()
        assert applied(after), (action, after["spec"])
        assert "cloudpilot" in _managers(after)
        _rollback(contract, "NodePool", pool, None, outcome.rollback_patch, patch, NODEPOOL)
        assert fields[action](read()) == value_before, (action, "not restored by the rollback")
    assert before["spec"]["template"] == read()["spec"]["template"]


def test_goldilocks_namespace_label(contract: Contract, admin: Any) -> None:
    from kubernetes import client

    from app.services.k8s_finops.management.patches import GOLDILOCKS_LABEL

    core = client.CoreV1Api(admin)
    system = {n["name"] for n in contract.bundles["aws"]["content"]["namespaces"] if n["system"]}
    namespace = next(n.metadata.name for n in core.list_namespace().items
                     if n.metadata.name not in system and GOLDILOCKS_LABEL not in (n.metadata.labels or {}))
    outcome, _r, patch = _governed(contract, "Namespace", namespace, None, "goldilocks.enable_namespace", {})
    assert (core.read_namespace(namespace).metadata.labels or {}).get(GOLDILOCKS_LABEL) == "true"
    _rollback(contract, "Namespace", namespace, None, outcome.rollback_patch, patch)
    assert GOLDILOCKS_LABEL not in (core.read_namespace(namespace).metadata.labels or {})


def _free_deployment(contract: Contract) -> dict[str, Any]:
    """A seeded Deployment with no HPA and no PDB over it (the power protections would refuse those)."""
    content = contract.bundles["aws"]["content"]
    guarded = {h["target_uid"] for h in content["hpas"]} | {p["target_uid"] for p in content["pdbs"]}
    return next(w for w in content["workloads"]
                if w["kind"] == "Deployment" and not w["system"] and w["uid"] not in guarded and w["replicas"] == 1)


def test_apply_requests_rolls_the_deployment_and_the_statefulset(contract: Contract, admin: Any) -> None:
    from kubernetes import client

    apps, core = client.AppsV1Api(admin), client.CoreV1Api(admin)
    content = contract.bundles["aws"]["content"]
    for workload in (_free_deployment(contract), next(w for w in content["workloads"] if w["kind"] == "StatefulSet")):
        kind, name, ns = workload["kind"], workload["name"], workload["namespace"]
        container = workload["containers"][0]
        cpu = f"{container['cpu_request_m'] + 10}m"
        selector = ",".join(f"{k}={v}" for k, v in workload["pod_labels"] if k == "app.kubernetes.io/name")
        rs_before = {r.metadata.name for r in apps.list_namespaced_replica_set(ns).items}
        changes = {"containers": [{"name": container["name"], "requests": {"cpu": cpu, "memory": f"{container['mem_request_mi']}Mi"}}]}
        outcome, _r, patch = _governed(contract, kind, name, ns, "workload.apply_requests", changes)

        def pods_follow(value: str) -> Callable[[], bool]:
            def check() -> bool:
                pods = [p for p in core.list_namespaced_pod(ns, label_selector=selector).items if p.status.phase == "Running"]
                return bool(pods) and all(p.spec.containers[0].resources.requests["cpu"] == value for p in pods)
            return check

        _wait(pods_follow(cpu), f"{kind} {name} pods with cpu {cpu}")
        _rollback(contract, kind, name, ns, outcome.rollback_patch, patch)
        _wait(pods_follow(f"{container['cpu_request_m']}m"), f"{kind} {name} pods restored")
        for rs in apps.list_namespaced_replica_set(ns).items:  # rollout leftovers (garbage collector is off, D3)
            if rs.metadata.name not in rs_before and not rs.spec.replicas:
                apps.delete_namespaced_replica_set(rs.metadata.name, ns)


def test_power_schedule_scale_to_zero_and_restore_with_protections(contract: Contract, admin: Any) -> None:
    from kubernetes import client

    from app.services.k8s_finops.management.patches import POWER_ACTION_TYPE
    from app.services.k8s_finops.power_schedules import protections

    apps, batch = client.AppsV1Api(admin), client.BatchV1Api(admin)
    content = contract.bundles["aws"]["content"]
    workload = _free_deployment(contract)
    name, ns = workload["name"], workload["namespace"]
    cron = next(w for w in content["workloads"] if w["kind"] == "CronJob")
    cron_ref = (cron["name"], cron["namespace"])
    # Protections, as the product evaluates them, over the seeded objects (read from the cluster).
    current = _raw(apps.read_namespaced_deployment, name, ns)
    assert protections.evaluate_target(kind="Deployment", name=name, namespace=ns, desired="off", workload=current) is not None  # no opt-in
    hpa = next(h for h in content["hpas"])
    hpa_target = next(w for w in content["workloads"] if w["uid"] == hpa["target_uid"])
    hpa_items = _raw(client.AutoscalingV2Api(admin).list_namespaced_horizontal_pod_autoscaler, hpa_target["namespace"])["items"]
    refused = protections.evaluate_target(
        kind=hpa_target["kind"], name=hpa_target["name"], namespace=hpa_target["namespace"], desired="off",
        workload={"metadata": {"labels": {protections.POWER_SCHEDULE_LABEL: "true"}}, "spec": {"replicas": 1}},
        hpa_items=hpa_items,
    )
    assert refused is not None
    # Opt-in (arrangement), then the governed scale to zero through the scale subresource, and the restore.
    apps.patch_namespaced_deployment(name, ns, {"metadata": {"labels": {protections.POWER_SCHEDULE_LABEL: "true"}}})
    try:
        outcome, _r, patch = _governed(contract, "Deployment", name, ns, POWER_ACTION_TYPE, {"spec": {"replicas": 0}})
        _wait(lambda: not apps.read_namespaced_deployment(name, ns).status.replicas, f"{name} scaled to zero")
        _rollback(contract, "Deployment", name, ns, outcome.rollback_patch, patch)
        _wait(lambda: (apps.read_namespaced_deployment(name, ns).status.ready_replicas or 0) == workload["replicas"], f"{name} restored")
        batch.patch_namespaced_cron_job(*cron_ref, {"metadata": {"labels": {protections.POWER_SCHEDULE_LABEL: "true"}}})
        outcome, _r, patch = _governed(contract, "CronJob", *cron_ref, POWER_ACTION_TYPE, {"spec": {"suspend": True}})
        assert batch.read_namespaced_cron_job(*cron_ref).spec.suspend is True
        _rollback(contract, "CronJob", *cron_ref, outcome.rollback_patch, patch)
        assert not batch.read_namespaced_cron_job(*cron_ref).spec.suspend
    finally:
        apps.patch_namespaced_deployment(name, ns, {"metadata": {"labels": {protections.POWER_SCHEDULE_LABEL: None}}})
        batch.patch_namespaced_cron_job(*cron_ref, {"metadata": {"labels": {protections.POWER_SCHEDULE_LABEL: None}}})


def _raw(fn: Callable[..., Any], *args: Any) -> Any:
    """The API JSON (camelCase) of a read, the shape the product's protections read."""
    import json

    return json.loads(fn(*args, _preload_content=False).data)


def test_the_seeded_fields_were_refused_as_owned_by_another_manager() -> None:
    """The managedFields conflict is part of the contract: every NodePool/workload action met it first."""
    assert {a for a, _k, _n in CONFLICTS} >= {"nodepool.set_limits", "workload.apply_requests"}, CONFLICTS


@pytest.mark.parametrize("cloud", ["azure", "gcp"])
def test_aks_and_gke_writes_are_refused(contract: Contract, cloud: str) -> None:
    from app.services.k8s_finops.cluster_api import ManagementCredentialMissingError

    async def go(db: Any) -> None:
        async with contract.api_client(db, cloud, write=True):
            pass

    with pytest.raises(ManagementCredentialMissingError, match="unsupported_provider"):
        contract.run(go)


def test_pod_logs_and_exec_are_never_called() -> None:
    """Measured in this session over D:\\Projetos\\cloudpilot-deploy\\backend\\app (read-only grep)."""
    from . import _product

    needles = ("read_namespaced_pod_log", "connect_get_namespaced_pod_exec", "pods/log", "pods/exec")
    hits = [
        (str(p), n) for p in (_product.CLOUDPILOT_BACKEND / "app").rglob("*.py")
        if "tests" not in p.parts for n in needles if n in p.read_text(encoding="utf-8", errors="ignore")
    ]
    assert hits == [], hits
