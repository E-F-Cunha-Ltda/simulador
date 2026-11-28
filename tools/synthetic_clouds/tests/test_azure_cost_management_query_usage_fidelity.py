"""Golden fidelity: the Azure Cost Management Query result carries the documented envelope.

Surface ``azure/cost-management-query-usage`` (FEAT-003). The spec is cited literally, as
``report.golden_gaps`` requires: cost-management-query-usage.schema.json.

Three things are proved on the BYTES the renderer wrote:

1. the envelope -- ``properties`` at the top, ``columns``/``rows``/``nextLink`` inside it, and
   NO top-level ``nextLink`` (the key the emulator used to emit and the page does not publish);
2. the cells -- ``UsageDate`` is a ``Number`` column whose cells are integer ``YYYYMMDD``, and
   only the two documented column types appear;
3. the positional contract -- every row has exactly one cell per column, which is what the
   consumer's ``zip(columns, row)`` needs.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from tools.synthetic_clouds.fidelity import matrix
from tools.synthetic_clouds.fidelity.checker import check
from tools.synthetic_clouds.fidelity.spec import load_spec
from tools.synthetic_clouds.generate.estate_builder import build_estate
from tools.synthetic_clouds.model.estate import CanonicalEstate
from tools.synthetic_clouds.render import azure_cost_management_query_usage as mod
from tools.synthetic_clouds.render.base import RenderError, registered_names

_SPEC = Path(__file__).resolve().parents[3] / "specs" / "azure" / "cost-management-query-usage.schema.json"
_DOCUMENTED_TYPES = {"Number", "String"}


@pytest.fixture(scope="module")
def estate() -> CanonicalEstate:
    return build_estate(seed=123, profile="small", currency="USD")


@pytest.fixture(scope="module")
def document(estate: CanonicalEstate, tmp_path_factory: pytest.TempPathFactory) -> dict[str, Any]:
    out = tmp_path_factory.mktemp("azure_query_usage")
    mod.AzureCostManagementQueryUsageRenderer().render(estate, out)
    path = out / mod.AzureCostManagementQueryUsageRenderer.name / mod.RESPONSE_FILE
    loaded = json.loads(path.read_text(encoding="utf-8"))
    assert isinstance(loaded, dict)
    return loaded


def test_surface_is_registered() -> None:
    coverage = matrix.coverage_for("azure/cost-management-query-usage")
    assert coverage is not None
    assert coverage.renderer == mod.AzureCostManagementQueryUsageRenderer.name
    assert coverage.renderer in registered_names()


def test_each_level_matches_its_spec_set(document: dict[str, Any]) -> None:
    spec = load_spec(_SPEC)
    assert check(spec, list(document), scope="query-result") == ()
    assert check(spec, list(document["properties"]), scope="query-result-properties") == ()
    for column in document["properties"]["columns"]:
        assert check(spec, list(column), scope="query-column") == ()


def test_next_link_is_inside_properties_only(document: dict[str, Any]) -> None:
    assert "nextLink" not in document
    assert "nextLink" in document["properties"]


def test_usage_date_is_a_number_column_with_yyyymmdd_cells(document: dict[str, Any]) -> None:
    columns = document["properties"]["columns"]
    names = [c["name"] for c in columns]
    index = names.index("UsageDate")
    assert columns[index]["type"] == "Number"
    rows = document["properties"]["rows"]
    assert rows
    for row in rows:
        cell = row[index]
        assert isinstance(cell, int) and not isinstance(cell, bool)
        assert 20000101 <= cell <= 20991231


def test_only_documented_column_types_are_emitted(document: dict[str, Any]) -> None:
    assert {c["type"] for c in document["properties"]["columns"]} <= _DOCUMENTED_TYPES


def test_rows_are_positional_over_the_columns(document: dict[str, Any]) -> None:
    width = len(document["properties"]["columns"])
    assert all(len(row) == width for row in document["properties"]["rows"])


def test_requested_aliases_and_dimensions_are_echoed_in_request_order(document: dict[str, Any]) -> None:
    names = [c["name"] for c in document["properties"]["columns"]]
    expected = [*mod.REQUEST_AGGREGATIONS, "UsageDate", *mod.REQUEST_DIMENSIONS, "Currency"]
    assert names == expected


def test_a_member_outside_the_spec_fails_closed() -> None:
    spec = load_spec(_SPEC)
    bad: dict[str, Any] = {"properties": {"columns": [], "rows": [], "nextLink": None}, "nextLink": None, "name": "x"}
    with pytest.raises(RenderError):
        mod._require_projection(spec, bad)
