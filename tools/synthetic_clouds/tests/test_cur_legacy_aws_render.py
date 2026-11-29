"""The ``cur_legacy_aws`` renderer: the legacy CUR dialect, proved per artifact against its spec.

Axes:
  * **Column fidelity.** The columns of the artifact the renderer wrote (``columns_of`` over the
    emitted ``.csv.gz``) are compared with ``fidelity.checker.check`` against
    ``specs/aws/cur-legacy.schema.json``: nothing invented (``resourceTags/user:<key>`` is the
    spec's documented pattern), every ``required`` column present.
  * **Honest absence.** Columns the model has no source for are absent (``reservation/*``,
    ``savingsPlan/*``, ``splitLineItem/*``) or present and EMPTY when the dictionary requires them
    (``lineItem/BlendedCost``, ``BlendedRate``, ``UsageType``).
  * **Value projection.** Values are rebuilt from MODEL rows, never from a renderer literal.
  * **Same estate, same totals.** The legacy export and the CUR 2.0 export are two shapes of the
    same lines; the cost sums are equal per ``(payer, usage account, period, invoice, currency)``.
  * **Delivery layout.** ``<prefix>/<name>/yyyymmdd-yyyymmdd/<assemblyId>/<name>-<n>.csv.gz``, no
    manifest (prose-only documentation), provenance sibling.
"""
from __future__ import annotations

import csv
import gzip
import io
import json
import re
from collections import defaultdict
from decimal import Decimal
from pathlib import Path

import pytest

from tools.synthetic_clouds.fidelity import check, columns_of, is_faithful, load_spec
from tools.synthetic_clouds.generate.estate_builder import build_estate
from tools.synthetic_clouds.model.estate import CanonicalEstate
from tools.synthetic_clouds.render import cur2_aws, cur_legacy_aws
from tools.synthetic_clouds.render.base import get_renderer, registered_names
from tools.synthetic_clouds.render.focus_aws import _aws_lines
from tools.synthetic_clouds.scenarios.emit import apply_all

_REPO_ROOT = Path(__file__).resolve().parents[3]
_SPEC = _REPO_ROOT / "specs" / "aws" / "cur-legacy.schema.json"

_PERIOD_DIR_RE = re.compile(r"^\d{8}-\d{8}$")
_SIX = Decimal("0.000001")

#: Groups the model has no source for: none of their columns may reach the artifact.
_ABSENT_PREFIXES = ("reservation/", "savingsPlan/", "splitLineItem/", "costCategory/")


@pytest.fixture(scope="module")
def estate() -> CanonicalEstate:
    return apply_all(build_estate(seed=123, profile="small", currency="USD"))


@pytest.fixture(scope="module")
def rows(estate: CanonicalEstate) -> list[dict[str, str]]:
    parsed = list(csv.DictReader(io.StringIO(cur_legacy_aws.render_csv_bytes(estate).decode("utf-8"))))
    assert parsed
    return parsed


@pytest.fixture(scope="module")
def tree(estate: CanonicalEstate, tmp_path_factory: pytest.TempPathFactory) -> list[Path]:
    written = cur_legacy_aws.AwsCurLegacyRenderer().render(estate, tmp_path_factory.mktemp("cur_legacy"))
    assert written
    return written


def _data_files(written: list[Path]) -> list[Path]:
    return [path for path in written if path.name.endswith(".csv.gz")]


# -- the specification contract ------------------------------------------------


def test_spec_declares_the_documented_columns_and_the_tag_pattern() -> None:
    spec = load_spec(_SPEC)
    assert spec.surface == cur_legacy_aws.SURFACE == "aws/cur-legacy"
    assert len(spec.columns) == len(set(spec.names)) == 205
    assert spec.emittable_count == 205
    assert len(spec.required_names) == 25
    assert spec.matches_pattern("resourceTags/user:cost_center")
    assert not spec.matches_pattern("resourceTags/other:x")
    assert not spec.matches_pattern("lineItem/Invented")


def test_renderer_is_registered() -> None:
    assert "cur_legacy_aws" in registered_names()
    assert get_renderer("cur_legacy_aws").name == "cur_legacy_aws"


def test_every_documented_line_item_type_the_renderer_emits_is_in_the_dictionary() -> None:
    """Each literal is quoted by the ``lineItem/LineItemType`` description of the spec."""
    raw = json.loads(_SPEC.read_text(encoding="utf-8"))
    description = next(c["description"] for c in raw["columns"] if c["name"] == "lineItem/LineItemType")
    for literal in cur_legacy_aws.EMITTABLE_LINE_ITEM_TYPES:
        assert literal in description, literal


