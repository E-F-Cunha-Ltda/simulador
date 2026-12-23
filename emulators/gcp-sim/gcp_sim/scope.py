"""The provider boundary for every runtime projection in gcp-sim (Phase 6).

gcp-sim consumes the **multi-cloud** canonical estate, so each surface must answer with
its own provider's rows. The renderer side already filters (``render/gcp_rest_fixtures.py:39``
builds every fixture from the estate's GCP resources only), but a runtime projection that
walks ``estate.resources`` without a filter answers a GCP screen with an Azure VM or an AWS
EC2 instance -- the owner's fidelity requirement inverted -- and that is the failure this
module exists to make impossible. Every Phase 6 projection reads its rows through here, so
the boundary is one place to check rather than one per router (the same discipline as
``emulators/azure-sim/azure_sim/projections/scope.py`` and ``emulators/aws-sim/aws_sim/scope.py``).

Where the provider lives on the model, and therefore where each filter is written:

* a resource carries ``ResourceIdentity.provider`` (the operational key, lowercase ``gcp``
  -- the key ``generate/constants.py`` dispatches on), so :func:`resources` and
  :func:`resources_of_type` filter on that field;
* the GCP hierarchy is the ``GcpOrg -> GcpFolder -> GcpProject`` tree, which is GCP by
  type. :func:`projects` is the only reader of ``estate.gcp_orgs`` in this package, so no
  projection can reach another provider's scoping through the hierarchy.

Scope selection is by ``parent_scope_id``, which on a GCP resource is the owning
``project_id`` (``model/resource.py``; the gate's ``check_resource_scoping`` enforces that
FK). A project this estate does not carry therefore selects **nothing**: the projections
answer with what the emulator owns instead of inventing a row for something it does not,
which is the position ``emulators/aws-sim/aws_sim/projections/elbv2.py`` already takes.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from tools.synthetic_clouds.model.estate import CanonicalEstate
from tools.synthetic_clouds.model.hierarchy import GcpProject
from tools.synthetic_clouds.model.iac import InventoryAsset
from tools.synthetic_clouds.model.resource import Resource

#: The operational provider key (``ResourceIdentity.provider``), lowercase.
PROVIDER = "gcp"


@dataclass(slots=True, frozen=True)
class ProjectScope:
    """One GCP project together with the folder that owns it.

    ``GcpProject`` carries no link back to its folder -- the nesting is the link -- so the
    walk that builds this pair is the only place the parent is known. ``projects.list``
    reports that parent, and a projection that re-derived it from the id would be guessing.
    """

    project: GcpProject
    folder_id: str


def resources(estate: CanonicalEstate) -> tuple[Resource, ...]:
    """This provider's resources, in estate order."""
    return tuple(r for r in estate.resources if r.identity.provider == PROVIDER)


def resources_of_type(
    estate: CanonicalEstate,
    resource_type: str,
    project_id: str | None = None,
) -> tuple[Resource, ...]:
    """This provider's resources of one ``resource_type``, ordered by name.

    ``project_id`` narrows the result to one project; ``None`` covers every GCP project
    the estate carries. Ordering is by ``resource_name`` so a page is stable across calls
    (the estate's own order is by uuid, which no wire shape sorts by).
    """
    return tuple(
        sorted(
            (
                r
                for r in resources(estate)
                if r.resource_type == resource_type and (project_id is None or r.parent_scope_id == project_id)
            ),
            key=lambda r: r.resource_name,
        ),
    )


def projects(estate: CanonicalEstate) -> tuple[ProjectScope, ...]:
    """Every GCP project of the org/folder tree, in estate order.

    The estate models one organization holding folders holding projects; flattening it
    here keeps the parent folder attached to each project instead of dropping it the way a
    plain project list would.
    """
    return tuple(
        ProjectScope(project=project, folder_id=folder.folder_id)
        for org in estate.gcp_orgs
        for folder in org.folders
        for project in folder.projects
    )


# ---------------------------------------------------------------------------
# Cloud Asset Inventory (CAI): the rows the consumer's inventory collector reads.
# ---------------------------------------------------------------------------

#: The label a Google Cloud asset carries when Terraform provisioned it.
#:
#: The key is the one the Terraform provider for Google Cloud puts on the resources it
#: creates, as published by Google Cloud
#: (https://cloud.google.com/blog/products/management-tools/announcing-terraform-google-provider-6-0-0):
#: "This provider-level label 'goog-terraform-provisioned' will be added to applicable
#: resources to identify resources that were created by Terraform." The VALUE ("true") is
#: the one the consumer's IaC marker reads, case-insensitively.
TERRAFORM_LABEL = "goog-terraform-provisioned"

