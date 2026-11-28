"""Consumer contract: the Simulador's AWS CUR 2.0 / FOCUS exports against CloudPilot's reader.

Approach per test (stated in each docstring):

* **real code** -- ``parser.py``, ``schemas/cur_ingestion.py`` and ``s3_reader.py`` of CloudPilot
  (``CLOUDPILOT_ROOT``, read only, no bytecode written) execute on bytes the Simulador's own
  renderers produced. ``s3_reader.py`` runs with only its ``AWSClient`` annotation import stubbed.
* **pinned fixture** -- not used on this surface.

Legacy CUR (``lineItem/...``) is NOT covered: the Simulador publishes no legacy spec and the
consumer picks the dialect from the file columns, so ``cur2``/``focus`` suffice (see
``docs/COBERTURA-CLOUDPILOT.md``, row ``cost-aws-cur-legacy``).
"""
from __future__ import annotations

import sys
from pathlib import Path
from types import ModuleType
from typing import Any

import pandas as pd
import pytest

from tools.synthetic_clouds.fidelity import load_spec
from tools.synthetic_clouds.generate.estate_builder import build_estate
from tools.synthetic_clouds.model.estate import CanonicalEstate
from tools.synthetic_clouds.render import cur2_aws, focus_aws
from tools.synthetic_clouds.scenarios.emit import apply_all
from tools.synthetic_clouds.tests import _cloudpilot_loader as cp

sys.dont_write_bytecode = True

_REPO = Path(__file__).resolve().parents[3]
_CUR2_SPEC = load_spec(_REPO / "specs" / "aws" / "bcm-data-exports-cur2.schema.json")
_FOCUS_SPEC = load_spec(_REPO / "specs" / "aws" / "bcm-data-exports-focus12.schema.json")

_PARSER = "backend/app/services/cur_ingestion/parser.py"
_S3_READER = "backend/app/services/cur_ingestion/s3_reader.py"


@pytest.fixture(scope="module")
def parser() -> ModuleType:
    return cp.load_cur_parser()


@pytest.fixture(scope="module")
def estate() -> CanonicalEstate:
    return apply_all(build_estate(seed=123, profile="small", currency="USD"))


@pytest.fixture(scope="module")
def cur2_frames(parser: ModuleType, estate: CanonicalEstate) -> dict[str, pd.DataFrame]:
    return {
        "parquet": parser.parse_cur_bytes(cur2_aws.render_parquet_bytes(estate), "cur2.snappy.parquet"),
        "csv.gz": parser.parse_cur_bytes(cur2_aws.render_csv_gz_bytes(estate), "cur2.csv.gz"),
    }


@pytest.fixture(scope="module")
def focus_frames(parser: ModuleType, estate: CanonicalEstate) -> dict[str, pd.DataFrame]:
    return {
        "parquet": parser.parse_cur_bytes(focus_aws.render_parquet_bytes(estate), "focus.snappy.parquet"),
        "csv.gz": parser.parse_cur_bytes(focus_aws.render_csv_gz_bytes(estate), "focus.csv.gz"),
    }


def _absent(columns: set[str], mapping: dict[str, tuple[str, ...]]) -> dict[str, tuple[str, ...]]:
    """Logical fields for which NO candidate column exists in the frame."""
    return {key: names for key, names in mapping.items() if not any(name in columns for name in names)}


def _fallbacks(columns: set[str], mapping: dict[str, tuple[str, ...]]) -> dict[str, str]:
    """Logical fields resolved by a non-first candidate: ``field -> column used``."""
    used: dict[str, str] = {}
    for key, names in mapping.items():
        present = [name for name in names if name in columns]
        if present and present[0] != names[0]:
            used[key] = present[0]
    return used


# ── contract: cost-aws-cur2-columns, cost-aws-cur-dialect ────────────────────


