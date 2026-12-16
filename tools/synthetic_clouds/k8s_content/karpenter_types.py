"""The instance-types file the Karpenter KWOK provider reads (``INSTANCE_TYPES_FILE_PATH``), one per cloud.

``python -m tools.synthetic_clouds.k8s_content.karpenter_types --bundle <bundle.json> --out <file>``

FORMAT. It is the format of ``kwok/cloudprovider/instance_types.json`` EMBEDDED in the provider tag v1.15.1
(``InstanceTypeOptions`` in ``kwok/cloudprovider/helpers.go``): ``name``, ``architecture``, ``operatingSystems``,
``resources`` and ``offerings[{Price, Available, Requirements}]``. Zone and capacity type live in the
``Requirements`` of each offering. It is NOT the ``kwok/examples`` format (flat ``capacityType``/``zone``/``price``),
which the Go decoder would silently drop (investigation-report.md section 2), leaving offerings without zone.

CONTENT, from the bundle only (no new fact is invented):

* the instance types are the ones whose size was CAPTURED on the real clusters (t3.medium, Standard_D2s_v4,
  e2-standard-2): ``resources`` are the captured node ``capacity`` (cpu, memory, ephemeral-storage, pods);
* the zones are the zones the estate gives the cluster (``generate.k8s_content._zone``, the real region + the
  captured suffix pattern);
* only ``on-demand`` offerings exist. The price is ``unit_price_usd_per_node_hour`` of the bundle: for AWS it is
  the official Price List public on-demand price of the node type (t3.medium, Linux, Shared, us-east-1, USD 0.0416/Hrs;
  source in ``specs/k8s-cluster/cluster-content.aws.contract.json``, pricing.eks_node). A SPOT price has no source in
  the estate, so no spot offering is emitted;
* the provider labels the real nodes carry (``karpenter.k8s.aws/instance-*``, ``karpenter.k8s.gcp/instance-*``,
  ``cloud.google.com/machine-family``) are added to EVERY offering as extra single-valued ``Requirements``: the
  provider turns every offering requirement key into a well-known label and stamps the single value on the node.
  ``karpenter.azure.com/sku-*`` is not emitted: those values were never captured as nodes (``unverified``).

Deterministic: sorted keys, fixed separators, no clock.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from tools.synthetic_clouds.generate.k8s_content import _zone

#: Label prefixes copied from the real NodeClaim/Node labels of the cluster onto the instance type.
PROVIDER_LABEL_PREFIXES = ("karpenter.k8s.aws/instance-", "karpenter.k8s.gcp/instance-", "cloud.google.com/machine-family")
_ZONE_SAMPLES = 3  # the estate names at most three zones per region (azure); aws/gcp repeat after two
_ARCH = "amd64"
_OS = ("linux",)


def _req(key: str, value: str) -> dict[str, Any]:
    return {"key": key, "operator": "In", "values": [value]}


def zones_for(cloud: str, region: str) -> list[str]:
    return sorted({_zone(cloud, region, i) for i in range(_ZONE_SAMPLES)})


def build_instance_types(bundle: dict[str, Any]) -> list[dict[str, Any]]:
    """The instance types of one cloud, from a FEAT-001 bundle."""
    content = bundle["content"]
    cloud = bundle["cloud"]
    region = content["identity"]["region"]
    price = float(content["unit_price_usd_per_node_hour"])
    zones = zones_for(cloud, region)
    claim_labels = {c["instance_type"]: dict(c["labels"]) for c in content["nodeclaims"]}
    seen: dict[str, dict[str, Any]] = {}
    for node in content["nodes"]:
        seen.setdefault(node["instance_type"], node)
    types = []
    for name in sorted(seen):
        node = seen[name]
        extra = sorted((k, v) for k, v in claim_labels.get(name, {}).items() if k.startswith(PROVIDER_LABEL_PREFIXES))
        offerings = [
            {"Price": price, "Available": True,
             "Requirements": [_req("karpenter.sh/capacity-type", "on-demand"), _req("topology.kubernetes.io/zone", zone),
                              *[_req(k, v) for k, v in extra]]}
            for zone in zones
        ]
        types.append({"name": name, "architecture": _ARCH, "operatingSystems": list(_OS),
                      "resources": {k: v for k, v in node["capacity"]}, "offerings": offerings})
    return types


def render(bundle: dict[str, Any]) -> str:
    return json.dumps(build_instance_types(bundle), sort_keys=True, indent=1) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m tools.synthetic_clouds.k8s_content.karpenter_types")
    parser.add_argument("--bundle", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args(argv)
    bundle = json.loads(args.bundle.read_text(encoding="utf-8"))
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(render(bundle), encoding="utf-8")
    print(f"wrote {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
