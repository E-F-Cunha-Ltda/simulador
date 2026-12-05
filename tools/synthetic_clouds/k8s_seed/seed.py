"""Seed one kwok cluster from a FEAT-001 bundle: ordered phases, server-side apply, parallel inside a phase.

Order (each phase needs the real uids of the one before): CRDs (wait ``Established``) -> namespaces and their
``default`` ServiceAccount -> captured system objects -> Nodes (+status) -> owners (Deployment, StatefulSet,
DaemonSet, CronJob, add-ons) -> ReplicaSets and Jobs -> PV/PVC (+status) -> Pods (``spec.nodeName`` set, the
scheduler is bypassed) -> HPA (+status), PDB, VPA (+status), Events.

A change is counted when the object did not exist or its ``resourceVersion`` moved: a server-side apply of an
identical configuration is a no-op and keeps the ``resourceVersion``, so a second run reports 0 changes.
Usage annotations are NOT written here: ``tick`` owns them under its own field manager (``sim-tick``).
"""
from __future__ import annotations

import json
import time
from collections import Counter
from collections.abc import Callable, Iterable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from tools.synthetic_clouds.k8s_seed import manifests as m
from tools.synthetic_clouds.k8s_seed.addons import ADDON_NAMESPACES, addon_objects, place_addon_pods
from tools.synthetic_clouds.k8s_seed.client import FIELD_MANAGER, KubeClient

TICK_FIELD_MANAGER = "sim-tick"
FIXTURES = Path(__file__).resolve().parents[1] / "k8s_content" / "fixtures"
CRDS = Path(__file__).resolve().parents[3] / "deploy" / "k8s-kwok" / "crds"
GOLDILOCKS_LABEL = "goldilocks.fairwinds.com/enabled"  # https://goldilocks.docs.fairwinds.com/installation/ (2026-12-04)
#: Events about Karpenter objects are seeded with them (FEAT-003, ``k8s_seed/karpenter.py``), not here.
DEFERRED_EVENT_KINDS = frozenset({"NodeClaim", "NodePool"})
_INVOLVED_API = {"Pod": "v1", "Node": "v1", "PersistentVolumeClaim": "v1", **m.API_VERSION}


@dataclass
class Item:
    kind: str
    obj: dict[str, Any]
    status: dict[str, Any] | None = None

    @property
    def key(self) -> tuple[str, str, str]:
        meta = self.obj["metadata"]
        return self.kind, meta.get("namespace", ""), meta["name"]


@dataclass
class Report:
    created: Counter[str] = field(default_factory=Counter)
    changed: Counter[str] = field(default_factory=Counter)
    unchanged: Counter[str] = field(default_factory=Counter)
    deleted: Counter[str] = field(default_factory=Counter)
    changed_objects: list[str] = field(default_factory=list)

    @property
    def changes(self) -> int:
        return sum(self.created.values()) + sum(self.changed.values()) + sum(self.deleted.values())

    def as_dict(self) -> dict[str, Any]:
        return {"changes": self.changes, "created": dict(sorted(self.created.items())),
                "changed": dict(sorted(self.changed.items())), "unchanged": dict(sorted(self.unchanged.items())),
                "deleted": dict(sorted(self.deleted.items())), "changed_objects": sorted(self.changed_objects)}


def _own_entries(obj: dict[str, Any], manager: str = FIELD_MANAGER) -> list[tuple[str, str, str]]:
    """The managedFields entries of ``manager``: a no-op apply leaves them (and their ``time``) untouched.

    The resourceVersion is not used: KWOK, the controllers and the tick also write the same objects, so a
    moved resourceVersion does not mean the SEEDER changed anything.
    """
    return sorted((str(f.get("subresource", "")), str(f.get("time", "")), json.dumps(f.get("fieldsV1"), sort_keys=True))
                  for f in (obj.get("metadata") or {}).get("managedFields") or []
                  if f.get("manager") == manager and f.get("operation") == "Apply")


def load_bundle(path: Path) -> dict[str, Any]:
    bundle: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    return bundle


