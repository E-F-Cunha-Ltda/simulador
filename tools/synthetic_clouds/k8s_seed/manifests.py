"""Bundle (FEAT-001 ``bundle.json``) -> Kubernetes objects. Pure functions, no I/O.

Owner uids are the REAL ones the apiserver assigned (``uids`` maps a bundle uid to it): the bundle's uids
are deterministic labels for the generator, the apiserver never accepts a client-chosen ``metadata.uid``.

Controller adoption (decision D3: kube-controller-manager runs with an allowlist):

* ReplicaSet template == Deployment template + ``pod-template-hash``; the Deployment controller finds it
  with ``EqualIgnoreHash`` and adopts it instead of creating a new ReplicaSet.
* DaemonSet pods carry ``pod-template-generation`` = 1 (the generation the apiserver gives a new DaemonSet),
  which is what the DaemonSet controller's ``IsPodUpdated`` accepts, so no pod is replaced.
* StatefulSet pods carry the identity the controller checks (hostname, subdomain, ``pod-name`` and
  ``pod-index`` labels, the claim volume). Their ``controller-revision-hash`` can only be known after the
  controller computed ``status.updateRevision``: until then the StatefulSet is written with ``OnDelete``
  (no pod is ever deleted for a revision mismatch) and a second pass writes the hash and ``RollingUpdate``.
* Job pods carry the selector labels the apiserver generated for the Job (``controller-uid`` of the REAL uid).
"""
from __future__ import annotations

from typing import Any

from tools.synthetic_clouds.k8s_seed.client import Resource

R = {
    "CustomResourceDefinition": Resource("apiextensions.k8s.io/v1", "CustomResourceDefinition", "customresourcedefinitions", False),
    "Namespace": Resource("v1", "Namespace", "namespaces", False),
    "ServiceAccount": Resource("v1", "ServiceAccount", "serviceaccounts", True),
    "StorageClass": Resource("storage.k8s.io/v1", "StorageClass", "storageclasses", False),
    "CSIDriver": Resource("storage.k8s.io/v1", "CSIDriver", "csidrivers", False),
    "PriorityClass": Resource("scheduling.k8s.io/v1", "PriorityClass", "priorityclasses", False),
    "Service": Resource("v1", "Service", "services", True),
    "Node": Resource("v1", "Node", "nodes", False),
    "Deployment": Resource("apps/v1", "Deployment", "deployments", True),
    "StatefulSet": Resource("apps/v1", "StatefulSet", "statefulsets", True),
    "DaemonSet": Resource("apps/v1", "DaemonSet", "daemonsets", True),
    "CronJob": Resource("batch/v1", "CronJob", "cronjobs", True),
    "ReplicaSet": Resource("apps/v1", "ReplicaSet", "replicasets", True),
    "Job": Resource("batch/v1", "Job", "jobs", True),
    "PersistentVolume": Resource("v1", "PersistentVolume", "persistentvolumes", False),
    "PersistentVolumeClaim": Resource("v1", "PersistentVolumeClaim", "persistentvolumeclaims", True),
    "Pod": Resource("v1", "Pod", "pods", True),
    "HorizontalPodAutoscaler": Resource("autoscaling/v2", "HorizontalPodAutoscaler", "horizontalpodautoscalers", True),
    "PodDisruptionBudget": Resource("policy/v1", "PodDisruptionBudget", "poddisruptionbudgets", True),
    "VerticalPodAutoscaler": Resource("autoscaling.k8s.io/v1", "VerticalPodAutoscaler", "verticalpodautoscalers", True),
    "Event": Resource("v1", "Event", "events", True),
    # Karpenter (FEAT-003): core kinds are cluster-scoped ``karpenter.sh/v1``; the NodeClass kinds are the ones
    # the REAL clusters serve (real-clusters-report.md section 4.2), the KWOKNodeClass belongs to the lab pool.
    "NodePool": Resource("karpenter.sh/v1", "NodePool", "nodepools", False),
    "NodeClaim": Resource("karpenter.sh/v1", "NodeClaim", "nodeclaims", False),
    "EC2NodeClass": Resource("karpenter.k8s.aws/v1", "EC2NodeClass", "ec2nodeclasses", False),
    "AKSNodeClass": Resource("karpenter.azure.com/v1beta1", "AKSNodeClass", "aksnodeclasses", False),
    "GCENodeClass": Resource("karpenter.k8s.gcp/v1alpha1", "GCENodeClass", "gcenodeclasses", False),
    "KWOKNodeClass": Resource("karpenter.kwok.sh/v1alpha1", "KWOKNodeClass", "kwoknodeclasses", False),
}

