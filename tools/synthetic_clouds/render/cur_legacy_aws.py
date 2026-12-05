"""AWS legacy Cost and Usage Report (CUR) renderer: ``aws/cur-legacy``.

Projects ``BillingLine`` rows into the legacy CUR column dialect
(``identity/LineItemId``, ``bill/PayerAccountId``, ``lineItem/UnblendedCost``, ...) that
``specs/aws/cur-legacy.schema.json`` documents from the *Data dictionary* of the Legacy
Cost and Usage Reports user guide, laid out as a legacy CUR delivered with report
versioning ("create new report version"):

    {prefix}/{report-name}/YYYYMMDD-YYYYMMDD/<assemblyId>/{report-name}-<n>.csv.gz
    {prefix}/{report-name}/_provenance.json

ONE FACT, TWO SHAPES
--------------------
The legacy CUR and CUR 2.0 describe the SAME billing line. This module does not recompute
a single money value, date, identifier or description: every value is read from the
record :func:`cur2_aws._record` already builds, and only RENAMED to its legacy column
(``line_item_unblended_cost`` -> ``lineItem/UnblendedCost``). The two AWS exports
therefore cannot disagree about a row, and the cost totals of the two are equal by
construction -- ``tests/test_cur_legacy_aws_render.py`` proves it through CloudPilot's own
aggregation. The one value the dialects decide differently is ``lineItem/LineItemType``,
see :func:`_line_item_type`.

WHICH COLUMNS APPEAR
--------------------
The data dictionary states that "All other columns are included in your report only if
your monthly AWS usage generates data to populate those columns", and that Identity, Bill
and LineItem columns are in every report. The header of a delivery is therefore the
spec's ``required`` columns plus every optional column some row actually fills, in the
spec's order, followed by the ``resourceTags/user:<key>`` columns (a documented PATTERN:
the key is the customer's, so the spec carries a ``column_patterns`` entry instead of an
enumeration). Nothing outside ``_PROJECTED`` may carry a value (:func:`_require_projection`).

WHAT THE MODEL CANNOT SUPPORT (and therefore stays out)
-------------------------------------------------------
* ``lineItem/BlendedCost``, ``lineItem/BlendedRate`` and ``lineItem/UsageType`` are
  required columns, so they are present, and EMPTY: a blended rate is an organization-wide
  average and the usage-type vocabulary (``USW2-BoxUsage:m2.2xlarge``) is not modelled.
* ``lineItem/TaxType``, ``lineItem/NormalizationFactor`` and ``lineItem/NormalizedUsageAmount``:
  no tax type or size-flexible normalization in the model.
* Line item types ``SavingsPlanCoveredUsage``, ``SavingsPlanNegation``,
  ``SavingsPlanUpfrontFee``, ``Discount``, ``BundledDiscount``, ``PrivateRateDiscount``,
  ``RIFee`` and ``FlatRateSubscription``: the estate folds a commitment's benefit into the
  line's ``billed_cost`` (there is no on-demand + negation pair, no upfront/recurring
  split, no discount line item; the Reserved Instances of the estate bill a recurring fee only and the covered usage is not relabelled), so emitting them would
  assign a meaning the model does not have. ``Credit`` is mapped but the sample estate has
  no credit line.
* ``reservation/*`` (applies to RI lines only), ``savingsPlan/*`` (the documentation lists
  the applicable line item types, none of which the model produces; ``SavingsPlanArn`` is
  documented for ``SavingsPlanUpfrontFee`` only and the start/end format is unpublished),
  ``splitLineItem/*`` (no split allocation) and ``costCategory/*`` (no rules) are not emitted.
* The report's manifest: the legacy documentation describes it in prose only (no key list),
  so no ``<report-name>-Manifest.json`` is written; the run is recorded in the sibling
  ``_provenance.json`` (ours by name and by construction), exactly as ``cur2_aws`` does.
"""

from __future__ import annotations

import csv
import gzip
import hashlib
import io
import json
from calendar import monthrange
from datetime import date
from pathlib import Path
from typing import Any