def crd_files(cloud: str, crd_dir: Path = CRDS, *, karpenter: bool = False, lab: bool = False) -> list[Path]:
    """``common`` + the cloud's served CRDs; ``karpenter-runtime`` (NodeOverlay, CapacityBuffer: the controller
    fails without them) when Karpenter runs; ``lab`` (KWOKNodeClass) for the ``kwok-lab`` pool."""
    files = sorted((crd_dir / "common").glob("*.json")) + sorted((crd_dir / cloud).glob("*.json"))
    if karpenter:
        files += sorted((crd_dir / "karpenter-runtime").glob("*.json"))
    if lab:
        files += sorted((crd_dir / "lab").glob("*.json"))
    return files


def with_addons(bundle: dict[str, Any]) -> dict[str, list[dict[str, Any]]]:
    """The bundle's workloads, ReplicaSets and pods plus the add-on ones (placed on the bundle's nodes)."""
    content = bundle["content"]
    extra = addon_objects(bundle)
    return {"workloads": content["workloads"] + extra["workloads"],
            "replicasets": content["replicasets"] + extra["replicasets"],
            "pods": content["pods"] + place_addon_pods(bundle, extra["pods"])}


class Seeder:
    def __init__(self, client: KubeClient, bundle: dict[str, Any], *, workers: int = 16, crd_dir: Path = CRDS,
                 fixtures_dir: Path = FIXTURES, crd_timeout: float = 60.0, karpenter: bool = False,
                 lab: bool = True) -> None:
        self.client = client
        self.bundle = bundle
        self.cloud = bundle["cloud"]
        self.content = bundle["content"]
        self.workers = workers
        self.crd_dir = crd_dir
        self.fixtures_dir = fixtures_dir
        self.crd_timeout = crd_timeout
        self.karpenter = karpenter
        self.lab = lab and karpenter
        self.report = Report()
        self.uids: dict[str, str] = {}  # bundle uid -> real uid
        self.desired: set[tuple[str, str, str]] = set()
        self.rolling: set[str] = set()  # StatefulSet uids already written RollingUpdate
        full = with_addons(bundle)
        self.workloads = full["workloads"]
        self.replicasets = full["replicasets"]
        self.pods = full["pods"]
        self.by_uid = {w["uid"]: w for w in self.workloads}
        self.workload_by_key = {(w["kind"], w["namespace"], w["name"]): w for w in self.workloads}
        self.pod_by_key = {("Pod", p["namespace"], p["name"]): p for p in self.pods}
        self.rs_by_uid = {r["uid"]: r for r in self.replicasets}

    # -- apply -----------------------------------------------------------------------------------
    def _apply_one(self, item: Item) -> tuple[Item, dict[str, Any], str]:
        res = m.R[item.kind]
        meta = item.obj["metadata"]
        before = self.client.get(res, meta.get("namespace"), meta["name"])
        after = self.client.apply(res, item.obj)
        if item.status is not None:
            after = self.client.apply(res, item.status, subresource="status")
        if before is None:
            outcome = "created"
        elif _own_entries(before) != _own_entries(after):
            outcome = "changed"
        else:
            outcome = "unchanged"
        return item, after, outcome

    def apply(self, items: Iterable[Item]) -> list[tuple[Item, dict[str, Any]]]:
        batch = list(items)
        with ThreadPoolExecutor(max_workers=self.workers) as pool:
            results = list(pool.map(self._apply_one, batch))
        out = []
        for item, after, outcome in results:
            getattr(self.report, outcome)[item.kind] += 1
            if outcome == "changed":
                self.report.changed_objects.append("/".join(item.key))
            self.desired.add(item.key)
            out.append((item, after))
        return out

    # -- phases ----------------------------------------------------------------------------------
    def crds(self) -> None:
        items = [Item("CustomResourceDefinition", json.loads(p.read_text(encoding="utf-8"))) for p in crd_files(self.cloud, self.crd_dir, karpenter=self.karpenter, lab=self.lab)]
        self.apply(items)
        deadline = time.monotonic() + self.crd_timeout
        pending = {i.obj["metadata"]["name"] for i in items}
        while pending:
            for name in sorted(pending):
                crd = self.client.get(m.R["CustomResourceDefinition"], None, name) or {}
                conds = (crd.get("status") or {}).get("conditions") or []
                if any(c.get("type") == "Established" and c.get("status") == "True" for c in conds):
                    pending.discard(name)
            if pending:
                if time.monotonic() > deadline:
                    raise TimeoutError(f"CRDs not Established: {sorted(pending)}")
                time.sleep(0.5)

    def namespaces(self) -> None:
        vpa_namespaces = {v["namespace"] for v in self.content["vpas"]}
        names = [n["name"] for n in self.content["namespaces"]] + list(ADDON_NAMESPACES[self.cloud])
        labels_by_ns = {n["name"]: dict(n["labels"]) for n in self.content["namespaces"]}
        items = []
        for name in dict.fromkeys(names):
            labels = labels_by_ns.get(name, {"kubernetes.io/metadata.name": name})
            if name in vpa_namespaces:
                labels = {**labels, GOLDILOCKS_LABEL: "true"}
            items.append(Item("Namespace", m._obj("Namespace", m._meta(name, labels=labels))))
        self.apply(items)
        self.apply(Item("ServiceAccount", m._obj("ServiceAccount", m._meta("default", name))) for name in dict.fromkeys(names))

    def system(self) -> None:
        system = json.loads((self.fixtures_dir / self.cloud / "system.json").read_text(encoding="utf-8"))
        items = []
        for key, kind in (("storageclasses", "StorageClass"), ("csidrivers", "CSIDriver"),
                          ("priorityclasses", "PriorityClass"), ("services", "Service")):
            for obj in system[key]:
                meta = obj["metadata"]
                if kind == "Service" and (meta["namespace"], meta["name"]) in m.HARNESS_SERVICES:
                    continue
                items.append(Item(kind, obj))
        self.apply(items)

    def nodes(self) -> None:
        version = self.content["identity"]["kubernetes_version"]
        version = version if version.startswith("v") else "v" + version
        self.apply(Item("Node", m.node_object(n), m.node_status(n, version)) for n in self.content["nodes"])

    def _sts_revision(self, w: dict[str, Any]) -> str | None:
        current = self.client.get(m.R["StatefulSet"], w["namespace"], w["name"])
        revision = ((current or {}).get("status") or {}).get("updateRevision")
        # The pod label ``controller-revision-hash`` carries the FULL ControllerRevision name
        # (``<set>-<hash>``), measured on a controller-created pod (kwok-eks, 2026-12-04).
        return str(revision) if revision else None

    def _sts_labelled(self, w: dict[str, Any], revision: str) -> bool:
        """Whether every seeded pod of the StatefulSet already carries ``revision`` (safe to roll)."""
        for pod in self.pods:
            if pod["workload_uid"] != w["uid"]:
                continue
            got = self.client.get(m.R["Pod"], pod["namespace"], pod["name"]) or {}
            if ((got.get("metadata") or {}).get("labels") or {}).get("controller-revision-hash") != revision:
                return False
        return True

    def _statefulsets(self, revisions: dict[str, str | None], rolling: set[str]) -> list[Item]:
        pvc_by_workload = {p["workload_uid"]: p for p in self.content["pvcs"]}
        return [Item("StatefulSet", m.workload_object(w, pvc=pvc_by_workload.get(w["uid"]),
                                                       sts_revision=revisions.get(w["uid"]) if w["uid"] in rolling else None))
                for w in self.workloads if w["kind"] == "StatefulSet"]

    def owners(self) -> dict[str, str | None]:
        """Owners first. A StatefulSet is written ``RollingUpdate`` only once its pods carry the revision label:
        rolling while a pod lacks it makes the controller DELETE the seeded pod (measured 2026-12-04)."""
        revisions = {w["uid"]: self._sts_revision(w) for w in self.workloads if w["kind"] == "StatefulSet"}
        self.rolling = {uid for uid, rev in revisions.items() if rev and self._sts_labelled(self.by_uid[uid], rev)}
        items = [Item(w["kind"], m.workload_object(w)) for w in self.workloads if w["kind"] != "StatefulSet"]
        items += self._statefulsets(revisions, self.rolling)
        for item, after in self.apply(items):
            self.uids[self.workload_by_key[item.key]["uid"]] = after["metadata"]["uid"]
        return revisions

    def roll_statefulsets(self, revisions: dict[str, str | None]) -> None:
        """After the pods carry the revision label, switch the StatefulSets that were held on ``OnDelete``."""
        ready = {uid for uid, rev in revisions.items() if rev} - self.rolling
        if ready:
            self.apply(i for i in self._statefulsets(revisions, ready | self.rolling)
                       if self.workload_by_key[i.key]["uid"] in ready)

    def children(self) -> None:
        items = [Item("ReplicaSet", m.replicaset_object(rs, self.by_uid[rs["deployment_uid"]], self.uids[rs["deployment_uid"]]))
                 for rs in self.replicasets]
        jobs = self.content["jobs"]
        items += [Item("Job", m.job_object(j, self.by_uid[j["cronjob_uid"]], self.uids[j["cronjob_uid"]]), m.job_status(j))
                  for j in jobs]
        bundle_uid = {("ReplicaSet", rs["namespace"], rs["name"]): rs["uid"] for rs in self.replicasets}
        bundle_uid.update({("Job", j["namespace"], j["name"]): j["uid"] for j in jobs})
        for item, after in self.apply(items):
            self.uids[bundle_uid[item.key]] = after["metadata"]["uid"]

    def storage(self) -> None:
        identity = self.content["identity"]
        pod_zone = {n["name"]: n["zone"] for n in self.content["nodes"]}
        zone_by_pvc = {p["pvc_name"]: pod_zone[p["node_name"]] for p in self.pods if p.get("pvc_name")}
        pvcs = self.content["pvcs"]
        self.apply(Item("PersistentVolume", m.pv_object(self.cloud, p, identity, zone_by_pvc.get(p["name"], "")), m.pv_status(p))
                   for p in pvcs)
        items = []
        for p in pvcs:
            labels = m.selector(self.by_uid[p["workload_uid"]]) if p["workload_uid"] in self.by_uid else {}
            items.append(Item("PersistentVolumeClaim", m.pvc_object(p, labels), m.pvc_status(p)))
        self.apply(items)

    def pods_phase(self, revisions: dict[str, str | None]) -> None:
        jobs = {j["uid"]: j for j in self.content["jobs"]}
        pvcs = {p["name"]: p for p in self.content["pvcs"]}
        items = []
        for pod in self.pods:
            w = self.by_uid[pod["workload_uid"]]
            owner = pod["owner"]
            real_owner = self.uids[owner["uid"]]
            extra = m.owner_labels(w, pod, revisions.get(w["uid"]))
            if owner["kind"] == "Job":
                extra.update(m.job_pod_labels(jobs[owner["uid"]], real_owner))
            if owner["kind"] == "ReplicaSet":
                extra["pod-template-hash"] = self.rs_by_uid[owner["uid"]]["pod_template_hash"]
            obj = m.pod_object(pod, w, owner["kind"], owner["name"], real_owner, extra_labels=extra,
                               pvc=pvcs.get(pod.get("pvc_name") or ""))
            items.append(Item("Pod", obj))
        for item, after in self.apply(items):
            self.uids[self.pod_by_key[item.key]["uid"]] = after["metadata"]["uid"]

    def policies(self) -> None:
        c = self.content
        items = [Item("HorizontalPodAutoscaler", m.hpa_object(h, self.by_uid[h["target_uid"]]), m.hpa_status(h)) for h in c["hpas"]]
        items += [Item("PodDisruptionBudget", m.pdb_object(p, self.by_uid[p["target_uid"]])) for p in c["pdbs"]]
        items += [Item("VerticalPodAutoscaler", m.vpa_object(v, self.by_uid[v["target_uid"]]), m.vpa_status(v, c["as_of"]))
                  for v in c["vpas"]]
        self.apply(items)
        node_uids = self._node_uids()
        events = []
        for ev in c["events"]:
            kind = ev["involved_kind"]
            if kind in DEFERRED_EVENT_KINDS:
                continue
            real = node_uids.get(ev["involved_name"]) if kind == "Node" else self.uids.get(ev["involved_uid"])
            if real is None:
                continue
            events.append(Item("Event", m.event_object(ev, _INVOLVED_API.get(kind, "v1"), real,
                                                       None if kind == "Node" else ev["namespace"])))
        self.apply(events)

    def _node_uids(self) -> dict[str, str]:
        out = {}
        for n in self.content["nodes"]:
            got = self.client.get(m.R["Node"], None, n["name"])
            if got:
                out[n["name"]] = got["metadata"]["uid"]
        return out

    def karpenter_phase(self) -> None:
        """Fidelity NodeClass/NodePool/NodeClaim with status (+ ``kwok-lab``), the Service ``karpenter`` and the
        Karpenter events. Runs after the pods: NodeClaims point at seeded Nodes, events at real uids."""
        from tools.synthetic_clouds.k8s_seed import karpenter as k

        c = self.content
        cluster = c["identity"]["name"]
        self.apply(k.nodeclass_item(self.cloud, nc, cluster) for nc in c["nodeclasses"])
        pools = {np["name"]: np for np in c["nodepools"]}
        for item, after in self.apply(k.nodepool_item(np) for np in c["nodepools"]):
            self.uids[pools[item.key[2]]["uid"]] = after["metadata"]["uid"]
        if self.lab:
            self.apply(k.lab_items())
        claims = {cl["name"]: cl for cl in c["nodeclaims"]}
        built = (k.nodeclaim_item(self.bundle, cl, pools[cl["nodepool"]], self.uids[pools[cl["nodepool"]]["uid"]])
                 for cl in claims.values())
        for item, after in self.apply(built):
            self.uids[claims[item.key[2]]["uid"]] = after["metadata"]["uid"]
        service = k.service_object(self.cloud)
        if service is not None:
            self.apply([Item("Service", service)])
        self.apply([Item("Event", m.event_object(ev, "karpenter.sh/v1", self.uids[ev["involved_uid"]], None))
                    for ev in c["events"] if ev["involved_kind"] in DEFERRED_EVENT_KINDS and ev["involved_uid"] in self.uids])

    def prune(self) -> None:
        for kind in m.PRUNABLE:
            res = m.R[kind]
            for obj in self.client.list(res):
                meta = obj["metadata"]
                managers = {(f.get("manager"), f.get("operation")) for f in meta.get("managedFields") or []}
                if (FIELD_MANAGER, "Apply") not in managers:
                    continue
                key = (kind, meta.get("namespace", ""), meta["name"])
                if key in self.desired:
                    continue
                if self.client.delete(res, meta.get("namespace"), meta["name"]):
                    self.report.deleted[kind] += 1

    def run(self, *, prune: bool = False, phases: Callable[[str], None] | None = None) -> Report:
        steps: list[tuple[str, Callable[[], Any]]] = [
            ("crds", self.crds), ("namespaces", self.namespaces), ("system", self.system), ("nodes", self.nodes)]
        for name, step in steps:
            step()
            if phases:
                phases(name)
        revisions = self.owners()
        self.children()
        self.storage()
        self.pods_phase(revisions)
        self.roll_statefulsets(revisions)
        self.policies()
        if self.karpenter:
            self.karpenter_phase()
        if prune:
            self.prune()
        return self.report


