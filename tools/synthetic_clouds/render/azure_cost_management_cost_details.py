"""Azure Cost Management classic cost details export renderer (CSV).

Projects the canonical estate's Azure billing lines into the **classic** cost and
usage details file -- the dataset that sits next to FOCUS 1.2 in the same Cost
Management export, but is a different contract.

WHAT THE OFFICIAL SOURCE PUBLISHES, AND WHAT IT DOES NOT
---------------------------------------------------------
Microsoft publishes, for the classic dataset, a **column list per agreement type
and per dataset version**: name, order and description. It does **not** publish a
per-column data type, nullability, unit, timestamp format or (with five
exceptions) an allowed-value enumeration. The schema page is a field table
without a type column.

What changed on 2026-11-27: the provider's own **artifact** exists. The FinOps
toolkit release ``dataset-examples.zip`` (``microsoft/finops-toolkit`` v15,
2026-10-28) carries ``EA-Cost-Actual.csv`` and ``EA-Cost-Amortized.csv`` -- the
provider's own cost details files. Measured on 2026-11-27:

* the header of ``EA-Cost-Actual.csv`` has **55 columns** and reproduces **byte
  for byte** the column list Microsoft publishes for the **2023-12-01-preview**
  version of the Enterprise Agreement contract -- same names, same order;
* the file has **135 253 rows**; the amortized file has the **same header** (which
  answers "do actual and amortized share a column list?" -- yes, measured);
* ``EffectivePrice == CostInBillingCurrency / Quantity`` holds in 3 790 of the
  4 000 rows verified (and in the amortized file too) -- the file's own
  arithmetic;
* five columns are **empty in 100% of the rows**: ``ServiceInfo1``,
  ``ReservationId``, ``ReservationName``, ``AvailabilityZone``,
  ``InvoiceSectionId``. For ``AvailabilityZone`` Microsoft itself says the field
  "is not applicable to native Azure resources" and is no longer supported.

That artifact is what authorizes ``type_source: "format-observed"`` on the EA
columns. The other four agreements (MCA, MPA, CSP, MOSA) have **no** official
artifact, so their columns stay ``name-only``: described, not emitted.

THE VERSION IS PINNED TO THE ONE THE ARTIFACT FIXES
----------------------------------------------------
EA publishes seven dataset versions; the sample's header reproduces
**2023-12-01-preview** exactly. Newer versions **append** columns to that list
(``AccountId`` and ``ResourceLocationNormalized`` in 2024-08-01; ``PriceFactors``
and ``SupplementalChargeDetails`` in 2026-10-01) and no official artifact fixes
their form, so those four names are registered UNVERIFIED and are not emitted.
Rendering the newest version instead would emit a header the provider's own
published contract does not describe.

WHAT THE RENDERER FILLS, AND WHAT IT LEAVES EMPTY
--------------------------------------------------
28 of the 55 columns carry a source in the canonical model; the other 27 are
declared in :data:`NOT_GENERATED` with a group and a reason, and the declaration
ships inside the delivery (``_provenance.json``). Absence is absence: no column
is filled with a plausible default.

The guard (:func:`_require_projection`) refuses a value in any column outside the
model-backed projected set, with the message the project uses for that case --
"sem fonte no modelo canonico (lacuna, nao valor)". A column that the official
artifact leaves empty therefore also stays empty here, and the file's width
never changes silently.

Two divergences are declared in the specification and in this module:

* ``Tags`` is a JSON **object** in the classic dataset (the official sample
  shows ``{"CostCenter": "1234", ...}``), while FOCUS 1.2 encodes tags as a list
  of ``[key, value]`` pairs.
* ``PublisherType`` is ``Azure`` for an EA account and ``PublisherName`` is
  ``Microsoft`` for first-party services -- both stated by Microsoft's own page
  for this dataset, and both confirmed by the official sample.
"""

from __future__ import annotations

import csv
import io
import json
from datetime import date
from decimal import ROUND_HALF_EVEN, Decimal
from pathlib import Path
from typing import Any

from tools.synthetic_clouds.fidelity.spec import SurfaceSpec, load_spec
from tools.synthetic_clouds.model.billing import BillingLine
from tools.synthetic_clouds.model.commitments import Commitment
from tools.synthetic_clouds.model.estate import CanonicalEstate
from tools.synthetic_clouds.model.identity import azure_subscription_guid
from tools.synthetic_clouds.model.resource import Resource
from tools.synthetic_clouds.render.base import RenderError
from tools.synthetic_clouds.render.markers import unmarked_name

#: The surface this renderer delivers.
SURFACE = "azure/cost-management-export-cost-details"

#: The named set of the specification that this artifact is: the Enterprise
#: Agreement contract, at the dataset version the official artifact fixes.
SCOPE = "Enterprise Agreement (EA) [2023-12-01-preview]"

#: Folder under the generator's output directory.
RENDER_DIR = "azure_cost_management_cost_details"

#: The data file, and the sibling report that never leaves the delivery.
CSV_NAME = "cost-details-ea.csv"
PROVENANCE_NAME = "_provenance.json"

