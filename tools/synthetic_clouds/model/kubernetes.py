"""Cluster content: what runs INSIDE one managed Kubernetes cluster of the estate.

The estate knows a cluster only as a billed resource (``eks_cluster`` / ``aks_cluster`` /
``gke_cluster``). The content below is derived from that resource by
``generate.k8s_content.build_cluster_content`` and is NEVER a field of ``CanonicalEstate``, so the
estate hash and every existing golden stay where they are.

Every dataclass is frozen and holds only tuples, strings, numbers: the bundle built from it is
byte-identical for the same inputs. Maps are stored as sorted ``tuple[tuple[str, str], ...]``.
Times are ISO-8601 UTC strings: no ``datetime.now`` anywhere (``as_of`` is a parameter).

Which fields are cloud facts (documented or observed) and which are simulator-internal sizing is
declared in ``specs/k8s-cluster/cluster-content.<cloud>.contract.json``.
"""
from __future__ import annotations

from dataclasses import dataclass

Pairs = tuple[tuple[str, str], ...]

CATEGORY_OVERSIZED = "oversized"
CATEGORY_RIGHTSIZED = "rightsized"
CATEGORY_UNDERSIZED = "undersized"
CATEGORY_NEW = "new"
CATEGORIES = (CATEGORY_OVERSIZED, CATEGORY_RIGHTSIZED, CATEGORY_UNDERSIZED, CATEGORY_NEW)

KIND_DEPLOYMENT = "Deployment"
KIND_STATEFULSET = "StatefulSet"
KIND_DAEMONSET = "DaemonSet"
KIND_CRONJOB = "CronJob"
WORKLOAD_KINDS = (KIND_DEPLOYMENT, KIND_STATEFULSET, KIND_DAEMONSET, KIND_CRONJOB)


@dataclass(slots=True, frozen=True)
class ContainerSpec:
    """One container: requests and limits in millicores / MiB."""

    name: str
    image: str
    cpu_request_m: int
    cpu_limit_m: int | None
    mem_request_mi: int
    mem_limit_mi: int | None


@dataclass(slots=True, frozen=True)
class UtilizationProfile:
    """How much of its request a workload really uses (drives ``usage_at``).

    ``cpu_ratio`` / ``mem_ratio`` are the MEAN usage over the request (always <= 1);
    ``peak_factor`` scales the daily peak (undersized workloads peak above their request).
    """

    category: str
    cpu_ratio: float
    mem_ratio: float
    peak_factor: float


@dataclass(slots=True, frozen=True)
class WorkloadSpec:
    """A Deployment, StatefulSet, DaemonSet or CronJob and its pod template."""

    uid: str
    kind: str
    namespace: str
    name: str
    replicas: int
    labels: Pairs
    pod_labels: Pairs
    containers: tuple[ContainerSpec, ...]
    profile: UtilizationProfile
    created_at: str
    system: bool
    schedule: str | None = None  # CronJob only
    service_name: str | None = None  # StatefulSet only
    pvc_template: str | None = None  # StatefulSet only: volumeClaimTemplate name


@dataclass(slots=True, frozen=True)
class ReplicaSetSpec:
    """The ReplicaSet a Deployment owns (controller=true owner of its pods)."""

    uid: str
    name: str
    namespace: str
    deployment_uid: str
    pod_template_hash: str
    replicas: int


@dataclass(slots=True, frozen=True)
class JobSpec:
    """The Job a CronJob created (controller=true owner of the CronJob's pod)."""

    uid: str
    name: str
    namespace: str
    cronjob_uid: str
    created_at: str


@dataclass(slots=True, frozen=True)
class OwnerRef:
    api_version: str
    kind: str
    name: str
    uid: str
    controller: bool = True


@dataclass(slots=True, frozen=True)
class PodSpec:
    uid: str
    name: str
    namespace: str
    workload_uid: str
    owner: OwnerRef
    node_name: str
    labels: Pairs
    containers: tuple[ContainerSpec, ...]
    phase: str
    created_at: str
    pvc_name: str | None = None


@dataclass(slots=True, frozen=True)
class NamespaceSpec:
    name: str
    uid: str
    labels: Pairs
    system: bool


@dataclass(slots=True, frozen=True)
class NodeSpec:
    """A node as the kubelet registers it (capacity/allocatable in the Node's own units)."""

    name: str
    uid: str
    provider_id: str
    instance_type: str
    zone: str
    region: str
    labels: Pairs
    annotations: Pairs
    taints: tuple[tuple[str, str, str], ...]  # (key, value, effect)
    capacity: Pairs
    allocatable: Pairs
    internal_ip: str
    created_at: str
    origin: str  # managed-pool | karpenter
    pool: str  # node group / agent pool / node pool name, or the NodePool for karpenter nodes
    nodeclaim: str | None
    billed_hours_on_as_of_day: float