# --- usage tick -------------------------------------------------------------------------------------
def _container_spec(c: dict[str, Any]) -> Any:
    from tools.synthetic_clouds.model.kubernetes import ContainerSpec

    return ContainerSpec(**{k: v for k, v in c.items() if k != "ports"})  # ``ports``: add-on pod port only


def _workload_spec(w: dict[str, Any]) -> Any:
    from tools.synthetic_clouds.model.kubernetes import UtilizationProfile, WorkloadSpec

    data = {k: v for k, v in w.items() if k != "addon"}
    data["labels"] = tuple(tuple(x) for x in w["labels"])
    data["pod_labels"] = tuple(tuple(x) for x in w["pod_labels"])
    data["containers"] = tuple(_container_spec(c) for c in w["containers"])
    data["profile"] = UtilizationProfile(**w["profile"])
    return WorkloadSpec(**data)


def expected_usage(bundle: dict[str, Any], at: datetime) -> dict[tuple[str, str], dict[str, tuple[int, int]]]:
    """``usage_at`` for every pod and container of the bundle (and the add-ons) at ``at``."""
    from tools.synthetic_clouds.generate.k8s_content import usage_at

    full = with_addons(bundle)
    specs = {w["uid"]: _workload_spec(w) for w in full["workloads"]}
    out: dict[tuple[str, str], dict[str, tuple[int, int]]] = {}
    for pod in full["pods"]:
        w = specs[pod["workload_uid"]]
        out[(pod["namespace"], pod["name"])] = {
            c["name"]: usage_at(w, _container_spec(c), at, pod["uid"]) for c in pod["containers"]}
    return out