#: FOCUS ServiceProviderName value that identifies this renderer's own provider.
_AZURE_PROVIDER = "Microsoft Azure"

#: <repo>/tools/synthetic_clouds/render/... -> parents[3] is the repo root.
_SPECS_ROOT: Path = Path(__file__).resolve().parents[3] / "specs"
SPEC_PATH: Path = _SPECS_ROOT / "azure" / "cost-management-export-cost-details.schema.json"

#: Precision of the unit prices this renderer computes. The classic dataset
#: publishes no precision (unlike FOCUS, whose contract is numeric(18,6)), so the
#: quotient is carried at 10 decimal places -- enough to reproduce the official
#: sample's own values -- and then written in the shortest plain form.
_UNIT_PRICE_QUANTUM = Decimal("0.0000000001")


def specification() -> SurfaceSpec:
    """Load the cited ``azure/cost-management-export-cost-details`` specification."""
    return load_spec(SPEC_PATH)


def _columns_of_spec() -> tuple[str, ...]:
    """Return the contracted columns of the scope, in the specification's order.

    Derived, never retyped: if the specification's EA set gains or loses a
    column, this renderer emits the new set. The order matters -- the classic
    dataset publishes the column order as part of the contract (the schema page
    enumerates it) and the official sample reproduces it exactly.
    """
    spec = specification()
    try:
        columns = spec.columns_for(SCOPE)
    except KeyError:
        raise RenderError(
            f"azure_cost_management_cost_details: a spec {spec.surface} nao tem o conjunto "
            f"{SCOPE!r}; o escopo do artefacto mudou e o renderer tem de ser reconciliado."
        ) from None
    return tuple(column.name for column in columns if column.belongs_to_schema)


#: The emitted columns, in the specification's own order.
_COLUMNS: tuple[str, ...] = _columns_of_spec()


#: The columns the canonical model can project into. A value outside this set is
#: a render error, not a gap to be filled later.
_PROJECTED: frozenset[str] = frozenset(
    {
        "BillingAccountId",
        "BillingAccountName",
        "BillingCurrencyCode",
        "BillingPeriodEndDate",
        "BillingPeriodStartDate",
        "BillingProfileId",
        "BillingProfileName",
        "ChargeType",
        "ConsumedService",
        "CostInBillingCurrency",
        "Date",
        "EffectivePrice",
        "Frequency",
        "MeterRegion",
        "PayGPrice",
        "PricingModel",
        "PublisherName",
        "PublisherType",
        "Quantity",
        "ResourceLocation",
        "ResourceName",
        "ServiceFamily",
        "SubscriptionId",
        "SubscriptionName",
        "Tags",
        "UnitOfMeasure",
        "UnitPrice",
        "benefitName",
    }
)


#: A column that is EMPTY in every row of the delivered artifact, and why.
#:
#: Groups: ``B`` = the provider documents the column as not applicable to this
#: dataset (or the official artifact leaves it empty in every row); ``C`` =
#: applicable, but the canonical model does not carry the data. Every entry
#: carries its reason: "the documentation does not publish this value" must read
#: differently from "the model does not carry it", and an empty column nobody
#: explained is indistinguishable from a bug.
GROUP_NOT_APPLICABLE = "B"
GROUP_MODEL_GAP = "C"