from tools.synthetic_clouds.fidelity.spec import SurfaceSpec, load_spec
from tools.synthetic_clouds.model.billing import BillingLine
from tools.synthetic_clouds.model.estate import CanonicalEstate
from tools.synthetic_clouds.render import cur2_aws
from tools.synthetic_clouds.render.aws_cluster_tag import cluster_name_tags
from tools.synthetic_clouds.render.base import RenderError
from tools.synthetic_clouds.render.focus_aws import (
    MAX_ROWS_PER_PART,
    _aws_lines,
    _execution_id,
    _Lookups,
    _periods,
    _views,
)

SURFACE = "aws/cur-legacy"

# The consumer's own choice (the report name and prefix are customer-defined in AWS).
EXPORT_NAME = "synthetic-cur-legacy-daily"
S3_PREFIX = "cur-legacy"
DATA_SUFFIX = ".csv.gz"
PROVENANCE_FILE = "_provenance.json"
RENDER_DIR = "cur_legacy_aws"

SPEC_PATH = Path(__file__).resolve().parents[3] / "specs" / "aws" / "cur-legacy.schema.json"

#: The tag-column prefix the documentation names (``resourceTags/user:creator`` for a
#: ``user:Creator`` tag): the key is lower-cased in the column name.
_TAG_PREFIX = "resourceTags/user:"
#: The documented AWS-generated tag family (``resourceTags/aws:<tag-key>``); the estate fills only
#: ``resourceTags/aws:eks:cluster-name`` (``render/aws_cluster_tag.py``).
_AWS_TAG_PREFIX = "resourceTags/aws:"

# legacy column -> the CUR 2.0 record key holding the SAME fact (see "ONE FACT, TWO SHAPES").
_FROM_CUR2: dict[str, str] = {
    "identity/LineItemId": "identity_line_item_id",
    "identity/TimeInterval": "identity_time_interval",
    "bill/BillingEntity": "bill_billing_entity",
    "bill/BillingPeriodEndDate": "bill_billing_period_end_date",
    "bill/BillingPeriodStartDate": "bill_billing_period_start_date",
    "bill/BillType": "bill_bill_type",
    "bill/InvoiceId": "bill_invoice_id",
    "bill/InvoicingEntity": "bill_invoicing_entity",
    "bill/PayerAccountId": "bill_payer_account_id",
    "lineItem/AvailabilityZone": "line_item_availability_zone",
    "lineItem/CurrencyCode": "line_item_currency_code",
    "lineItem/LegalEntity": "line_item_legal_entity",
    "lineItem/LineItemDescription": "line_item_line_item_description",
    "lineItem/NetUnblendedCost": "line_item_net_unblended_cost",
    "lineItem/NetUnblendedRate": "line_item_net_unblended_rate",
    "lineItem/Operation": "line_item_operation",
    "lineItem/ProductCode": "line_item_product_code",
    "lineItem/ResourceId": "line_item_resource_id",
    "lineItem/UnblendedCost": "line_item_unblended_cost",
    "lineItem/UnblendedRate": "line_item_unblended_rate",
    "lineItem/UsageAccountId": "line_item_usage_account_id",
    "lineItem/UsageAmount": "line_item_usage_amount",
    "lineItem/UsageEndDate": "line_item_usage_end_date",
    "lineItem/UsageStartDate": "line_item_usage_start_date",
    "pricing/publicOnDemandCost": "pricing_public_on_demand_cost",
    "pricing/publicOnDemandRate": "pricing_public_on_demand_rate",
    "pricing/RateId": "pricing_rate_id",
    "pricing/term": "pricing_term",
    "pricing/unit": "pricing_unit",
    "product/ProductFamily": "product_product_family",
    "product/location": "product_location",
    "product/operation": "product_operation",
    "product/region": "product_region_code",
    "product/servicecode": "product_servicecode",
    "product/sku": "product_sku",
    "discount/TotalDiscount": "discount_total_discount",
}

# Required columns the model has no source for: present, and always empty.
_REQUIRED_EMPTY: frozenset[str] = frozenset({"lineItem/BlendedCost", "lineItem/BlendedRate", "lineItem/UsageType"})

# Columns that may carry a value. ``lineItem/LineItemType`` and ``product/ProductName`` have a
# dedicated source; the rest are renames of CUR 2.0 facts. A value anywhere else is a render error.
_OWN_SOURCE: frozenset[str] = frozenset({"lineItem/LineItemType", "product/ProductName"})
_PROJECTED: frozenset[str] = frozenset(_FROM_CUR2) | _OWN_SOURCE