@pytest.mark.parametrize("fmt", ["parquet", "csv.gz"])
def test_cur2_dialect_and_columns_real_parser(
    parser: ModuleType, cur2_frames: dict[str, pd.DataFrame], fmt: str
) -> None:
    """REAL CODE: ``parser.py:238`` ``parse_cur_bytes``, ``:270`` ``_detect_dialect``, ``:162`` ``_CUR2_COLUMNS``.

    The Simulador's CUR 2.0 export (parquet and csv.gz) decodes, is detected as ``cur2``, and every
    logical field of ``_CUR2_COLUMNS`` resolves to a column the Simulador spec documents. The only
    non-first candidate used is ``region_id`` -> ``product_region_code`` (``product_region`` is a
    consumer-side guess that the spec does not document, so it is absent, never invented).
    Contract tests: ``cost-aws-cur2-columns`` and ``cost-aws-cur-dialect``.
    """
    frame = cur2_frames[fmt]
    columns = set(frame.columns)
    dialect, mapping = parser._detect_dialect(columns)
    assert dialect == "cur2"
    assert mapping is parser._CUR2_COLUMNS
    assert _absent(columns, parser._CUR2_COLUMNS) == {}
    assert _fallbacks(columns, parser._CUR2_COLUMNS) == {"region_id": "product_region_code"}
    documented = set(_CUR2_SPEC.emittable_names)
    for names in parser._CUR2_COLUMNS.values():
        used = [name for name in names if name in columns]
        assert used and all(name in documented for name in used), names
    assert "product_region" not in columns


@pytest.mark.parametrize("fmt", ["parquet", "csv.gz"])
def test_cur2_aggregates_invoice_rows_real_parser(
    parser: ModuleType, cur2_frames: dict[str, pd.DataFrame], fmt: str
) -> None:
    """REAL CODE: ``parser.py:309`` ``parse_cur_dataframe`` and ``:820`` ``aggregate_invoice_rows``.

    The CUR 2.0 frame aggregates to invoice rows with a positive billed cost and a USD currency.
    Contract test: ``cost-aws-cur2-columns``.
    """
    frame = cur2_frames[fmt]
    rows = parser.parse_cur_dataframe(frame)
    assert rows
    assert len(parser.aggregate_invoice_rows([frame])) == len(rows)
    assert {row.currency for row in rows} == {"USD"}
    assert sum(row.billed_cost for row in rows) > 0
    assert parser.parse_cur_cost_dataframe(frame)


def test_cur2_split_columns_are_declared_but_unpopulated(
    parser: ModuleType, cur2_frames: dict[str, pd.DataFrame]
) -> None:
    """REAL CODE: ``parser.py:180`` ``_CUR2_SPLIT_COLUMNS`` and ``:1396`` ``parse_cur2_scad_rows``.

    All eleven split columns are in the Simulador spec and in the export, but the estate carries no
    Split Cost Allocation Data (no EKS split), so every cell is empty and no line carries a split measure. This is why ``cost-aws-cur2-split`` stays ``partial``: filling them would be invention.
    """
    documented = set(_CUR2_SPEC.emittable_names)
    assert set(parser._CUR2_SPLIT_COLUMNS) <= documented
    for fmt, frame in cur2_frames.items():
        assert set(parser._CUR2_SPLIT_COLUMNS) <= set(frame.columns), fmt
        scad = parser.parse_cur2_scad_rows(frame)
        # No line carries a split measure, whichever serialization the consumer reads.
        assert all(
            getattr(row, field) is None
            for row in scad
            for field in ("split_cost", "net_split_cost", "actual_usage", "split_usage_ratio")
        ), fmt
    # csv.gz: empty cells decode as NaN, so the consumer selects no line at all.
    assert parser.parse_cur2_scad_rows(cur2_frames["csv.gz"]) == []
    # parquet: the cells are empty STRINGS (not null), so ``parse_cur2_scad_rows`` (``notna`` mask,
    # parser.py:~1425) selects every line as a SCAD line with all-None measures. CloudPilot-side
    # recommendation in the final report; the Simulador does not change the cell encoding.
    assert len(parser.parse_cur2_scad_rows(cur2_frames["parquet"])) == len(cur2_frames["parquet"])