_NOT_GENERATED: dict[str, tuple[str, str]] = {
    # -- B: the official artifact leaves it empty in every row --------------------------
    "ServiceInfo1": (
        GROUP_NOT_APPLICABLE,
        "a amostra oficial deixa a coluna VAZIA em 100% das linhas (135 253 do ficheiro actual e "
        "11 511 do amortizado verificados). Nao ha valor oficial que projecar, e o modelo canonico "
        "nao carrega metadados de servico.",
    ),
    "ServiceInfo2": (
        GROUP_NOT_APPLICABLE,
        "a amostra oficial carrega texto em parte das linhas (ex.: 'Canonical', 'Windows Server "
        "BYOL') e vazia noutras: e' metadado legado por servico, que o modelo canonico nao carrega.",
    ),
    "ReservationId": (
        GROUP_NOT_APPLICABLE,
        "a amostra oficial deixa a coluna VAZIA em 100% das linhas, mesmo nas 684 linhas que tem "
        "reserva ou savings plan -- o ficheiro de 2023-12-01-preview usa 'benefitId'/'benefitName' "
        "para isso. E' o id do pedido de reserva (um ARM id), que o modelo canonico nao carrega.",
    ),
    "ReservationName": (
        GROUP_NOT_APPLICABLE,
        "idem 'ReservationId': a amostra oficial deixa-a vazia em 100% das linhas.",
    ),
    "AvailabilityZone": (
        GROUP_NOT_APPLICABLE,
        "a propria pagina oficial diz que o campo so existe para contas ligadas ao AWS pelo "
        "conector cross-cloud, que nao se aplica a recursos Azure nativos, e que ja nao e "
        "suportado; a amostra oficial mostra-o vazio em 100% das linhas.",
    ),
    "InvoiceSectionId": (
        GROUP_NOT_APPLICABLE,
        "a amostra oficial deixa a coluna VAZIA em 100% das linhas; e' o id do departamento da "
        "inscricao EA, que o modelo canonico nao tem.",
    ),
    # -- C: applicable, but the canonical model does not carry the data ------------------
    "AccountName": (
        GROUP_MODEL_GAP,
        "a amostra oficial mostra o valor a VARIAR por inscricao (ex.: 'ACM Team', 'ACMTiago') e "
        "diferente de 'BillingAccountName': sao o nome de exibicao da conta de inscricao EA e o "
        "nome da conta de faturamento raiz. O modelo canonico tem uma so conta de faturamento.",
    ),
    "AccountOwnerId": (
        GROUP_MODEL_GAP,
        "o dono responsavel pelo faturamento da conta de inscricao EA nao existe no modelo "
        "canonico (mesmo limite que o renderer FOCUS declara em 'x_AccountOwnerId').",
    ),
    "InvoiceSectionName": (
        GROUP_MODEL_GAP,
        "a amostra oficial mostra o valor a VARIAR por departamento (ex.: 'ACM', 'FinOps toolkit'): "
        "a hierarquia inscricao -> departamento da conta EA nao existe no modelo canonico.",
    ),
    "ResourceGroup": (
        GROUP_MODEL_GAP,
        "o modelo canonico nao modela resource group -- mesmo limite que o renderer "
        "azure_arm_instances declara, que entrega o token do template em vez de inventar um nome.",
    ),
    "ResourceId": (
        GROUP_MODEL_GAP,
        "a pagina oficial define 'ResourceId' como o identificador do recurso do Azure Resource "
        "Manager; sem resource group no modelo nao ha id ARM para projetar.",
    ),
    "MeterCategory": (
        GROUP_MODEL_GAP,
        "a pagina oficial da a 'MeterCategory' como a categoria de classificacao do medidor ('Cloud "
        "services', 'Networking') e a amostra mostra 'Azure DNS': o vocabulario do dataset classico "
        "NAO e' o do 'ServiceCategory' do modelo canonico ('Compute', 'Storage'), que a amostra "
        "carrega em 'ServiceFamily'.",
    ),
    "ProductName": (
        GROUP_MODEL_GAP,
        "a amostra oficial mostra 'ProductName' e 'ConsumedService' com valores DIFERENTES na mesma "
        "linha (ex.: 'Azure DNS - Public Queries' e 'Microsoft.Network'): sao campos distintos, e o "
        "modelo canonico carrega o nome do SERVICO, que e' o que 'ConsumedService' leva.",
    ),
    "MeterSubCategory": (
        GROUP_MODEL_GAP,
        "a subcategoria do medidor nao existe no modelo canonico (que carrega o par "
        "service_name/service_category).",
    ),
    "MeterId": (
        GROUP_MODEL_GAP,
        "o modelo canonico nao guarda o id do medidor: o catalogo tem sku_id, unidade e preco.",
    ),
    "MeterName": (
        GROUP_MODEL_GAP,
        "o modelo canonico nao guarda o nome do medidor (mesmo limite que o renderer FOCUS declara "
        "em 'x_SkuMeterName').",
    ),
    "CostCenter": (
        GROUP_MODEL_GAP,
        "a pagina oficial define 'CostCenter' como o centro de custo definido PARA A ASSINATURA, e "
        "a amostra oficial mostra-o diferente da tag 'CostCenter' do mesmo recurso (ex.: 'ACM9000' "
        "contra a tag '1234'): nao e' a tag que o modelo canonico carrega.",
    ),
    "OfferId": (
        GROUP_MODEL_GAP,
        "o tipo de oferta da assinatura Azure nao existe no modelo canonico.",
    ),
    "AdditionalInfo": (
        GROUP_MODEL_GAP,
        "metadados por servico (ex.: o tipo de imagem de uma maquina virtual) nao existem no "
        "modelo canonico.",
    ),
    "ProductOrderId": (
        GROUP_MODEL_GAP,
        "a encomenda de produto nao existe no modelo canonico.",
    ),
    "ProductOrderName": (
        GROUP_MODEL_GAP,
        "a encomenda de produto nao existe no modelo canonico.",
    ),
    "Term": (
        GROUP_MODEL_GAP,
        "o prazo de um contrato (reserva, savings plan, Marketplace) nao existe no modelo "
        "canonico. A pagina oficial descreve-o como uma duracao ('P1M', 'P1Y') e a amostra oficial "
        "mostra um numero de meses -- divergencia DOC vs AMOSTRA registada na spec.",
    ),
    "IsAzureCreditEligible": (
        GROUP_MODEL_GAP,
        "a pagina oficial publica o dominio ('True'/'False') mas nao diz qual valor se aplica a "
        "uma linha; o modelo canonico nao carrega elegibilidade de credito.",
    ),
    "PartNumber": (
        GROUP_MODEL_GAP,
        "o numero de parte do medidor ('T6Z-00026') nao existe no modelo canonico: o catalogo "
        "carrega sku_id, que e' um token do simulador e nao um numero de parte.",
    ),
    "PlanName": (
        GROUP_MODEL_GAP,
        "o plano Marketplace nao existe no modelo canonico.",
    ),
    "CostAllocationRuleName": (
        GROUP_MODEL_GAP,
        "as regras de alocacao de custo nao existem no modelo canonico (mesmo limite que o "
        "renderer FOCUS declara em 'x_CostAllocationRuleName').",
    ),
    "benefitId": (
        GROUP_MODEL_GAP,
        "a amostra oficial mostra 'benefitId' como um ARM id do pedido de reserva ou de savings "
        "plan (ex.: '/providers/Microsoft.Capacity/reservationOrders/<guid>/reservations/<guid>'). O "
        "modelo canonico carrega o id do compromisso como um UUIDv5, que nao tem essa forma, e os "
        "moldadores de id vivem em model/identity.py -- fora do escopo deste renderer.",
    ),
}