def tick(client: KubeClient, bundle: dict[str, Any], at: datetime, *, workers: int = 16) -> Report:
    report = Report()
    usage = expected_usage(bundle, at)
    pods = {(p["namespace"], p["name"]): p for p in with_addons(bundle)["pods"]}

    def one(key: tuple[str, str]) -> str:
        pod = pods[key]
        annotations = m.usage_annotations(pod, usage[key])
        obj = {"apiVersion": "v1", "kind": "Pod", "metadata": {"name": key[1], "namespace": key[0], "annotations": annotations}}
        before = client.get(m.R["Pod"], key[0], key[1])
        if before is None:
            return "missing"
        after = client.apply(m.R["Pod"], obj, field_manager=TICK_FIELD_MANAGER)
        return "unchanged" if _own_entries(before, TICK_FIELD_MANAGER) == _own_entries(after, TICK_FIELD_MANAGER) else "changed"

    with ThreadPoolExecutor(max_workers=workers) as pool:
        for outcome in pool.map(one, sorted(pods)):
            if outcome == "missing":
                report.deleted["Pod(missing)"] += 1
            else:
                getattr(report, outcome)["Pod"] += 1
        for outcome in pool.map(lambda ev: _restamp_event(client, ev, bundle, at), bundle["content"]["events"]):
            if outcome != "missing":  # an event not seeded yet (Karpenter phase) is not the tick's to report
                getattr(report, outcome)["Event"] += 1
    return report