@dataclass(slots=True, frozen=True)
class NodePoolSpec:
    """A Karpenter NodePool with a NodeClass of the cloud's own kind (faithful, not KWOK)."""

    name: str
    uid: str
    node_class_kind: str
    node_class_group: str
    node_class_name: str
    requirements: tuple[tuple[str, str, tuple[str, ...]], ...]
    limits: Pairs
    labels: Pairs
    created_at: str
    nodes: int
    resources: Pairs
    conditions: tuple[tuple[str, str, str], ...]  # (type, status, reason)


@dataclass(slots=True, frozen=True)
class NodeClassSpec:
    kind: str
    group: str
    version: str
    name: str
    uid: str
    spec: Pairs
    created_at: str
    conditions: tuple[tuple[str, str, str], ...]


@dataclass(slots=True, frozen=True)
class NodeClaimSpec:
    name: str
    uid: str
    nodepool: str
    node_name: str
    provider_id: str
    instance_type: str
    zone: str
    labels: Pairs
    capacity: Pairs
    allocatable: Pairs
    created_at: str
    conditions: tuple[tuple[str, str], ...]  # (type, status)


@dataclass(slots=True, frozen=True)
class PvcSpec:
    uid: str
    name: str
    namespace: str
    storage_class: str
    request_gi: int
    workload_uid: str
    volume_name: str


@dataclass(slots=True, frozen=True)
class HpaSpec:
    """autoscaling/v2 HorizontalPodAutoscaler. Status is seeded, never computed."""

    uid: str
    name: str
    namespace: str
    target_uid: str
    min_replicas: int
    max_replicas: int
    cpu_target_percent: int
    current_replicas: int
    desired_replicas: int
    current_cpu_percent: int


@dataclass(slots=True, frozen=True)
class PdbSpec:
    uid: str
    name: str
    namespace: str
    target_uid: str
    min_available: int
    current_healthy: int
    expected_pods: int


@dataclass(slots=True, frozen=True)
class VpaRecommendation:
    container: str
    target_cpu_m: int
    lower_cpu_m: int
    upper_cpu_m: int
    uncapped_cpu_m: int
    target_mem_mi: int
    lower_mem_mi: int
    upper_mem_mi: int
    uncapped_mem_mi: int


@dataclass(slots=True, frozen=True)
class VpaSpec:
    """autoscaling.k8s.io/v1 VerticalPodAutoscaler in ``Off`` mode (recommendations only)."""

    uid: str
    name: str
    namespace: str
    target_uid: str
    update_mode: str
    recommendations: tuple[VpaRecommendation, ...]
    conditions: tuple[tuple[str, str, str], ...]  # (type, status, reason)


@dataclass(slots=True, frozen=True)
class EventSpec:
    uid: str
    namespace: str
    reason: str
    message: str
    event_type: str
    involved_kind: str
    involved_name: str
    involved_uid: str
    reporting_controller: str
    created_at: str
    count: int


@dataclass(slots=True, frozen=True)
class CostDay:
    """One billed day of the cluster: node-hours x the catalog unit price = the billed cost."""

    day: str
    node_hours: str
    unit_price: str
    billed_cost: str


@dataclass(slots=True, frozen=True)
class ClusterIdentity:
    cloud: str  # aws | azure | gcp
    resource_uuid: str
    name: str
    scope_id: str  # account id / subscription scope / project id as the estate carries it
    native_scope: str  # the id the cloud publishes for the scope
    region: str
    kubernetes_version: str
    cluster_id: str  # ARN | ARM id | selfLink-style path
    node_resource_group: str | None  # AKS only: MC_<rg>_<cluster>_<region>
    resource_group: str | None  # AKS only


@dataclass(slots=True, frozen=True)
class ClusterContent:
    identity: ClusterIdentity
    as_of: str
    seed: int
    namespaces: tuple[NamespaceSpec, ...]
    workloads: tuple[WorkloadSpec, ...]
    replicasets: tuple[ReplicaSetSpec, ...]
    jobs: tuple[JobSpec, ...]
    pods: tuple[PodSpec, ...]
    nodes: tuple[NodeSpec, ...]
    nodepools: tuple[NodePoolSpec, ...]
    nodeclasses: tuple[NodeClassSpec, ...]
    nodeclaims: tuple[NodeClaimSpec, ...]
    pvcs: tuple[PvcSpec, ...]
    hpas: tuple[HpaSpec, ...]
    pdbs: tuple[PdbSpec, ...]
    vpas: tuple[VpaSpec, ...]
    events: tuple[EventSpec, ...]
    cost_days: tuple[CostDay, ...]
    unit_price_usd_per_node_hour: str
    control_plane_fee_usd_per_day: str