#: The classic dataset's ``ChargeType`` domain, as Microsoft's page publishes it
#: ("usage (Usage), a purchase (Purchase), or a refund (Refund)"). The model's
#: own ``charge_category`` vocabulary is wider (it also carries Tax, Credit and
#: Adjustment), and those three are NOT in the published domain of this dataset --
#: so those lines leave the column empty instead of receiving a value the
#: documentation does not list.
_CHARGE_TYPE: dict[str, str] = {"Usage": "Usage", "Purchase": "Purchase"}

#: The classic dataset's ``Frequency`` domain ("OneTime", "Recurring",
#: "UsageBased"), projected from the charge category -- the only frequency signal
#: the model carries. The official sample confirms the mapping for the purchase
#: row it carries ('Recurring').
_FREQUENCY: dict[str, str] = {"Usage": "UsageBased", "Purchase": "Recurring"}

#: The classic dataset's ``PricingModel`` domain ("OnDemand", "Reservation",
#: "Spot", "SavingsPlan", "SpotPlus"). The model's ``pricing_category`` says
#: Standard/Committed, which does NOT distinguish a reservation from a savings
#: plan -- the commitment's kind does.
_PRICING_MODEL_STANDARD = "OnDemand"
_PRICING_MODEL_BY_COMMITMENT: dict[str, str] = {
    "reservation": "Reservation",
    "savings_plan": "SavingsPlan",
}


def _plain(value: Decimal) -> str:
    """A decimal in the shortest plain form, without exponent or trailing zeros.

    The official file writes ``1``, ``0.000144`` and ``0.000005256``: the raw
    decimal, not a fixed scale. The canonical model carries money at 6 decimal
    places, so the plain form is what this renderer writes.
    """
    if value == 0:
        return "0"
    return format(value.normalize(), "f")


def _unit_price(cost: Decimal, quantity: Decimal) -> str:
    """The unit price implied by a cost and its quantity, or empty.

    The official file's own arithmetic is ``EffectivePrice =
    CostInBillingCurrency / Quantity`` (measured in 3 790 of 4 000 verified rows
    of the actual file, and in the amortized file too). A tax or fully-credited
    line legitimately carries zero quantity, and a division would raise.
    """
    if not quantity:
        return ""
    quotient = (cost / quantity).quantize(_UNIT_PRICE_QUANTUM, rounding=ROUND_HALF_EVEN)
    return _plain(quotient)


def _us_date(value: date) -> str:
    """A date in the form the official file uses: ``MM/DD/YYYY``.

    The schema page gives the semantics of the date columns and no format; the
    official artifact shows ``06/12/2024`` (the usage day inside the June 2024
    billing period), i.e. month first.
    """
    return f"{value.month:02d}/{value.day:02d}/{value.year:04d}"


class _AccountNames:
    """Estate-wide names a single billing line cannot resolve by itself.

    The classic file names the billing account and the Azure subscription, and the
    estate models both: ``BillingAccount.name`` and ``AzureSubscription.name``.
    Both carry the FinOps ``[SYNTH] `` storage marker, which no Azure export
    carries -- so the lookup resolves them and :func:`unmarked_name` strips the
    prefix. A line whose account or subscription the estate does not carry keeps
    the empty column (absence is absence).
    """

    def __init__(self, estate: CanonicalEstate) -> None:
        self.billing_account: dict[str, str] = {
            account.billing_account_id: account.name for account in estate.billing_accounts
        }
        self.subscription: dict[str, str] = {
            subscription.subscription_id: subscription.name
            for group in estate.azure_mgmt_groups
            for subscription in group.subscriptions
        }


class _Commitments:
    """The estate's commitments, keyed by the id a covered billing line carries.

    Mirrors ``focus_azure._Commitments``: both renderers project the same
    ``Commitment`` rows, so a line the estate covers must describe its commitment
    the same way in either export.
    """

    def __init__(self, estate: CanonicalEstate) -> None:
        self.by_id: dict[str, Commitment] = {
            commitment.identity.uuid: commitment for commitment in estate.commitments
        }


