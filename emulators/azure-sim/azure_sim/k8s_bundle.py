"""The AKS cluster the simulator seeds into kwok, as the Azure APIs see it (FEAT-004).

``tools.synthetic_clouds.k8s_content`` writes ``bundle.json`` for the cloud ``azure``: the identity of ONE
estate cluster, the node pools it runs and the per-day cluster cost. The kwok apiserver holds the same content,
so what ARM, Cost Management and ``listClusterUserCredential`` answer here agrees with it by construction.

Opt-in by environment, inert when unset (every projection behaves exactly as before):

``AZURE_SIM_K8S_BUNDLE``          path of ``bundle.json`` (azure)
``AZURE_SIM_K8S_FRONT_CA_FILE``   PEM of the CA the TLS front signs the apiserver FQDN with
``AZURE_SIM_K8S_TOKEN_FILE``      the static bearer token the front swaps in for the Authorization header

Only the seeded cluster changes; the other estate clusters keep the row they always had.
"""

from __future__ import annotations

import base64
import json
import re
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

_MAJOR_MINOR = re.compile(r"^v?(\d+)\.(\d+)")
_AGENT_POOL_LABEL = "kubernetes.azure.com/agentpool"


@dataclass(frozen=True, slots=True)
class AgentPool:
    name: str
    vm_size: str
    count: int
    mode: str


@dataclass(frozen=True, slots=True)
class SeededCluster:
    name: str
    scope_label: str  # the estate's own subscription label (``Resource.parent_scope_id``)
    subscription_id: str
    resource_group: str
    node_resource_group: str
    region: str
    kubernetes_version: str  # full, e.g. ``1.36.5``
    nap: bool  # the bundle carries Karpenter node pools: node auto provisioning is on
    pools: tuple[AgentPool, ...]
    cost_by_day: tuple[tuple[str, str], ...]  # (ISO day, billed cost)
    front_ca_pem: str
    token: str

    @property
    def version(self) -> str:
        match = _MAJOR_MINOR.match(self.kubernetes_version)
        return f"{match.group(1)}.{match.group(2)}" if match else self.kubernetes_version

    def cluster_properties(self) -> dict[str, object]:
        """The ARM properties the bundle backs. Everything here is read from the bundle, none invented.

        ``nodeProvisioningProfile`` follows the captured NAP cluster (2026-12-03): ``mode`` ``Auto`` when
        Karpenter pools exist, else ``Manual``; ``defaultNodePools`` is ``None`` in the capture.
        """
        return {
            "nodeResourceGroup": self.node_resource_group,
            "kubernetesVersion": self.version,
            "currentKubernetesVersion": self.kubernetes_version,
            "powerState": {"code": "Running"},
            "agentPoolProfiles": [
                {
                    "name": pool.name,
                    "count": pool.count,
                    "vmSize": pool.vm_size,
                    "mode": pool.mode,
                    "orchestratorVersion": self.version,
                    "currentOrchestratorVersion": self.kubernetes_version,
                    "osType": "Linux",
                    "type": "VirtualMachineScaleSets",
                    "powerState": {"code": "Running"},
                    "provisioningState": "Succeeded",
                }
                for pool in self.pools
            ],
            "nodeProvisioningProfile": {
                "mode": "Auto" if self.nap else "Manual",
                **({"defaultNodePools": "None"} if self.nap else {}),
            },
        }

    def kubeconfig(self, server: str) -> str:
        """A kubeconfig for ``clusterUser`` (shape of the captured ``listClusterUserCredential``)."""
        ca = base64.b64encode(self.front_ca_pem.encode("utf-8")).decode("ascii") if self.front_ca_pem else ""
        user = f"clusterUser_{self.resource_group}_{self.name}"
        lines = [
            "apiVersion: v1",
            "clusters:",
            "- cluster:",
            f"    certificate-authority-data: {ca}",
            f"    server: {server}",
            f"  name: {self.name}",
            "contexts:",
            "- context:",
            f"    cluster: {self.name}",
            f"    user: {user}",
            f"  name: {self.name}",
            f"current-context: {self.name}",
            "kind: Config",
            "users:",
            f"- name: {user}",
            "  user:",
            f"    token: {self.token}",
            "",
        ]
        return "\n".join(lines)

    def cost_rows(self, currency: str) -> list[list[object]]:
        """One daily row per billed day: ``[Cost, UsageDate(YYYYMMDD), Currency]`` (ungrouped query)."""
        return [
            [float(Decimal(cost).quantize(Decimal("0.0000001"))), int(day.replace("-", "")), currency]
            for day, cost in self.cost_by_day
        ]

    def cost_rows_for_window(
        self, currency: str, start: date | None, end: date | None
    ) -> list[list[object]]:
        """Rows for the days the caller asked for, inside or outside the bundle's own horizon.

        The bundle's ``cost_by_day`` is the estate's billing window (it ends at the estate's ``sim_now``), while
        CloudPilot asks for **wall-clock** days — one ``CostManagement/query`` per day, all of them the day it is
        syncing. A day the bundle bills is answered verbatim; a day outside that horizon is answered by wrapping
        the profile on its own length (``day.toordinal() % len(profile)``).

        Wrapping is a decision, not an accident: this profile is the ONLY source of the cluster's cost (there are
        no wall-clock billing rows for it), and answering zero made the whole AKS side of the product empty
        (measured on vps-02, 2026-12-05: 0 records synced for a cluster that was up). It keeps the daily
        variation and the profile's total instead of inventing a single flat number, and it is stateless and
        deterministic — no clock, no random, the same day always answers the same value.
        """
        if start is None and end is None:
            return self.cost_rows(currency)
        days = {day: cost for day, cost in self.cost_by_day}
        ordered = sorted(days.items())
        if not ordered:
            return []
        # ``to`` is exclusive in the Cost Management Query API (and the product sends end_date + 1 day).
        window_start = start or date.fromisoformat(ordered[0][0])
        stop = end if end is not None else date.fromisoformat(ordered[-1][0]) + timedelta(days=1)
        rows: list[list[object]] = []
        day = window_start
        while day < stop:
            iso = day.isoformat()
            cost = days[iso] if iso in days else ordered[day.toordinal() % len(ordered)][1]
            rows.append([float(Decimal(cost).quantize(Decimal("0.0000001"))), int(iso.replace("-", "")), currency])
            day += timedelta(days=1)
        return rows