def event_stamp(event: dict[str, Any], as_of: str, at: datetime) -> str:
    """The event's timestamp on the clock of the tick: ``at - (as_of - created_at)``, deterministic from ``at``.

    FEAT-006 (user decision B, 2026-12-04): CloudPilot shows the events of the last hour of the WALL clock
    (cluster_api.EVENT_WINDOW_SECONDS), and the seeded events carry the estate's clock (<= as_of), so none showed. The
    tick moves the estate timeline to the tick instant, keeping every event's age: what the estate recorded in the
    hour before ``as_of`` is what the panel shows in the hour before the tick, with the bundle's reason, object and
    count (the dedupe of the product is unchanged).
    """
    age = _instant(as_of) - _instant(event["created_at"])
    return (at.astimezone(UTC) - age).strftime("%Y-%m-%dT%H:%M:%SZ")


def _instant(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def _restamp_event(client: KubeClient, event: dict[str, Any], bundle: dict[str, Any], at: datetime) -> str:
    name = m.event_name(event)
    namespace = event["namespace"] or "default"
    before = client.get(m.R["Event"], namespace, name)
    if before is None:
        return "missing"  # e.g. a NodeClaim event before the Karpenter phase seeded it
    stamp = event_stamp(event, bundle["content"]["as_of"], at)
    obj = {"apiVersion": "v1", "kind": "Event", "metadata": {"name": name, "namespace": namespace},
           "firstTimestamp": stamp, "lastTimestamp": stamp}
    after = client.apply(m.R["Event"], obj, field_manager=TICK_FIELD_MANAGER)
    return "unchanged" if _own_entries(before, TICK_FIELD_MANAGER) == _own_entries(after, TICK_FIELD_MANAGER) else "changed"
