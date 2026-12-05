"""The Kubernetes cluster the simulator seeds into kwok, as the AWS APIs see it (FEAT-004).

``tools.synthetic_clouds.k8s_content`` writes one ``bundle.json`` per cloud: the identity of ONE estate
cluster plus the nodes it runs. The kwok apiserver of that cluster holds the same content (the seeder
reads the same bundle), so what EKS, EC2, the Price List and SSM answer here and what the apiserver
answers agree by construction.

Everything is **opt-in by environment**. With nothing configured the module is inert and every
projection behaves exactly as before:

``AWS_SIM_K8S_BUNDLE``
    path of ``bundle.json`` (aws). The cluster it names is the *seeded* cluster.
``AWS_SIM_K8S_FRONT_CA_FILE``
    PEM of the CA the TLS front signs the apiserver endpoint with. Read from a file, never embedded:
    ``certificateAuthority.data`` is its base64.
``AWS_SIM_K8S_APISERVER_URL`` / ``AWS_SIM_K8S_APISERVER_CA_FILE`` / ``AWS_SIM_K8S_TOKEN_FILE``
    how the SSM Run Command reads the apiserver (URL, CA PEM, static bearer token file).

Only the seeded cluster changes. The other estate clusters keep the document they always had: the front
serves one apiserver, and claiming its CA for a cluster it does not hold would be a lie.
"""

from __future__ import annotations

import base64
import json
import re
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

#: ``v1.37.1-eks-91f89a9`` -> ``1.37`` (what ``DescribeCluster.version`` publishes: major.minor).
_MAJOR_MINOR = re.compile(r"^v?(\d+)\.(\d+)")
_INSTANCE_ID = re.compile(r"/(i-[0-9a-f]+)$")

#: EC2 tag names, read off the real EKS instances captured on 2026-12-03 (aws/raw/ec2-mng-instances.json).
TAG_EKS_CLUSTER = "eks:cluster-name"
TAG_AWS_EKS_CLUSTER = "aws:eks:cluster-name"  # documented: docs.aws.amazon.com/eks/latest/userguide/eks-using-tags.html
TAG_EKS_NODEGROUP = "eks:nodegroup-name"
#: `amiType` of the seeded cluster's managed node group (FEAT-006). The estate does not model the AMI family
#: (specs/aws/eks-describe-nodegroup.schema.json `unverified`), and for the estate's clusters it stays out. The seeded
#: cluster mirrors the captured reference EKS (capture 2026-12-03, eks-describe-nodegroup.json: AL2023_x86_64_STANDARD,
#: the same source as its instance type and providerID format); the value is in the documented AmiType enum
#: (https://docs.aws.amazon.com/eks/latest/APIReference/API_Nodegroup.html, read 2026-12-04). CloudPilot's private-
#: cluster SSM path (addons/ops/target_node.py) needs it to accept a node as an AL2/AL2023 SSM target.
SEEDED_NODEGROUP_AMI_TYPE = "AL2023_x86_64_STANDARD"
TAG_CLUSTER_OWNED_PREFIX = "kubernetes.io/cluster/"
TAG_KARPENTER_NODEPOOL = "karpenter.sh/nodepool"


@dataclass(frozen=True, slots=True)
class SeededNode:
    """One node of the seeded cluster, as an EC2 instance."""

    instance_id: str
    instance_type: str
    zone: str
    private_dns_name: str
    private_ip: str
    launched: datetime | None
    nodegroup: str | None
    nodepool: str | None
    arch: str


