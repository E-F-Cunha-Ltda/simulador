"""Commitments, credits, and taxes (design sec. 4.4)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta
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


#: ``ReservedInstances.offeringType`` / RDS ``OfferingType`` literals the estate emits. The EC2 page lists
#: ``Heavy Utilization | Medium Utilization | Light Utilization | No Upfront | Partial Upfront | All Upfront``;
#: the RDS page lists ``"Partial Upfront" | "All Upfront" | "No Upfront"``. The estate buys ``No Upfront``
#: only: the reservation's whole cost is the hourly recurring charge, which is what the billing line carries.
AWS_RESERVATION_OFFERING_TYPE = "No Upfront"
#: ``ReservedInstances.offeringClass`` literals (``standard | convertible``).
AWS_RESERVATION_OFFERING_CLASSES = ("standard", "convertible")
#: The two services whose Reserved Instances the estate holds.
AWS_RESERVATION_SERVICES = ("ec2", "rds")


@dataclass(slots=True, frozen=True)
class AwsReservation:
    """An AWS Reserved Instance of EC2 or RDS (AWS only).

    The estate's AWS ``Commitment`` is a Savings Plan; a Reserved Instance is a different
    instrument (a count of one instance type for a term), and calling the plan one would be
    invention. This record is the reservation itself, derived from relations the estate already
    has: ``resource_uuids`` are the EC2 instances (one reservation per account, region and
    instance type) or the single RDS instance (one reservation per instance, because an RDS
    reservation matches class, engine and deployment together and the estate's instances of one
    class differ in engine) the reservation covers, so ``count`` is ``len(resource_uuids)``.

    ``commitment_uuid`` is the identity of the ``Commitment(kind="reservation")`` the billing
    line (the ``RIFee`` the CUR documents for a reservation's recurring fee) names, so the
    reservation, its commitment and its fee lines share one id. ``hourly_recurring_amount`` is the
    hourly ``RecurringCharges`` amount PER INSTANCE of a ``No Upfront`` offering (the covered
    instances' contracted hourly price); ``Decimal`` at 6 fractional digits.
    """

    reservation_uuid: str  # ReservedInstancesId (EC2) / ReservedDBInstanceId (RDS)
    commitment_uuid: str  # the Commitment(kind="reservation") its fee lines name
    service: str  # one of AWS_RESERVATION_SERVICES
    scope_id: str  # AWS account that owns the reservation
    region_id: str
    sku_id: str  # catalog SKU of the covered instances
    resource_uuids: tuple[str, ...]  # the covered instances (FK -> Resource)
    start: datetime  # UTC start of the term
    duration_seconds: int  # 31536000 (1 year) or 94608000 (3 years)
    offering_class: str  # AWS_RESERVATION_OFFERING_CLASSES
    offering_type: str  # AWS_RESERVATION_OFFERING_TYPE
    hourly_recurring_amount: Decimal  # per instance, per hour

    @property
    def count(self) -> int:
        """Number of instances the reservation covers."""
        return len(self.resource_uuids)

    @property
    def end(self) -> datetime:
        """The instant the term ends (``start`` plus ``duration_seconds``)."""
        return self.start + timedelta(seconds=self.duration_seconds)


#: ``Commitment.plan`` literals of the GCP ``regionCommitments`` resource (``TWELVE_MONTH`` is
#: 1 year and ``THIRTY_SIX_MONTH`` is 3 years, per the Commitment page).
GCP_COMMITMENT_PLANS = ("TWELVE_MONTH", "THIRTY_SIX_MONTH")


@dataclass(slots=True, frozen=True)
class GcpRegionCommitment:
    """A resource-based committed use contract of Compute Engine (``regionCommitments``).

    The estate's GCP ``Commitment`` is a spend-based CUD (it surfaces through the billing export,
    with no region, no resources and no plan). A regional commitment is the resource-based
    instrument: it commits to vCPU and memory of one machine series in ONE region of ONE project.
    It is derived from the project's own instances of that series and region (``vcpus`` and
    ``memory_mb`` are the machine type's published shape times the covered instance count), and it
    is state-only: the billing export carries no charge line for it (like ``AzureReservation``).
    """

    commitment_uuid: str
    scope_id: str  # GCP project
    region_id: str
    machine_series: str  # the ``Commitment.type`` literal (e.g. GENERAL_PURPOSE_E2)
    plan: str  # GCP_COMMITMENT_PLANS
    start: date
    end: date
    vcpus: int
    memory_mb: int
    resource_uuids: tuple[str, ...]  # the instances the commitment sizes (FK -> Resource)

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
