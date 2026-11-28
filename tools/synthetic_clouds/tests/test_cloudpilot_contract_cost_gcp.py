"""Consumer contract: the Simulador's GCP BigQuery detailed billing export against CloudPilot's SQL.

**Pinned fixture, names read from the real source.** The GCP readers import the ``app`` package and
``google.cloud.bigquery`` (not loadable here), so nothing is executed. The reader's own column list
(``gcp_ingestion/reader.py:_SELECT_COLUMNS``) is read from its source with ``ast.literal_eval``; the
STRUCT/ARRAY paths ``providers/gcp/costs.py:119-185`` and ``focus/gcp_mapper.py:23-301`` read are
pinned below with their file:line. Each pinned path must exist in the rows the renderer emits
(``render/gcp_bigquery.py``), with the shape BigQuery gives it (``STRUCT`` as an object,
``ARRAY<STRUCT>`` as a list of objects), and in the DDL the estate provisions.

Rows: ``cost-gcp-bq-reader``, ``cost-gcp-bq-costs``, ``cost-gcp-focus-mapper``, ``gcp-bq-datasets``,
``gcp-bq-health``. Nothing here starts a BigQuery emulator: the query *text* is not executed, so the
parameterised ``DATE(usage_start_time)`` query of ``gcp-bq-health`` stays ``partial``.
"""
from __future__ import annotations

import ast
import re
from typing import Any

import pytest

from tools.synthetic_clouds.generate.estate_builder import build_estate
from tools.synthetic_clouds.model.estate import CanonicalEstate
from tools.synthetic_clouds.render import gcp_bigquery
from tools.synthetic_clouds.render.gcp_bigquery_topology import GcpBigQueryTopologyRenderer
from tools.synthetic_clouds.scenarios.emit import apply_all
from tools.synthetic_clouds.tests import _cloudpilot_loader as cp

_READER = "backend/app/services/gcp_ingestion/reader.py"
_COSTS = "backend/app/services/providers/gcp/costs.py"
_MAPPER = "backend/app/services/focus/gcp_mapper.py"
_COLLECTOR = "backend/app/services/cloud_health/gcp_collector.py"

#: Dotted paths ``costs.py:145`` (``_query_costs``) reads: ``service.description``, ``project.id``,
#: ``sku.description``, ``location.region``, ``cost``, ``currency``, ``usage_start_time`` and
#: ``UNNEST(credits)`` -> ``c.amount``.
_COSTS_PATHS = ("service.description", "project.id", "sku.description", "location.region", "cost", "currency", "usage_start_time")
#: ``gcp_mapper.py:23-301``: ``invoice.month``, ``invoice.invoice_id``, ``labels[{key,value}]``,
#: ``credits[{id,type,amount}]``, ``cost_type``, ``resource.global_name``/``name``, ``usage.*``.
_MAPPER_PATHS = ("invoice.month", "service.description", "cost_type", "location.region", "usage.amount", "usage.unit")
#: ``resource`` (``resource.global_name`` / ``resource.name``, gcp_mapper.py:93) exists only in the
#: RESOURCE-level export table (``gcp_billing_export_resource_v1_*``), never in the standard one.
_RESOURCE_ONLY = "resource"


@pytest.fixture(scope="module")
def estate() -> CanonicalEstate:
    return apply_all(build_estate(seed=123, profile="small", currency="USD"))


@pytest.fixture(scope="module")
def rows(estate: CanonicalEstate) -> list[dict[str, Any]]:
    produced = gcp_bigquery.render_rows(estate)
    assert produced
    return produced


@pytest.fixture(scope="module")
def topology(tmp_path_factory: pytest.TempPathFactory, estate: CanonicalEstate) -> dict[str, str]:
    """The provisioning SQL the estate's ``gcp-bq-provision`` runs (only the heads of the big inserts)."""
    out = tmp_path_factory.mktemp("gcp_topology")
    GcpBigQueryTopologyRenderer().render(estate, out)
    files = {path.name: path for path in out.rglob("*.sql")}
    with files["04_insert_resource.sql"].open(encoding="utf-8") as handle:
        insert_head = handle.read(2000)
    # The first delivered row that carries a credit: the credits are allocated per scope, so
    # they sit in the usage rows, not necessarily the first one.
    with files["04_insert_resource.sql"].open(encoding="utf-8") as handle:
        credit_head = handle.read(2_000_000)
    return {
        "credit_head": credit_head,
        "01_datasets.sql": files["01_datasets.sql"].read_text(encoding="utf-8"),
        "02_tables.sql": files["02_tables.sql"].read_text(encoding="utf-8"),
        "04_insert_resource.sql": insert_head,
    }


