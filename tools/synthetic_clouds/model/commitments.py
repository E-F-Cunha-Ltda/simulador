"""Commitments, credits, and taxes (design sec. 4.4)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from tools.synthetic_clouds.model.identity import ResourceIdentity


@dataclass(slots=True, frozen=True)
class Commitment:
    """A reservation / Savings Plan / CUD applied to a scope.

    ``name``/``quantity``/``unit`` are the three fields the FOCUS
    ``CommitmentDiscountName``/``Quantity``/``Unit`` columns project: a real
    commitment has a display name the customer picks, a metered quantity and the
    unit that quantity is expressed in. They live here rather than in a renderer
    because inventing them at render time is exactly what the phase's
    derive-never-invent rule forbids.
    """

    identity: ResourceIdentity
    kind: str  # "reservation" | "savings_plan" | "cud"
    scope_id: str  # subscription_id / project_id it applies to
    period_start: date
    period_end: date
    committed_amount: Decimal
    status: str  # "Used" | "Unused" (FOCUS CommitmentDiscountStatus)
    name: str  # display name; carries the FinOps ``[SYNTH] `` marker
    quantity: Decimal  # metered amount the commitment covers, in ``unit``
    unit: str  # the unit ``quantity`` is expressed in (FOCUS CommitmentDiscountUnit)
    #: AWS only: the Savings Plans API ``savingsPlanType`` (``Compute`` | ``EC2Instance`` |
    #: ``SageMaker`` | ``Database``). ``Compute`` is the one the estate's plan IS: a spend
    #: commitment (``committed_amount`` per hour) that covers every compute-hour line of the
    #: account, with no instance family and no region -- the two members an ``EC2Instance``
    #: plan must name. ``None`` for the other providers and for kinds that are not a plan.
    plan_type: str | None = None


@dataclass(slots=True, frozen=True)
class AzureReservation:
    """A ``Microsoft.Capacity`` reservation of virtual machines (Azure only).

    The estate's Azure ``Commitment`` is a Savings Plan; a reservation is a different instrument
    (a count of one SKU for a term), and labelling the plan a reservation would be invention. This
    record is the reservation itself, derived from relations the estate already has: it reserves
    the virtual machines of ONE SKU in ONE subscription (``quantity`` = how many the subscription
    runs), over the window being generated. ``term`` is one of the documented ``P1Y|P3Y|P5Y``,
    chosen by the hash of the reservation id. It is not a billing line: the FOCUS export carries
    no reservation charge for it (state-only, like the instance profiles).
    """

    order_uuid: str  # id of the reservation order (the parent of the reservation in ARM)
    reservation_uuid: str
    scope_id: str  # subscription label it is applied to (appliedScopeType Single)
    sku_id: str  # catalog SKU of the reserved VMs (e.g. azure-vm-d2s-v5)
    term: str  # P1Y | P3Y | P5Y
    quantity: int  # number of reserved VMs
    effective_date: date
    expiry_date: date


@dataclass(slots=True, frozen=True)
class Credit:
    """A credit validated against applicable cost (FR-E2: amount <= applicable_cost)."""

    identity: ResourceIdentity
    scope_id: str  # subscription_id / project_id
    name: str
    amount: Decimal  # <= applicable_cost (FR-E2)
    applicable_cost: Decimal  # the cost this credit is validated against
    period_start: date
    period_end: date  # when the credit runs out (C06)


@dataclass(slots=True, frozen=True)
class Tax:
    """A tax amount applied to a scope for a period."""

    scope_id: str
    period_start: date
    amount: Decimal
    currency: str