#: The kinds ``--prune`` scans (everything the seeder writes, except CRDs and namespaces it never removes).
PRUNABLE = ("Event", "VerticalPodAutoscaler", "PodDisruptionBudget", "HorizontalPodAutoscaler", "Pod",
            "PersistentVolumeClaim", "PersistentVolume", "Job", "ReplicaSet", "CronJob", "DaemonSet",
            "StatefulSet", "Deployment", "Node", "NodeClaim", "NodePool", "EC2NodeClass", "AKSNodeClass",
            "GCENodeClass", "KWOKNodeClass", "Service", "PriorityClass", "CSIDriver", "StorageClass")

#: Services the harness owns (kwokctl registers ``kube-system/metrics-server`` for the APIService):
#: re-applying the captured one would give it a selector and break ``metrics.k8s.io``.
HARNESS_SERVICES = {("kube-system", "metrics-server")}

USAGE_CPU = "kwok.x-k8s.io/usage-cpu"
USAGE_MEMORY = "kwok.x-k8s.io/usage-memory"
#: Per-container usage for multi-container pods (read by the ClusterResourceUsage in the kwokctl config).
USAGE_CPU_CONTAINER = "usage.synthetic-clouds.test/cpu."
USAGE_MEMORY_CONTAINER = "usage.synthetic-clouds.test/memory."
KWOK_NODE_ANNOTATION = "kwok.x-k8s.io/node"
METRICS_PATH_ANNOTATION = "metrics.k8s.io/resource-metrics-path"

API_VERSION = {"Deployment": "apps/v1", "StatefulSet": "apps/v1", "DaemonSet": "apps/v1", "ReplicaSet": "apps/v1",
               "CronJob": "batch/v1", "Job": "batch/v1"}


def _meta(name: str, namespace: str | None = None, labels: dict[str, str] | None = None,
          annotations: dict[str, str] | None = None) -> dict[str, Any]:
    meta: dict[str, Any] = {"name": name}
    if namespace:
        meta["namespace"] = namespace
    if labels:
        meta["labels"] = labels
    if annotations:
        meta["annotations"] = annotations
    return meta


def _obj(kind: str, meta: dict[str, Any], **body: Any) -> dict[str, Any]:
    return {"apiVersion": R[kind].api_version, "kind": kind, "metadata": meta, **body}


def owner_ref(kind: str, name: str, uid: str) -> dict[str, Any]:
    return {"apiVersion": API_VERSION[kind], "kind": kind, "name": name, "uid": uid,
            "controller": True, "blockOwnerDeletion": True}


# --- pod template ---------------------------------------------------------------------------------
def _resources(c: dict[str, Any]) -> dict[str, Any]:
    res: dict[str, Any] = {"requests": {"cpu": f"{c['cpu_request_m']}m", "memory": f"{c['mem_request_mi']}Mi"}}
    limits = {}
    if c.get("cpu_limit_m") is not None:
        limits["cpu"] = f"{c['cpu_limit_m']}m"
    if c.get("mem_limit_mi") is not None:
        limits["memory"] = f"{c['mem_limit_mi']}Mi"
    if limits:
        res["limits"] = limits
    return res


