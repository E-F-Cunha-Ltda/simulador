"""k8s_seed against a fake apiserver (``http.server``): ordering, uid propagation, SSA bodies, idempotency, prune.

The fake keeps objects in memory, assigns its OWN uids (never the bundle's), bumps ``resourceVersion`` only when
an apply changes the object and keeps a ``managedFields`` entry per manager, like the real server.
"""
from __future__ import annotations

import json
import threading
import urllib.parse
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest

from tools.synthetic_clouds.k8s_content.bundle import build_bundle
from tools.synthetic_clouds.k8s_seed import manifests as m
from tools.synthetic_clouds.k8s_seed.client import APPLY_CONTENT_TYPE, FIELD_MANAGER, KubeClient
from tools.synthetic_clouds.k8s_seed.seed import Seeder, expected_usage, tick, with_addons

AS_OF = "2026-02-10T12:00:00Z"
PLURALS_BY_KIND = {r.kind: r.plural for r in m.R.values()}


class FakeApi:
    def __init__(self) -> None:
        self.objects: dict[tuple[str, str, str], dict[str, Any]] = {}
        self.log: list[tuple[str, str, str, str]] = []  # (method, plural, namespace, name)
        self.bodies: list[tuple[str, dict[str, Any], str]] = []  # (path, body, content-type)
        self.rv = 0
        self.lock = threading.Lock()

    @staticmethod
    def parse(path: str) -> tuple[str, str, str | None, str | None]:
        parts = [urllib.parse.unquote(p) for p in path.split("?")[0].strip("/").split("/")]
        parts = parts[2:] if parts[0] == "api" else parts[3:]
        namespace = ""
        if parts and parts[0] == "namespaces" and len(parts) > 2:
            namespace, parts = parts[1], parts[2:]
        plural = parts[0]
        name = parts[1] if len(parts) > 1 else None
        sub = parts[2] if len(parts) > 2 else None
        return plural, namespace, name, sub

    def _bump(self) -> str:
        self.rv += 1
        return str(self.rv)

    def apply(self, path: str, body: dict[str, Any], manager: str) -> dict[str, Any]:
        plural, ns, name, sub = self.parse(path)
        assert name is not None
        key = (plural, ns, name)
        with self.lock:
            current = self.objects.get(key)
            if current is None:
                assert sub is None, f"status apply before the object exists: {path}"
                current = {"apiVersion": body["apiVersion"], "kind": body["kind"],
                           "metadata": {"name": name, "uid": str(uuid.uuid4()), "resourceVersion": self._bump(),
                                        "managedFields": []}}
                if ns:
                    current["metadata"]["namespace"] = ns
                if plural == "customresourcedefinitions":
                    current["status"] = {"conditions": [{"type": "Established", "status": "True"}]}
                self.objects[key] = current
            before = json.dumps({k: v for k, v in current.items() if k != "metadata"}, sort_keys=True) + json.dumps(
                {k: v for k, v in current["metadata"].items() if k not in ("resourceVersion", "managedFields")}, sort_keys=True)
            meta = body.get("metadata", {})
            for k in ("labels", "annotations", "ownerReferences"):
                if k in meta:
                    current["metadata"][k] = {**current["metadata"].get(k, {}), **meta[k]} if k != "ownerReferences" else meta[k]
            for k, v in body.items():
                if k not in ("apiVersion", "kind", "metadata"):
                    current[k] = v
            after = json.dumps({k: v for k, v in current.items() if k != "metadata"}, sort_keys=True) + json.dumps(
                {k: v for k, v in current["metadata"].items() if k not in ("resourceVersion", "managedFields")}, sort_keys=True)
            if before != after:
                current["metadata"]["resourceVersion"] = self._bump()
                entries = [f for f in current["metadata"]["managedFields"]
                           if not (f["manager"] == manager and f.get("subresource", "") == (sub or ""))]
                entry = {"manager": manager, "operation": "Apply", "time": f"t{self.rv}", "fieldsV1": {"keys": sorted(body)}}
                if sub:
                    entry["subresource"] = sub
                current["metadata"]["managedFields"] = [*entries, entry]
            out: dict[str, Any] = json.loads(json.dumps(current))
            return out


