"""The EKS projection: clusters, node groups and add-ons.

Clusters are estate rows. **Node groups and add-ons are not**, and the two are treated
differently because that is what the two actually are:

* every EKS cluster runs the managed add-ons AWS installs with it (``vpc-cni``,
  ``kube-proxy``, ``coredns``), so reporting exactly those is a fact about EKS and not a
  claim about the estate — and the estate records nothing about add-ons that could
  contradict it.
* a node group is a customer's choice. The estate models none, so one is derived per
  cluster, named off the cluster's own id (``<id>-ng``), which keeps the answer
  traceable to the cluster it hangs from and stops the caller from reading an empty
  list as "this cluster runs no compute".

Deliberately omitted, each because the estate cannot back it:

* ``resourcesVpcConfig`` carries the access flags, the ``vpcId`` and the ``subnetIds`` of the
  cluster's own network segment (``scope.segment_by_resource``) — and no
  ``securityGroupIds`` (security groups are not attached to anything in the model, so naming
  some would invent an attachment).
* ``version`` is the Kubernetes version AWS ships by default rather than a hashed
  number: a version no cluster ever ran would be worse than a constant.
* ``createdAt`` is the resource's earliest billed day, and is omitted when the estate has
  never billed the cluster.

**The cluster is published under the estate's OWN name, and the LIST publishes the same
name.** ``name`` is ``Resource.resource_name``: the name the estate publishes, the name
the k8s-sim fixture carries and the name the CloudPilot sends back as
``filter=cluster:"<name>"``. ``arn`` is
``arn:aws:eks:<region>:<account>:cluster/<name>`` — the shape AWS itself publishes, whose
resource part IS the cluster name. The list and the document therefore say the same
thing: every name ``ListClusters`` publishes is a name ``DescribeCluster`` answers with.

**The surface is scoped by the account of the credentials.** The real EKS resolves a name
inside the account that signed the request, and the emulator does the same: the account
is decoded from the SigV4 credential, the ONE account-from-credential rule the package
already has (``projections/sts.py``, used by ``sts.GetCallerIdentity``, the IAM
credential report and the SSO credentials). The account is therefore never invented and
never carried by a header of its own — it is the account the caller signed with.

**That scope is what makes the list a lossless address space.** The estate reuses a name
across accounts (``generate/estate_builder.py:292`` restarts the per-scope counter for
every account): measured on the canonical estate of 2026-10-28 (seed 123, ``medium``),
the 75 EKS clusters carry 41 distinct names, the same names repeated across the three
accounts. **Inside one account the names are unique** — the generator names each
resource once per scope — so a name addresses exactly one cluster there, and the ARN
(which carries the account and the region besides the name) identifies the cluster in
the world. The consumer's discovery walks the list and describes every entry, so with
the names published and the list scoped by account, every cluster is described and every
cluster publishes its own ARN.

**The derived id is therefore never published as a name.** It is the simulator's own
address, and it is accepted as an **alias** by :func:`find_cluster` beside the estate's
own name, so a caller that stored either resolves: an alias is accepted, never published
— the rule the k8s-sim's ``cluster_id`` alias and the Azure subscription-label alias
already follow. The alias resolves inside the account too, because a name does.

**What does NOT follow the name.** The node group name and the IAM role name stay on the
derived id: they are AWS-assigned conventions of their own (the node group name carries the
``-ng`` suffix, the role name the ``KarpenterNodeRole-``/``eksClusterRole`` shape), and
deriving them from the cluster name would make two clusters in different accounts collide. Everything else derived from the cluster — the
endpoint, the OIDC issuer, the tags — hangs off the resource's own identity and is
untouched.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Any

from tools.synthetic_clouds.model.estate import CanonicalEstate
from tools.synthetic_clouds.model.resource import Resource

from tools.synthetic_clouds.render import _aws_read_api as read_api

from aws_sim import arns, ids, k8s_bundle, scope

RESOURCE_TYPE = "eks_cluster"

STATUS_ACTIVE = "ACTIVE"
KUBERNETES_VERSION = read_api.EKS_KUBERNETES_VERSION

#: The managed add-ons AWS installs on every cluster.
DEFAULT_ADDONS: tuple[str, ...] = ("vpc-cni", "kube-proxy", "coredns")

#: The node group every cluster is assumed to run. See the module docstring.
NODE_GROUP_SUFFIX = "ng"

#: Access mode AWS uses for a cluster created by the console or the SDK default path.
AUTHENTICATION_MODE = "API_AND_CONFIG_MAP"

#: The ``resourcesVpcConfig`` AWS publishes for a cluster whose endpoint answers on the public
#: internet: the three members EKS documents, with the open CIDR set.
PUBLIC_VPC_CONFIG: dict[str, Any] = {
    "endpointPublicAccess": True,
    "endpointPrivateAccess": False,
    "publicAccessCidrs": ["0.0.0.0/0"],
}

#: The same three members for a cluster whose endpoint is PRIVATE (SIM-AG-1): no public access
#: at all, the private access on, and no CIDR set — there is no public endpoint to restrict.
#: The members are the ones EKS documents; only the VALUES change, and the switch that
#: chooses between the two configurations is the operator's (the list of cluster names).
PRIVATE_VPC_CONFIG: dict[str, Any] = {
    "endpointPublicAccess": False,
    "endpointPrivateAccess": True,
    "publicAccessCidrs": [],
}


def _cluster_resources(estate: CanonicalEstate) -> tuple[Resource, ...]:
    return tuple(
        sorted(
            (r for r in scope.resources(estate) if r.resource_type == RESOURCE_TYPE),
            key=lambda r: r.resource_name,
        ),
    )


def _account_clusters(estate: CanonicalEstate, account: str) -> tuple[Resource, ...]:
    """The clusters ``account`` owns, ordered by name.

    The estate's names are unique inside one account (the generator names each resource
    once per scope), so this set has no duplicates and every name addresses exactly one
    cluster — which is what the real service resolves inside the account of the
    credentials.
    """
    return tuple(r for r in _cluster_resources(estate) if r.parent_scope_id == account)


def covered_account(estate: CanonicalEstate, account: str) -> str:
    """The account the request speaks for: the caller's, or the estate's first.

    The same fallback ``sts.caller_identity`` and the IAM credential report use, for
    the same reason: a request that presents no decodable credential still has to reach
    an answer, and the estate's first account is a deterministic one to reach. The
    account is the estate's OWN, never one the caller made up.
    """
    known = scope.scope_ids(estate)
    if account in known:
        return account
    return min(known) if known else "000000000000"


def clusters(estate: CanonicalEstate, account: str) -> tuple[str, ...]:
    """The names of the clusters ``account`` owns, ordered.

    The values are the estate's own names — the very ones the cluster document
    publishes — so the list and the document agree. The list is scoped to the account
    of the credentials, the way the real service scopes it (see the module docstring).
    """
    return tuple(r.resource_name for r in _account_clusters(estate, account))


def find_cluster(estate: CanonicalEstate, name: str, account: str) -> Resource | None:
    """Resolve one cluster by the estate's name or by the simulator's handle.

    Both are accepted, and both are aliases: the name is what the surface publishes,
    and the handle is the simulator's own address, which is accepted so a caller that
    stored either resolves. Both resolve **inside the account** of the credentials,
    because a name does — a name the estate reuses across accounts names one cluster
    per account, and each of them its own.
    """
    resources = _account_clusters(estate, account)
    for resource in resources:
        if resource.resource_name == name:
            return resource
    for resource in resources:
        if ids.resource_id(resource) == name:
            return resource
    return None


def node_groups(estate: CanonicalEstate, name: str, account: str) -> tuple[str, ...]:
    """The node group names for one cluster (empty for an unknown cluster)."""
    cluster = find_cluster(estate, name, account)
    if cluster is None:
        return ()
    return (f"{ids.resource_id(cluster)}-{NODE_GROUP_SUFFIX}",)


def addons(estate: CanonicalEstate, name: str, account: str) -> tuple[str, ...]:
    """The add-on names for one cluster (empty for an unknown cluster)."""
    if find_cluster(estate, name, account) is None:
        return ()
    return DEFAULT_ADDONS


def cluster_arn(cluster: Resource) -> str:
    """The ARN AWS publishes for one cluster: ``arn:aws:eks:<region>:<account>:cluster/<name>``.

    The shape — the service and the ``cluster/`` segment — comes from the package's
    own ARN table (:func:`arns.arn_for_type`), so it is written in one place; what
    fills the resource-name slot is the cluster's OWN NAME, because that is what AWS
    puts there. The account and the region are the cluster's own, so the ARN names
    one cluster even where two accounts reuse a name.
    """
    arn = arns.arn_for_type(
        RESOURCE_TYPE,
        cluster.resource_name,
        cluster.region_id,
        cluster.parent_scope_id,
    )
    if arn is None:  # the ARN table holds the EKS shape, so this branch is unreachable
        raise ValueError(f"the ARN table has no shape for {RESOURCE_TYPE!r}")
    return arn


def _epoch(value: datetime) -> float:
    """JSON/rest-JSON timestamps are numbers; the Query protocol's are ISO strings."""
    return value.astimezone(UTC).timestamp()


