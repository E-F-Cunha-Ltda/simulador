"""The Karpenter controller metrics (Prometheus text) of one synthetic cluster (FEAT-003, decision D1/D2).

CloudPilot reads ``GET /api/v1/namespaces/<ns>/services/karpenter:http-metrics/proxy/metrics`` through the apiserver
of the cluster (``addons/karpenter/metrics_source.py``, mode ``service_proxy``) and parses the text with its own
``prom_text.parse_prom_text``. This module is the body behind that path. It is self-contained: the numbers come from
the versioned fixture ``k8s_sim/fixtures/karpenter_metrics.<cloud>.json`` (exported from the cluster-content bundle
by ``scripts/export_cluster_content.py``), the generator is not imported.

FAMILIES, exactly the ones CloudPilot reads, with the names, label keys and unit spellings CAPTURED on the real
clusters (real-clusters-report.md section 4.4; Karpenter 1.15.3 on EKS, cloudpilot-ai provider v0.7.0 on GKE):
``karpenter_build_info``, ``cluster_state_node_count``, ``cluster_state_synced``, ``nodepools_limit``,
``nodepools_usage`` (``resource_type`` with underscores: ``ephemeral_storage``, ``hugepages_1gi``),
``nodepools_allowed_disruptions`` (reason ``underutilized`` on EKS, ``Underutilized`` on GKE),
``nodepools_nodes_consuming_budgets``, ``nodes_allocatable`` (cpu in cores, bytes for memory), ``nodes_current_lifetime_seconds``,
``nodeclaims_disrupted_total`` and ``cloudprovider_errors_total``. A counter with no observed event has no sample (the
real controller exposes none until the event happens); nothing is invented to fill it.

DEVIATIONS, declared:

* ``nodes_allocatable`` and ``nodes_current_lifetime_seconds`` carry the label keys CloudPilot reads (``node_name``,
  ``nodepool``, ``capacity_type``, ``instance_type``, ``zone``, ``managed``, ``resource_type``) plus the provider
  labels the nodes of the cluster carry. The real series carry ~40 labels, most of them empty; the empty ones are not
  emitted. A node of the managed pool has ``managed="false"`` and an empty ``nodepool``, as captured.
* EKS only: ``karpenter_cloudprovider_instance_type_offering_price_estimate`` and ``karpenter_interruption_*`` exist in
  the real AWS provider but their values have no source in the estate. They are emitted as SYNTHETIC: the HELP text ends
  with ``(synthetic: simulador)`` and an info series ``simulador_synthetic_series{family="<name>"} 1`` names each one.
  The price is the estate price of the node SKU; the interruption counters are 0 (no message was received). GKE has
  neither family (absent in the real provider); AKS exposes no route at all (NAP is managed).
* When ``KARPENTER_SCRAPE_URL`` points at the real Karpenter KWOK of the lab, the samples of the ``kwok-lab`` pool
  (``nodepool="kwok-lab"``) are appended and their nodes are added to ``cluster_state_node_count``.

The one clock the module reads is the evaluation instant of the request (``time`` query parameter, else now): the
lifetime of a node is that instant minus its creation time.
"""
from __future__ import annotations