@pytest.fixture
def api() -> Iterator[tuple[FakeApi, str]]:
    fake = FakeApi()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args: Any) -> None:  # silence
            pass

        def _send(self, status: int, body: Any) -> None:
            raw = json.dumps(body).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self) -> None:  # noqa: N802 - http.server API
            assert self.headers["Authorization"] == "Bearer test-token"
            plural, ns, name, _ = fake.parse(self.path)
            fake.log.append(("GET", plural, ns, name or ""))
            if name is None:
                items = [o for (p, n, _), o in fake.objects.items() if p == plural and (not ns or n == ns)]
                return self._send(200, {"items": items, "metadata": {}})
            obj = fake.objects.get((plural, ns, name))
            return self._send(200, obj) if obj else self._send(404, {"kind": "Status", "code": 404})

        def do_PATCH(self) -> None:  # noqa: N802
            query = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            plural, ns, name, _ = fake.parse(self.path)
            fake.log.append(("PATCH", plural, ns, name or ""))
            fake.bodies.append((self.path, body, self.headers["Content-Type"]))
            self._send(200, fake.apply(self.path, body, query["fieldManager"][0]))

        def do_DELETE(self) -> None:  # noqa: N802
            plural, ns, name, _ = fake.parse(self.path)
            fake.log.append(("DELETE", plural, ns, name or ""))
            gone = fake.objects.pop((plural, ns, name or ""), None)
            self._send(200 if gone else 404, {})

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield fake, f"http://127.0.0.1:{server.server_address[1]}"
    finally:
        server.shutdown()


@pytest.fixture(scope="module")
def bundle() -> dict[str, Any]:
    out: dict[str, Any] = json.loads(json.dumps(build_bundle("aws", AS_OF)))
    return out


def _seed(url: str, bundle: dict[str, Any], **kw: Any) -> Any:
    return Seeder(KubeClient(url, "test-token", None), bundle, workers=4, **kw).run()


def test_phases_run_in_dependency_order(api: tuple[FakeApi, str], bundle: dict[str, Any]) -> None:
    fake, url = api
    _seed(url, bundle)
    first: dict[str, int] = {}
    for i, (method, plural, _, _) in enumerate(fake.log):
        if method == "PATCH":
            first.setdefault(plural, i)
    order = ["customresourcedefinitions", "namespaces", "nodes", "deployments", "replicasets", "pods",
             "verticalpodautoscalers", "events"]
    assert [first[p] for p in order] == sorted(first[p] for p in order)
    assert first["jobs"] > first["cronjobs"]
    assert first["persistentvolumeclaims"] < first["pods"]


def test_owner_references_carry_the_real_uids(api: tuple[FakeApi, str], bundle: dict[str, Any]) -> None:
    fake, url = api
    _seed(url, bundle)
    bundle_uids = {x["uid"] for k in ("workloads", "replicasets", "jobs") for x in bundle["content"][k]}
    pods = [o for (p, _, _), o in fake.objects.items() if p == "pods"]
    assert len(pods) == len(with_addons(bundle)["pods"])
    for pod in pods:
        ref = pod["metadata"]["ownerReferences"][0]
        assert ref["uid"] not in bundle_uids
        owner = fake.objects[(PLURALS_BY_KIND[ref["kind"]], pod["metadata"]["namespace"], ref["name"])]
        assert owner["metadata"]["uid"] == ref["uid"]
        assert ref["controller"] is True
    for (p, ns, _), rs in fake.objects.items():
        if p == "replicasets":
            ref = rs["metadata"]["ownerReferences"][0]
            assert fake.objects[("deployments", ns, ref["name"])]["metadata"]["uid"] == ref["uid"]