# The line item types this renderer can emit (CloudPilot's ``_LINE_ITEM_TYPE_TO_CATEGORY``
# knows 14; the others are listed in the module docstring with the reason).
EMITTABLE_LINE_ITEM_TYPES: tuple[str, ...] = (
    "Usage",
    "DiscountedUsage",
    "SavingsPlanRecurringFee",
    "RIFee",
    "Fee",
    "Tax",
    "Credit",
    "Refund",
)

MODEL_GAPS: tuple[str, ...] = (
    "lineItem/BlendedCost, lineItem/BlendedRate: organization-wide blended rate not modelled (columns present, empty)",
    "lineItem/UsageType: usage-type vocabulary not modelled (column present, empty)",
    "lineItem/TaxType, lineItem/NormalizationFactor, lineItem/NormalizedUsageAmount: not modelled",
    "line item types SavingsPlanCoveredUsage/SavingsPlanNegation/SavingsPlanUpfrontFee/Discount/BundledDiscount/"
    "PrivateRateDiscount/FlatRateSubscription: the commitment benefit is folded into billed_cost; no negation pair, "
    "upfront/recurring split or discount line item in the model",
    "SavingsPlanRecurringFee for a savings-plan purchase line: the payment option (No/Partial/All Upfront) is not modelled",
    "reservation/*: only the RIFee lines of the estate's Reserved Instances carry reservation columns (id, start/end, "
    "availability zone); the fee accounting, units and modification status are not modelled",
    "savingsPlan/*: documented line item types not produced by the model; SavingsPlanArn documented for SavingsPlanUpfrontFee only; "
    "start/end format unpublished",
    "splitLineItem/*, costCategory/*: no split allocation or Cost Category rules in the model",
)


def specification() -> SurfaceSpec:
    """Load the cited specification for ``aws/cur-legacy``."""
    return load_spec(SPEC_PATH)


def _columns_of_spec() -> tuple[str, ...]:
    """Return the spec's column names in spec order, refusing a column that does not belong."""
    spec = specification()
    refused = tuple(column.name for column in spec.columns if not column.belongs_to_schema)
    if refused:
        raise RenderError(f"cur_legacy_aws: colunas da spec sem contrato para emitir: {list(refused)}")
    return tuple(column.name for column in spec.columns)


_SPEC_COLUMNS: tuple[str, ...] = _columns_of_spec()
_REQUIRED: tuple[str, ...] = tuple(specification().required_names)

# A renderer entry that is not a documented column is a bug, caught at import time.
_unknown = (_PROJECTED | _REQUIRED_EMPTY) - set(_SPEC_COLUMNS)
if _unknown:  # pragma: no cover - guards a spec edit
    raise RenderError(f"cur_legacy_aws: colunas fora da spec: {sorted(_unknown)}")


def _line_item_type(line: BillingLine, lookups: _Lookups) -> str:
    """Return the documented ``lineItem/LineItemType`` literal for ``line``.

    The signals are the row's own, and the mapping to CloudPilot's ChargeCategory is the same
    as the CUR 2.0 export's (so the aggregation of the two is identical):

    * ``Usage`` covered by a commitment (or priced in the ``Committed`` tier) is
      ``DiscountedUsage`` -- the model's ``billed_cost`` already carries the benefit, which is
      what a DiscountedUsage line carries;
    * an uncovered ``Usage`` row is ``Usage``;
    * a ``Purchase`` naming no commitment is ``Fee``; naming a savings plan,
      ``SavingsPlanRecurringFee``; naming a reservation, ``RIFee``;
    * ``Tax`` -> ``Tax``, ``Credit`` -> ``Credit``, ``Adjustment`` -> ``Refund`` (the only
      documented corrective literal, the same decision ``cur2_aws`` records).
    """
    category = line.charge_category
    if category == "Usage":
        committed = line.commitment_discount_id is not None or line.pricing_category == "Committed"
        return "DiscountedUsage" if committed else "Usage"
    if category == "Purchase":
        commitment = lookups.commitment_by_id.get(line.commitment_discount_id or "")
        if commitment is None:
            return "Fee"
        return "SavingsPlanRecurringFee" if commitment.kind == "savings_plan" else "RIFee"
    return {"Tax": "Tax", "Credit": "Credit", "Adjustment": "Refund"}.get(category, "")


