"""Karpenter objects of one cluster (FEAT-003, decision D2 of plan.md): both sides coexist.

* FIDELITY objects (the source of every number the tabs read): the NodeClass of the cloud (``EC2NodeClass``,
  ``AKSNodeClass``, ``GCENodeClass``), the NodePool and the NodeClaim of the bundle, written statically with their
  ``status`` through the subresource. The Karpenter KWOK controller does not manage them: its core ignores
  NodePools/NodeClaims whose NodeClass is not one the provider supports (``GetSupportedNodeClasses`` returns only
  ``KWOKNodeClass``; ``nodeclaimutils.ListManaged``). ``--lab`` adds ``kwok-lab``, the opposite side: a NodePool of
  ``KWOKNodeClass`` that the real controller drives (NodeClaims, consolidation, ``nodeclaims_disrupted_total``).
* The Service ``karpenter`` (EKS ``kube-system``, GKE ``karpenter-system``, port ``http-metrics`` 8080) whose pod is the
  add-on pod of ``addons.py``. AKS gets none: NAP is managed and the real answer is ``NotFound``.

The NodeClass specs keep ONLY what the captures show (real-clusters-report.md section 4.3, the raw captures of the
probe clusters): the REQUIRED fields of the served CRD (selector terms, role) are written in the captured shape with
the cluster name where the capture carried the probe cluster name. Status carries the conditions only (no image ids,
subnet ids or security-group ids: those values were captured from the probe account and are not this cluster's).
"""
from __future__ import annotations

from typing import TYPE_CHECKING, Any

from tools.synthetic_clouds.k8s_seed import manifests as m
from tools.synthetic_clouds.k8s_seed.client import KubeClient

if TYPE_CHECKING:
    from tools.synthetic_clouds.k8s_seed.seed import Item

NODECLASS_KIND = {"aws": "EC2NodeClass", "azure": "AKSNodeClass", "gcp": "GCENodeClass"}
#: Namespace of the ``karpenter`` Service per cloud (captured). AKS has none.
SERVICE_NAMESPACE = {"aws": "kube-system", "gcp": "karpenter-system"}
LAB_POOL = "kwok-lab"
LAB_CLASS = "default"
PROXY_FIELD_MANAGER = "sim-karpenter"
_SERVICE_PORT = {"name": "http-metrics", "port": 8080, "protocol": "TCP", "targetPort": "http-metrics"}
_SERVICE_SELECTOR = {"app.kubernetes.io/instance": "karpenter", "app.kubernetes.io/name": "karpenter"}


def _condition(c: list[str], at: str) -> dict[str, Any]:
    reason = c[2] if len(c) > 2 else c[0]
    return {"type": c[0], "status": c[1], "reason": reason, "message": "", "lastTransitionTime": at, "observedGeneration": 1}


def _nodeclass_spec(cloud: str, pairs: list[list[str]], cluster: str) -> dict[str, Any]:
    spec: dict[str, Any] = {}
    for key, value in pairs:
        head, _, tail = key.partition(".")
        if tail:  # ``imageSelectorTerms.family`` -> imageSelectorTerms[0].family
            spec.setdefault(head, [{}])[0][tail] = value
        else:
            spec[key] = int(value) if value.isdigit() else value
    if cloud == "aws":
        spec.pop("amiFamily", None)  # the CRD refuses it next to an alias; the capture used the alias
        discovery = {"karpenter.sh/discovery": cluster}
        spec.update({
            "amiSelectorTerms": [{"alias": "al2023@latest"}], "role": f"KarpenterNodeRole-{cluster}",
            "subnetSelectorTerms": [{"tags": discovery}],
            "securityGroupSelectorTerms": [{"tags": discovery}, {"tags": {"aws:eks:cluster-name": cluster}}],
            "metadataOptions": {"httpEndpoint": "enabled", "httpProtocolIPv6": "disabled",
                                "httpPutResponseHopLimit": 1, "httpTokens": "required"}})
    elif cloud == "gcp":
        spec.setdefault("disks", [{"boot": True, "sizeGiB": 30}])
    return spec


def nodeclass_item(cloud: str, nc: dict[str, Any], cluster: str) -> Item:
    from tools.synthetic_clouds.k8s_seed.seed import Item

    kind = NODECLASS_KIND[cloud]
    obj = m._obj(kind, m._meta(nc["name"]), spec=_nodeclass_spec(cloud, nc["spec"], cluster))
    status = m._obj(kind, m._meta(nc["name"]), status={"conditions": [_condition(c, nc["created_at"]) for c in nc["conditions"]]})
    return Item(kind, obj, status)


def nodepool_item(np: dict[str, Any]) -> Item:
    from tools.synthetic_clouds.k8s_seed.seed import Item

    template: dict[str, Any] = {"spec": {
        "nodeClassRef": {"group": np["node_class_group"], "kind": np["node_class_kind"], "name": np["node_class_name"]},
        "requirements": [{"key": k, "operator": op, "values": list(v)} for k, op, v in np["requirements"]]}}
    if np["labels"]:
        template["metadata"] = {"labels": {k: v for k, v in np["labels"]}}
    spec = {"template": template, "limits": {k: v for k, v in np["limits"]},
            "disruption": {"consolidationPolicy": "WhenEmptyOrUnderutilized", "consolidateAfter": "0s", "budgets": [{"nodes": "10%"}]}}
    status = {"conditions": [_condition(c, np["created_at"]) for c in np["conditions"]], "nodeClassObservedGeneration": 1,
              "nodes": np["nodes"], "resources": {k: v for k, v in np["resources"]}}
    return Item("NodePool", m._obj("NodePool", m._meta(np["name"]), spec=spec),
                m._obj("NodePool", m._meta(np["name"]), status=status))