def test_bodies_are_server_side_apply_with_the_seed_manager(api: tuple[FakeApi, str], bundle: dict[str, Any]) -> None:
    fake, url = api
    _seed(url, bundle)
    assert fake.bodies
    for path, body, ctype in fake.bodies:
        assert ctype == APPLY_CONTENT_TYPE
        assert f"fieldManager={FIELD_MANAGER}" in path and "force=true" in path
        assert {"apiVersion", "kind", "metadata"} <= set(body)
        assert "uid" not in body["metadata"]  # the apiserver assigns uids
    pods = [b for p, b, _ in fake.bodies if "/pods/" in p and not p.split("?")[0].endswith("/status")]
    assert all(b["spec"]["nodeName"] for b in pods)  # the scheduler is bypassed
    rs = next(b for p, b, _ in fake.bodies if "/replicasets/" in p)
    dep = next(b for p, b, _ in fake.bodies if "/deployments/" in p and b["metadata"]["name"] == rs["metadata"]["ownerReferences"][0]["name"])
    hash_ = rs["metadata"]["labels"]["pod-template-hash"]
    expected = json.loads(json.dumps(dep["spec"]["template"]))
    expected["metadata"]["labels"]["pod-template-hash"] = hash_
    assert rs["spec"]["template"] == expected  # adoption: identical template + hash


def test_nodes_are_kwok_managed_with_the_bundle_identity(api: tuple[FakeApi, str], bundle: dict[str, Any]) -> None:
    fake, url = api
    _seed(url, bundle)
    for node in bundle["content"]["nodes"]:
        obj = fake.objects[("nodes", "", node["name"])]
        assert obj["metadata"]["annotations"][m.KWOK_NODE_ANNOTATION] == "fake"
        assert obj["spec"]["providerID"] == node["provider_id"]
        assert obj["status"]["allocatable"] == dict(node["allocatable"])


def test_vpa_status_is_written_through_the_subresource(api: tuple[FakeApi, str], bundle: dict[str, Any]) -> None:
    fake, url = api
    _seed(url, bundle)
    status_paths = [p for p, _, _ in fake.bodies if "/verticalpodautoscalers/" in p and p.split("?")[0].endswith("/status")]
    assert len(status_paths) == len(bundle["content"]["vpas"])
    vpa = bundle["content"]["vpas"][0]
    obj = fake.objects[("verticalpodautoscalers", vpa["namespace"], vpa["name"])]
    assert obj["status"]["conditions"]
    assert obj["status"]["recommendation"]["containerRecommendations"][0]["containerName"] == vpa["recommendations"][0]["container"]


def test_second_run_reports_zero_changes(api: tuple[FakeApi, str], bundle: dict[str, Any]) -> None:
    fake, url = api
    first = _seed(url, bundle)
    assert sum(first.created.values()) > 0
    versions = {k: o["metadata"]["resourceVersion"] for k, o in fake.objects.items()}
    second = _seed(url, bundle)
    assert second.changes == 0, second.as_dict()
    assert versions == {k: o["metadata"]["resourceVersion"] for k, o in fake.objects.items()}


def test_prune_removes_only_objects_of_the_seed_manager(api: tuple[FakeApi, str], bundle: dict[str, Any]) -> None:
    fake, url = api
    _seed(url, bundle)
    stale = {"apiVersion": "v1", "kind": "Pod", "metadata": {"name": "stale", "namespace": "batch"}, "spec": {}}
    foreign = {"apiVersion": "v1", "kind": "Pod", "metadata": {"name": "foreign", "namespace": "batch"}, "spec": {}}
    fake.apply("/api/v1/namespaces/batch/pods/stale", stale, FIELD_MANAGER)
    fake.apply("/api/v1/namespaces/batch/pods/foreign", foreign, "kubectl")
    report = Seeder(KubeClient(url, "test-token", None), bundle, workers=4).run(prune=True)
    assert ("pods", "batch", "stale") not in fake.objects
    assert ("pods", "batch", "foreign") in fake.objects
    assert report.deleted["Pod"] == 1