def cluster_document(
    estate: CanonicalEstate,
    cluster: Resource,
    private_clusters: Sequence[str] = (),
) -> dict[str, Any]:
    """The ``DescribeCluster`` cluster document for one estate cluster.

    ``private_clusters`` names the clusters published with a PRIVATE endpoint (SIM-AG-1).
    It is empty by default, and then the document is the one this simulator published
    before the switch existed: the switch changes the SCENARIO of one cluster, never the
    contract of the surface. A name that matches no cluster changes nothing.
    """
    uuid = cluster.identity.uuid
    name = cluster.resource_name
    document: dict[str, Any] = {
        "name": name,
        "arn": cluster_arn(cluster),
        "version": KUBERNETES_VERSION,
        "endpoint": f"https://{arns.stable_digest(uuid)}.gr7.{cluster.region_id}.eks.amazonaws.com",
        # The role is an IAM name: it stays on the derived id, because the estate's
        # own names are not names IAM accepts.
        "roleArn": f"arn:aws:iam::{cluster.parent_scope_id}:role/{ids.resource_id(cluster)}-cluster-role",
        # A copy: the document carries the segment of the cluster below, and a constant
        # that a document mutated would leak one cluster's network into the next one.
        "resourcesVpcConfig": dict(
            PRIVATE_VPC_CONFIG if name in private_clusters else PUBLIC_VPC_CONFIG
        ),
        "identity": {
            "oidc": {
                "issuer": (
                    f"https://oidc.eks.{cluster.region_id}.amazonaws.com/id/"
                    f"{arns.stable_digest(uuid, 32).upper()}"
                ),
            },
        },
        "accessConfig": {
            "authenticationMode": AUTHENTICATION_MODE,
            "bootstrapClusterCreatorAdminPermissions": True,
        },
        "status": STATUS_ACTIVE,
        "tags": {key: value for key, value in cluster.tags},
    }
    seeded = k8s_bundle.is_seeded(name, cluster.parent_scope_id)
    if seeded is not None:
        # The cluster seeded into kwok: the version is the apiserver's (major.minor, as EKS publishes
        # it) and the CA is the one the TLS front signs the endpoint with. Other clusters keep the
        # constant version and carry no CA, because the front serves one apiserver only.
        document["version"] = seeded.version
        if seeded.ca_data is not None:
            document["certificateAuthority"] = {"data": seeded.ca_data}
    segment = scope.segment_by_resource(estate).get(uuid)
    if segment is not None:
        document["resourcesVpcConfig"]["vpcId"] = segment.segment_id
        document["resourcesVpcConfig"]["subnetIds"] = [segment.subnet_id]
    created = scope.first_charge(estate).get(uuid)
    if created is not None:
        document["createdAt"] = _epoch(created)
    return document
