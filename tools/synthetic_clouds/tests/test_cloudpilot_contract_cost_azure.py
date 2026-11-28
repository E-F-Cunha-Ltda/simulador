"""Consumer contract: the Azure Cost Management Query answer against CloudPilot's Azure reader.

**Pinned fixture, constants read from the real source.** ``azure_ingestion/reader.py`` imports the
``app`` package (not loadable here), so the module is NOT executed. The module-level constants the
reader sends (``_QUERY_DIMENSIONS``, ``_DATE_COLUMNS``, ``_COST_ALIAS``, ``_QUANTITY_ALIAS``) are
read from its source with ``ast.literal_eval`` -- the values are the consumer's own, never copies --
and the Simulador's Query projection (``render/_azure_cost_query``, the module the azure-sim route
imports, so artifact == live answer) is asked for exactly that request.

CloudPilot sites: ``backend/app/services/azure_ingestion/reader.py:111`` (request), ``:169``/``:178``
(``UsageDate`` and the cost alias), ``:503`` ``_next_link``; ``backend/app/services/focus/azure_mapper.py:198``
(``ChargeType``, ``PricingModel`` ...); ``backend/app/services/providers/azure/costs.py:23``.
Rows: ``cost-azure-query``, ``cost-azure-query-usage``, ``cost-azure-focus-mapper``.
"""
from __future__ import annotations

import ast
from typing import Any

import pytest

from tools.synthetic_clouds.generate.estate_builder import build_estate
from tools.synthetic_clouds.model.estate import CanonicalEstate
from tools.synthetic_clouds.render import _azure_cost_query as query
from tools.synthetic_clouds.scenarios.emit import apply_all
from tools.synthetic_clouds.tests import _cloudpilot_loader as cp

_READER = "backend/app/services/azure_ingestion/reader.py"
_MAPPER = "backend/app/services/focus/azure_mapper.py"
_NAMES = ("_QUERY_DIMENSIONS", "_DATE_COLUMNS", "_COST_ALIAS", "_QUANTITY_ALIAS")


def _reader_constants() -> dict[str, Any]:
    tree = ast.parse("\n".join(cp.cloudpilot_text(_READER)))
    found: dict[str, Any] = {}
    for node in tree.body:
        if isinstance(node, ast.Assign):
            target, value = node.targets[0], node.value
        elif isinstance(node, ast.AnnAssign) and node.value is not None:
            target, value = node.target, node.value
        else:
            continue
        if isinstance(target, ast.Name) and target.id in _NAMES:
            found[target.id] = ast.literal_eval(value.args[0] if isinstance(value, ast.Call) else value)
    assert set(found) == set(_NAMES), found
    return found


@pytest.fixture(scope="module")
def constants() -> dict[str, Any]:
    return _reader_constants()


@pytest.fixture(scope="module")
def estate() -> CanonicalEstate:
    return apply_all(build_estate(seed=123, profile="small", currency="USD"))


@pytest.fixture(scope="module")
def answer(constants: dict[str, Any], estate: CanonicalEstate) -> dict[str, Any]:
    """The Query result for the reader's own request: its cost+quantity aliases and all its dimensions."""
    result = query.project_cost_query(
        estate,
        aggregations={constants["_COST_ALIAS"]: "Sum", constants["_QUANTITY_ALIAS"]: "Sum"},
        dimensions=list(constants["_QUERY_DIMENSIONS"]),
    )
    columns = [column["name"] for column in result["columns"]]
    populated = {name: any(row[i] not in ("", None) for row in result["rows"]) for i, name in enumerate(columns)}
    return {"result": result, "columns": columns, "populated": populated}


def test_query_echoes_the_aliases_and_every_dimension_the_reader_sends(
    constants: dict[str, Any], answer: dict[str, Any]
) -> None:
    """PINNED FIXTURE (reader.py:111,:178): cost alias first, then every requested dimension, positional rows.

    Contract test: ``cost-azure-query``.
    """
    columns = answer["columns"]
    assert columns[0] == constants["_COST_ALIAS"]
    assert constants["_QUANTITY_ALIAS"] in columns
    assert set(constants["_QUERY_DIMENSIONS"]) <= set(columns)
    assert all(len(row) == len(columns) for row in answer["result"]["rows"])


def test_usage_date_is_a_yyyymmdd_integer(constants: dict[str, Any], answer: dict[str, Any]) -> None:
    """PINNED FIXTURE (reader.py:169): ``UsageDate`` is in the reader's date columns and is an 8-digit integer.

    Contract test: ``cost-azure-query``.
    """
    assert "UsageDate" in constants["_DATE_COLUMNS"]
    index = answer["columns"].index("UsageDate")
    cells = {row[index] for row in answer["result"]["rows"]}
    assert cells and all(isinstance(cell, int) and len(str(cell)) == 8 for cell in cells)


def test_query_usage_resolves_cost_dimension_and_currency_by_name(answer: dict[str, Any]) -> None:
    """PINNED FIXTURE (providers/azure/costs.py:23, _COST_COLUMN_NAMES / _CURRENCY_COLUMN_NAMES).

    The aggregation resolves by column NAME (case-insensitive): the cost alias, a ``Currency`` column
    and the grouped dimension are all present. Contract test: ``cost-azure-query-usage``.
    """
    lowered = {name.lower() for name in answer["columns"]}
    assert {"costinbillingcurrency", "currency", "servicename", "usagedate"} <= lowered
    assert lowered & {"cost", "totalcost", "pre_tax_cost", "pretaxcost", "costinbillingcurrency"}


# Dimensions the reader requests that the estate has no source for: the projection answers the
# column with EMPTY strings (never an invented value). Measured 2026-11-28 on seed 123 / small.
_NEVER_POPULATED = frozenset({"Product", "PricingModel", "BillingProfileId", "ReservationId"})


def test_focus_mapper_dimensions_are_present_and_the_empty_ones_are_declared(
    constants: dict[str, Any], answer: dict[str, Any]
) -> None:
    """PINNED FIXTURE (focus/azure_mapper.py:198, ``row.get("ChargeType")`` / ``row.get("PricingModel")`` ...).

    ``ChargeType`` is populated; ``PricingModel`` is requested but the estate has no source, so the
    column exists and is always empty: the mapper's ``row.get("PricingModel", "")`` falls back to its
    default. This is why ``cost-azure-focus-mapper`` is ``partial``. Declared set = measured set.
    """
    populated = answer["populated"]
    assert populated["ChargeType"] and populated["MeterCategory"] and populated["ResourceLocation"]
    empty = {name for name in constants["_QUERY_DIMENSIONS"] if not populated[name]}
    assert empty == _NEVER_POPULATED


def test_azure_pins_have_not_drifted() -> None:
    """DRIFT: the sites the docstring cites still hold the symbols pinned here."""
    assert cp.line_contains(_READER, 503, "def _next_link")
    for needle in ("ChargeType", "PricingModel", "BillingPeriodStartDate", "CostInBillingCurrency"):
        assert cp.file_contains(_MAPPER, needle), needle
    assert cp.file_contains("backend/app/services/providers/azure/costs.py", "_COST_COLUMN_NAMES")