class _Resources:
    """The estate's resources, keyed by the identity a billing line names.

    The classic file's ``Tags`` are the tags assigned **to the resource**
    ("Doesn't include resource group tags"), and its ``ResourceName`` is the
    resource's name. A line with no resource (the FR-D5 billing-only construct)
    resolves to nothing and keeps those columns empty.
    """

    def __init__(self, estate: CanonicalEstate) -> None:
        self.by_uuid: dict[str, Resource] = {
            resource.identity.uuid: resource for resource in estate.resources
        }


def _tag_json(resource: Resource | None) -> str:
    """``Tags`` as the JSON **object** the classic dataset encodes.

    The official sample shows ``{"CostCenter": "1234", "env": "prod", ...}`` --
    an object, not the list of ``[key, value]`` pairs FOCUS 1.2 uses.
    """
    if resource is None:
        return ""
    return json.dumps(dict(resource.tags))


def _pricing_model(line: BillingLine, commitments: _Commitments) -> str:
    """The classic dataset's ``PricingModel`` for a line.

    The published domain is "OnDemand", "Reservation", "Spot", "SavingsPlan",
    "SpotPlus". The model's ``pricing_category`` distinguishes Standard from
    Committed, which is not the same vocabulary; the commitment's kind is what
    tells a reservation from a savings plan. A Committed line whose commitment
    is neither (a CUD) leaves the column empty: the published domain has no
    value for it.
    """
    if line.pricing_category != "Committed":
        return _PRICING_MODEL_STANDARD
    commitment = commitments.by_id.get(line.commitment_discount_id or "")
    if commitment is None:
        return ""
    return _PRICING_MODEL_BY_COMMITMENT.get(commitment.kind, "")


