"""Azure Kubernetes Service resource plane: ``managedClusters`` (Phase 6).

``managed_clusters.list`` is consumed — ``service_discovery.py (modulo do consumidor):393`` reads ``cluster.name`` and ``cluster.location`` — and that pair
is the whole row this estate can back honestly. It models an ``aks_cluster`` as identity,
region, tags and a node SKU (``azure-aks-node-d4s``); it has no Kubernetes version, no node
pool, no DNS prefix, no identity block and no service principal, so none of those appear.
In particular ``properties.agentPoolProfiles`` is omitted rather than emitted empty: an
empty pool list asserts a cluster with no node pools, which is a claim about the cluster,
whereas an absent member is the estate's silence. The node SKU is NOT promoted to a size
either — Azure's agent-pool VM size vocabulary (``Standard_D4s_v5``) is a different axis
from a node-pool name, and nothing reads it.

**The rows are the scope's rows, not the estate's.** Every subscription of the estate
reuses every cluster name (``generate/estate_builder.py:292`` restarts the counter per
scope), so a cluster name is not unique across the estate and the subscription is what
disambiguates the caller's question. The subscription is named in two spellings — the GUID
the served ids carry and the estate's own scope label — and both are accepted, the same
alias rule ``projections/subscription.py`` and ``projections/sql.py`` follow. A request
that names no subscription at all answers every cluster, as the sibling projections do.

**``properties.fqdn`` is the API server endpoint the cluster answers on.** The field is
official -- ``Microsoft.ContainerService/managedClusters.properties.fqdn``, published by
the Azure model reference as "The FQDN of the master pool" (the host the AKS control
plane answers on), consulted 2026-10-28:
https://learn.microsoft.com/en-us/python/api/azure-mgmt-containerservice/azure.mgmt.containerservice.models.managedclusterproperties?view=azure-python
It is what the FinOps Kubernetes discovery reads (``_list_aks_clusters`` reads it off the
ARM payload by NAME, because ``azure-mgmt-resource`` types ``GenericResource.properties``
as ``object`` and hands over a plain dict) and what ``get_cluster_health`` hands back as
the cluster's ``endpoint``. Without it the estate published an empty endpoint, and the
cost path that needs one had nothing to consume.

**The value is DERIVED, and it is not resolvable.** The estate models no DNS prefix and
no Kubernetes API server, so the FQDN is minted from the cluster's own identity rather
than read from somewhere -- ``sha256(identity.uuid + resource_name + region_id)``, with
the name normalized into a DNS label. It is a CONTRACT (a host, stable, unique per
cluster, identical on both routes), not a route: nothing listens on it and it does not
resolve. The shape is ``<cluster>-<hash>.<region>.azmk8s.io`` -- the suffix AKS
publishes under, with the region the cluster sits in.

Two properties of the derivation are load-bearing and are why the identity is in the
digest at all:

- **The hash is what makes the FQDN unique.** The estate reuses cluster names across
  subscriptions, so a name alone cannot key an endpoint: two subscriptions would publish
  the same host for two different clusters. The identity uuid does not repeat, so the
  hash does not either.
- **The hash is computed with ``hashlib``, never ``hash()``.** ``hash()`` is salted per
  process, so the same cluster would answer a different FQDN on every restart -- the
  opposite of a contract. This is the same rule ``model/identity.py`` follows (AC-6).

**Only ``fqdn`` is added** to the public scenario. The other properties stay
exactly as they were: ``provisioningState`` and nothing else. In particular
``agentPoolProfiles``, ``dnsPrefix`` and ``privateFQDN`` stay ABSENT rather than empty --
an empty member asserts a fact about the cluster (a cluster with no node pools, a
cluster with no DNS prefix), whereas an absent member is the estate's silence.

**The private scenario (SIM-AG-1b) adds three members, and only to the cluster the
operator listed.** ``properties.apiServerAccessProfile`` (with ``enablePrivateCluster``
and ``enablePrivateClusterPublicFQDN``) and ``properties.privateFQDN`` are published for a
cluster whose control plane is private; the members are the ones the reference publishes
("Managed Clusters - Get", consulted 2026-12-20:
https://learn.microsoft.com/en-us/rest/api/aks/managed-clusters/get?view=rest-aks-2025-09-01),
and the member is published there as ``privateFQDN`` -- the name this module publishes. The
public FQDN is NOT withdrawn: the reference does not say that it disappears in a cluster
without a public FQDN, and what the page does not publish stays out.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Sequence

from tools.synthetic_clouds.model.estate import CanonicalEstate
from tools.synthetic_clouds.model.resource import Resource

from azure_sim import config, k8s_bundle
from azure_sim.projections import arm, scope

MANAGED_CLUSTER = "aks_cluster"

#: The suffix AKS publishes its API server FQDN under.
_FQDN_SUFFIX = "azmk8s.io"

#: The label of the private DNS zone AKS creates for a private cluster's control plane
#: ("Private AKS clusters", https://learn.microsoft.com/en-us/azure/aks/private-clusters,
#: consulted 2026-12-20): ``privatelink.<region>.azmk8s.io``.
_PRIVATE_ZONE_PREFIX = "privatelink"

#: The length of the hash segment of the FQDN. Ten hex characters is 40 bits, which
#: separates the estate's 123 clusters with a margin wide enough to be asserted rather
#: than assumed, and it leaves the 63-character budget of the first DNS label to the
#: cluster's own name.
_HASH_LENGTH = 10

#: The maximum length of a DNS label (RFC 1035).
_MAX_LABEL_LENGTH = 63

#: Every run of characters that a DNS label does not carry.
_NOT_DNS = re.compile(r"[^a-z0-9]+")


def _dns_label(value: str) -> str:
    """Normalize ``value`` into a DNS label.

    Lower-case, only ``[a-z0-9-]``, no leading or trailing hyphen, at most 63
    characters. Estate cluster names are cloud-valid since 2026-12-16 (FR-D3 retired),
    so this is a guard for callers that hold older data: a name that is already a DNS
    label (e.g. ``aks-cluster-0043``) passes through unchanged.
    """
    label = _NOT_DNS.sub("-", value.strip().lower()).strip("-")
    # The truncation can cut a hyphen in half, so the label is stripped again after it.
    return label[:_MAX_LABEL_LENGTH].strip("-")


def _fqdn_label(resource: Resource) -> str:
    """The first label of the cluster's FQDN: ``<name>-<hash>``.

    The hash is ``sha256`` over the cluster's identity uuid, its name and its region,
    so it is deterministic for a given estate (the same cluster answers the same FQDN
    on every call and on every rebuild) and unique across the estate (the uuid does
    not repeat, even where the name does). The name is normalized into a DNS label and
    the region is the one the cluster sits in.
    """
    digest = hashlib.sha256(
        f"{resource.identity.uuid}:{resource.resource_name}:{resource.region_id}".encode()
    ).hexdigest()[:_HASH_LENGTH]
    # The name yields to the hash when the two together would exceed a DNS label: the
    # hash is what keeps the FQDN unique, the name is what makes it readable.
    name = _dns_label(resource.resource_name) or "aks"
    name = name[: _MAX_LABEL_LENGTH - len(digest) - 1].strip("-") or "aks"
    return f"{name}-{digest}"


def cluster_fqdn(resource: Resource) -> str:
    """The API server FQDN of one managed cluster, in the shape AKS publishes.

    ``<cluster>-<hash>.<region>.azmk8s.io`` -- a HOST: no scheme, no port, no path.

    A region the estate does not carry yields a host WITHOUT the region segment rather
    than one with an invented region: the estate assigns every resource a region, so
    the segment is always there in practice, and the shape stays a valid DNS name
    either way.
    """
    region = _dns_label(resource.region_id)
    segments = [_fqdn_label(resource)]
    if region:
        segments.append(region)
    segments.append(_FQDN_SUFFIX)
    return ".".join(segments)


def private_cluster_fqdn(resource: Resource) -> str:
    """The PRIVATE FQDN of one managed cluster: its own label under the private zone.

    ``<cluster>-<hash>.privatelink.<region>.azmk8s.io``.

    The zone is the one AKS publishes for a private cluster's control plane
    (``privatelink.<region>.azmk8s.io`` -- "Private AKS clusters",
    https://learn.microsoft.com/en-us/azure/aks/private-clusters, consulted 2026-12-20)
    and the label is the one the cluster's own FQDN already carries, so the two name the
    same cluster.
    """
    region = _dns_label(resource.region_id)
    zone = f"{_PRIVATE_ZONE_PREFIX}.{region}.{_FQDN_SUFFIX}" if region else f"{_PRIVATE_ZONE_PREFIX}.{_FQDN_SUFFIX}"
    return f"{_fqdn_label(resource)}.{zone}"


def project_managed_clusters(
    estate: CanonicalEstate,
    subscription_id: str | None = None,
    resource_group: str | None = None,
    private_clusters: Sequence[str] | None = None,
) -> list[dict[str, object]]:
    """Return ``managedClusters.list`` rows: this provider's clusters, ordered by name.

    ``subscription_id`` is the subscription the request scope names, when it names one,
    and ``resource_group`` the resource group it names, when it names one. Both are
    optional: a request that is not scoped to a subscription answers every cluster.

    The two are narrowed on separately because they are two different claims: the
    subscription says WHICH subscription the caller asks under, and the resource group
    says which group inside it. The estate models one group per subscription — the group
    is named after the scope (``projections/arm.py``) — so a request that names both
    consistently answers that subscription's clusters, and one that names them
    inconsistently answers none.

    Every row carries ``properties.fqdn``: the API server endpoint the cluster answers
    on, derived from the cluster's own identity (see :func:`cluster_fqdn`). Both routes
    that serve managed clusters -- the typed list and the ARM resources list -- go
    through this function, which is what makes the FQDN of a cluster the SAME on both.

    **``private_clusters`` names the clusters published as PRIVATE (SIM-AG-1b).** It
    defaults to the operator's list (``AZURE_SIM_AKS_PRIVATE_CLUSTERS`, read by
    ``config.aks_private_clusters()``), which is empty: then every cluster keeps the
    public document this simulator published before the switch existed. A cluster of the
    list gains the members AKS documents for a private one -- ``apiServerAccessProfile`
    (``enablePrivateCluster``, ``enablePrivateClusterPublicFQDN``) and
    ``privateFQDN`` -- and nothing else changes: the identity of the cluster and the
    FQDN it answers on are the public ones. An explicit list overrides the environment
    (the tests pass one).
    """
    if private_clusters is None:
        # The operator's switch, resolved where the answer is composed (the route that
        # would carry the settings is not part of this phase's allowlist).
        private_clusters = config.aks_private_clusters()
    clusters = scope.of_type(estate, MANAGED_CLUSTER)
    if subscription_id is not None:
        # The alias is resolved once: the GUID the caller holds and the estate's own
        # scope label name the same subscription, and a subscription the estate does not
        # carry selects nothing.
        label = scope.subscription_label(estate, subscription_id)
        clusters = tuple(resource for resource in clusters if label is not None and resource.parent_scope_id == label)
    rows: list[dict[str, object]] = []
    for resource in clusters:
        if resource_group is not None and resource.parent_scope_id != resource_group:
            continue
        properties: dict[str, object] = {
            "provisioningState": arm.PROVISIONING_SUCCEEDED,
            "fqdn": cluster_fqdn(resource),
        }
        if resource.resource_name in private_clusters:
            # The private scenario (SIM-AG-1b). The three members are the ones the
            # reference publishes for a cluster whose control plane is private
            # ("Managed Clusters - Get", consulted 2026-12-20:
            # https://learn.microsoft.com/en-us/rest/api/aks/managed-clusters/get?view=rest-aks-2025-09-01).
            # The public FQDN stays published: the reference does not say that it
            # disappears in a cluster without a public FQDN, and what the page does not
            # publish stays out.
            properties["apiServerAccessProfile"] = {
                "enablePrivateCluster": True,
                "enablePrivateClusterPublicFQDN": False,
            }
            properties["privateFQDN"] = private_cluster_fqdn(resource)
        top_level: dict[str, object] | None = None
        seeded = k8s_bundle.is_seeded(resource.resource_name, resource.parent_scope_id)
        if seeded is not None:
            # The cluster seeded into kwok: the blocks the bundle backs (see ``k8s_bundle``). ``identity`` and
            # ``sku`` sit BESIDE ``properties`` in ARM; the principal/tenant ids of the captured cluster are
            # not in the estate, so only the documented ``type`` is published.
            properties.update(seeded.cluster_properties())
            top_level = {"identity": {"type": "SystemAssigned"}, "sku": {"name": "Base", "tier": "Free"}}
        rows.append(
            arm.arm_row(
                estate,
                resource,
                arm_type=arm.MANAGED_CLUSTER_TYPE,
                properties=properties,
                top_level=top_level,
            )
        )
    return rows
