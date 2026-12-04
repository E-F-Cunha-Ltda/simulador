"""Allocation, Chargeback, Rightsizing and Governance tabs: the product's engines over the snapshots its OWN daily
sync persisted (``synced`` fixture: 7 consecutive days per cloud, tasks/k8s_finops_sync._sync_cluster)."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any

import pytest

from . import _expected
from .conftest import CLOUDS, SYNC_DAYS, Contract, Synced
from .test_overview import product_day_total

DAY = date.fromisoformat(_expected.AS_OF_DAY)
NATIVE_OK = ("aws", "azure")
REQUIRED = ("environment", "team", "product")


def _day_rows(synced: Synced, cloud: str) -> list[Any]:
    if cloud in synced.errors:
        pytest.fail(f"{cloud} sync failed: {synced.errors[cloud]}")
    return [s for s in synced.snapshots[cloud] if s.date == DAY]


def expected_labels(contract: Contract, cloud: str, namespace: str) -> dict[str, str]:
    """The labels the sync persists for a namespace row, by the product's rules applied to the estate.

    1. ``_enrich_cost_data_labels`` asks ``get_resource_labels(ns, workload)``, which reads a Deployment, a
       StatefulSet or a DaemonSet NAMED like the row's workload. The workload is ``<kind>/<owner>`` on EKS (never a
       workload name: always misses) and the first pod's owner name on AKS/GKE (a ReplicaSet name misses; a
       StatefulSet/DaemonSet owner hits). FINDING A13: Deployment labels never reach a snapshot.
    2. ``_enrich_cost_data_governance`` fills the missing required keys with ``classify_governance_labels``.
    """
    from app.services.k8s_finops.governance_labels import classify_governance_labels

    owner = _expected.namespaces(cloud)[namespace].first_pod_owner
    real: dict[str, str] = {}
    if cloud != "aws" and owner and owner[0] in ("StatefulSet", "DaemonSet"):
        real = _expected.workload_labels(cloud).get((namespace, owner[1]), {})
    derived = classify_governance_labels(contract.seed.clusters[cloud], namespace)
    return {**{k: v for k, v in derived.items() if k in REQUIRED and v}, **real}


@pytest.mark.parametrize("cloud", NATIVE_OK)
def test_sync_persists_seven_consecutive_metrics_days(synced: Synced, cloud: str) -> None:
    assert cloud not in synced.errors, synced.errors
    days = {s.date.isoformat() for s in synced.snapshots[cloud]}
    assert days == set(SYNC_DAYS)
    assert {s.collection_method for s in synced.snapshots[cloud]} == {"k8s_metrics_api"}


def test_gke_sync_is_blocked_by_the_bigquery_emulator(synced: Synced) -> None:
    """Simulator limit (2026-12-04, pending a decision): the BigQuery emulator HML runs (bqemulator, DuckDB) does
    not bind ``FROM t, UNNEST(labels) AS labels WHERE labels.key ...`` (alias equal to the column), the query the
    GKE cost allocation page itself publishes and providers/gcp.py sends. The GKE sync raises and persists no row."""
    assert "Ambiguous reference" in synced.errors.get("gcp", ""), synced.errors


@pytest.mark.parametrize("cloud", NATIVE_OK)
def test_allocation_by_namespace_workload_and_labels(contract: Contract, synced: Synced, cloud: str) -> None:
    from app.services.k8s_finops.allocation import AllocationEngine

    rows = _day_rows(synced, cloud)
    usage = _expected.namespaces(cloud)
    total = product_day_total(contract, cloud)
    engine = AllocationEngine()
    assert abs(sum(r.total_cost_usd for r in rows) - total) <= Decimal("0.0001") * len(rows)
    for model in ("request", "actual_usage"):
        groups = contract.run_plain(engine.allocate(rows, "namespace", model=model))
        assert {g.dimension_value for g in groups} == set(usage), model
        assert sum(g.percentage for g in groups) == Decimal("100")
    # The request model prices the rows by their cpu_cost + memory_cost (allocation.py ``_compute_request_group``).
    request = contract.run_plain(engine.allocate(rows, "namespace", model="request"))
    assert abs(sum(g.total_cost for g in request) - sum(r.cpu_cost_usd + r.memory_cost_usd for r in rows)) <= Decimal("0.001")
    if cloud == "aws":
        # FINDING A13: aws.py ``_build_cluster_cost_rows`` sets cpu_cost = cost x cpu_pct and memory_cost = cost x
        # mem_pct (shares of the CLUSTER), so cpu + memory of a row is not its total: the request model and the
        # chargeback by request report a fraction of the EKS cost (azure/gcp split the row 0.6/0.4).
        assert sum(r.cpu_cost_usd + r.memory_cost_usd for r in rows) < sum(r.total_cost_usd for r in rows) / 2
    workloads = {g.dimension_value for g in contract.run_plain(engine.allocate(rows, "workload", model="request"))}
    assert workloads == {_expected.workload_name(cloud, u.first_pod_owner) for u in usage.values()}
    for row in rows:
        labels = row.labels_json or {}
        assert {k: labels.get(k) for k in REQUIRED if k in labels} == {
            k: v for k, v in expected_labels(contract, cloud, row.namespace).items() if k in REQUIRED
        }, row.namespace


@pytest.mark.parametrize("cloud", NATIVE_OK)
def test_chargeback_models_and_department(contract: Contract, synced: Synced, cloud: str) -> None:
    from app.services.k8s_finops.chargeback import ChargebackEngine

    rows = _day_rows(synced, cloud)
    engine = ChargebackEngine()
    totals = {}
    for model in ("actual_usage", "request", "showback"):
        groups = contract.run_plain(engine.compute(model, rows, "team"))
        assert groups, model
        totals[model] = sum(g.total_cost for g in groups)
    assert abs(totals["request"] - sum(r.cpu_cost_usd + r.memory_cost_usd for r in rows)) <= Decimal("0.001")
    teams = {g.group_name for g in contract.run_plain(engine.compute("request", rows, "team"))}
    assert teams == {expected_labels(contract, cloud, r.namespace).get("team", "unassigned") for r in rows}
    departments = {g.group_name for g in contract.run_plain(engine.compute("request", rows, "department"))}
    expected_departments = {
        expected_labels(contract, cloud, r.namespace).get("department", "unassigned") for r in rows
    }
    # FINDING A13: ``department`` is not among the autotag keys (governance_labels.REQUIRED_LABEL_KEYS), and the
    # real labels that carry it never reach the EKS rows (rule 1 above).
    assert departments == expected_departments


@pytest.mark.parametrize("cloud", NATIVE_OK)
def test_rightsizing_from_seven_days_of_telemetry(contract: Contract, synced: Synced, cloud: str) -> None:
    from app.services.k8s_finops.rightsizing_telemetry import recommendations_from_telemetry

    _day_rows(synced, cloud)

    async def go(db: Any) -> Any:
        return await recommendations_from_telemetry(
            db=db, workspace_id=contract.seed.workspace_id, cluster_id=contract.seed.clusters[cloud],
            start_date=date.fromisoformat(SYNC_DAYS[0]), end_date=DAY,
        )

    recs = contract.run(go)
    usage = _expected.namespaces(cloud)
    assert recs, "no recommendation from 7 measured days"
    from app.services.k8s_finops.addons.nodes.inventory import parse_cpu_millicores

    ready = [r for r in recs if r.recommendation_status == "ready"]
    assert ready, [r.recommendation_status for r in recs]
    for rec in recs:
        assert rec.namespace in usage
        assert parse_cpu_millicores(rec.current_requests["cpu"]) == usage[rec.namespace].cpu_m
    assert all(r.observation_period_days == len(SYNC_DAYS) for r in ready)


def test_governance_compliance_and_tagging(contract: Contract, synced: Synced) -> None:
    from app.services.k8s_finops.service import K8sFinOpsService

    async def go(db: Any) -> tuple[Any, Any]:
        service = K8sFinOpsService(db=db, workspace_id=contract.seed.workspace_id)
        (compliance, _), (tagging, _) = await service.get_compliance(), await service.get_tagging_compliance()
        return compliance, tagging

    compliance, tagging = contract.run(go)
    expected_missing = {
        (contract.seed.clusters[c], ns)
        for c in NATIVE_OK if c not in synced.errors
        for ns in _expected.namespaces(c)
        if not all(expected_labels(contract, c, ns).get(k) for k in REQUIRED)
    }
    assert compliance.status == "evaluated", compliance
    assert compliance.compliant_count + compliance.non_compliant_count + compliance.pending_count + compliance.excluded_count == compliance.total_resources_evaluated
    assert {(v.cluster_id, v.namespace) for v in compliance.violations} == expected_missing
    assert tagging.required_tags and set(tagging.required_tags) >= set(REQUIRED)
    assert {(u.cluster_id, u.namespace) for u in tagging.untagged_resources} == expected_missing