def _record(
    line: BillingLine,
    *,
    seed: int,
    names: _AccountNames,
    commitments: _Commitments,
    resources: _Resources,
) -> dict[str, Any]:
    """Return one row of the classic cost details file: every column, empty unless it has a source.

    Built as ``dict.fromkeys(_COLUMNS, "")`` plus the projected values, so a
    column the specification adds starts EMPTY instead of being dropped from the
    record, and a misspelled projection key is caught by
    :func:`_require_projection` rather than silently dropped by the CSV writer.

    The projections, and why each is a projection and not a guess:

    * ``SubscriptionId`` -- the Azure subscription GUID, minted by
      :func:`azure_subscription_guid` (the classic file's ``SubscriptionId`` is
      that GUID; the official sample shows one).
    * ``SubscriptionName`` -- the estate's Azure subscription name.
    * ``BillingAccountId``/``BillingAccountName`` -- the line's own billing
      account. The classic file names the billing account twice: the root billing
      account (``BillingAccount*``) and the billing profile, which for an EA
      account is the enrollment -- the official sample shows both columns with
      the same value (``8611537``), so ``BillingProfile*`` carries the same
      source.
    * the money columns -- ``BillingLine`` carries ``billed_cost``,
      ``effective_cost``, ``list_cost`` and ``contracted_cost`` at 6 decimal
      places. ``CostInBillingCurrency`` is the cost before credits or taxes (the
      line's billed cost). ``PayGPrice`` is the market price (the list cost per
      unit), ``UnitPrice`` the price inclusive of the negotiated discount (the
      contracted cost per unit) and ``EffectivePrice`` the blended unit price,
      which the official file computes as cost divided by quantity.

      The three price columns follow the **published semantics**, not the
      accident of the sample account: Microsoft defines ``PayGPrice`` as the
      market/list price and ``UnitPrice`` as the price *inclusive of any
      negotiated discount*, and in the official sample the two are equal in
      99,95% of the rows (20 000 verified) because that EA account has no
      negotiated discount. Here they differ on the committed lines, which is
      what the two definitions say should happen -- and it is declared in the
      specification and in the delivery report.
    * ``Date`` -- the usage or purchase date of the charge: the day the charge
      period opens.
    * ``BillingPeriodStartDate``/``BillingPeriodEndDate`` -- the billing period.
    * ``Quantity``/``UnitOfMeasure`` -- the quantity and the unit it is counted
      in.
    * ``ResourceLocation``/``MeterRegion`` -- the region of the charge. The
      classic file documents that the meter region "generally aligns with the
      resource location"; the model carries one region per line.
    * ``ConsumedService`` -- the service the charge is associated with.
    * ``ServiceFamily`` -- the service family the service belongs to; the
      official sample carries 'Compute' there, the model's ``service_category``
      vocabulary.
    * ``ResourceName`` -- the resource's name (the model carries it; the FOCUS
      sibling projects the identity UUID here instead, which is a data decision
      of that renderer, not a contract of this one).
    * ``Tags`` -- the tags assigned to the resource, as a JSON object.
    * ``PublisherType`` -- ``Azure``: Microsoft's page says the value is Azure for
      EA and pay-as-you-go accounts.
    * ``PublisherName`` -- ``Microsoft``: Microsoft's page says first-party
      services are listed as Microsoft or Microsoft Corporation, and the estate's
      Azure lines are first-party.
    * ``ChargeType``/``Frequency``/``PricingModel`` -- the published domains of
      this dataset, projected from the charge category, the commitment's kind and
      the model's pricing category (see :data:`_CHARGE_TYPE`,
      :data:`_FREQUENCY` and :func:`_pricing_model`).
    * ``benefitName`` -- the name of the savings plan or reservation the line is
      covered by; the official sample shows a name there paired with the ARM id
      in ``benefitId``.

    Every OTHER contracted column is EMPTY in this estate, and each one is
    declared with its group and reason in :data:`_NOT_GENERATED`; the columns
    that are filled only on part of the rows are declared in
    :data:`_CONDITIONAL_COLUMNS`.
    """
    subscription = azure_subscription_guid(seed, line.sub_account_id)
    resource = resources.by_uuid.get(line.resource_uuid) if line.resource_uuid else None
    commitment = commitments.by_id.get(line.commitment_discount_id or "")
    billing_account_name = unmarked_name(names.billing_account.get(line.billing_account_id, ""))
    has_commitment = line.commitment_discount_id is not None
    record: dict[str, Any] = dict.fromkeys(_COLUMNS, "")
    record.update(
        {
            "BillingAccountId": line.billing_account_id,
            "BillingAccountName": billing_account_name,
            "BillingCurrencyCode": line.currency,
            "BillingPeriodEndDate": _us_date(line.billing_period_end),
            "BillingPeriodStartDate": _us_date(line.billing_period_start),
            # For an EA account the billing profile IS the enrollment: the
            # official sample shows 'BillingProfileId' with the same value as
            # 'BillingAccountId' ('8611537') in every row.
            "BillingProfileId": line.billing_account_id,
            "BillingProfileName": billing_account_name,
            "ChargeType": _CHARGE_TYPE.get(line.charge_category, ""),
            "ConsumedService": line.service_name,
            "CostInBillingCurrency": _plain(line.billed_cost),
            "Date": _us_date(line.charge_period_start.date()),
            "EffectivePrice": _unit_price(line.billed_cost, line.pricing_quantity),
            "Frequency": _FREQUENCY.get(line.charge_category, ""),
            "MeterRegion": line.region_name,
            "PayGPrice": _unit_price(line.list_cost, line.pricing_quantity),
            "PricingModel": _pricing_model(line, commitments),
            "PublisherName": "Microsoft",
            "PublisherType": "Azure",
            "Quantity": _plain(line.pricing_quantity),
            "ResourceLocation": line.region_name,
            "ResourceName": "" if resource is None else resource.resource_name,
            "ServiceFamily": line.service_category,
            "SubscriptionId": subscription,
            "SubscriptionName": unmarked_name(names.subscription.get(line.sub_account_id, "")),
            "Tags": _tag_json(resource),
            "UnitOfMeasure": line.pricing_unit,
            "UnitPrice": _unit_price(line.contracted_cost, line.pricing_quantity),
            "benefitName": (
                "" if commitment is None or not has_commitment else unmarked_name(commitment.name)
            ),
        }
    )
    return record


#: Columns that are filled only on PART of the rows, and the condition.
_CONDITIONAL_COLUMNS: dict[str, str] = {
    "ChargeType": (
        "preenchida nas linhas cuja categoria de cobranca esta no dominio publicado "
        "('Usage', 'Purchase'); as linhas de Tax/Credit/Adjustment ficam vazias porque o dominio "
        "publicado desta dataset nao as inclui."
    ),
    "Frequency": (
        "preenchida nas linhas cuja categoria de cobranca esta no dominio publicado ('Usage' -> "
        "'UsageBased', 'Purchase' -> 'Recurring'); as restantes ficam vazias."
    ),
    "PricingModel": (
        "'OnDemand' nas linhas de preco padrao; nas linhas 'Committed' o valor vem do TIPO do "
        "compromisso ('Reservation', 'SavingsPlan'); uma linha 'Committed' cujo compromisso nao for "
        "um dos dois fica vazia, porque o dominio publicado nao tem valor para ela."
    ),
    "benefitName": (
        "preenchida nas linhas cobertas por um compromisso (reserva ou savings plan); as restantes "
        "ficam vazias."
    ),
    "ResourceName": "vazia nas linhas sem recurso (a linha de faturamento sem recurso do FR-D5).",
    "Tags": "vazia nas linhas sem recurso (a linha de faturamento sem recurso do FR-D5).",
}