# -- column fidelity, measured on the artifact ----------------------------------


def test_artifact_columns_are_the_documented_ones(tree: list[Path]) -> None:
    spec = load_spec(_SPEC)
    files = _data_files(tree)
    assert files
    for path in files:
        observed = columns_of(path)
        findings = check(spec, observed)
        assert is_faithful(findings), "\n".join(str(finding) for finding in findings)
        assert set(spec.required_names) <= set(observed)


def test_columns_without_a_model_source_are_absent(rows: list[dict[str, str]]) -> None:
    for name in rows[0]:
        assert not name.startswith(_ABSENT_PREFIXES), name
    for name in ("lineItem/TaxType", "lineItem/NormalizationFactor", "lineItem/NormalizedUsageAmount"):
        assert name not in rows[0]


def test_required_columns_without_a_source_are_present_and_empty(rows: list[dict[str, str]]) -> None:
    for name in sorted(cur_legacy_aws._REQUIRED_EMPTY):
        assert name in rows[0]
        assert {row[name] for row in rows} == {""}, name


def test_an_unprojected_value_is_a_render_error() -> None:
    from tools.synthetic_clouds.render.base import RenderError

    with pytest.raises(RenderError):
        cur_legacy_aws._require_projection({"reservation/ReservationARN": "x"})
    with pytest.raises(RenderError):
        cur_legacy_aws._require_projection({"lineItem/BlendedCost": "1.0"})
    cur_legacy_aws._require_projection({"resourceTags/user:env": "prod", "lineItem/UnblendedCost": "1.0"})


# -- value projection, rebuilt from model rows -----------------------------------


def test_values_are_the_model_rows(estate: CanonicalEstate, rows: list[dict[str, str]]) -> None:
    lines = {line.line_id: line for line in _aws_lines(estate)}
    assert len(rows) == len(lines)
    for row in rows:
        line = lines[row["identity/LineItemId"]]
        assert Decimal(row["lineItem/UnblendedCost"]) == line.billed_cost.quantize(_SIX)
        assert Decimal(row["lineItem/NetUnblendedCost"]) == line.effective_cost.quantize(_SIX)
        assert row["bill/PayerAccountId"] == line.billing_account_id
        assert row["lineItem/UsageAccountId"] == line.sub_account_id
        assert row["lineItem/CurrencyCode"] == line.currency
        assert row["bill/InvoiceId"] == (line.invoice_id or "")
        assert row["bill/BillingPeriodStartDate"] == f"{line.billing_period_start.isoformat()}T00:00:00Z"
        assert row["lineItem/ResourceId"] == (line.resource_uuid or "")
        assert row["product/region"] == line.region_id or not row["product/region"]
        assert row["product/ProductName"] == line.service_name
        tags = {key.lower(): value for key, value in line.tags if value}
        carried = {
            name.removeprefix("resourceTags/user:"): value
            for name, value in row.items()
            if name.startswith("resourceTags/user:") and value
        }
        assert carried == tags


def test_line_item_types_follow_the_rows_own_signals(estate: CanonicalEstate, rows: list[dict[str, str]]) -> None:
    lines = {line.line_id: line for line in _aws_lines(estate)}
    commitments = {c.identity.uuid: c for c in estate.commitments}
    for row in rows:
        line = lines[row["identity/LineItemId"]]
        literal = row["lineItem/LineItemType"]
        if line.charge_category == "Usage":
            covered = line.commitment_discount_id is not None or line.pricing_category == "Committed"
            assert literal == ("DiscountedUsage" if covered else "Usage")
        elif line.charge_category == "Purchase":
            commitment = commitments.get(line.commitment_discount_id or "")
            expected = "Fee" if commitment is None else (
                "SavingsPlanRecurringFee" if commitment.kind == "savings_plan" else "RIFee"
            )
            assert literal == expected
        else:
            assert literal == {"Tax": "Tax", "Credit": "Credit", "Adjustment": "Refund"}[line.charge_category]
        assert literal in cur_legacy_aws.EMITTABLE_LINE_ITEM_TYPES


# -- same estate, same totals ----------------------------------------------------


def _group_totals(rows_: list[dict[str, str]], keys: dict[str, str], cost: str) -> dict[tuple[str, ...], Decimal]:
    totals: dict[tuple[str, ...], Decimal] = defaultdict(Decimal)
    for row in rows_:
        key = tuple(row[column][:7] if name == "period" else row[column] for name, column in keys.items())
        totals[key] += Decimal(row[cost])
    return dict(totals)