_ACTIVE: SeededCluster | None = None


def _pools(nodes: list[dict[str, Any]]) -> tuple[AgentPool, ...]:
    grouped: dict[str, list[dict[str, Any]]] = {}
    for node in nodes:
        if node.get("origin") != "managed-pool":
            continue
        labels = {str(k): str(v) for k, v in node.get("labels") or ()}
        grouped.setdefault(labels.get(_AGENT_POOL_LABEL) or str(node.get("pool") or "nodepool1"), []).append(node)
    return tuple(
        AgentPool(name=name, vm_size=str(items[0].get("instance_type") or ""), count=len(items), mode="System")
        for name, items in sorted(grouped.items())
    )


def _assert_published_cluster(cluster: SeededCluster) -> None:
    """The bundle must name a cluster the estate publishes (SIM-K8S-F3).

    A bundle written by a build older than SIM-K8S-F1 carries the off-standard name
    ("aks_cluster-0043_FINAL_v2"), and the Cost Management answer for its node
    resource group would then publish a cost of a cluster that does not exist.
    """
    from tools.synthetic_clouds.deliver.cluster_names import (
        AKS_CLUSTER_TYPE,
        aks_cluster_name_from_scope,
        is_published_cluster_name,
    )

    if not is_published_cluster_name(AKS_CLUSTER_TYPE, cluster.name):
        raise ValueError(
            f"the bundle names the AKS cluster {cluster.name!r}, which is not a published cluster name; "
            "regenerate the bundle with the current generator"
        )
    scoped = aks_cluster_name_from_scope(cluster.node_resource_group)
    if scoped is not None and not is_published_cluster_name(AKS_CLUSTER_TYPE, scoped):
        raise ValueError(
            f"the node resource group {cluster.node_resource_group!r} names the AKS cluster {scoped!r}, "
            "which is not a published cluster name; regenerate the bundle with the current generator"
        )


def load(bundle_path: str, *, front_ca_file: str = "", token_file: str = "") -> SeededCluster:
    document = json.loads(Path(bundle_path).read_text(encoding="utf-8"))
    content = document["content"]
    identity = content["identity"]
    if identity.get("cloud") != "azure":
        raise ValueError(f"the bundle is for cloud {identity.get('cloud')!r}, azure-sim needs 'azure'")
    cluster = SeededCluster(
        name=str(identity["name"]),
        scope_label=str(identity["scope_id"]),
        subscription_id=str(identity["native_scope"]),
        resource_group=str(identity["resource_group"]),
        node_resource_group=str(identity["node_resource_group"]),
        region=str(identity["region"]),
        kubernetes_version=str(identity["kubernetes_version"]),
        nap=bool(content.get("nodepools")),
        pools=_pools(list(content.get("nodes", ()))),
        cost_by_day=tuple((str(d["day"]), str(d["billed_cost"])) for d in content.get("cost_days", ())),
        front_ca_pem=Path(front_ca_file).read_text(encoding="utf-8") if front_ca_file else "",
        token=Path(token_file).read_text(encoding="utf-8").strip() if token_file else "",
    )
    _assert_published_cluster(cluster)
    return cluster


def configure(cluster: SeededCluster | None) -> None:
    """Install (or clear, with ``None``) the seeded cluster. Called by ``create_app``."""
    global _ACTIVE  # noqa: PLW0603 - one process-wide registry, set once per app
    _ACTIVE = cluster


def active() -> SeededCluster | None:
    return _ACTIVE


def is_seeded(name: str, scope_label: str) -> SeededCluster | None:
    cluster = _ACTIVE
    if cluster is not None and cluster.name == name and cluster.scope_label == scope_label:
        return cluster
    return None


def seeded_for_node_resource_group(node_resource_group: str) -> SeededCluster | None:
    cluster = _ACTIVE
    if cluster is not None and cluster.node_resource_group.casefold() == node_resource_group.casefold():
        return cluster
    return None