@pytest.fixture(scope="module")
def ddl(estate: CanonicalEstate) -> str:
    return gcp_bigquery.render_ddl(estate)


def _select_columns() -> tuple[str, ...]:
    tree = ast.parse("\n".join(cp.cloudpilot_text(_READER)))
    for node in tree.body:
        if isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Name) and node.targets[0].id == "_SELECT_COLUMNS":
            return tuple(ast.literal_eval(node.value))
    raise AssertionError("_SELECT_COLUMNS not found in reader.py")


def _get(row: dict[str, Any], dotted: str) -> Any:
    node: Any = row
    for part in dotted.split("."):
        assert isinstance(node, dict) and part in node, f"{dotted}: {part!r} missing"
        node = node[part]
    return node


def test_reader_select_columns_exist_in_every_exported_row(rows: list[dict[str, Any]]) -> None:
    """PINNED FIXTURE (gcp_ingestion/reader.py ``_SELECT_COLUMNS``, read from source).

    Every column the reader SELECTs is a top-level key of the detailed-export row.
    Contract test: ``cost-gcp-bq-reader``.
    """
    columns = _select_columns()
    assert {"service", "usage_start_time", "cost", "currency", "invoice", "credits", "labels", "cost_type", _RESOURCE_ONLY} <= set(columns)
    standard = set(columns) - {_RESOURCE_ONLY}
    for row in rows[:200]:
        assert standard <= set(row), sorted(standard - set(row))
        assert _RESOURCE_ONLY not in row


def test_cost_query_paths_exist_with_the_right_shape(rows: list[dict[str, Any]]) -> None:
    """PINNED FIXTURE (providers/gcp/costs.py:145): the dimension columns and the credits UNNEST.

    ``cost`` is numeric, ``usage_start_time`` a timestamp string and ``credits`` an ARRAY (a list,
    never ``None``), so ``SUM(IFNULL((SELECT SUM(c.amount) FROM UNNEST(credits) c), 0))`` evaluates to
    zero. These are the probe rows (``render/gcp_bigquery.py``), which project no credit; the tables the
    estate delivers do (``test_the_delivered_tables_carry_the_credit_the_mapper_reads``).
    Contract test: ``cost-gcp-bq-costs``.
    """
    for row in rows:
        for path in _COSTS_PATHS:
            _get(row, path)
        assert isinstance(row["cost"], (int, float))
        assert isinstance(row["credits"], list)
    assert not any(row["credits"] for row in rows)  # the probe projects none; see the delivered tables


def test_mapper_paths_labels_credits_and_invoice_id(rows: list[dict[str, Any]]) -> None:
    """PINNED FIXTURE (focus/gcp_mapper.py:23,:93,:156,:187,:212,:222,:301).

    Present: ``invoice.month``, ``cost_type``, ``labels`` as ``ARRAY<STRUCT<key,value>>``, ``usage.*``,
    ``location.region``. Declared gap (why ``cost-gcp-focus-mapper`` is ``partial``): ``invoice`` carries
    ``month`` but no ``invoice_id``. The official usage-cost export documents only ``invoice.month`` and
    ``invoice.publisher_type`` (page consulted 2026-11-28), so the member is ``unverified`` and stays out; the
    mapper falls back to an empty invoice id. The credits are NOT a gap: the delivered tables carry them
    (next test). Contract test: ``cost-gcp-focus-mapper``.
    """
    for row in rows:
        for path in _MAPPER_PATHS:
            _get(row, path)
        assert "invoice_id" not in row["invoice"]
    labelled = next(row for row in rows if row["labels"])
    assert set(labelled["labels"][0]) >= {"key", "value"}
    assert re.fullmatch(r"\d{6}", str(rows[0]["invoice"]["month"]))
    assert {row["cost_type"] for row in rows} == {"regular"}


