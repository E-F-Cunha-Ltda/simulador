"""Advisor projection (design §5).

Projects ``estate.recommendations`` into Azure Advisor ``recommendations`` rows.
A native recommendation is a cloud INPUT; FinOps computes any opportunity or
savings ranking from these (P1). This projection never emits a FinOps-computed
output.

TODO-verificar §11.10: the exact Advisor ``recommendations`` envelope keys
(``category``/``impact``/``shortDescription``/``properties``) and the category/
impact vocabularies are NOT offline-verifiable. Rows are emitted official-shaped
and flagged.

``resourceId`` is the recommended resource's ARM id (``arm.resource_id_of_uuid``): Advisor
names the resource, not the estate, and that is the id every other Azure surface in this
package publishes for it.
"""

from __future__ import annotations

from tools.synthetic_clouds.model.estate import CanonicalEstate
from tools.synthetic_clouds.model.native import NativeRecommendation

from azure_sim.projections import arm, scope


#: ``properties.category`` value for every native recommendation (see ``_recommendation_row``).
ADVISOR_CATEGORY_COST = "Cost"
#: ``ResourceRecommendationBase.type`` -- the ARM type of an Advisor recommendation.
ADVISOR_RECOMMENDATION_TYPE = "Microsoft.Advisor/recommendations"


def _recommendation_row(estate: CanonicalEstate, rec: NativeRecommendation) -> dict[str, object]:
    """Project one native recommendation into an Advisor row.

    ``properties`` carries only the members the estate can back, each read off the official
    ``ResourceRecommendationBase`` (consulted 2026-11-28,
    https://learn.microsoft.com/en-us/rest/api/advisor/recommendations/list?view=rest-advisor-2023-01-01):

    * ``category`` -- ``Cost``: the estate's native recommendations (``rightsize``, ``idle``,
      ``sku_change``) are the cost-optimisation kinds the FinOps side turns into
      opportunities, which is what Advisor's ``Cost`` category is;
    * ``impactedField`` -- "the resource type identified by Advisor": the ARM type of the
      recommended resource (``arm.ARM_TYPES``), the same string its own row publishes as
      ``type``;
    * ``impactedValue`` -- "the resource identified by Advisor": the resource's name;
    * ``resourceMetadata.resourceId`` -- "Azure resource Id of the assessed resource": the
      ARM id every other surface publishes for it.

    ``impact``, ``shortDescription``, ``risk``, ``lastUpdated``, ``recommendationTypeId`` and
    the rest stay out: Advisor writes them per recommendation type, and the estate carries no
    Advisor text, severity or timestamp -- a sentence or a ``High`` would be invented. A
    resource whose type has no ARM path (``public_ip``, ``log_analytics``, ``openai``) gets
    ``category`` only, so the consumer (which titles an item by ``shortDescription.problem`` or
    ``impactedField``) skips it rather than reading a title the estate never said.

    ``NativeRecommendation.detail_json`` is NOT spread into ``properties``: it is a FinOps-side
    marker bag (``synthetic`` + ``kind``, ``generate/estate_builder.py``) whose keys the
    official Advisor shape does not define.

    ``recommendationModel`` is likewise blank: the estate's value for it is
    ``markers.RECOMMENDATION_MODEL`` (``synthetic.seed.v1``), the generator's own model
    tag rather than anything an Advisor row carries. The key stays so the row keeps the
    shape its consumers and tests describe.
    """
    resource = scope.resource_index(estate).get(rec.resource_uuid)
    arm_id = arm.resource_id_of_uuid(estate, rec.resource_uuid)
    properties: dict[str, object] = {"category": ADVISOR_CATEGORY_COST}
    if resource is not None and arm_id is not None:
        properties["impactedField"] = arm.ARM_TYPES[resource.resource_type]
        properties["impactedValue"] = resource.resource_name
        properties["resourceMetadata"] = {"resourceId": arm_id}
    # The flat members (``resourceId``/``category``/``recommendationModel``) predate the
    # official ``properties`` and are kept for the readers that already use them; ``name`` and
    # ``type`` are the two top-level members ``ResourceRecommendationBase`` documents.
    return {
        "id": rec.recommendation_id,
        "name": rec.recommendation_id,
        "type": ADVISOR_RECOMMENDATION_TYPE,
        "resourceId": arm_id or rec.resource_uuid,
        "category": rec.kind,
        "recommendationModel": "",
        "properties": properties,
    }


def project_recommendations(estate: CanonicalEstate) -> list[dict[str, object]]:
    """Return Advisor ``recommendations`` rows for THIS provider, ordered by id."""
    rows = [_recommendation_row(estate, rec) for rec in scope.recommendations(estate)]
    return sorted(rows, key=lambda row: str(row["id"]))