def test_cur2_scad_rows_are_read_when_the_split_columns_carry_data(
    parser: ModuleType, cur2_frames: dict[str, pd.DataFrame]
) -> None:
    """REAL CODE: ``parser.py:1396`` ``parse_cur2_scad_rows`` on the Simulador's column shape.

    Shape check only: one real export row gets a split cost written into the Simulador's own
    ``split_line_item_*`` columns; the consumer then yields one SCAD line, proving the column names and
    the dialect gate agree. The value is a probe for the shape, not data the Simulador emits.
    """
    frame = cur2_frames["parquet"].head(1).copy()
    frame["split_line_item_split_cost"] = "1.5"
    rows = parser.parse_cur2_scad_rows(frame)
    assert len(rows) == 1
    assert str(rows[0].split_cost) == "1.5"


# ── contract: cost-aws-focus-columns ─────────────────────────────────────────


@pytest.mark.parametrize("fmt", ["parquet", "csv.gz"])
def test_focus_dialect_columns_and_aggregation_real_parser(
    parser: ModuleType, focus_frames: dict[str, pd.DataFrame], fmt: str
) -> None:
    """REAL CODE: ``parser.py:123`` ``_FOCUS_COLUMNS``, ``:270`` ``_detect_dialect``, ``:309`` aggregation.

    The FOCUS 1.2 export is detected as ``focus``, every logical field resolves to a column the
    Simulador spec documents, and the invoice rows aggregate. Contract tests: ``cost-aws-focus-columns``
    and ``cost-aws-cur-dialect``.
    """
    frame = focus_frames[fmt]
    columns = set(frame.columns)
    dialect, mapping = parser._detect_dialect(columns)
    assert dialect == "focus"
    assert mapping is parser._FOCUS_COLUMNS
    absent = _absent(columns, parser._FOCUS_COLUMNS)
    # ``sku_details`` (SkuPriceDetails) and ``usage_type`` (SkuMeter) are optional for the consumer.
    assert set(absent) <= {"usage_type", "sku_details"}, absent
    documented = set(_FOCUS_SPEC.emittable_names)
    for names in parser._FOCUS_COLUMNS.values():
        assert all(name in documented for name in names if name in columns), names
    assert parser.parse_cur_dataframe(frame)
    assert parser.parse_cur_cost_dataframe(frame)


# ── contract: cost-aws-cur-discover ──────────────────────────────────────────


class _FakeS3:
    """list_objects_v2 over a rendered tree; keys are what the delivery would publish."""

    def __init__(self, keys: list[str]) -> None:
        self._keys = keys

    def list_objects_v2(self, **kwargs: Any) -> dict[str, Any]:
        prefix = kwargs["Prefix"]
        return {
            "Contents": [{"Key": key} for key in self._keys if key.startswith(prefix)],
            "IsTruncated": False,
        }


class _FakeClient:
    def __init__(self, keys: list[str]) -> None:
        self._s3 = _FakeS3(keys)

    def client(self, service: str, region: str | None = None) -> _FakeS3:
        assert service == "s3"
        return self._s3


@pytest.mark.parametrize(
    ("renderer", "surface_dir", "prefix", "export_name"),
    [
        (cur2_aws, "cur2_aws", cur2_aws.S3_PREFIX, cur2_aws.EXPORT_NAME),
        (focus_aws, "aws_focus", focus_aws.S3_PREFIX, focus_aws.EXPORT_NAME),
    ],
    ids=["cur2", "focus12"],
)
def test_rendered_s3_layout_is_discovered_by_the_real_reader(
    estate: CanonicalEstate,
    tmp_path: Path,
    renderer: Any,
    surface_dir: str,
    prefix: str,
    export_name: str,
) -> None:
    """REAL CODE: ``s3_reader.py:122`` ``CurS3Reader.discover`` (``AWSClient`` import stubbed).

    The keys the Simulador publishes (render tree, ``_provenance.json`` excluded, as in
    ``deliver/surfaces.py``) are listed through the real ``discover``: every billing period of the
    estate is found, each with one execution and its data files. Contract test: ``cost-aws-cur-discover``.
    """
    reader_module = cp.load_s3_reader()
    renderer_cls = cur2_aws.AwsCur2Renderer if renderer is cur2_aws else focus_aws.AwsFocusRenderer
    renderer_cls().render(estate, tmp_path)
    root = tmp_path / surface_dir
    keys = sorted(
        path.relative_to(root).as_posix()
        for path in root.rglob("*")
        if path.is_file() and path.name != "_provenance.json"
    )
    assert keys
    reader = reader_module.CurS3Reader(_FakeClient(keys), "synthetic-bucket")
    groups = reader.discover(prefix, export_name)
    assert groups, f"discover found no period under {prefix}/{export_name}"
    assert [g.billing_period for g in groups] == sorted((g.billing_period for g in groups), reverse=True)
    for group in groups:
        assert group.billing_period.day == 1
        assert group.execution_id
        assert group.keys and all(reader_module._is_data_file(key) for key in group.keys)