#: The value of :data:`TERRAFORM_LABEL` that means "created by Terraform".
TERRAFORM_LABEL_VALUE = "true"


def inventory_assets(estate: CanonicalEstate) -> tuple[tuple[InventoryAsset, Resource | None], ...]:
    """This provider's inventory assets paired with their resource.

    An inventory asset carries no provider field -- it belongs to whichever provider owns
    its ``resource_uuid`` -- so the pairing goes through the resource index, the same
    indirection ``azure_sim/projections/scope.py::inventory`` makes.
    """
    index = {r.identity.uuid: r for r in resources(estate)}
    return tuple(
        (asset, index.get(asset.resource_uuid))
        for asset in estate.inventory
        if asset.resource_uuid in index
    )


def _scope_project_ids(estate: CanonicalEstate, scope: str) -> frozenset[str] | None:
    """The project ids a CAI scope selects, or ``None`` when it selects every project.

    ``projects/{id}`` names one project; ``folders/{n}`` and ``organizations/{n}`` name
    a node of the tree the estate carries, so their projects are read off the hierarchy.
    ``billingAccounts/...`` is the one scope the estate does not link to its projects:
    the billing account holds no project membership in the model, so it selects everything
    this provider owns rather than a set nobody can name.
    """
    if scope.startswith("projects/"):
        return frozenset({scope[len("projects/") :]})
    if scope.startswith("folders/"):
        return frozenset(
            project.project_id
            for org in estate.gcp_orgs
            for folder in org.folders
            if folder.folder_id == scope
            for project in folder.projects
        )
    if scope.startswith("organizations/"):
        return frozenset(
            project.project_id
            for org in estate.gcp_orgs
            if org.org_id == scope
            for folder in org.folders
            for project in folder.projects
        )
    return None


def _asset_path(resource: Resource) -> str:
    """The full resource name the ``name`` field carries.

    The shape is the audited renderer's (``render/gcp_cai_search_all_resources.py``):
    ``//<service>.googleapis.com/projects/<project>/<type>/<name>``. The official table
    of asset names publishes a shape PER TYPE
    (https://docs.cloud.google.com/asset-inventory/docs/asset-names), and the spec records
    this composed shape as UNVERIFIED (the ``asset-search-all-resources`` spec, whose
    ``unverified`` block names both the name and the assetType shapes) -- the field
    exists, the value is under audit.
    """
    return (
        f"//{resource.resource_type}.googleapis.com"
        f"/projects/{resource.parent_scope_id}/{resource.resource_type}/{resource.resource_name}"
    )


def cai_results(estate: CanonicalEstate, scope: str) -> tuple[dict[str, Any], ...]:
    """The CAI ``results[]`` rows for one scope, ordered by project and resource name.

    One row per resource this provider owns inside the scope. The FIELDS are the ones the
    official ``ResourceSearchResult`` declares (``name``, ``assetType``,
    ``displayName``, ``location``, ``labels``, plus ``project``); the values of
    ``name`` and ``assetType`` are composed the way the audited renderer composes them,
    and the spec records both shapes as UNVERIFIED.

    **The IaC marker lives INSIDE ``labels``, and nowhere else.** The estate already
    knows which assets are managed by IaC (``InventoryAsset.managed_by_iac`, deterministic
    per seed), so that flag -- not a second coin flip -- decides which rows carry
    ``goog-terraform-provisioned: "true"`. The simulator's join flag is never published
    as a cloud field of its own: the consumer reads the LABEL, which is the provider's own
    convention, not a simulator artifact.
    """
    managed = {
        asset.resource_uuid for asset, _ in inventory_assets(estate) if asset.managed_by_iac
    }
    project_ids = _scope_project_ids(estate, scope)
    rows: list[dict[str, Any]] = []
    for resource in resources(estate):
        if project_ids is not None and resource.parent_scope_id not in project_ids:
            continue
        labels = dict(resource.tags)
        if resource.identity.uuid in managed:
            labels[TERRAFORM_LABEL] = TERRAFORM_LABEL_VALUE
        rows.append(
            {
                "name": _asset_path(resource),
                "assetType": f"{resource.resource_type}.googleapis.com",
                "project": f"projects/{resource.parent_scope_id}",
                "displayName": resource.resource_name,
                "location": resource.region_id,
                "labels": labels,
            }
        )
    return tuple(sorted(rows, key=lambda row: (str(row["project"]), str(row["name"]))))