import json
import math
import os
import urllib.request
from datetime import UTC, datetime
from functools import lru_cache
from pathlib import Path
from typing import Any

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
SYNTHETIC_SUFFIX = " (synthetic: simulador)"
LAB_POOL = "kwok-lab"
SCRAPE_TIMEOUT_SECONDS = 3.0
#: The ``resource_type`` values of ``nodepools_usage`` (captured, underscore spelling).
USAGE_RESOURCES = ("cpu", "ephemeral_storage", "hugepages_1gi", "hugepages_2mi", "memory", "nodes", "pods")
#: Cloud -> route key. AKS is absent on purpose.
CLOUDS = ("aws", "gcp")
#: ``reason`` label of the disruption budgets per cloud (captured spelling; GKE capitalises it and has no ``empty``).
BUDGET_REASONS = {"aws": ("empty", "underutilized"), "gcp": ("Underutilized",)}
_HELP = {
    "karpenter_build_info": ("gauge", "A metric with a constant '1' value labeled by version from which karpenter was built."),
    "karpenter_cluster_state_node_count": ("gauge", "Current count of nodes in cluster state"),
    "karpenter_cluster_state_synced": ("gauge", "Returns 1 if cluster state is synced and 0 otherwise. Synced checks that nodeclaims and nodes that are stored in the APIServer have the same representation as Karpenter's cluster state"),
    "karpenter_nodepools_limit": ("gauge", "Limits specified on the nodepool that restrict the quantity of resources provisioned. Labeled by nodepool name and resource type."),
    "karpenter_nodepools_usage": ("gauge", "The amount of resources that have been provisioned for a nodepool. Labeled by nodepool name and resource type."),
    "karpenter_nodepools_allowed_disruptions": ("gauge", "The number of nodes for a given NodePool that can be concurrently disrupting at a point in time. Labeled by NodePool. Note that allowed disruptions can change very rapidly, as new nodes may be created and others may be deleted at any point."),
    "karpenter_nodepools_nodes_consuming_budgets": ("gauge", "The number of nodes consuming the budget of a nodepool at a point in time. Labeled by NodePool."),
    "karpenter_nodes_allocatable": ("gauge", "Node allocatable are the resources allocatable by nodes."),
    "karpenter_nodes_current_lifetime_seconds": ("gauge", "Node age in seconds"),
    "karpenter_nodeclaims_disrupted_total": ("counter", "Number of nodeclaims disrupted in total by Karpenter. Labeled by reason the nodeclaim was disrupted, the owning nodepool, the capacity type, the consolidation policy, and the termination mode."),
    "karpenter_cloudprovider_errors_total": ("counter", "Total number of errors returned from CloudProvider calls."),
}
_SYNTHETIC_HELP = {
    "karpenter_cloudprovider_instance_type_offering_price_estimate": ("gauge", "Instance type offering estimated hourly price used when making informed decisions on node cost calculation, based on instance type, capacity type, and zone."),
    "karpenter_interruption_received_messages_total": ("counter", "Count of messages received from the SQS queue. Broken down by message type and whether the message was actionable."),
    "karpenter_interruption_deleted_messages_total": ("counter", "Count of messages deleted from the SQS queue."),
}
FAMILIES = tuple(_HELP)
SYNTHETIC_FAMILIES = tuple(_SYNTHETIC_HELP)


@lru_cache(maxsize=4)
def load(cloud: str) -> dict[str, Any]:
    """The fixture of ``cloud`` (``aws`` or ``gcp``). :raises FileNotFoundError: a deployment error."""
    data: dict[str, Any] = json.loads((FIXTURES / f"karpenter_metrics.{cloud}.json").read_text(encoding="utf-8"))
    return data


def _escape(value: str) -> str:
    return value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")


def _fmt(value: float) -> str:
    """Prometheus float text: integers without a fraction, large/small numbers in the Go ``e+`` form."""
    if value == math.floor(value) and abs(value) < 1e6:
        return str(int(value))
    text = repr(float(value))
    if "e" in text:
        mantissa, _, exp = text.partition("e")
        sign = "-" if exp.startswith("-") else "+"
        return f"{mantissa}e{sign}{exp.lstrip('+-').zfill(2)}"
    return f"{value:.9g}" if abs(value) >= 1e6 else text


def _sample(name: str, labels: dict[str, str], value: float) -> str:
    if not labels:
        return f"{name} {_fmt(value)}"
    body = ",".join(f'{k}="{_escape(v)}"' for k, v in sorted(labels.items()))
    return f"{name}{{{body}}} {_fmt(value)}"


def _parse_time(text: str) -> datetime:
    return datetime.fromisoformat(text.replace("Z", "+00:00")).astimezone(UTC)


def _node_labels(node: dict[str, Any], cloud: str, resource: str | None = None) -> dict[str, str]:
    labels = {"arch": node["arch"], "capacity_type": node["capacity_type"], "instance_type": node["instance_type"],
              "managed": "true" if node["managed"] else "false", "node_name": node["name"], "nodepool": node["nodepool"],
              "os": node["os"], "phase": "", "region": node["region"], "zone": node["zone"]}
    if cloud == "gcp":
        labels["zone_id"] = ""
    labels.update(node.get("provider_labels") or {})
    if resource is not None:
        labels["resource_type"] = resource
    return labels


def _scrape_lab(url: str | None) -> list[str]:
    """The lines of the real Karpenter KWOK scrape of the lab pool; ``[]`` when unset or unreachable."""
    if not url:
        return []
    try:
        with urllib.request.urlopen(url, timeout=SCRAPE_TIMEOUT_SECONDS) as resp:  # noqa: S310 - operator-set URL of the lab
            text = resp.read().decode("utf-8", errors="replace")
    except OSError:
        return []
    return text.splitlines()


def _lab_samples(lines: list[str]) -> tuple[list[str], list[str], int]:
    """(sample lines of the lab pool, HELP/TYPE lines of families we do not declare, lab node count)."""
    samples, meta, nodes = [], [], set()
    marker = f'nodepool="{LAB_POOL}"'
    for line in lines:
        if line.startswith("# "):
            parts = line.split(None, 3)
            if len(parts) >= 3 and parts[2] not in _HELP and parts[2] not in _SYNTHETIC_HELP and parts[2].startswith("karpenter_"):
                meta.append(line)
        elif marker in line and line.startswith("karpenter_"):
            samples.append(line)
            if line.startswith("karpenter_nodes_current_lifetime_seconds") and 'node_name="' in line:
                nodes.add(line.split('node_name="', 1)[1].split('"', 1)[0])
    return samples, meta, len(nodes)