def test_the_delivered_tables_carry_the_credit_the_mapper_reads(topology: dict[str, str]) -> None:
    """PINNED FIXTURE (focus/gcp_mapper.py:187,:212 ``credits[{id,type,amount}]``; costs.py:145 ``UNNEST(credits)``).

    The tables the estate provisions (``04_insert_resource.sql``) carry the ``Credit`` of each project,
    allocated pro rata over its usage rows, as ``ARRAY<STRUCT<id, full_name, type, name, amount>>`` -- the
    five members the official ``credits`` record documents -- with ``type`` derived from the project's
    commitment kind (a CUD -> ``COMMITTED_USAGE_DISCOUNT``) and ``amount`` negative. So the mapper's CUD
    categorisation and ``SUM(c.amount)`` are exercised. Contract test: ``cost-gcp-focus-mapper``.
    """
    head = topology["credit_head"]
    match = re.search(
        r"\[STRUCT\('([0-9a-f-]{36})' AS id, '([^']+)' AS full_name, '([A-Z_]+)' AS type, '([^']+)' AS name, (-[0-9.]+) AS amount\)",
        head,
    )
    assert match, "no delivered row carries a credit"
    credit_id, full_name, credit_type, _name, amount = match.groups()
    assert full_name.endswith(f"/credits/{credit_id}")
    assert credit_type == "COMMITTED_USAGE_DISCOUNT"
    assert float(amount) < 0


def test_ddl_declares_the_columns_the_consumer_selects(ddl: str) -> None:
    """The estate's provisioning DDL carries every column the reader selects (STRUCT / ARRAY<STRUCT>)."""
    for column in set(_select_columns()) - {_RESOURCE_ONLY}:
        assert re.search(rf"\b{re.escape(column)}\b", ddl), column
    assert "ARRAY<STRUCT<" in re.sub(r"\s+", "", ddl).upper()


def test_the_resource_level_table_carries_the_resource_struct(topology: dict[str, str]) -> None:
    """PINNED FIXTURE (gcp_ingestion/reader.py ``resource`` column; focus/gcp_mapper.py:93).

    The reader selects ``resource``; the Simulador provides it in the resource-level export table
    (``gcp_billing_export_resource_v1_*``) and its insert script, not in the standard table. A consumer
    configured with the standard table would fail the SELECT: the account must point at the resource
    table (open decision recorded in the final report). Contract test: ``cost-gcp-bq-reader``.
    """
    tables = topology["02_tables.sql"]
    match = re.search(r"CREATE TABLE\s+`[^`]*gcp_billing_export_resource_v1_[^`]*`\s*\(", tables)
    assert match, "resource-level table is not provisioned"
    block = tables[match.end() :].split("CREATE TABLE", 1)[0]
    assert re.search(r"`?resource`?\s+STRUCT<", block), block[:300]
    assert re.search(r"\bresource\b", topology["04_insert_resource.sql"])


def test_a_billing_dataset_is_provisioned_for_the_connection_check(topology: dict[str, str]) -> None:
    """PINNED FIXTURE (providers/gcp/connection_validator.py:291): ``list_datasets`` + ``"billing" in dataset_id``.

    The topology's ``01_datasets.sql`` creates at least one schema whose id contains ``billing``, so
    the consumer's check reports ``configured``. Contract test: ``gcp-bq-datasets``.
    """
    sql = topology["01_datasets.sql"]
    schemas = re.findall(r"CREATE SCHEMA(?: IF NOT EXISTS)?\s+`?([\w.-]+)`?", sql, flags=re.IGNORECASE)
    assert any("billing" in name.lower() for name in schemas), schemas


def test_health_trend_columns_exist(rows: list[dict[str, Any]]) -> None:
    """PINNED FIXTURE (cloud_health/gcp_collector.py:287): ``DATE(usage_start_time)`` and ``SUM(cost)``.

    The columns exist and ``usage_start_time`` is an ISO timestamp. The parameterised query itself is
    not run (no BigQuery emulator here), which is why ``gcp-bq-health`` stays ``partial``.
    """
    assert re.match(r"\d{4}-\d{2}-\d{2}", str(rows[0]["usage_start_time"]))
    assert isinstance(rows[0]["cost"], (int, float))


def test_gcp_cost_pins_have_not_drifted() -> None:
    """DRIFT: the consumer files still mention the paths pinned above."""
    for needle in ("service.description", "project.id", "sku.description", "location.region", "UNNEST(credits)"):
        assert cp.file_contains(_COSTS, needle), needle
    for needle in ("invoice", "cost_type", "credits", "labels"):
        assert cp.file_contains(_MAPPER, needle), needle
    assert cp.file_contains(_COLLECTOR, "DATE(usage_start_time)")
    assert cp.file_contains("backend/app/services/providers/gcp/connection_validator.py", '"billing"')
