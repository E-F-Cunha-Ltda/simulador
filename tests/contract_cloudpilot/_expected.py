"""Expected values, computed from the ESTATE (the bundle and the seeder's own view of it), never from the output.

The per-cluster source is ``live-<cloud>.json``, which ``export_billing.py`` writes with the GENERATOR's code: the
bundle's pods plus the add-ons the seeder adds, the phase KWOK leaves each pod in, and the usage the seeder
annotated at the tick instant. Where the product applies a rule of its own (the split formula, the system
namespaces it skips, the name it gives a workload), the rule is the one READ in the CloudPilot code (file and line
cited), applied here to those inputs. A rule that differs per cloud is written per cloud, and the difference is a
finding (``docs/regression/k8s-cobertura-abas.md``).
"""

from __future__ import annotations

import json
from collections import defaultdict
from dataclasses import dataclass
from decimal import Decimal
from functools import cache
from typing import Any

from . import _stack

#: The day every assertion is made for: the bundle's ``as_of`` day (the last billed day).
AS_OF_DAY = "2026-02-10"

#: providers/<cloud>.py ``_SYSTEM_NAMESPACES`` (aws.py:58, azure.py:61, gcp.py:42): skipped by the native split.
SYSTEM_NAMESPACES = {
    "aws": {"kube-system", "kube-public", "kube-node-lease", "aws-node", "amazon-cloudwatch", "cert-manager",
            "ingress-nginx", "kubernetes-dashboard", "metrics-server"},
    "azure": {"kube-system", "kube-public", "kube-node-lease", "gatekeeper-system", "azure-policy", "kube-apiserver",
              "coredns"},
    "gcp": {"kube-system", "kube-public", "kube-node-lease", "gke-gmp-system"},
}


@cache
def live(cloud: str) -> dict[str, Any]:
    return json.loads((_stack.WORK / "billing" / f"live-{cloud}.json").read_text(encoding="utf-8"))  # type: ignore[no-any-return]


def system_namespaces(cloud: str) -> set[str]:
    """The list as read, checked against the product module so a product change fails here loudly."""
    from app.services.k8s_finops.providers import aws, azure, gcp

    current = {"aws": aws, "azure": azure, "gcp": gcp}[cloud]._SYSTEM_NAMESPACES
    assert set(current) >= SYSTEM_NAMESPACES[cloud], f"{cloud} system namespaces changed in the product"
    return set(current)


@dataclass(frozen=True)
class NamespaceExpectation:
    cpu_m: int
    mem_mi: int
    pods: int
    running_pods: int
    first_pod_owner: tuple[str, str] | None  # (kind, name) of the first pod by name with an owner


def namespaces(cloud: str, *, extra_job_pods: int = 0) -> dict[str, NamespaceExpectation]:
    """Requests per namespace, as the native providers add them: every pod of the namespace, ANY phase (no phase
    filter in aws.py ``_parse_pods_to_namespace_usage`` / azure.py:1035 / gcp.py:625).

    ``extra_job_pods`` adds the runs the cronjob controller created after the seed (FEAT-002 finding d), each with
    the CronJob template's requests, to the CronJob's namespace.
    """
    skip = system_namespaces(cloud)
    acc: dict[str, dict[str, Any]] = defaultdict(lambda: {"cpu": 0, "mem": 0, "pods": []})

    def add(slot: dict[str, Any], containers: list[dict[str, Any]]) -> None:
        slot["cpu"] += sum(c["cpu_request_m"] for c in containers)
        slot["mem"] += sum(c["mem_request_mi"] for c in containers)

    for pod in live(cloud)["pods"]:
        if pod["namespace"] in skip:
            continue
        add(acc[pod["namespace"]], pod["containers"])
        acc[pod["namespace"]]["pods"].append(pod)
    if extra_job_pods:
        cron = next(w for w in live(cloud)["workloads"] if w["kind"] == "CronJob")
        for _ in range(extra_job_pods):
            add(acc[cron["namespace"]], cron["containers"])
    out = {}
    for ns, slot in acc.items():
        if slot["cpu"] <= 0 and slot["mem"] <= 0:
            continue
        owned = sorted((p for p in slot["pods"] if p.get("owner")), key=lambda p: p["name"])
        first = (owned[0]["owner"]["kind"], owned[0]["owner"]["name"]) if owned else None
        running = sum(1 for p in slot["pods"] if p["usage"] is not None)
        out[ns] = NamespaceExpectation(slot["cpu"], slot["mem"], len(slot["pods"]), running, first)
    return out


def usage_by_namespace(cloud: str) -> dict[str, tuple[int, int]]:
    """metrics.k8s.io usage per namespace (CPU m, memory MiB): the running pods' annotated usage at the tick."""
    skip = system_namespaces(cloud)
    out: dict[str, list[int]] = defaultdict(lambda: [0, 0])
    for pod in live(cloud)["pods"]:
        if pod["namespace"] in skip or pod["usage"] is None:
            continue
        for cpu, mem in pod["usage"].values():
            out[pod["namespace"]][0] += cpu
            out[pod["namespace"]][1] += mem
    return {ns: (v[0], v[1]) for ns, v in out.items()}