def render(cloud: str, *, at: datetime | None = None, scrape_url: str | None = None) -> str:
    """The Prometheus text body of ``cloud`` (``aws`` or ``gcp``) at ``at`` (default: now)."""
    if cloud not in CLOUDS:
        raise KeyError(cloud)
    fx = load(cloud)
    now = at or datetime.now(UTC)
    lab_lines, lab_meta, lab_nodes = _lab_samples(_scrape_lab(scrape_url if scrape_url is not None else os.environ.get("KARPENTER_SCRAPE_URL")))
    body: dict[str, list[str]] = {name: [] for name in _HELP}
    build = fx["build_info"]
    body["karpenter_build_info"].append(_sample("karpenter_build_info", {"commit": build["commit"], "goarch": "amd64",
                                                                         "goversion": build["goversion"], "version": build["version"]}, 1))
    body["karpenter_cluster_state_node_count"].append(_sample("karpenter_cluster_state_node_count", {}, len(fx["nodes"]) + lab_nodes))
    body["karpenter_cluster_state_synced"].append(_sample("karpenter_cluster_state_synced", {}, 1))
    for pool in fx["nodepools"]:
        name = pool["name"]
        for resource, value in sorted(pool["limits"].items()):
            body["karpenter_nodepools_limit"].append(_sample("karpenter_nodepools_limit", {"nodepool": name, "resource_type": resource}, value))
        for resource in USAGE_RESOURCES:
            body["karpenter_nodepools_usage"].append(
                _sample("karpenter_nodepools_usage", {"nodepool": name, "resource_type": resource}, pool["usage"].get(resource, 0)))
        allowed = max(1, math.ceil(pool["nodes"] * 0.1)) if pool["nodes"] else 0  # default budget nodes: 10 %
        for reason in BUDGET_REASONS[cloud]:
            body["karpenter_nodepools_allowed_disruptions"].append(
                _sample("karpenter_nodepools_allowed_disruptions", {"nodepool": name, "reason": reason}, allowed))
            body["karpenter_nodepools_nodes_consuming_budgets"].append(
                _sample("karpenter_nodepools_nodes_consuming_budgets", {"nodepool": name, "reason": reason}, 0))
    for node in fx["nodes"]:
        for resource, value in sorted(node["allocatable"].items()):
            body["karpenter_nodes_allocatable"].append(
                _sample("karpenter_nodes_allocatable", _node_labels(node, cloud, resource), value))
        lifetime = max(0.0, (now - _parse_time(node["created_at"])).total_seconds())
        body["karpenter_nodes_current_lifetime_seconds"].append(
            _sample("karpenter_nodes_current_lifetime_seconds", _node_labels(node, cloud), lifetime))

    out: list[str] = []
    for name, (kind, help_text) in _HELP.items():
        out += [f"# HELP {name} {help_text}", f"# TYPE {name} {kind}", *body[name]]
    if cloud == "aws":
        out += _synthetic_aws(fx)
    if lab_lines:
        out += lab_meta + lab_lines
    return "\n".join(out) + "\n"


def _synthetic_aws(fx: dict[str, Any]) -> list[str]:
    """The AWS-provider-only families, marked synthetic (values without an estate source)."""
    out: list[str] = []
    name = "karpenter_cloudprovider_instance_type_offering_price_estimate"
    kind, help_text = _SYNTHETIC_HELP[name]
    out += [f"# HELP {name} {help_text}{SYNTHETIC_SUFFIX}", f"# TYPE {name} {kind}"]
    out += [_sample(name, {"capacity_type": "on-demand", "instance_type": o["instance_type"], "zone": o["zone"]}, o["price"])
            for o in fx["offerings"]]
    received = "karpenter_interruption_received_messages_total"
    out += [f"# HELP {received} {_SYNTHETIC_HELP[received][1]}{SYNTHETIC_SUFFIX}", f"# TYPE {received} counter"]
    out += [_sample(received, {"message_type": t}, 0) for t in ("instance_terminated", "no_op")]
    deleted = "karpenter_interruption_deleted_messages_total"
    out += [f"# HELP {deleted} {_SYNTHETIC_HELP[deleted][1]}{SYNTHETIC_SUFFIX}", f"# TYPE {deleted} counter", _sample(deleted, {}, 0)]
    info = "simulador_synthetic_series"
    out += [f"# HELP {info} Names the series of this scrape whose values come from the simulator, not from a real controller.",
            f"# TYPE {info} gauge"]
    out += [_sample(info, {"family": family}, 1) for family in SYNTHETIC_FAMILIES]
    return out
