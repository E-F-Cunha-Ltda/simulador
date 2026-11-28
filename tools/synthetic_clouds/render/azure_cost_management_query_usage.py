"""Renderer of ``azure/cost-management-query-usage`` -- the ``QueryResult`` of ``Query - Usage``.

Surface: ``specs/azure/cost-management-query-usage.schema.json`` (FEAT-003, consulted
2026-11-28). The artifact is the body the ``azure-sim`` Query route answers: the projection is
:mod:`tools.synthetic_clouds.render._azure_cost_query`, the module the emulator imports, so the
file and the live answer are the same function of the estate.

The request that "produced" the answer is the one CloudPilot's Azure reader sends
(``azure_ingestion/reader.py``): daily granularity, the ``CostInBillingCurrency`` aggregation of
``Cost``, the ``Quantity`` aggregation of ``UsageQuantity`` and the 15 grouping dimensions. It
travels in ``_provenance.json``, because the response does not carry it.

The artifact is ONE page holding the whole result (``properties.nextLink`` null): the service's
page size is not published. Members of ``QueryResult`` the estate has no value for (``name``,
``id``, ``type``, ...) are ``unverified`` in the spec and absent here.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from tools.synthetic_clouds.fidelity.spec import SurfaceSpec, load_spec
from tools.synthetic_clouds.model.estate import CanonicalEstate
from tools.synthetic_clouds.render._azure_cost_query import project_cost_query, query_result
from tools.synthetic_clouds.render.base import RenderError

_SPEC_FILE = Path(__file__).resolve().parents[3] / "specs" / "azure" / "cost-management-query-usage.schema.json"
RESPONSE_FILE = "query-usage-response.json"

#: The request body CloudPilot sends (``reader.py``: ``_COST_ALIAS``, ``_QUANTITY_ALIAS``,
#: ``_QUERY_DIMENSIONS``). The ``name`` of each aggregation is the measure the Query API sums.
REQUEST_AGGREGATIONS: dict[str, str] = {"CostInBillingCurrency": "Cost", "Quantity": "UsageQuantity"}
REQUEST_DIMENSIONS: tuple[str, ...] = (
    "ChargeType",
    "MeterCategory",
    "ResourceLocation",
    "ResourceId",
    "SubscriptionId",
    "SubscriptionName",
    "Product",
    "ServiceName",
    "PricingModel",
    "UnitOfMeasure",
    "BillingAccountName",
    "BillingProfileId",
    "InvoiceId",
    "BenefitId",
    "ReservationId",
)

#: Members each level may carry. A member outside the set is a member the spec does not publish.
_TOP_PROJECTED = frozenset({"properties"})
_PROPERTIES_PROJECTED = frozenset({"columns", "rows", "nextLink"})
_COLUMN_PROJECTED = frozenset({"name", "type"})


def _spec() -> SurfaceSpec:
    return load_spec(_SPEC_FILE)


def _members(spec: SurfaceSpec, scope: str) -> frozenset[str]:
    return frozenset(c.name for c in spec.columns_for(scope) if c.belongs_to_schema)


def _require_projection(spec: SurfaceSpec, document: dict[str, Any]) -> None:
    """Fail closed on a member outside the spec or outside the projected set (lacuna, nao valor)."""
    levels: list[tuple[str, dict[str, Any], frozenset[str]]] = [
        ("query-result", document, _TOP_PROJECTED),
        ("query-result-properties", document["properties"], _PROPERTIES_PROJECTED),
    ]
    levels.extend(("query-column", column, _COLUMN_PROJECTED) for column in document["properties"]["columns"])
    for scope, level, projected in levels:
        documented = _members(spec, scope)
        unknown = sorted(set(level) - documented)
        if unknown:
            raise RenderError(f"{spec.surface}: {scope} emitiu membros fora da spec: {unknown}")
        unsourced = sorted(k for k, v in level.items() if v is not None and k not in projected)
        if unsourced:
            raise RenderError(
                f"{spec.surface}: {scope} preencheu colunas sem fonte no modelo canonico (lacuna, nao valor): {unsourced}"
            )


class AzureCostManagementQueryUsageRenderer:
    """One ``QueryResult`` holding the whole daily result of the CloudPilot-shaped request."""

    name = "azure_cost_management_query_usage"

    def render(self, estate: CanonicalEstate, out_dir: Path) -> list[Path]:
        spec = _spec()
        projected = project_cost_query(
            estate,
            granularity="daily",
            aggregations=REQUEST_AGGREGATIONS,
            dimensions=REQUEST_DIMENSIONS,
        )
        document = query_result(projected["columns"], projected["rows"], None)
        _require_projection(spec, document)
        target = out_dir / self.name
        target.mkdir(parents=True, exist_ok=True)
        response = target / RESPONSE_FILE
        response.write_text(json.dumps(document, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        provenance = target / "_provenance.json"
        provenance.write_text(
            json.dumps(
                {
                    "kind": "provenance",
                    "surface": spec.surface,
                    "spec": "specs/azure/cost-management-query-usage.schema.json",
                    "renderer": self.name,
                    "mechanism": {
                        "kind": "arm-rest-api",
                        "endpoint": "POST {scope}/providers/Microsoft.CostManagement/query?api-version=2025-03-01",
                        "artifact_format": "json",
                    },
                    "request": {
                        "granularity": "Daily",
                        "aggregation": {alias: {"name": measure, "function": "Sum"} for alias, measure in REQUEST_AGGREGATIONS.items()},
                        "grouping": [{"type": "Dimension", "name": name} for name in REQUEST_DIMENSIONS],
                    },
                    "counts": {"columns": len(projected["columns"]), "rows": len(projected["rows"])},
                    "columns": {s.name: [c.name for c in s.columns] for s in spec.sets},
                    "model_gaps": [{"field": item.name, "reason": item.reason} for item in spec.unverified_fields],
                    "not_generated": [],
                    "derivations": [
                        {
                            "field": "UsageDate",
                            "reason": "o estado guarda o dia; a pagina publica a celula como o inteiro YYYYMMDD (representacao, nao fato novo).",
                        }
                    ],
                },
                indent=2,
                ensure_ascii=False,
            )
            + "\n",
            encoding="utf-8",
        )
        return [response, provenance]