def _require_projection(
    record: dict[str, Any],
    columns: tuple[str, ...],
    projected: frozenset[str],
    where: str,
) -> None:
    """Refuse a record that is not exactly the contracted column set.

    Three failures, each of them a different defect:

    * a member set that diverges from the specification (a column added or
      dropped by the projection code);
    * a value in a column the canonical model has no source for -- the defect
      this project calls "sem fonte no modelo canonico (lacuna, nao valor)": a
      plausible-looking value in a column the model does not carry would be an
      invention, and the guard is what stops it;
    * a value in a column the official artifact leaves empty in every row.
    """
    members = tuple(record)
    if members != columns:
        missing = [name for name in columns if name not in members]
        extra = [name for name in members if name not in columns]
        raise RenderError(
            f"{where}: o registo nao tem o conjunto de colunas contratado: "
            f"faltam {missing}, sobram {extra}."
        )
    for name in columns:
        value = record[name]
        if value in ("", None):
            continue
        if name not in projected:
            raise RenderError(
                f"{where}: a coluna {name!r} recebeu valor sem fonte no modelo canonico "
                "(lacuna, nao valor)."
            )


def _sorted_lines(estate: CanonicalEstate) -> list[BillingLine]:
    """This renderer's own rows, in deterministic order.

    A Cost Management export carries Azure charges ONLY. Rendering every
    ``BillingLine`` of the multi-cloud estate would put GCP scope labels -- and
    GCP cost -- into an Azure export.
    """
    return sorted(
        (line for line in estate.billing_lines if line.service_provider_name == _AZURE_PROVIDER),
        key=lambda line: line.line_id,
    )


def _rows(estate: CanonicalEstate) -> list[dict[str, Any]]:
    """Every emitted row, each one exactly the emitted column set (checked once)."""
    names = _AccountNames(estate)
    commitments = _Commitments(estate)
    resources = _Resources(estate)
    rows: list[dict[str, Any]] = []
    checked = False
    for line in _sorted_lines(estate):
        record = _record(
            line, seed=estate.seed, names=names, commitments=commitments, resources=resources
        )
        if not checked:
            _require_projection(record, _COLUMNS, _PROJECTED, "azure_cost_management_cost_details")
            checked = True
        rows.append(record)
    return rows


def _populated_columns(rows: list[dict[str, Any]]) -> tuple[str, ...]:
    """The emitted columns that carry a value in AT LEAST ONE row of ``rows``.

    Deliberately measured on the records that are about to be written, not on
    the projection code: the report has to say what the file says.
    """
    return tuple(name for name in _COLUMNS if any(row[name] for row in rows))


def _csv_bytes(rows: list[dict[str, Any]]) -> bytes:
    """Encode ``rows`` (already complete records) as the classic cost details CSV.

    UTF-8 **without** BOM: the official sample carries a BOM (it was exported
    for Excel), and the divergence is declared in the specification. The header
    is written in the specification's order, which is the order Microsoft
    publishes and the order the official sample reproduces byte for byte.
    """
    buffer = io.StringIO(newline="")
    writer = csv.DictWriter(
        buffer, fieldnames=list(_COLUMNS), extrasaction="raise", lineterminator="\n"
    )
    writer.writeheader()
    for record in rows:
        writer.writerow(record)
    return buffer.getvalue().encode("utf-8")