def lab_items() -> list[Item]:
    """``kwok-lab``: the pool the REAL controller drives. KWOKNodeClass, on-demand only, small CPU limit."""
    from tools.synthetic_clouds.k8s_seed.seed import Item

    template = {"metadata": {"labels": {"simulador/lab": "true"}}, "spec": {
        "nodeClassRef": {"group": "karpenter.kwok.sh", "kind": "KWOKNodeClass", "name": LAB_CLASS},
        "requirements": [{"key": "karpenter.sh/capacity-type", "operator": "In", "values": ["on-demand"]},
                         {"key": "kubernetes.io/arch", "operator": "In", "values": ["amd64"]}]}}
    pool = m._obj("NodePool", m._meta(LAB_POOL), spec={
        "template": template, "limits": {"cpu": "4"},
        "disruption": {"consolidationPolicy": "WhenEmptyOrUnderutilized", "consolidateAfter": "30s", "budgets": [{"nodes": "100%"}]}})
    return [Item("KWOKNodeClass", m._obj("KWOKNodeClass", m._meta(LAB_CLASS), spec={})), Item("NodePool", pool)]


def _requests(bundle: dict[str, Any], node_name: str) -> dict[str, str]:
    cpu = mem = pods = 0
    for pod in bundle["content"]["pods"]:
        if pod["node_name"] == node_name:
            pods += 1
            cpu += sum(int(c["cpu_request_m"]) for c in pod["containers"])
            mem += sum(int(c["mem_request_mi"]) for c in pod["containers"])
    return {"cpu": f"{cpu}m", "memory": f"{mem}Mi", "pods": str(pods)}


def nodeclaim_item(bundle: dict[str, Any], claim: dict[str, Any], pool: dict[str, Any], pool_uid: str) -> Item:
    from tools.synthetic_clouds.k8s_seed.seed import Item

    labels = dict(claim["labels"])
    spec = {"nodeClassRef": {"group": pool["node_class_group"], "kind": pool["node_class_kind"], "name": pool["node_class_name"]},
            "requirements": [
                {"key": "karpenter.sh/nodepool", "operator": "In", "values": [claim["nodepool"]]},
                {"key": "node.kubernetes.io/instance-type", "operator": "In", "values": [claim["instance_type"]]},
                {"key": "topology.kubernetes.io/zone", "operator": "In", "values": [claim["zone"]]},
                {"key": "karpenter.sh/capacity-type", "operator": "In", "values": [labels["karpenter.sh/capacity-type"]]}],
            "resources": {"requests": _requests(bundle, claim["node_name"])}}
    meta = m._meta(claim["name"], labels=labels)
    meta["ownerReferences"] = [{"apiVersion": "karpenter.sh/v1", "kind": "NodePool", "name": pool["name"], "uid": pool_uid,
                                "controller": True, "blockOwnerDeletion": True}]
    status = {"allocatable": dict(claim["allocatable"]), "capacity": dict(claim["capacity"]), "nodeName": claim["node_name"],
              "providerID": claim["provider_id"], "conditions": [_condition(c, claim["created_at"]) for c in claim["conditions"]]}
    return Item("NodeClaim", m._obj("NodeClaim", meta, spec=spec), m._obj("NodeClaim", m._meta(claim["name"]), status=status))


def service_object(cloud: str) -> dict[str, Any] | None:
    """The ``karpenter`` Service as captured (EKS, GKE). AKS: ``None`` (NAP is managed, the real answer is NotFound)."""
    namespace = SERVICE_NAMESPACE.get(cloud)
    if namespace is None:
        return None
    return m._obj("Service", m._meta("karpenter", namespace, labels={"app.kubernetes.io/instance": "karpenter",
                                                                     "app.kubernetes.io/name": "karpenter"}),
                  spec={"type": "ClusterIP", "ports": [dict(_SERVICE_PORT)], "selector": dict(_SERVICE_SELECTOR)})


def set_karpenter_pod_ip(client: KubeClient, bundle: dict[str, Any], ip: str) -> str | None:
    """Point the Karpenter add-on pod at ``ip`` (the metrics shim/controller reachable from the apiserver).

    KWOK writes the pod status once (its ``pod-ready`` stage selects pods that are not Ready yet), so a status
    written after the pod is Running is kept. The endpoints of the Service follow the pod (the EndpointSlice
    controller of kube-controller-manager builds the slice with ``targetRef`` to the pod).
    """
    namespace = SERVICE_NAMESPACE.get(bundle["cloud"])
    if namespace is None:
        return None
    pods = [p for p in client.list(m.R["Pod"], namespace)
            if (p["metadata"].get("labels") or {}).get("app.kubernetes.io/name") == "karpenter"]
    if not pods:
        raise RuntimeError(f"no karpenter pod in {namespace}: seed the add-ons first")
    meta = pods[0]["metadata"]
    obj = {"apiVersion": "v1", "kind": "Pod", "metadata": {"name": meta["name"], "namespace": namespace},
           "status": {"podIP": ip, "podIPs": [{"ip": ip}]}}
    client.apply(m.R["Pod"], obj, subresource="status", field_manager=PROXY_FIELD_MANAGER)
    return str(meta["name"])