def _record(line: BillingLine, lookups: _Lookups) -> dict[str, str]:
    """Return the legacy record for ``line`` (static columns plus ``resourceTags/user:*``)."""
    source = cur2_aws._record(line, lookups)
    record: dict[str, str] = {name: str(source[key]) for name, key in _FROM_CUR2.items()}
    record["lineItem/LineItemType"] = _line_item_type(line, lookups)
    record["product/ProductName"] = line.service_name
    for name in _REQUIRED_EMPTY:
        record[name] = ""
    for key, value in line.tags:
        if value:
            record[f"{_TAG_PREFIX}{key.lower()}"] = str(value)
    for key, value in cluster_name_tags(line, lookups.resource_by_uuid):
        record[f"resourceTags/{key}"] = value
    return record


def _require_projection(record: dict[str, str]) -> None:
    """Fail closed when a record fills a column outside the projected set.

    ``resourceTags/user:*`` is the documented pattern and is the only open family.
    """
    unknown = sorted(
        name
        for name, value in record.items()
        if value and name not in _PROJECTED and not name.startswith((_TAG_PREFIX, _AWS_TAG_PREFIX))
    )
    if unknown:
        raise RenderError(
            f"cur_legacy_aws: preencheu colunas sem fonte no modelo canonico (lacuna, nao valor): {unknown}"
        )
    empty_required = sorted(name for name in _REQUIRED_EMPTY if record.get(name))
    if empty_required:
        raise RenderError(f"cur_legacy_aws: colunas sem fonte receberam valor: {empty_required}")


def _header(records: list[dict[str, str]]) -> tuple[str, ...]:
    """The delivery's columns: required + every optional column some row fills + tag columns."""
    filled = {name for record in records for name, value in record.items() if value}
    static = tuple(name for name in _SPEC_COLUMNS if name in _REQUIRED or name in filled)
    tags = sorted(name for name in filled if name.startswith((_TAG_PREFIX, _AWS_TAG_PREFIX)))
    return static + tuple(tags)


def _net_columns_apply(lines: list[BillingLine]) -> bool:
    """``lineItem/NetUnblended*`` is "included only when your account has a discount"."""
    return any(line.effective_cost != line.billed_cost for line in lines)


def _rows(estate: CanonicalEstate, lines: list[BillingLine]) -> tuple[tuple[str, ...], list[dict[str, str]]]:
    lookups = _Lookups(estate)
    records = [_record(line, lookups) for line in lines]
    for record in records:
        _require_projection(record)
    if not _net_columns_apply(lines):
        for record in records:
            record.pop("lineItem/NetUnblendedCost", None)
            record.pop("lineItem/NetUnblendedRate", None)
    return _header(records), records


def _csv_bytes(header: tuple[str, ...], records: list[dict[str, str]]) -> bytes:
    buffer = io.StringIO(newline="")
    writer = csv.DictWriter(buffer, fieldnames=list(header), restval="", extrasaction="raise", lineterminator="\n")
    writer.writeheader()
    for record in records:
        writer.writerow(record)
    return buffer.getvalue().encode("utf-8")


def render_csv_bytes(estate: CanonicalEstate) -> bytes:
    """Return the legacy CUR CSV bytes for every AWS line (one file, one header)."""
    header, records = _rows(estate, _aws_lines(estate))
    return _csv_bytes(header, records)


def render_csv_gz_bytes(estate: CanonicalEstate) -> bytes:
    """Return the gzip of :func:`render_csv_bytes` (the documented ``.csv.gz`` name)."""
    return gzip.compress(render_csv_bytes(estate), mtime=0)


def period_folder(billing_period: str) -> str:
    """Return the ``yyyymmdd-yyyymmdd`` folder for a ``YYYY-MM`` period.

    The user guide's own example is ``20160101-20160131`` (first to last day of the month).
    """
    year, month = (int(part) for part in billing_period.split("-"))
    first = date(year, month, 1)
    last = date(year, month, monthrange(year, month)[1])
    return f"{first:%Y%m%d}-{last:%Y%m%d}"


def s3_key(
    *,
    billing_period: str,
    filename: str,
    assembly: str | None = None,
    prefix: str = S3_PREFIX,
    export_name: str = EXPORT_NAME,
) -> str:
    """Return the S3 key of one object.

    With ``assembly`` this is the "create new report version" layout
    (``<prefix>/<name>/yyyymmdd-yyyymmdd/<assemblyId>/<file>``); without it, the "overwrite
    existing report" layout (``<prefix>/<name>/yyyymmdd-yyyymmdd/<file>``).
    """
    head = f"{prefix}/{export_name}/{period_folder(billing_period)}"
    return f"{head}/{assembly}/{filename}" if assembly else f"{head}/{filename}"