@dataclass(frozen=True, slots=True)
class SeededCluster:
    """The seeded cluster: identity, nodes and the files the front and SSM use."""

    name: str
    account: str
    region: str
    kubernetes_version: str
    unit_price_usd_per_node_hour: str
    nodes: tuple[SeededNode, ...]
    front_ca_pem: str
    apiserver_url: str
    apiserver_ca_file: str
    token_file: str

    @property
    def version(self) -> str:
        """``major.minor``, the way ``DescribeCluster`` publishes the version."""
        match = _MAJOR_MINOR.match(self.kubernetes_version)
        return f"{match.group(1)}.{match.group(2)}" if match else self.kubernetes_version

    @property
    def ca_data(self) -> str | None:
        """``certificateAuthority.data``: the base64 of the front CA PEM, or ``None`` when none is mounted."""
        if not self.front_ca_pem:
            return None
        return base64.b64encode(self.front_ca_pem.encode("utf-8")).decode("ascii")

    def nodegroups(self) -> tuple[str, ...]:
        """The managed node groups of the cluster: the pools of its managed nodes (the name on their
        `eks:nodegroup-name` tag and `eks.amazonaws.com/nodegroup` label), as `ListNodegroups` lists them."""
        return tuple(sorted({node.nodegroup for node in self.nodes if node.nodegroup}))

    def instance_ids(self) -> tuple[str, ...]:
        return tuple(node.instance_id for node in self.nodes)

    def instance_tags(self, node: SeededNode) -> list[dict[str, str]]:
        """The EC2 tags of one node: the ones EKS (and Karpenter) put on the instances of a cluster."""
        tags = {
            TAG_EKS_CLUSTER: self.name,
            TAG_AWS_EKS_CLUSTER: self.name,
            f"{TAG_CLUSTER_OWNED_PREFIX}{self.name}": "owned",
        }
        if node.nodegroup:
            tags[TAG_EKS_NODEGROUP] = node.nodegroup
        if node.nodepool:
            tags[TAG_KARPENTER_NODEPOOL] = node.nodepool
        return [{"Key": key, "Value": value} for key, value in sorted(tags.items())]


_ACTIVE: SeededCluster | None = None


def _pairs(rows: Any) -> dict[str, str]:
    return {str(key): str(value) for key, value in rows or ()}


def _parse_time(value: str | None) -> datetime | None:
    if not value:
        return None
    return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(UTC)


def _node(raw: dict[str, Any]) -> SeededNode | None:
    match = _INSTANCE_ID.search(str(raw.get("provider_id") or ""))
    if match is None:
        return None
    labels = _pairs(raw.get("labels"))
    managed = raw.get("origin") == "managed-pool"
    karpenter = raw.get("origin") == "karpenter"
    return SeededNode(
        instance_id=match.group(1),
        instance_type=str(raw.get("instance_type") or ""),
        zone=labels.get("topology.kubernetes.io/zone", ""),
        private_dns_name=str(raw.get("name") or ""),
        private_ip=str(raw.get("internal_ip") or ""),
        launched=_parse_time(raw.get("created_at")),
        nodegroup=str(raw.get("pool")) if managed and raw.get("pool") else None,
        nodepool=str(raw.get("pool")) if karpenter and raw.get("pool") else None,
        arch="x86_64" if labels.get("kubernetes.io/arch", "amd64") == "amd64" else "arm64",
    )


def load(
    bundle_path: str,
    *,
    front_ca_file: str = "",
    apiserver_url: str = "",
    apiserver_ca_file: str = "",
    token_file: str = "",
) -> SeededCluster:
    """Read ``bundle.json`` and the mounted files. Raises ``ValueError``/``OSError`` on a bad input."""
    document = json.loads(Path(bundle_path).read_text(encoding="utf-8"))
    content = document["content"]
    identity = content["identity"]
    if identity.get("cloud") != "aws":
        raise ValueError(f"the bundle is for cloud {identity.get('cloud')!r}, aws-sim needs 'aws'")
    nodes = tuple(n for n in (_node(raw) for raw in content.get("nodes", ())) if n is not None)
    return SeededCluster(
        name=str(identity["name"]),
        account=str(identity["native_scope"]),
        region=str(identity["region"]),
        kubernetes_version=str(identity["kubernetes_version"]),
        unit_price_usd_per_node_hour=str(content.get("unit_price_usd_per_node_hour", "")),
        nodes=nodes,
        front_ca_pem=Path(front_ca_file).read_text(encoding="utf-8") if front_ca_file else "",
        apiserver_url=apiserver_url.rstrip("/"),
        apiserver_ca_file=apiserver_ca_file,
        token_file=token_file,
    )


def configure(cluster: SeededCluster | None) -> None:
    """Install (or clear, with ``None``) the seeded cluster. Called by ``create_app``."""
    global _ACTIVE  # noqa: PLW0603 - one process-wide registry, set once per app
    _ACTIVE = cluster


def active() -> SeededCluster | None:
    return _ACTIVE


def is_seeded(name: str, account: str) -> SeededCluster | None:
    """The seeded cluster when ``name`` in ``account`` is it, else ``None``."""
    cluster = _ACTIVE
    if cluster is not None and cluster.name == name and cluster.account == account:
        return cluster
    return None
