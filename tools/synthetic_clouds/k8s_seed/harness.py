"""What kwokctl registers for the local harness and nothing else registers on vps-02 (FEAT-005).

Locally ``kwokctl --enable metrics-server`` applies the ``kube-system/metrics-server`` Service and the
``v1beta1.metrics.k8s.io`` APIService. On vps-02 the components run as Quadlet units, so the seeder applies the same
two objects (``--harness``), plus the least-privilege identity CloudPilot reaches the cluster with (FEAT-002 finding:
the local seed token is ``system:masters``; the front must not forward it to CloudPilot).

The metrics-server shares the pod network namespace with the apiserver, so the Service is an ExternalName to
``localhost`` (kwokctl uses the docker container name for the same object).
"""
from __future__ import annotations

import time
from typing import Any

from tools.synthetic_clouds.k8s_seed.client import KubeClient, Resource

SERVICE = Resource("v1", "Service", "services", True)
APISERVICE = Resource("apiregistration.k8s.io/v1", "APIService", "apiservices", False)
CLUSTER_ROLE = Resource("rbac.authorization.k8s.io/v1", "ClusterRole", "clusterroles", False)
CLUSTER_ROLE_BINDING = Resource("rbac.authorization.k8s.io/v1", "ClusterRoleBinding", "clusterrolebindings", False)

FIELD_MANAGER = "sim-harness"
#: The group the front's token belongs to (``deploy/vps02/scripts/gen_k8s_pki.py`` writes the token with it).
CLOUDPILOT_GROUP = "cloudpilot-hml"
CLOUDPILOT_ROLE = "cloudpilot-hml"

#: Karpenter API groups of the three providers CloudPilot patches (NodePool/NodeClaim) and reads (NodeClasses).
_KARPENTER_GROUPS = ["karpenter.sh", "karpenter.k8s.aws", "karpenter.azure.com", "karpenter.k8s.gcp"]


def metrics_server_service(external_name: str = "localhost") -> dict[str, Any]:
    return {
        "apiVersion": "v1", "kind": "Service",
        "metadata": {"name": "metrics-server", "namespace": "kube-system", "labels": {"k8s-app": "metrics-server"}},
        "spec": {"type": "ExternalName", "externalName": external_name},
    }


def metrics_apiservice() -> dict[str, Any]:
    return {
        "apiVersion": "apiregistration.k8s.io/v1", "kind": "APIService",
        "metadata": {"name": "v1beta1.metrics.k8s.io", "labels": {"k8s-app": "metrics-server"}},
        "spec": {
            "group": "metrics.k8s.io", "version": "v1beta1", "groupPriorityMinimum": 100, "versionPriority": 100,
            "insecureSkipTLSVerify": True,
            "service": {"name": "metrics-server", "namespace": "kube-system", "port": 4443},
        },
    }


def cloudpilot_cluster_role() -> dict[str, Any]:
    """Read everything; write only what the governed actions of CloudPilot patch.

    ``management/executor.py`` patches Deployments, StatefulSets and CronJobs (``patch_namespaced_*``), the scale
    subresource of Deployments and StatefulSets (power schedules) and cluster-scoped Karpenter objects
    (``patch_cluster_custom_object``). Nothing else is written, so nothing else is granted.
    """
    return {
        "apiVersion": "rbac.authorization.k8s.io/v1", "kind": "ClusterRole", "metadata": {"name": CLOUDPILOT_ROLE},
        "rules": [
            {"apiGroups": ["*"], "resources": ["*"], "verbs": ["get", "list", "watch"]},
            {"apiGroups": ["apps"], "resources": ["deployments", "statefulsets", "deployments/scale", "statefulsets/scale"],
             "verbs": ["patch", "update"]},
            {"apiGroups": ["batch"], "resources": ["cronjobs"], "verbs": ["patch", "update"]},
            {"apiGroups": _KARPENTER_GROUPS, "resources": ["*"], "verbs": ["patch", "update"]},
            {"nonResourceURLs": ["/version", "/api", "/api/*", "/apis", "/apis/*", "/healthz", "/livez", "/readyz", "/openapi/*"],
             "verbs": ["get"]},
        ],
    }


def cloudpilot_binding() -> dict[str, Any]:
    return {
        "apiVersion": "rbac.authorization.k8s.io/v1", "kind": "ClusterRoleBinding", "metadata": {"name": CLOUDPILOT_ROLE},
        "roleRef": {"apiGroup": "rbac.authorization.k8s.io", "kind": "ClusterRole", "name": CLOUDPILOT_ROLE},
        "subjects": [{"apiGroup": "rbac.authorization.k8s.io", "kind": "Group", "name": CLOUDPILOT_GROUP}],
    }


def wait_statefulset_revisions(client: KubeClient, timeout: float = 120.0, poll: float = 3.0) -> int:
    """Wait until every StatefulSet has ``status.updateRevision`` (kube-controller-manager computed it).

    The seeder writes a StatefulSet OnDelete until its pods carry the revision, then RollingUpdate (FEAT-002 finding a).
    Returns the number of StatefulSets still without a revision when the wait ends (0 = settled).
    """
    sts = Resource("apps/v1", "StatefulSet", "statefulsets", True)
    deadline = time.monotonic() + timeout
    while True:
        pending = [s for s in client.list(sts) if not (s.get("status") or {}).get("updateRevision")]
        if not pending or time.monotonic() >= deadline:
            return len(pending)
        time.sleep(poll)


def apply_harness(client: KubeClient, *, external_name: str = "localhost") -> list[str]:
    """Server-side apply of the harness objects (idempotent). Returns ``kind/name`` of each."""
    done: list[str] = []
    for res, obj in (
        (SERVICE, metrics_server_service(external_name)),
        (APISERVICE, metrics_apiservice()),
        (CLUSTER_ROLE, cloudpilot_cluster_role()),
        (CLUSTER_ROLE_BINDING, cloudpilot_binding()),
    ):
        client.apply(res, obj, field_manager=FIELD_MANAGER)
        done.append(f"{obj['kind']}/{obj['metadata']['name']}")
    return done
