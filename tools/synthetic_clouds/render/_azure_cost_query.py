"""Cost Management Query projection: ``properties.columns``/``properties.rows`` (design §5, DISCOVERY §2.3).

Projects ``estate.billing_lines`` into the tabular ``QueryResult`` shape the real
``CostManagementClient.query.usage(...)`` returns (DISCOVERY §2.3): a
``QueryDefinition`` carries an ``aggregation`` (user-chosen alias -> measure)
and a ``grouping`` list of dimensions, and the response echoes **the requested
aliases and dimensions as columns**, in the order the request asked for them.
That is why this module no longer hard-codes ``PreTaxCost``: the column name is
whatever alias the caller sent (CloudPilot asks for
``CostInBillingCurrency``), and the dimension columns are the requested
dimensions — not a fixed four.

This is a NATIVE input (the as-charged cost rows Azure itself returns); it is
never a FinOps-computed output. The money measure is the line's
``billed_cost`` (ActualCost semantics), summed per grouping bucket per period.

Dimension values are projections of the canonical estate, using the same
identity functions the FOCUS renderer uses, so the two surfaces cannot disagree:
``SubscriptionId`` is ``azure_subscription_guid`` of the line's scope label and
the billing/subscription names are the estate's own (unmarked). A dimension the
estate does not carry projects the empty string — absence is absence.

Billing-period dimension values
-------------------------------
For ``granularity=DAILY`` the estate's unit IS the usage day, so
``BillingPeriodStartDate``/``BillingPeriodEndDate`` project that day. This is
deliberate: CloudPilot's Azure mapper derives ``ChargePeriodStart`` from the row
date and falls back to the billing-period start, and its natural key includes
both — projecting a month-long billing period onto a one-day row would collapse
every day of the month onto the same key. ``granularity=MONTHLY`` projects the
line's real billing period.

Column metadata and cell types (FEAT-003, consulted 2026-11-28)
---------------------------------------------------------------
The official page "Query - Usage" (api-version 2025-03-01,
https://learn.microsoft.com/en-us/rest/api/cost-management/query/usage?view=rest-cost-management-2025-03-01)
publishes ``QueryColumn`` as ``{name, type}`` and shows exactly two ``type`` strings in every
response example: ``"Number"`` (the aggregated cost and ``UsageDate``) and ``"String"``
(``ResourceGroup``, ``ResourceType``, ``Currency``). ``UsageDate`` is a **Number** whose cell is
the integer ``YYYYMMDD`` (``20180331``), not an ISO string. No page publishes a ``"DateTime"``
type for a Query column, so none is emitted: every dimension column is ``"String"``, the one
type the page shows for a dimension. The type of the two billing-period dimensions is the
documented gap (``unverified`` in the spec), not a value.
``nextLink`` lives at ``properties.nextLink`` (``QueryResult`` table, same page): the envelope
:func:`query_result` builds has no top-level ``nextLink``.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_EVEN, Decimal
from typing import Any

from tools.synthetic_clouds.generate.constants import PROVIDER_AZURE
from tools.synthetic_clouds.model.billing import BillingLine
from tools.synthetic_clouds.model.estate import CanonicalEstate
from tools.synthetic_clouds.model.identity import azure_subscription_guid
from tools.synthetic_clouds.model.azure_arm import arm_resource_id
from tools.synthetic_clouds.render.consumed_hours import CONSUMED_HOURS_CAP, consumed_hours_quantity, consumed_scale_by_line
from tools.synthetic_clouds.render.markers import unmarked_name

_SIX = Decimal("0.000001")

# Grouping dimensions the previous fixed projection emitted. Kept as the
# default so callers that do not send a grouping (unit tests, smoke checks)
# still get the historical four-dimension shape.
GROUPING_DIMENSIONS: tuple[str, ...] = (
    "ServiceName",
    "ResourceGroupName",
    "ResourceLocation",
    "ResourceId",
)

# Column metadata types: the two strings the official "Query - Usage" response examples
# publish (see the module docstring). No ``DateTime`` type is documented for a Query column.
_COLUMN_TYPE_NUMBER = "Number"
_COLUMN_TYPE_STRING = "String"

_GRANULARITIES: frozenset[str] = frozenset({"daily", "monthly"})

# Dimensions a daily/monthly row can carry, derived from the estate. Any other
# requested dimension projects the empty string rather than an invented value.
_DATE_DIMENSIONS: frozenset[str] = frozenset(
    {"BillingPeriodStartDate", "BillingPeriodEndDate"}
)


@dataclass(slots=True, frozen=True)
class _Lookups:
    """Estate-wide names the billing line cannot resolve by itself."""

    seed: int
    subscription_name: dict[str, str]
    billing_account_name: dict[str, str]
    # K8S-FINAL / item 4: uuid -> Resource, to build the ARM ResourceId in the Query API.
    resource_by_uuid: dict[str, Any]


def _build_lookups(estate: CanonicalEstate) -> _Lookups:
    return _Lookups(
        seed=estate.seed,
        resource_by_uuid={r.identity.uuid: r for r in estate.resources},
        subscription_name={
            subscription.subscription_id: unmarked_name(subscription.name)
            for group in estate.azure_mgmt_groups
            for subscription in group.subscriptions
        },
        billing_account_name={
            account.billing_account_id: unmarked_name(account.name)
            for account in estate.billing_accounts
        },
    )


def _money(value: Decimal) -> Decimal:
    return value.quantize(_SIX, ROUND_HALF_EVEN)


def _resource_group_name(line: BillingLine) -> str:
    """Derive a ResourceGroupName dimension value from the resource identity.

    The FR-D5 null-resource line has no resource group (empty, mirroring the
    FOCUS renderer's empty ResourceId for that line).
    """
    if line.resource_uuid is None:
        return ""
    # Native rows group by the subscription scope's resource group; the estate
    # does not model a separate RG string, so the sub-account scopes the bucket.
    return line.sub_account_id


def _resource_id(line: BillingLine, lookups: _Lookups | None = None) -> str:
    """K8S-FINAL / item 4: the ARM id of the resource (the Query API publishes ResourceId.n    as the ARM resource id); the estate uuid only for a type with no ARM path."""
    if line.resource_uuid is None:
        return ""
    if lookups is not None:
        resource = lookups.resource_by_uuid.get(line.resource_uuid)
        if resource is not None:
            arm = arm_resource_id(resource, seed=lookups.seed)
            if arm:
                return arm
    return line.resource_uuid


def _period_key(line: BillingLine, granularity: str) -> date:
    """Return the period bucket key for the granularity."""
    if granularity == "monthly":
        return line.billing_period_start
    return line.charge_period_start.date()


def _dimension_value(name: str, line: BillingLine, lookups: _Lookups, granularity: str) -> str:
    """Return one dimension's value from the line (empty when not modelled)."""
    if name == "ServiceName":
        return line.service_name
    if name == "MeterCategory":
        # Azure's MeterCategory is the service classification (e.g. "Virtual
        # Machines"), which is exactly what the estate carries as service_name.
        return line.service_name
    if name == "ResourceGroupName":
        return _resource_group_name(line)
    if name == "ResourceLocation":
        return line.region_name
    if name == "ResourceId":
        return _resource_id(line, lookups)
    if name == "SubscriptionId":
        return azure_subscription_guid(lookups.seed, line.sub_account_id)
    if name == "SubscriptionName":
        # The hierarchy keys its subscriptions by the same scope label the
        # billing line carries (``sub-01``); the GUID is derived for the id.
        return lookups.subscription_name.get(line.sub_account_id, "")
    if name == "ChargeType":
        return line.charge_category
    if name == "UnitOfMeasure":
        return line.pricing_unit
    if name == "BillingCurrency":
        return line.currency
    if name == "PricingCurrency":
        return line.currency
    if name == "BillingAccountId":
        return line.billing_account_id
    if name == "BillingAccountName":
        return lookups.billing_account_name.get(line.billing_account_id, "")
    if name == "InvoiceId":
        return line.invoice_id or ""
    if name == "BenefitId":
        return line.commitment_discount_id or ""
    if name == "BillingPeriodStartDate":
        return (
            line.billing_period_start
            if granularity == "monthly"
            else line.charge_period_start.date()
        ).isoformat()
    if name == "BillingPeriodEndDate":
        return (
            line.billing_period_end
            if granularity == "monthly"
            else line.charge_period_start.date()
        ).isoformat()
    # Dimensions the estate does not model (PublisherName, ProductName,
    # PricingModel, BillingProfileId, ReservationId, ...) stay empty: a value
    # invented here would be indistinguishable from a real one downstream.
    return ""


def _dimension_values(
    line: BillingLine,
    lookups: _Lookups,
    *,
    dimensions: Sequence[str],
    granularity: str,
) -> tuple[str, ...]:
    """Return the grouping bucket key: one value per requested dimension."""
    return tuple(
        _dimension_value(name, line, lookups, granularity) for name in dimensions
    )


def _column_type(name: str) -> str:
    """Every dimension column is ``String`` -- the only type the page shows for one."""
    del name
    return _COLUMN_TYPE_STRING


def build_columns(
    *,
    aggregations: Mapping[str, str] | None = None,
    dimensions: Sequence[str] | None = None,
) -> list[dict[str, str]]:
    """Return ``properties.columns`` in request order (aliases, date, dims, currency)."""
    aliases = list(aggregations if aggregations is not None else {"PreTaxCost": "Cost"})
    dims = list(dimensions if dimensions is not None else GROUPING_DIMENSIONS)
    columns: list[dict[str, str]] = [
        {"name": alias, "type": _COLUMN_TYPE_NUMBER} for alias in aliases
    ]
    columns.append({"name": "UsageDate", "type": _COLUMN_TYPE_NUMBER})
    columns.extend({"name": name, "type": _column_type(name)} for name in dims)
    columns.append({"name": "Currency", "type": _COLUMN_TYPE_STRING})
    return columns


def usage_date_cell(day_iso: str) -> int:
    """``UsageDate`` cell: the integer ``YYYYMMDD`` of the official response examples."""
    return int(day_iso.replace("-", ""))


def _measure_value(line: BillingLine, measure: str, consumed_scales: Mapping[str, Decimal] | None = None) -> Decimal:
    """Return the value of one aggregation's source measure for a line.

    K8S-FINAL / R3: the UsageQuantity (consumed Hours) is capped per resource-day at
    24 h (`consumed_hours_quantity`); the Cost measure is untouched.
    """
    if measure in {"UsageQuantity", "Quantity", "Usage"}:
        return consumed_hours_quantity(line, consumed_scales)
    # "Cost" is the only measure the estate carries as money; an alias asking
    # for anything else still sums the same as-charged cost, never a zero.
    return line.billed_cost


def build_rows(
    lines: Sequence[BillingLine],
    *,
    granularity: str,
    currency: str,
    aggregations: Mapping[str, str] | None = None,
    dimensions: Sequence[str] | None = None,
    lookups: _Lookups | None = None,
    consumed_scales: Mapping[str, Decimal] | None = None,
) -> list[list[object]]:
    """Return ``properties.rows`` — one row per (period, requested grouping).

    Each row is ``[<aggregation alias values...>, UsageDate, <dimensions...>,
    Currency]`` matching :func:`build_columns`. Rows are summed per measure and
    deterministically ordered.
    """
    agg = dict(aggregations if aggregations is not None else {"PreTaxCost": "Cost"})
    dims = list(dimensions if dimensions is not None else GROUPING_DIMENSIONS)
    if lookups is None:
        raise ValueError("lookups are required to project dimension values")
    buckets: dict[tuple[str, ...], list[Decimal]] = {}
    for line in lines:
        period = _period_key(line, granularity)
        key = (period.isoformat(), *_dimension_values(line, lookups, dimensions=dims, granularity=granularity))
        sums = buckets.get(key)
        if sums is None:
            sums = [Decimal("0") for _ in agg]
            buckets[key] = sums
        for index, measure in enumerate(agg.values()):
            sums[index] += _measure_value(line, measure, consumed_scales)
    ordered = sorted(buckets.items(), key=lambda item: item[0])
    rows: list[list[object]] = []
    for key, sums in ordered:
        period_iso, dimension_values = key[0], list(key[1:])
        rows.append(
            [
                *[float(_money(value)) for value in sums],
                usage_date_cell(period_iso),
                *dimension_values,
                currency,
            ]
        )
    return rows


def project_cost_query(
    estate: CanonicalEstate,
    *,
    granularity: str = "daily",
    aggregations: Mapping[str, str] | None = None,
    dimensions: Sequence[str] | None = None,
) -> dict[str, Any]:
    """Return ``{columns, rows}`` for the Query API (native ActualCost shape).

    ``granularity`` defaults to ``daily``; ``monthly`` buckets by billing period.
    Raises :class:`ValueError` on an unknown granularity (routers map it to a 400
    Azure envelope).

    Only this tenant's own lines are projected. The canonical estate carries every
    provider's billing lines, and the export renderer has always filtered to
    ``Microsoft Azure`` (``render/focus_azure.py``); this projection did not, so the
    Cost Management Query API answered with AWS and GCP services mixed in (observed:
    ``AWS Lambda``, region ``South America (Sao Paulo)``). That is not cosmetic: this
    endpoint is the reference FinOps ingestion compares its Azure-only promoted
    total against, so the mixture guaranteed a permanent parity mismatch.
    """
    if granularity not in _GRANULARITIES:
        raise ValueError(f"granularity must be one of {sorted(_GRANULARITIES)}, got {granularity!r}")
    azure_lines = [
        line for line in estate.billing_lines if line.service_provider_name == PROVIDER_AZURE
    ]
    lookups = _build_lookups(estate)
    consumed_scales = consumed_scale_by_line(estate.billing_lines)
    columns = build_columns(aggregations=aggregations, dimensions=dimensions)
    rows = build_rows(
        azure_lines, consumed_scales=consumed_scales,
        granularity=granularity,
        currency=estate.currency,
        aggregations=aggregations,
        dimensions=dimensions,
        lookups=lookups,
    )
    # K8S-FINAL / R3: the Query API aggregate SUM of UsageQuantity is also capped -
    # the per-line cap is not enough once several meters of one resource are summed.
    rows = _cap_usage_quantity_rows(rows, aggregations=aggregations, dimensions=dimensions)
    return {"columns": columns, "rows": rows}



def _cap_usage_quantity_rows(
    rows: list[list[object]],
    *,
    aggregations: Mapping[str, str] | None,
    dimensions: Sequence[str] | None,
) -> list[list[object]]:
    """K8S-FINAL / R3: cap the aggregated UsageQuantity of a (day, ResourceId) at 24 h.

    The Query API SUMs the UsageQuantity measure over every line of a group, so
    several meters of the same resource on the same day add up past 24 h even when
    each line was capped.  Group the projected rows by (UsageDate, ResourceId) and,
    when the total passes 24 h, scale the UsageQuantity column of the group so the
    total is 24 h (the Cost columns are untouched).
    """
    if aggregations is None:
        aggregations = {"PreTaxCost": "Cost"}
    dims = list(dimensions if dimensions is not None else GROUPING_DIMENSIONS)
    aliases = list(aggregations)
    usage_indexes = [
        index
        for index, alias in enumerate(aliases)
        if aggregations[alias] in {"UsageQuantity", "Quantity", "Usage"}
    ]
    if not usage_indexes or "ResourceId" not in dims:
        return rows
    date_index = len(aliases)
    resource_index = date_index + 1 + dims.index("ResourceId")
    totals: dict[tuple[object, object], Decimal] = {}
    for row in rows:
        key = (row[date_index], row[resource_index])
        totals[key] = totals.get(key, Decimal("0")) + Decimal(str(row[usage_indexes[0]]))
    for row in rows:
        total = totals[(row[date_index], row[resource_index])]
        if total <= CONSUMED_HOURS_CAP:
            continue
        factor = CONSUMED_HOURS_CAP / total
        for index in usage_indexes:
            row[index] = float(_money(Decimal(str(row[index])) * factor))
    return rows

def query_result(
    columns: Sequence[Mapping[str, str]],
    rows: Sequence[Sequence[object]],
    next_link: str | None,
) -> dict[str, Any]:
    """The ``QueryResult`` envelope: ``properties.columns``, ``properties.rows``, ``properties.nextLink``.

    ``nextLink`` is a member of ``properties`` in the published ``QueryResult`` table; the
    pre-FEAT-003 emulator put it at the top level, a key the page does not publish.
    ``name``/``id``/``type``/``eTag``/``location``/``sku``/``tags`` are documented members the
    estate has no value for and stay out (see the spec's ``unverified``).
    """
    return {
        "properties": {
            "columns": [dict(column) for column in columns],
            "nextLink": next_link,
            "rows": [list(row) for row in rows],
        }
    }