def test_tick_writes_usage_at_under_its_own_manager(api: tuple[FakeApi, str], bundle: dict[str, Any]) -> None:
    fake, url = api
    client = KubeClient(url, "test-token", None)
    Seeder(client, bundle, workers=4).run()
    at = datetime(2026, 2, 10, 15, 0, tzinfo=UTC)
    report = tick(client, bundle, at, workers=4)
    assert report.changed["Pod"] == len(with_addons(bundle)["pods"])
    usage = expected_usage(bundle, at)
    single = next(p for p in bundle["content"]["pods"] if len(p["containers"]) == 1)
    obj = fake.objects[("pods", single["namespace"], single["name"])]
    cpu, mem = usage[(single["namespace"], single["name"])][single["containers"][0]["name"]]
    assert obj["metadata"]["annotations"][m.USAGE_CPU] == f"{cpu}m"
    assert obj["metadata"]["annotations"][m.USAGE_MEMORY] == f"{mem}Mi"
    multi = next(p for p in bundle["content"]["pods"] if len(p["containers"]) > 1)
    ann = fake.objects[("pods", multi["namespace"], multi["name"])]["metadata"]["annotations"]
    for c in multi["containers"]:
        assert ann[m.USAGE_CPU_CONTAINER + c["name"]] == f"{usage[(multi['namespace'], multi['name'])][c['name']][0]}m"
    assert tick(client, bundle, at, workers=4).changes == 0  # same instant: no change
    managers = {f["manager"] for f in obj["metadata"]["managedFields"]}
    assert managers == {FIELD_MANAGER, "sim-tick"}


def test_karpenter_addon_is_never_seeded_on_aks() -> None:
    aks = json.loads(json.dumps(build_bundle("azure", AS_OF)))
    names = {(w["namespace"], w["name"]) for w in with_addons(aks)["workloads"]}
    assert not any(n == "karpenter" for _, n in names)
    assert ("kube-system", "vpa-recommender") in names and ("goldilocks", "goldilocks-controller") in names
    for cloud in ("aws", "gcp"):
        other = json.loads(json.dumps(build_bundle(cloud, AS_OF)))
        assert any(w["name"] == "karpenter" for w in with_addons(other)["workloads"])


def test_crd_files_exist_for_every_cloud() -> None:
    from tools.synthetic_clouds.k8s_seed.seed import crd_files

    for cloud, kind in (("aws", "ec2nodeclasses"), ("azure", "aksnodeclasses"), ("gcp", "gcenodeclasses")):
        names = {Path(p).name for p in crd_files(cloud)}
        assert "nodepools.karpenter.sh.json" in names and "verticalpodautoscalers.autoscaling.k8s.io.json" in names
        assert any(n.startswith(kind) for n in names)


def test_tick_moves_the_event_timeline_to_the_tick_keeping_every_age() -> None:
    """FEAT-006 decision B: the event stamp is ``at - (as_of - created_at)``, a pure function of the tick instant."""
    from tools.synthetic_clouds.k8s_seed.seed import event_stamp

    as_of = "2026-02-10T12:00:00Z"
    at = datetime(2026, 12, 4, 18, 30, tzinfo=UTC)
    assert event_stamp({"created_at": as_of}, as_of, at) == "2026-12-04T18:30:00Z"
    assert event_stamp({"created_at": "2026-02-10T11:15:00Z"}, as_of, at) == "2026-12-04T17:45:00Z"
    assert event_stamp({"created_at": "2025-07-25T12:00:00Z"}, as_of, at) == "2026-05-18T18:30:00Z"
    assert event_stamp({"created_at": as_of}, as_of, at) == event_stamp({"created_at": as_of}, as_of, at)