def split(cloud: str, usage: dict[str, NamespaceExpectation], total: Decimal) -> dict[str, Decimal]:
    """The day's cost per namespace by the product's formula of that cloud.

    aws.py:1311 ``weight = (cpu_pct + mem_pct) / 2`` (unrounded); azure.py:1129 and gcp.py:722
    ``0.6 * cpu_pct + 0.4 * mem_pct``, quantized to 4 decimals.
    """
    cpu = sum(u.cpu_m for u in usage.values())
    mem = sum(u.mem_mi for u in usage.values())
    out = {}
    for ns, u in usage.items():
        cpu_pct, mem_pct = u.cpu_m / cpu, u.mem_mi / mem
        if cloud == "aws":
            out[ns] = total * Decimal(str((cpu_pct + mem_pct) / 2.0))
        else:
            out[ns] = (total * Decimal(str(0.6 * cpu_pct + 0.4 * mem_pct))).quantize(Decimal("0.0001"))
    return out


def workload_name(cloud: str, owner: tuple[str, str] | None) -> str:
    """aws.py:422 ``f"{owner.kind.lower()}/{owner.name}"`` (controller owner); azure.py:1047 / gcp.py:641 the owner
    name of the first pod; ``unknown`` (aws) / ``namespace-aggregate`` (azure, gcp) when none."""
    if owner is None:
        return "unknown" if cloud == "aws" else "namespace-aggregate"
    return f"{owner[0].lower()}/{owner[1]}" if cloud == "aws" else owner[1]


def workload_labels(cloud: str) -> dict[tuple[str, str], dict[str, str]]:
    """``(namespace, name) -> labels`` of the Deployments/StatefulSets/DaemonSets in the cluster."""
    return {
        (w["namespace"], w["name"]): dict(w["labels"])
        for w in live(cloud)["workloads"]
        if w["kind"] in ("Deployment", "StatefulSet", "DaemonSet")
    }


# ── the agent of CloudPilot (SIM-AG-2) ─────────────────────────────────────────────────────────────────────────────────
# The helpers below are ADDITIVE: they read the expected tables of the bundle (the file the seeder wrote) and
# never a value typed by hand. The contract of the agent confronts them with the payload of the real agent.


def agent_node_names(bundle: dict[str, Any]) -> list[str]:
    """The names of the nodes the agent must deliver (the expected table of the bundle)."""
    return list(bundle["expected"]["node_names"])


def agent_pod_keys(bundle: dict[str, Any]) -> set[tuple[str, str]]:
    """The (namespace, name) of the pods the bundle declares."""
    return {(pod["namespace"], pod["name"]) for pod in bundle["content"]["pods"]}


def agent_namespace_names(bundle: dict[str, Any]) -> set[str]:
    """The names of the namespaces the bundle declares."""
    return {namespace["name"] for namespace in bundle["content"]["namespaces"]}


def agent_live_pods(cloud: str) -> list[dict[str, Any]]:
    """The pods of the cluster as the SEEDER wrote them: the bundle's pods plus the add-ons of the harness."""
    return list(live(cloud)["pods"])


def agent_live_pod_keys(cloud: str) -> set[tuple[str, str]]:
    """The (namespace, name) of every pod the seed left in the cluster (the bundle's ones and the add-ons)."""
    return {(pod["namespace"], pod["name"]) for pod in agent_live_pods(cloud)}


def agent_live_namespaces(cloud: str) -> set[str]:
    """The namespaces the seed left a pod in (the add-ons live in namespaces the bundle does not carry)."""
    return {pod["namespace"] for pod in agent_live_pods(cloud)}


def agent_live_usage(cloud: str) -> dict[str, tuple[float, float]]:
    """The usage the seeder annotated at the tick instant, by namespace (CPU in m, memory in Mi).

    A completed (Job) pod has no live usage: the metrics API reports the running containers only, and the
    seeder's own view says so with a null usage.
    """
    out: dict[str, list[float]] = defaultdict(lambda: [0.0, 0.0])
    for pod in agent_live_pods(cloud):
        usage = pod.get("usage")
        if not usage:
            continue
        for cpu, memory in usage.values():
            out[pod["namespace"]][0] += float(cpu)
            out[pod["namespace"]][1] += float(memory)
    return {namespace: (values[0], values[1]) for namespace, values in out.items()}


def agent_compute_class_names(bundle: dict[str, Any]) -> set[str]:
    """The ComputeClasses of the bundle (empty when the bundle seeds none: the CRD alone proves nothing)."""
    return {str(item["name"]) for item in bundle["content"].get("compute_classes", [])}


def agent_usage_tolerance(pods: int, cpu: float) -> float:
    """The tolerance of the seeded usage: max(2m, 2 %) per pod (the same of the contract of the overview)."""
    return max(2 * pods, cpu * 0.02 + 2)
