"""K8S-FINAL / R3 - the consumed Hours quantity of a resource-day is capped at 24 h.

FOCUS separates ``ConsumedQuantity`` (the usage the resource consumed, measured in
``ConsumedUnit``) from ``PricingQuantity`` (the amount used to calculate the cost).
A resource cannot consume more than the 24 hours of a day, so the **consumed**
quantity is capped per RESOURCE per DAY - never per reservation:

* group the provider's billing lines by ``(resource_uuid, charge day)``;
* sum the ``Hours`` quantity of the group (``pricing_quantity``);
* if the total is above 24 h, scale every line of the group so the total is 24 h.

``pricing_quantity`` is NOT changed: a reservation / commitment can make the billed
quantity exceed the purchased hours (``test_reserved_instance_hours_can_exceed_the_
purchased_hours``), and so can the priced quantity of a cluster split in shares.
Only the ConsumedQuantity attribute of the FOCUS row is capped.

Measured on the HML before this change (December): 15,383 FOCUS rows with
ConsumedQuantity > 24 h and 12,124 resource-days whose Hours sum passed 24 (the
weekday/growth/jitter factors of ``daily_quantity`` push the 24-unit base past 24).
"""
from __future__ import annotations

from decimal import Decimal

from tools.synthetic_clouds.model.billing import BillingLine

CONSUMED_HOURS_CAP = Decimal("24")
HOURS_UNIT = "Hours"
_ONE = Decimal("1")


def consumed_scale_by_line(lines: list[BillingLine]) -> dict[str, Decimal]:
    """``line_id -> factor`` so the consumed Hours of each resource-day sums to <= 24 h."""
    groups: dict[tuple[str, object], list[BillingLine]] = {}
    for line in lines:
        if line.resource_uuid is None or line.pricing_unit != HOURS_UNIT:
            continue
        key = (line.resource_uuid, line.charge_period_start.date())
        groups.setdefault(key, []).append(line)
    scales: dict[str, Decimal] = {}
    for group in groups.values():
        total = sum((line.pricing_quantity for line in group), Decimal("0"))
        if total <= CONSUMED_HOURS_CAP:
            continue
        factor = CONSUMED_HOURS_CAP / total
        for line in group:
            scales[line.line_id] = factor
    return scales


def consumed_hours_quantity(line: BillingLine, scales: dict[str, Decimal] | None = None) -> Decimal:
    """The line's ConsumedQuantity (hours), capped per resource-day when ``scales`` is given."""
    factor = (scales or {}).get(line.line_id, _ONE)
    return line.pricing_quantity * factor