def _provenance_document(populated: tuple[str, ...]) -> dict[str, Any]:
    """The sibling report: what this delivery carries, and what it refuses to carry.

    Every column of the specification is accounted for in exactly one way: POPULATED
    (observed on at least one row of this very run), or declared in
    :data:`_NOT_GENERATED` with its group and its reason. A column that is neither
    would be an unexplained empty cell -- indistinguishable from a bug -- and the
    golden test fails on exactly that.

    The file name starts with ``_`` on purpose: ``audit_renderers._export_artifacts``
    treats that as the sibling report and skips it, so provenance keys can never
    be read as export fields.
    """
    spec = specification()
    populated_set = set(populated)
    empty = tuple(name for name in _COLUMNS if name not in populated_set)
    return {
        "surface": spec.surface,
        "spec": f"specs/{spec.surface}.schema.json",
        "mechanism": (
            "Azure Cost Management export -> Azure Blob Storage "
            "(StorageContainer/StorageDirectory/ExportName/[YYYYMMDD-YYYYMMDD]/[RunID]/); CSV, "
            "UTF-8, header in every file; the classic cost and usage details file of the Enterprise "
            "Agreement contract, dataset version 2023-12-01-preview"
        ),
        "scope": SCOPE,
        "dataset_version": "2023-12-01-preview",
        "columns": list(_COLUMNS),
        "counts": {
            "spec_columns": len(spec.columns),
            "spec_columns_in_scope": len(spec.columns_for(SCOPE)),
            "emitted": len(_COLUMNS),
            "populated": len(populated),
            "empty": len(empty),
            "not_generated": len(_NOT_GENERATED),
            "not_emittable": len(spec.columns) - len(_COLUMNS),
        },
        "not_generated": {
            name: {"group": group, "reason": reason} for name, (group, reason) in _NOT_GENERATED.items()
        },
        "model_gaps": {
            name: reason
            for name, (group, reason) in _NOT_GENERATED.items()
            if group == GROUP_MODEL_GAP
        },
        "conditional": dict(_CONDITIONAL_COLUMNS),
        "populated_columns": list(populated),
        "empty_columns": list(empty),
        "value_sources": {
            "SubscriptionId": "azure_subscription_guid(seed, line.sub_account_id)",
            "SubscriptionName": "AzureSubscription.name (marcador [SYNTH] removido)",
            "BillingAccountId": "BillingLine.billing_account_id",
            "BillingAccountName": "BillingAccount.name (marcador [SYNTH] removido)",
            "BillingProfileId": "BillingLine.billing_account_id (perfil = inscricao EA)",
            "BillingProfileName": "BillingAccount.name (perfil = inscricao EA)",
            "BillingCurrencyCode": "BillingLine.currency",
            "BillingPeriodStartDate": "BillingLine.billing_period_start (MM/DD/YYYY)",
            "BillingPeriodEndDate": "BillingLine.billing_period_end (MM/DD/YYYY)",
            "ChargeType": "BillingLine.charge_category no dominio publicado (Usage, Purchase)",
            "ConsumedService": "BillingLine.service_name",
            "CostInBillingCurrency": "BillingLine.billed_cost",
            "Date": "BillingLine.charge_period_start.date() (MM/DD/YYYY)",
            "EffectivePrice": "billed_cost / pricing_quantity (aritmetica medida do ficheiro oficial)",
            "Frequency": "BillingLine.charge_category no dominio publicado (UsageBased, Recurring)",
            "MeterRegion": "BillingLine.region_name",
            "PayGPrice": "list_cost / pricing_quantity",
            "PricingModel": "pricing_category + Commitment.kind no dominio publicado",
            "PublisherName": "Microsoft (servicos de primeira parte; a pagina oficial diz Microsoft "
            "ou Microsoft Corporation)",
            "PublisherType": "Azure (a pagina oficial diz Azure para contas EA)",
            "Quantity": "BillingLine.pricing_quantity",
            "ResourceLocation": "BillingLine.region_name",
            "ResourceName": "Resource.resource_name",
            "ServiceFamily": "BillingLine.service_category",
            "Tags": "Resource.tags como objecto JSON (o dataset classico codifica as tags assim)",
            "UnitOfMeasure": "BillingLine.pricing_unit",
            "UnitPrice": "contracted_cost / pricing_quantity",
            "benefitName": "Commitment.name (reserva ou savings plan)",
        },
        "divergences": {
            "tags_encoding": (
                "o dataset classico codifica as tags como objecto JSON; o FOCUS 1.2 usa uma lista "
                "de pares [chave, valor]"
            ),
            "bom": "a amostra oficial traz BOM UTF-8 no cabecalho; este artefacto nao traz",
            "amortized_variant": (
                "o ficheiro amortizado oficial tem o MESMO cabecalho, mas com a quantidade "
                "repartida e o preco efectivo alterado -- o modelo canonico nao modela essa "
                "reparticao, por isso o artefacto entrega o ficheiro de custo ACTUAL"
            ),
            "market_price_vs_unit_price": (
                "PayGPrice (preco de mercado) e UnitPrice (preco com desconto negociado) sao IGUAIS "
                "em 99,95% das linhas da amostra oficial, porque a conta da amostra nao tem desconto "
                "negociado; aqui divergem nas linhas com compromisso, que e' o que as duas definicoes "
                "publicadas dizem"
            ),
            "versions_not_rendered": (
                "as versoes 2024-08-01 e 2026-10-01 do contrato EA acrescentam colunas que nenhum "
                "artefacto oficial fixa (AccountId, ResourceLocationNormalized, PriceFactors, "
                "SupplementalChargeDetails): ficam registadas como nao comprovadas"
            ),
        },
    }


class AzureCostManagementCostDetailsRenderer:
    """Renders the canonical estate to the Azure classic cost details CSV."""

    name = "azure_cost_management_cost_details"

    def render(self, estate: CanonicalEstate, out_dir: Path) -> list[Path]:
        """Write the cost details file and the report under ``out_dir/azure_cost_management_cost_details/``.

        Two artifacts in ONE delivery folder -- the path template the export
        documents puts the data files under a run folder:

        * ``cost-details-ea.csv`` -- the classic cost and usage details rows of the
          Enterprise Agreement contract, dataset version 2023-12-01-preview, built
          from ONE projection pass so the header and the rows cannot disagree;
        * ``_provenance.json`` -- the sibling report (:func:`_provenance_document`):
          the emitted columns, the populated/empty split observed on this run, and
          the declared group+reason for every column that is empty in all rows.
          ``_``-prefixed on purpose, so the package's artifact audit reads it as
          provenance.
        """
        target = out_dir / RENDER_DIR
        target.mkdir(parents=True, exist_ok=True)
        rows = _rows(estate)
        csv_path = target / CSV_NAME
        provenance_path = target / PROVENANCE_NAME
        csv_path.write_bytes(_csv_bytes(rows))
        provenance_path.write_text(
            json.dumps(_provenance_document(_populated_columns(rows)), indent=2) + "\n",
            encoding="utf-8",
        )
        return [csv_path, provenance_path]
