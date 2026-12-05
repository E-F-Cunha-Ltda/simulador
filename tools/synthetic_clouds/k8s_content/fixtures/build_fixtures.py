"""One-off, tracked: derive the sanitized system fixtures and the CRDs from the real captures.

Run by hand when the captures change (they are read-only evidence under ``D:\\Projetos\\_scratch``):

    python -m tools.synthetic_clouds.k8s_content.fixtures.build_fixtures --scratch D:\\Projetos\\_scratch \
        --crd-out deploy/k8s-kwok/crds

Output (committed):
* ``fixtures/<aws|azure|gcp>/system.json``: StorageClasses, CSIDrivers, PriorityClasses and the
  kube-system/monitoring Services captured from the real EKS, AKS and GKE clusters, reduced to
  ``spec`` and the labels that matter. Everything the real cluster generates for itself (uid,
  resourceVersion, timestamps, clusterIP, managedFields, last-applied annotations) is dropped.
* ``deploy/k8s-kwok/crds/<cloud>/*.json``: the Karpenter CRDs as the real clusters serve them
  (``status`` and server-set metadata removed) plus the VerticalPodAutoscaler and KWOK CRDs.

The sanitizer fails the run on anything that looks like an account id, key, token, email or the
private IP of a real resource (``test_k8s_fixture_sanitization.py`` re-checks the committed files).
"""
from __future__ import annotations

import argparse
import json
import re
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent

#: cloud -> (directory under the scratch root, files per kind). Real captures, read-only.
SOURCES: dict[str, dict[str, Any]] = {
    "aws": {
        "base": "sim-k8s-probe/aws/raw/",
        "storageclasses": "k8s-storageclasses.json",
        "csidrivers": "k8s-csidrivers.json",
        "services": "k8s-services.json",
        "priorityclasses": None,
        "crds": ("sim-k8s-probe/aws/raw/k8s-crds-karpenter.json", ("nodepools.karpenter.sh", "nodeclaims.karpenter.sh", "ec2nodeclasses.karpenter.k8s.aws")),
    },
    "azure": {
        "base": "sim-k8s-probe-aks/evidence/",
        "storageclasses": "B-storageclasses.json",
        "csidrivers": "B-csidrivers.json",
        "services": "B-services.json",
        "priorityclasses": None,
        "crds": ("sim-k8s-probe-aks/evidence/B-crds.json", ("nodepools.karpenter.sh", "nodeclaims.karpenter.sh", "aksnodeclasses.karpenter.azure.com")),
    },
    "gcp": {
        "base": "sim-k8s-probe/gcp/B/",
        "storageclasses": "storageclasses.json",
        "csidrivers": "csidrivers.json",
        "services": "services.json",
        "priorityclasses": "priorityclasses.json",
        "crds": ("sim-k8s-probe/gcp/C/crds-karpenter.json", ("nodepools.karpenter.sh", "nodeclaims.karpenter.sh", "gcenodeclasses.karpenter.k8s.gcp")),
    },
}
#: Services that are provisioned by other parts of the simulator (or by the apiserver itself).
SKIP_SERVICES = {("default", "kubernetes"), ("kube-system", "karpenter"), ("monitoring", "prometheus-server"),
                 ("kube-system", "eks-extension-metrics-api")}
BUILTIN_PRIORITY_CLASSES = {"system-cluster-critical", "system-node-critical"}

SERVER_META = ("uid", "resourceVersion", "creationTimestamp", "managedFields", "generation", "selfLink", "ownerReferences",
               "deletionTimestamp", "deletionGracePeriodSeconds", "finalizers")

# --- sanitizer: the same patterns the test applies to the committed files ---------------------
FORBIDDEN = {
    "aws account id": re.compile(r"(?<![\w.-])\d{12}(?![\w.-])"),
    "aws access key": re.compile(r"\b(AKIA|ASIA)[A-Z0-9]{16}\b"),
    "bearer/jwt token": re.compile(r"eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}"),
    "private key": re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    "email": re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}"),
    "private ip": re.compile(r"\b(10\.\d{1,3}\.\d{1,3}\.\d{1,3}|192\.168\.\d{1,3}\.\d{1,3}|172\.(1[6-9]|2\d|3[01])\.\d{1,3}\.\d{1,3})\b"),
    # The all-zero placeholder GUID is what the AKSNodeClass CRD documents in its examples.
    "azure subscription/tenant guid": re.compile(r"/subscriptions/(?!00000000-0000-0000-0000-)[0-9a-fA-F-]{36}"),
    # Google's public image projects (documented in the GCENodeClass CRD) are not a customer project.
    "gcp project": re.compile(r"projects/(?!gke-node-images/|cos-cloud/)[a-z][a-z0-9-]{4,28}[a-z0-9]/"),
}


def findings(text: str) -> list[str]:
    return [f"{name}: {m.group(0)[:60]}" for name, rx in FORBIDDEN.items() for m in rx.finditer(text)]


def _clean_meta(meta: dict[str, Any]) -> dict[str, Any]:
    out = {k: v for k, v in meta.items() if k not in SERVER_META}
    annotations = {k: v for k, v in (out.get("annotations") or {}).items() if k != "kubectl.kubernetes.io/last-applied-configuration"}
    if annotations:
        out["annotations"] = annotations
    else:
        out.pop("annotations", None)
    return out


