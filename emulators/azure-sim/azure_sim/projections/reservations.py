"""Azure Capacity reservations: ``GET /providers/Microsoft.Capacity/reservations`` (Phase 2 / Block 2).

One ``ReservationResponse`` per ``AzureReservation`` of the estate (``model/commitments.py``): the
reservation of one VM SKU in one subscription. The members emitted are the ones the estate backs:

* ``id`` / ``name`` / ``type``: the reservation under its order
  (``/providers/Microsoft.Capacity/reservationOrders/{order}/reservations/{reservation}``, the
  ``name`` being ``{order}/{reservation}``, the shapes the reference gives).
* ``kind`` ``Microsoft.Compute`` and ``properties.reservedResourceType`` ``VirtualMachines``: the
  reservation is of VMs.
* ``sku.name``: the ARM VM size of the reserved SKU (``compute.VM_SIZES``).
* ``properties.quantity``, ``term``, ``effectiveDateTime``, ``expiryDate``, ``expiryDateTime``,
  ``appliedScopeType`` (``Single``), ``appliedScopeProperties.subscriptionId`` and
  ``provisioningState`` ``Succeeded``: the record's own values.

Left out because the estate has no source for them (the spec-less ARM response is not a surface of
``specs/``): ``instanceFlexibility``, ``utilization``, ``displayName``, ``purchaseDateTime``,
``billingScopeId``, ``location``. The commitment mapper of the consumer reads the first two and
degrades to ``None`` when they are absent, which is what an unmeasured value should be.

Official page consulted 2026-11-28:
https://learn.microsoft.com/en-us/rest/api/reserved-vm-instances/reservation/list-all
(``ReservationResponse``, ``ReservationsProperties``, ``ReservationTerm``, ``AppliedScopeProperties``).
"""
from __future__ import annotations

from datetime import date

from tools.synthetic_clouds.model.estate import CanonicalEstate

from azure_sim.projections import arm
from azure_sim.projections.compute import VM_SIZES

RESERVATION_TYPE = "Microsoft.Capacity/reservationOrders/reservations"
KIND_COMPUTE = "Microsoft.Compute"
RESERVED_VIRTUAL_MACHINES = "VirtualMachines"
APPLIED_SCOPE_SINGLE = "Single"


def _datetime(day: date) -> str:
    """A model date as the RFC 3339 date-time the API types use (midnight UTC)."""
    return f"{day.isoformat()}T00:00:00Z"


def project_reservations(estate: CanonicalEstate) -> list[dict[str, object]]:
    """``ReservationResponse`` rows of the estate's Azure reservations, ordered by id."""
    rows: list[dict[str, object]] = []
    for reservation in estate.azure_reservations:
        subscription = arm.subscription_id(estate, reservation.scope_id)
        rows.append(
            {
                "id": (
                    f"/providers/Microsoft.Capacity/reservationOrders/{reservation.order_uuid}"
                    f"/reservations/{reservation.reservation_uuid}"
                ),
                "name": f"{reservation.order_uuid}/{reservation.reservation_uuid}",
                "type": RESERVATION_TYPE,
                "kind": KIND_COMPUTE,
                "sku": {"name": VM_SIZES[reservation.sku_id]},
                "properties": {
                    "reservedResourceType": RESERVED_VIRTUAL_MACHINES,
                    "appliedScopeType": APPLIED_SCOPE_SINGLE,
                    "appliedScopeProperties": {"subscriptionId": f"/subscriptions/{subscription}"},
                    "quantity": reservation.quantity,
                    "term": reservation.term,
                    "effectiveDateTime": _datetime(reservation.effective_date),
                    "expiryDate": reservation.expiry_date.isoformat(),
                    "expiryDateTime": _datetime(reservation.expiry_date),
                    "provisioningState": arm.PROVISIONING_SUCCEEDED,
                },
            }
        )
    return sorted(rows, key=lambda row: str(row["id"]))