def test_cur_s3_reader_regexes_are_still_the_ones_the_layout_assumes() -> None:
    """DRIFT (pinned lines): ``s3_reader.py:44`` / ``:48`` and ``:41`` data suffixes.

    The layout test above runs the real reader; this guards the documented assumption that both the
    legacy ``YYYYMMDD-YYYYMMDD`` and the ``billing_period=YYYY-MM`` partition (case-insensitive) stay.
    """
    assert cp.line_contains(_S3_READER, 44, "_RANGE_RE")
    assert cp.line_contains(_S3_READER, 48, "billing_period=")
    assert cp.file_contains(_S3_READER, "re.IGNORECASE")
    assert cp.line_contains(_S3_READER, 41, '".parquet", ".snappy.parquet", ".csv", ".csv.gz"')


# ── contract: CurConfig ──────────────────────────────────────────────────────


def test_cur_config_accepts_a_simulador_style_account() -> None:
    """REAL CODE: ``schemas/cur_ingestion.py:28`` ``CurExportFormat`` and ``:112`` ``CurConfig``.

    A Simulador-style S3 config (s3mock endpoint, path style, delivered prefix and export name)
    validates for ``focus``. ``cur2`` is NOT an allowed ``export_format``: a CUR 2.0 account is
    configured as ``focus`` and the parser picks ``cur2`` from the columns, never from the field
    (recorded as an open decision in the final report).
    """
    schemas = cp.load_cur_schemas()
    for prefix, name in ((focus_aws.S3_PREFIX, focus_aws.EXPORT_NAME), (cur2_aws.S3_PREFIX, cur2_aws.EXPORT_NAME)):
        config = schemas.CurConfig(
            enabled=True,
            s3_bucket="synthetic-focus12-daily-full",
            s3_prefix=prefix,
            export_name=name,
            export_format="focus",
            region="us-east-1",
            endpoint_url="http://s3mock:9090",
            s3_force_path_style=True,
        )
        assert config.export_format == "focus"
    with pytest.raises(ValueError):
        schemas.CurConfig(s3_bucket="b", export_name="n", export_format="cur2")
    with pytest.raises(ValueError):
        schemas.CurConfig(s3_bucket="s3://b", export_name="n")


def test_cloudpilot_cost_pins_have_not_drifted() -> None:
    """DRIFT (pinned lines): the symbols the tests above cite in ``parser.py``."""
    assert cp.line_contains(_PARSER, 123, "_FOCUS_COLUMNS")
    assert cp.line_contains(_PARSER, 162, "_CUR2_COLUMNS")
    assert cp.line_contains(_PARSER, 180, "_CUR2_SPLIT_COLUMNS")
    assert cp.line_contains(_PARSER, 270, "def _detect_dialect")
    assert cp.line_contains(_PARSER, 1396, "def parse_cur2_scad_rows")
    assert cp.file_contains("backend/app/schemas/cur_ingestion.py", 'CurExportFormat = Literal["cur-legacy", "focus"]')


def test_csv_gz_and_parquet_carry_the_same_columns(
    cur2_frames: dict[str, pd.DataFrame], focus_frames: dict[str, pd.DataFrame]
) -> None:
    """The two serializations offered to the consumer expose identical column sets."""
    assert set(cur2_frames["parquet"].columns) == set(cur2_frames["csv.gz"].columns)
    assert set(focus_frames["parquet"].columns) == set(focus_frames["csv.gz"].columns)