def schema_fingerprint() -> str:
    """Return a stable digest of the spec's column set."""
    return hashlib.sha256("\n".join(sorted(_SPEC_COLUMNS)).encode()).hexdigest()


def provenance_record(*, estate: CanonicalEstate, objects: list[dict[str, Any]]) -> dict[str, Any]:
    """Return the run's provenance record (the manifest's place; see the module docstring)."""
    raw = json.loads(SPEC_PATH.read_text(encoding="utf-8"))
    return {
        "kind": "provenance",
        "surface": SURFACE,
        "spec": f"specs/aws/{SPEC_PATH.name}",
        "seed": estate.seed,
        "profile": estate.profile,
        "currency": estate.currency,
        "mechanism": {
            "kind": "s3",
            "export_name": EXPORT_NAME,
            "prefix": S3_PREFIX,
            "layout": "create-new-report-version",
            "period_folder": "yyyymmdd-yyyymmdd",
            "format": "csv",
            "compression": "gzip",
            "manifest_delivered": False,
            "manifest_note": (
                "The legacy documentation describes the manifest in prose only (no key list or example); "
                "a document whose field names we chose is the same fabrication as an invented column."
            ),
        },
        "columns": {"documented": len(_SPEC_COLUMNS), "schema_fingerprint": schema_fingerprint()},
        "line_item_types_emittable": list(EMITTABLE_LINE_ITEM_TYPES),
        "model_gaps": list(MODEL_GAPS),
        "totals": {
            "objects": len(objects),
            "records": sum(int(entry["recordCount"]) for entry in objects),
            "bytes": sum(int(entry["bytes"]) for entry in objects),
        },
        "objects": objects,
        "manifest": raw.get("manifest", {}),
    }


def _write_object(path: Path, payload: bytes, written: list[Path]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(payload)
    if path not in written:
        written.append(path)


def _write_execution(
    *,
    target: Path,
    estate: CanonicalEstate,
    billing_period: str,
    view: list[BillingLine],
    written: list[Path],
    objects: list[dict[str, Any]],
) -> None:
    """Write one assembly's data files (the manifest is recorded in the provenance, not written)."""
    if not view:
        return
    export_time = max(line.export_time for line in view)
    assembly = _execution_id(estate, billing_period, export_time)
    header, records = _rows(estate, view)
    for start in range(0, len(records), MAX_ROWS_PER_PART):
        chunk = records[start : start + MAX_ROWS_PER_PART]
        number = start // MAX_ROWS_PER_PART + 1
        payload = gzip.compress(_csv_bytes(header, chunk), mtime=0)
        key = s3_key(billing_period=billing_period, filename=f"{EXPORT_NAME}-{number}{DATA_SUFFIX}", assembly=assembly)
        _write_object(target / key, payload, written)
        objects.append(
            {
                "key": key,
                "billing_period": billing_period,
                "assembly": assembly,
                "bytes": len(payload),
                "recordCount": len(chunk),
                "md5": hashlib.md5(payload, usedforsecurity=False).hexdigest(),  # noqa: S324
            }
        )


class AwsCurLegacyRenderer:
    """Renders the canonical estate to an AWS legacy CUR delivery tree."""

    name = "cur_legacy_aws"

    def render(self, estate: CanonicalEstate, out_dir: Path) -> list[Path]:
        """Write the tree under ``out_dir/cur_legacy_aws/``; return written paths."""
        target = out_dir / RENDER_DIR
        written: list[Path] = []
        objects: list[dict[str, Any]] = []
        for billing_period, lines in _periods(_aws_lines(estate)).items():
            for view in _views(lines):
                _write_execution(
                    target=target,
                    estate=estate,
                    billing_period=billing_period,
                    view=view,
                    written=written,
                    objects=objects,
                )
        provenance = target / PROVENANCE_FILE
        provenance.parent.mkdir(parents=True, exist_ok=True)
        provenance.write_text(
            json.dumps(provenance_record(estate=estate, objects=objects), indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        written.append(provenance)
        return written