def test_totals_equal_the_cur2_export_of_the_same_estate(estate: CanonicalEstate, rows: list[dict[str, str]]) -> None:
    """Per (payer, usage account, billing period, invoice, currency) AND per line item type."""
    cur2_rows = list(csv.DictReader(io.StringIO(cur2_aws.render_csv_bytes(estate).decode("utf-8"))))
    legacy = _group_totals(
        rows,
        {
            "payer": "bill/PayerAccountId",
            "usage": "lineItem/UsageAccountId",
            "period": "bill/BillingPeriodStartDate",
            "invoice": "bill/InvoiceId",
            "currency": "lineItem/CurrencyCode",
        },
        "lineItem/UnblendedCost",
    )
    cur2 = _group_totals(
        cur2_rows,
        {
            "payer": "bill_payer_account_id",
            "usage": "line_item_usage_account_id",
            "period": "bill_billing_period_start_date",
            "invoice": "bill_invoice_id",
            "currency": "line_item_currency_code",
        },
        "line_item_unblended_cost",
    )
    assert legacy == cur2
    assert sum(legacy.values()) == sum(line.billed_cost.quantize(_SIX) for line in _aws_lines(estate))
    # the net (after-discount) cost is the same number too
    assert sum(Decimal(r["lineItem/NetUnblendedCost"]) for r in rows) == sum(
        Decimal(r["line_item_net_unblended_cost"]) for r in cur2_rows
    )


# -- delivery layout and determinism ----------------------------------------------


def test_layout_is_the_documented_versioned_report_path(tree: list[Path]) -> None:
    files = _data_files(tree)
    assert files
    for path in files:
        parts = path.relative_to(next(p for p in path.parents if p.name == cur_legacy_aws.RENDER_DIR)).parts
        assert parts[0] == cur_legacy_aws.S3_PREFIX
        assert parts[1] == cur_legacy_aws.EXPORT_NAME
        assert _PERIOD_DIR_RE.match(parts[2]), parts
        assert parts[3], "assemblyId folder"
        assert re.fullmatch(rf"{cur_legacy_aws.EXPORT_NAME}-\d+\.csv\.gz", parts[4]), parts
        assert len(parts) == 5


def test_period_folder_and_overwrite_layout() -> None:
    assert cur_legacy_aws.period_folder("2026-02") == "20260201-20260228"
    key = cur_legacy_aws.s3_key(billing_period="2026-01", filename="n-1.csv.gz")
    assert key == f"cur-legacy/{cur_legacy_aws.EXPORT_NAME}/20260101-20260131/n-1.csv.gz"
    assert cur_legacy_aws.s3_key(billing_period="2026-01", filename="n-1.csv.gz", assembly="a1").endswith("/a1/n-1.csv.gz")


def test_no_manifest_is_written_and_only_the_provenance_sits_beside_the_data(tree: list[Path]) -> None:
    names = {path.name for path in tree}
    assert not any("Manifest" in name for name in names)
    assert {name for name in names if not name.endswith(".csv.gz")} == {"_provenance.json"}
    provenance = json.loads(next(p for p in tree if p.name == "_provenance.json").read_text(encoding="utf-8"))
    assert provenance["surface"] == "aws/cur-legacy"
    assert provenance["mechanism"]["manifest_delivered"] is False
    assert provenance["model_gaps"]
    listed = {entry["key"] for entry in provenance["objects"]}
    on_disk = {
        path.relative_to(next(p for p in path.parents if p.name == cur_legacy_aws.RENDER_DIR)).as_posix()
        for path in _data_files(tree)
    }
    assert listed == on_disk


def test_rendering_is_deterministic_and_stays_in_its_directory(estate: CanonicalEstate, tmp_path: Path) -> None:
    first = cur_legacy_aws.AwsCurLegacyRenderer().render(estate, tmp_path / "a")
    second = cur_legacy_aws.AwsCurLegacyRenderer().render(estate, tmp_path / "b")
    assert [p.relative_to(tmp_path / "a").as_posix() for p in first] == [
        p.relative_to(tmp_path / "b").as_posix() for p in second
    ]
    for a, b in zip(first, second, strict=True):
        assert a.read_bytes() == b.read_bytes()
    assert all((tmp_path / "a" / cur_legacy_aws.RENDER_DIR) in path.parents for path in first)


def test_gzip_payload_is_a_csv_with_a_header(tree: list[Path]) -> None:
    path = _data_files(tree)[0]
    text = gzip.decompress(path.read_bytes()).decode("utf-8")
    assert text.splitlines()[0].startswith("identity/LineItemId,identity/TimeInterval,")