def _clean(item: dict[str, Any]) -> dict[str, Any]:
    out = {k: v for k, v in item.items() if k != "status"}
    out["metadata"] = _clean_meta(item["metadata"])
    if item.get("kind") == "Service":
        spec = dict(item["spec"])
        for key in ("clusterIP", "clusterIPs", "internalTrafficPolicy", "ipFamilies", "ipFamilyPolicy"):
            spec.pop(key, None)
        out["spec"] = spec
    return out


def _load(path: Path) -> dict[str, Any]:
    doc: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    return doc


def _load_many(path: Path) -> list[dict[str, Any]]:
    """``kubectl create --dry-run=client -o json`` prints one JSON document per object."""
    text, decoder, docs, pos = path.read_text(encoding="utf-8"), json.JSONDecoder(), [], 0
    while pos < len(text):
        while pos < len(text) and text[pos].isspace():
            pos += 1
        if pos >= len(text):
            break
        doc, pos = decoder.raw_decode(text, pos)
        docs.append(doc)
    return docs


def _write_json(target: Path, doc: dict[str, Any]) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(doc, indent=1, sort_keys=True) + "\n", encoding="utf-8")


def _kind(items: list[dict[str, Any]], api_version: str, kind: str) -> list[dict[str, Any]]:
    result = []
    for item in items:
        item = dict(item)
        item.setdefault("apiVersion", api_version)
        item.setdefault("kind", kind)
        result.append(_clean(item))
    return sorted(result, key=lambda o: (o["metadata"].get("namespace", ""), o["metadata"]["name"]))


def build_system(scratch: Path, cloud: str) -> dict[str, Any]:
    src = SOURCES[cloud]
    base = scratch / src["base"]
    system: dict[str, Any] = {"cloud": cloud, "source": "real cluster capture 2026-12-03 (sanitized)"}
    system["storageclasses"] = _kind(_load(base / src["storageclasses"])["items"], "storage.k8s.io/v1", "StorageClass")
    system["csidrivers"] = _kind(_load(base / src["csidrivers"])["items"], "storage.k8s.io/v1", "CSIDriver")
    classes = _load(base / src["priorityclasses"])["items"] if src["priorityclasses"] else []
    system["priorityclasses"] = _kind([c for c in classes if c["metadata"]["name"] not in BUILTIN_PRIORITY_CLASSES],
                                      "scheduling.k8s.io/v1", "PriorityClass")
    services = [s for s in _load(base / src["services"])["items"]
                if (s["metadata"]["namespace"], s["metadata"]["name"]) not in SKIP_SERVICES]
    system["services"] = _kind(services, "v1", "Service")
    return system


def build_crds(scratch: Path, cloud: str, out: Path, extra: dict[str, Path]) -> list[str]:
    path, names = SOURCES[cloud]["crds"]
    wanted = set(names)
    written = []
    for crd in _load(scratch / path)["items"]:
        name = crd["metadata"]["name"]
        if name not in wanted:
            continue
        annotations = {k: v for k, v in (crd["metadata"].get("annotations") or {}).items() if k.startswith(("controller-gen", "api-approved"))}
        annotations["synthetic-clouds/source"] = f"CRD as served by the real {cloud} cluster, captured 2026-12-03"
        crd = {"apiVersion": crd["apiVersion"], "kind": crd["kind"],
               "metadata": {"name": name, "annotations": annotations}, "spec": crd["spec"]}
        _write_json(out / cloud / f"{name}.json", crd)
        written.append(name)
    for label, source in extra.items():
        for crd in _load_many(source):
            crd["metadata"] = {"name": crd["metadata"]["name"],
                               "annotations": {**{k: v for k, v in (crd["metadata"].get("annotations") or {}).items() if k.startswith(("controller-gen", "api-approved"))},
                                               "synthetic-clouds/source": label}}
            crd.pop("status", None)
            _write_json(out / "common" / f"{crd['metadata']['name']}.json", crd)
            written.append(crd["metadata"]["name"])
    return written


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--scratch", type=Path, required=True)
    parser.add_argument("--crd-out", type=Path, required=True)
    args = parser.parse_args(argv)
    bad: list[str] = []
    for cloud in SOURCES:
        system = build_system(args.scratch, cloud)
        text = json.dumps(system, indent=1, sort_keys=True) + "\n"
        bad += [f"{cloud}: {f}" for f in findings(text)]
        target = HERE / cloud / "system.json"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
    extra = {
        "kubernetes/autoscaler vertical-pod-autoscaler-1.8.1 deploy/vpa-v1-crd-gen.yaml (read 2026-12-04)": args.scratch / "vpa-crd.json",
    }
    for cloud in SOURCES:
        build_crds(args.scratch, cloud, args.crd_out, extra if cloud == "aws" else {})
    for n in ("metrics", "clusterresourceusages", "resourceusages"):
        crd = _load(args.scratch / f"kwok.x-k8s.io_{n}.json")
        crd["metadata"] = {"name": crd["metadata"]["name"],
                           "annotations": {"synthetic-clouds/source": f"kubernetes-sigs/kwok v0.8.0 kustomize/crd/bases/kwok.x-k8s.io_{n}.yaml (read 2026-12-04)"}}
        crd.pop("status", None)
        _write_json(args.crd_out / "common" / f"{crd['metadata']['name']}.json", crd)
    if bad:
        print("SANITIZATION FAILED:\n" + "\n".join(bad))
        return 1
    print("ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