def containers(spec: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out = [{"name": c["name"], "image": c["image"], "resources": _resources(c)} for c in spec]
    for built, c in zip(out, spec, strict=True):
        if c.get("ports"):
            built["ports"] = c["ports"]  # add-ons only (the Karpenter metrics port the Service names)
    return out


def selector(workload: dict[str, Any]) -> dict[str, str]:
    labels = dict(workload["pod_labels"])
    if "app.kubernetes.io/name" in labels:
        keep = {"app.kubernetes.io/name": labels["app.kubernetes.io/name"]}
        if "app.kubernetes.io/instance" in labels:
            keep["app.kubernetes.io/instance"] = labels["app.kubernetes.io/instance"]
        return keep
    return labels


def pod_template(workload: dict[str, Any], extra_labels: dict[str, str] | None = None) -> dict[str, Any]:
    spec: dict[str, Any] = {"containers": containers(workload["containers"])}
    if workload["kind"] == "CronJob":
        spec["restartPolicy"] = "OnFailure"
    if workload.get("pvc_template"):
        # A claim template is mounted by name; the StatefulSet controller adds the volume to the pods it makes.
        spec["containers"][0]["volumeMounts"] = [{"name": workload["pvc_template"], "mountPath": "/data"}]
    return {"metadata": {"labels": {**dict(workload["pod_labels"]), **(extra_labels or {})}}, "spec": spec}


# --- workloads ------------------------------------------------------------------------------------
def workload_object(w: dict[str, Any], *, pvc: dict[str, Any] | None = None, sts_revision: str | None = None) -> dict[str, Any]:
    meta = _meta(w["name"], w["namespace"], dict(w["labels"]) or None)
    kind = w["kind"]
    if kind == "CronJob":
        return _obj(kind, meta, spec={"schedule": w["schedule"], "jobTemplate": {"spec": {"template": pod_template(w)}}})
    spec: dict[str, Any] = {"selector": {"matchLabels": selector(w)}, "template": pod_template(w)}
    if kind in ("Deployment", "StatefulSet"):
        spec["replicas"] = w["replicas"]
    if kind == "StatefulSet":
        spec["serviceName"] = w.get("service_name") or w["name"]
        spec["updateStrategy"] = {"type": "RollingUpdate"} if sts_revision else {"type": "OnDelete"}
        if w.get("pvc_template") and pvc is not None:
            spec["volumeClaimTemplates"] = [{
                "metadata": {"name": w["pvc_template"]},
                "spec": {"accessModes": ["ReadWriteOnce"], "storageClassName": pvc["storage_class"],
                         "resources": {"requests": {"storage": f"{pvc['request_gi']}Gi"}}},
            }]
    return _obj(kind, meta, spec=spec)


def replicaset_object(rs: dict[str, Any], deployment: dict[str, Any], deployment_uid: str) -> dict[str, Any]:
    pth = rs["pod_template_hash"]
    labels = {**dict(deployment["pod_labels"]), "pod-template-hash": pth}
    meta = _meta(rs["name"], rs["namespace"], labels)
    meta["ownerReferences"] = [owner_ref("Deployment", deployment["name"], deployment_uid)]
    return _obj("ReplicaSet", meta, spec={
        "replicas": rs["replicas"],
        "selector": {"matchLabels": {**selector(deployment), "pod-template-hash": pth}},
        "template": pod_template(deployment, {"pod-template-hash": pth}),
    })


def job_object(job: dict[str, Any], cronjob: dict[str, Any], cronjob_uid: str) -> dict[str, Any]:
    meta = _meta(job["name"], job["namespace"], dict(cronjob["labels"]) or None)
    meta["ownerReferences"] = [owner_ref("CronJob", cronjob["name"], cronjob_uid)]
    return _obj("Job", meta, spec={"template": pod_template(cronjob)})


def job_status(job: dict[str, Any]) -> dict[str, Any]:
    """A finished run: KWOK completes every Job pod (its default ``pod-complete`` stage), so a Job left
    without a terminal status makes the Job controller start a second pod (measured on kwok-eks, 2026-12-04)."""
    done = job["created_at"]
    conditions = [{"type": t, "status": "True", "lastTransitionTime": done} for t in ("SuccessCriteriaMet", "Complete")]
    return _obj("Job", _meta(job["name"], job["namespace"]), status={
        "startTime": job["created_at"], "completionTime": done, "succeeded": 1, "conditions": conditions})


def job_pod_labels(job: dict[str, Any], job_uid: str) -> dict[str, str]:
    """The selector labels the apiserver generates for a Job without ``manualSelector``."""
    return {"batch.kubernetes.io/controller-uid": job_uid, "controller-uid": job_uid,
            "batch.kubernetes.io/job-name": job["name"], "job-name": job["name"]}


# --- pods -----------------------------------------------------------------------------------------
def pod_object(pod: dict[str, Any], workload: dict[str, Any], owner_kind: str, owner_name: str, owner_uid: str, *,
               extra_labels: dict[str, str] | None = None, pvc: dict[str, Any] | None = None) -> dict[str, Any]:
    labels = {**dict(pod["labels"]), **(extra_labels or {})}
    meta = _meta(pod["name"], pod["namespace"], labels)
    meta["ownerReferences"] = [owner_ref(owner_kind, owner_name, owner_uid)]
    spec: dict[str, Any] = {"nodeName": pod["node_name"], "containers": containers(pod["containers"])}
    if workload["kind"] == "CronJob":
        spec["restartPolicy"] = "OnFailure"
    if workload["kind"] == "StatefulSet":
        spec["hostname"] = pod["name"]
        spec["subdomain"] = workload.get("service_name") or workload["name"]
        if pvc is not None and workload.get("pvc_template"):
            spec["volumes"] = [{"name": workload["pvc_template"], "persistentVolumeClaim": {"claimName": pvc["name"]}}]
            spec["containers"][0]["volumeMounts"] = [{"name": workload["pvc_template"], "mountPath": "/data"}]
    return _obj("Pod", meta, spec=spec)


def owner_labels(workload: dict[str, Any], pod: dict[str, Any], sts_revision: str | None) -> dict[str, str]:
    """Labels the owning controller expects on its pods (see module docstring)."""
    kind = workload["kind"]
    if kind == "DaemonSet":
        return {"pod-template-generation": "1"}
    if kind == "StatefulSet":
        index = pod["name"].rsplit("-", 1)[-1]
        labels = {"statefulset.kubernetes.io/pod-name": pod["name"], "apps.kubernetes.io/pod-index": index}
        if sts_revision:
            labels["controller-revision-hash"] = sts_revision
        return labels
    return {}


def usage_annotations(pod: dict[str, Any], usage: dict[str, tuple[int, int]]) -> dict[str, str]:
    """Usage per container: the documented pod annotation when there is one container, per container otherwise."""
    if len(pod["containers"]) == 1:
        cpu, mem = usage[pod["containers"][0]["name"]]
        return {USAGE_CPU: f"{cpu}m", USAGE_MEMORY: f"{mem}Mi"}
    out: dict[str, str] = {}
    for c in pod["containers"]:
        cpu, mem = usage[c["name"]]
        out[USAGE_CPU_CONTAINER + c["name"]] = f"{cpu}m"
        out[USAGE_MEMORY_CONTAINER + c["name"]] = f"{mem}Mi"
    return out


# --- nodes ----------------------------------------------------------------------------------------
def node_object(node: dict[str, Any]) -> dict[str, Any]:
    annotations = {**dict(node["annotations"]), KWOK_NODE_ANNOTATION: "fake",
                   METRICS_PATH_ANNOTATION: f"/metrics/nodes/{node['name']}/metrics/resource"}
    # Always written, even empty: the apiserver taints a new Node ``node.kubernetes.io/not-ready:NoSchedule``
    # and only the node-lifecycle controller (off under D3) removes it, so new pods would never schedule.
    spec: dict[str, Any] = {"providerID": node["provider_id"],
                            "taints": [{"key": k, "value": v, "effect": e} for k, v, e in node["taints"]]}
    return _obj("Node", _meta(node["name"], labels=dict(node["labels"]), annotations=annotations), spec=spec)


def node_status(node: dict[str, Any], kubelet_version: str) -> dict[str, Any]:
    labels = dict(node["labels"])
    return _obj("Node", _meta(node["name"]), status={
        "capacity": dict(node["capacity"]),
        "allocatable": dict(node["allocatable"]),
        "addresses": [{"type": "InternalIP", "address": node["internal_ip"]},
                      {"type": "Hostname", "address": labels.get("kubernetes.io/hostname", node["name"])}],
        "nodeInfo": {"kubeletVersion": kubelet_version, "architecture": labels.get("kubernetes.io/arch", "amd64"),
                     "operatingSystem": labels.get("kubernetes.io/os", "linux"), "containerRuntimeVersion": "",
                     "kernelVersion": "", "osImage": "", "kubeProxyVersion": "", "machineID": "", "systemUUID": "",
                     "bootID": ""},
    })


# --- storage --------------------------------------------------------------------------------------
_CSI = {"aws": "ebs.csi.aws.com", "azure": "disk.csi.azure.com", "gcp": "pd.csi.storage.gke.io"}


def pv_object(cloud: str, pvc: dict[str, Any], identity: dict[str, Any], zone: str) -> dict[str, Any]:
    name = pvc["volume_name"]
    if cloud == "aws":
        handle = "vol-" + name.replace("pvc-", "").replace("-", "")[:17]
    elif cloud == "azure":
        handle = f"{identity['node_resource_group']}/disks/{name}"
    else:
        handle = f"projects/{identity['scope_id']}/zones/{zone}/disks/{name}"
    return _obj("PersistentVolume", _meta(name, annotations=BOUND_BY_CONTROLLER), spec={
        "capacity": {"storage": f"{pvc['request_gi']}Gi"}, "accessModes": ["ReadWriteOnce"],
        "persistentVolumeReclaimPolicy": "Delete", "storageClassName": pvc["storage_class"],
        "claimRef": {"apiVersion": "v1", "kind": "PersistentVolumeClaim", "namespace": pvc["namespace"], "name": pvc["name"]},
        "csi": {"driver": _CSI[cloud], "volumeHandle": handle},
    })


#: What the PV binder writes on a bound claim and volume (kubernetes.io/docs/reference/labels-annotations-taints/,
#: `pv.kubernetes.io/bind-completed` and `pv.kubernetes.io/bound-by-controller`, read 2026-12-04). The binder is
#: outside the D3 controller allowlist, so the seeder writes them: without `bind-completed` the scheduler treats the
#: claim as unbound, and a StatefulSet pod RECREATED by a rollout never schedules (measured by the FEAT-006 contract).
BOUND_BY_CONTROLLER = {"pv.kubernetes.io/bound-by-controller": "yes"}
PVC_BOUND_ANNOTATIONS = {"pv.kubernetes.io/bind-completed": "yes", **BOUND_BY_CONTROLLER}


def pv_status(pvc: dict[str, Any]) -> dict[str, Any]:
    return _obj("PersistentVolume", _meta(pvc["volume_name"]), status={"phase": "Bound"})


def pvc_object(pvc: dict[str, Any], labels: dict[str, str]) -> dict[str, Any]:
    return _obj("PersistentVolumeClaim", _meta(pvc["name"], pvc["namespace"], labels or None, PVC_BOUND_ANNOTATIONS), spec={
        "accessModes": ["ReadWriteOnce"], "storageClassName": pvc["storage_class"], "volumeName": pvc["volume_name"],
        "resources": {"requests": {"storage": f"{pvc['request_gi']}Gi"}},
    })


def pvc_status(pvc: dict[str, Any]) -> dict[str, Any]:
    return _obj("PersistentVolumeClaim", _meta(pvc["name"], pvc["namespace"]), status={
        "phase": "Bound", "accessModes": ["ReadWriteOnce"], "capacity": {"storage": f"{pvc['request_gi']}Gi"}})


# --- autoscaling, disruption, events ---------------------------------------------------------------
def hpa_object(hpa: dict[str, Any], target: dict[str, Any]) -> dict[str, Any]:
    return _obj("HorizontalPodAutoscaler", _meta(hpa["name"], hpa["namespace"]), spec={
        "scaleTargetRef": {"apiVersion": API_VERSION[target["kind"]], "kind": target["kind"], "name": target["name"]},
        "minReplicas": hpa["min_replicas"], "maxReplicas": hpa["max_replicas"],
        "metrics": [{"type": "Resource", "resource": {"name": "cpu", "target": {
            "type": "Utilization", "averageUtilization": hpa["cpu_target_percent"]}}}],
    })


def hpa_status(hpa: dict[str, Any]) -> dict[str, Any]:
    return _obj("HorizontalPodAutoscaler", _meta(hpa["name"], hpa["namespace"]), status={
        "currentReplicas": hpa["current_replicas"], "desiredReplicas": hpa["desired_replicas"],
        "currentMetrics": [{"type": "Resource", "resource": {"name": "cpu", "current": {
            "averageUtilization": hpa["current_cpu_percent"]}}}],
    })


def pdb_object(pdb: dict[str, Any], target: dict[str, Any]) -> dict[str, Any]:
    return _obj("PodDisruptionBudget", _meta(pdb["name"], pdb["namespace"]), spec={
        "minAvailable": pdb["min_available"], "selector": {"matchLabels": selector(target)}})


def vpa_object(vpa: dict[str, Any], target: dict[str, Any]) -> dict[str, Any]:
    return _obj("VerticalPodAutoscaler", _meta(vpa["name"], vpa["namespace"]), spec={
        "targetRef": {"apiVersion": API_VERSION[target["kind"]], "kind": target["kind"], "name": target["name"]},
        "updatePolicy": {"updateMode": vpa["update_mode"]},
    })


def vpa_status(vpa: dict[str, Any], as_of: str) -> dict[str, Any]:
    recs = [{
        "containerName": r["container"],
        "target": {"cpu": f"{r['target_cpu_m']}m", "memory": f"{r['target_mem_mi']}Mi"},
        "lowerBound": {"cpu": f"{r['lower_cpu_m']}m", "memory": f"{r['lower_mem_mi']}Mi"},
        "upperBound": {"cpu": f"{r['upper_cpu_m']}m", "memory": f"{r['upper_mem_mi']}Mi"},
        "uncappedTarget": {"cpu": f"{r['uncapped_cpu_m']}m", "memory": f"{r['uncapped_mem_mi']}Mi"},
    } for r in vpa["recommendations"]]
    conditions = [{"type": t, "status": s, "reason": reason, "lastTransitionTime": as_of} for t, s, reason in vpa["conditions"]]
    status: dict[str, Any] = {"conditions": conditions}
    if recs:
        status["recommendation"] = {"containerRecommendations": recs}
    return _obj("VerticalPodAutoscaler", _meta(vpa["name"], vpa["namespace"]), status=status)


def event_name(ev: dict[str, Any]) -> str:
    """The object name of a seeded event (stable: the involved object's name + the event uid)."""
    return f"{ev['involved_name']}.{ev['uid'].replace('-', '')[:16]}"


def event_object(ev: dict[str, Any], involved_api_version: str, involved_uid: str, involved_namespace: str | None) -> dict[str, Any]:
    name = event_name(ev)
    involved: dict[str, Any] = {"apiVersion": involved_api_version, "kind": ev["involved_kind"],
                                "name": ev["involved_name"], "uid": involved_uid}
    if involved_namespace:
        involved["namespace"] = involved_namespace
    # Events about cluster-scoped objects (Node) live in ``default``, as the kubelet records them.
    return _obj("Event", _meta(name, ev["namespace"] or "default"), involvedObject=involved, reason=ev["reason"],
                message=ev["message"], type=ev["event_type"], count=ev["count"], firstTimestamp=ev["created_at"],
                lastTimestamp=ev["created_at"], source={"component": ev["reporting_controller"]},
                reportingComponent=ev["reporting_controller"])
