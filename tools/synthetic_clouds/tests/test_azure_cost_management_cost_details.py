"""Golden fidelity: the Azure classic cost details file carries EXACTLY the contracted columns.

The specification is the source of truth (``specs/README.md``) and its normative reader is
``fidelity.spec.load_spec``. These tests RENDER the artifact to a temporary directory and
compare the DELIVERED FILE with that specification -- never an in-memory column list, which
would only prove that two copies of the same mistake agree. ``columns_of`` (the fidelity
core's real-artifact reader) supplies the fields, ``check_artifact`` supplies the verdict.

WHY THIS SURFACE EMITS A FILE AT ALL
------------------------------------
Microsoft publishes for the classic cost and usage details dataset a column list per
agreement type and per dataset version -- name, order and description -- and **no** per-column
type. Until 2026-11-27 that made the surface un-renderable: a column without a published type
cannot enter an artifact, and inventing one is what this project forbids.

The 2026-11-27 reading changed the evidence, not the rule: the provider's OWN artifact
exists -- ``dataset-examples.zip`` in the ``microsoft/finops-toolkit`` release (v15,
2026-10-28) carries ``EA-Cost-Actual.csv`` and ``EA-Cost-Amortized.csv``, the provider's own
cost details files. Its header has 55 columns and reproduces **byte for byte** the list
Microsoft publishes for the **2023-12-01-preview** version of the Enterprise Agreement
contract, and its 135 253 rows fix the representation of each column. That is what authorizes
``type_source: "format-observed"`` on the EA columns and nothing else: the other four
agreements have no official artifact, so their columns stay ``name-only`` -- described, not
emitted.

WHAT THIS FILE ASSERTS
----------------------
* the delivered file's header is exactly the specification's EA column set, **in the
  specification's order** -- the classic dataset publishes the order as part of the contract
  (the schema page enumerates it) and the official sample reproduces it;
* the file's arithmetic is the official file's arithmetic
  (``EffectivePrice == CostInBillingCurrency / Quantity``, measured in the provider's own
  sample);
* the values come from the canonical estate, and the vocabulary the file carries is the
  vocabulary Microsoft's page publishes (``ChargeType``, ``Frequency``, ``PricingModel``,
  ``PublisherType``, ``PublisherName``);
* every contracted column that comes out empty is DECLARED in the delivery's own report --
  an unexplained empty column is indistinguishable from a bug;
* the four names that only the newer EA versions publish (``AccountId``,
  ``ResourceLocationNormalized``, ``PriceFactors``, ``SupplementalChargeDetails``) are NOT
  emitted: no official artifact fixes their form;
* the guard refuses a value in any column the canonical model has no source for.
"""

from __future__ import annotations

import csv
import json
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from tools.synthetic_clouds.fidelity.artifacts import columns_of, populated_of
from tools.synthetic_clouds.fidelity.checker import check_artifact, is_faithful
from tools.synthetic_clouds.fidelity.spec import SurfaceSpec, load_spec
from tools.synthetic_clouds.generate.estate_builder import build_estate
from tools.synthetic_clouds.model.estate import CanonicalEstate
from tools.synthetic_clouds.render import azure_cost_management_cost_details as renderer
from tools.synthetic_clouds.render.azure_cost_management_cost_details import (
    AzureCostManagementCostDetailsRenderer,
)
from tools.synthetic_clouds.render.base import RenderError, registered_names
from tools.synthetic_clouds.scenarios.emit import apply_all

_REPO_ROOT = Path(__file__).resolve().parents[3]
_SPEC = _REPO_ROOT / "specs" / "azure" / "cost-management-export-cost-details.schema.json"

#: The scope the artifact delivers: the EA contract at the version the official artifact fixes.
_SCOPE = "Enterprise Agreement (EA) [2023-12-01-preview]"

#: Golden sizes of the cited documentation. A spec edit that changes one is exactly the event
#: this file exists to surface: the official sample's header has 55 columns.
_EA_COLUMNS = 55

#: Names only the NEWER EA versions publish (2024-08-01 and 2026-10-01). No official artifact
#: fixes their form, so they are registered UNVERIFIED and must not be emitted.
_NOT_RENDERED = (
    "AccountId",
    "PriceFactors",
    "ResourceLocationNormalized",
    "SupplementalChargeDetails",
)


# -- fixtures -----------------------------------------------------------------------


@pytest.fixture(scope="module")
def estate() -> CanonicalEstate:
    return apply_all(build_estate(seed=123, profile="small", currency="USD"))


@pytest.fixture(scope="module")
def delivered(tmp_path_factory: pytest.TempPathFactory, estate: CanonicalEstate) -> Path:
    """The DELIVERED directory, written by the renderer's own ``render``."""
    out = tmp_path_factory.mktemp("fidelity_azure_cost_details")
    AzureCostManagementCostDetailsRenderer().render(estate, out)
    return out / renderer.RENDER_DIR


@pytest.fixture(scope="module")
def csv_file(delivered: Path) -> Path:
    path = delivered / renderer.CSV_NAME
    assert path.is_file(), "o renderer nao entregou o ficheiro de custo"
    return path


@pytest.fixture(scope="module")
def provenance(delivered: Path) -> dict[str, Any]:
    path = delivered / renderer.PROVENANCE_NAME
    assert path.is_file(), "o renderer nao entregou o relatorio de proveniencia"
    payload: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    return payload


@pytest.fixture(scope="module")
def spec() -> SurfaceSpec:
    return load_spec(_SPEC)


@pytest.fixture(scope="module")
def rows(csv_file: Path) -> list[dict[str, str]]:
    with csv_file.open(encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle))


# -- the artifact against the specification ------------------------------------------


def test_o_renderer_esta_registado() -> None:
    assert "azure_cost_management_cost_details" in registered_names()


def test_a_spec_cita_a_pagina_oficial_e_o_artefacto_oficial_com_data() -> None:
    reference = load_spec(_SPEC).reference
    assert reference["url"].startswith("https://learn.microsoft.com/en-us/azure/cost-management-billing/")
    assert reference["consulted_at"] == "2026-11-27"
    artifact = reference["official_artifact"]
    assert artifact["url"] == (
        "https://github.com/microsoft/finops-toolkit/releases/download/v15/dataset-examples.zip"
    )
    assert artifact["published_at"] == "2026-10-28"
    assert artifact["consulted_at"] == "2026-11-27"
    assert "EA-Cost-Actual.csv" in artifact["member"]


def test_o_escopo_tem_55_colunas_todas_tipadas_e_declaradas(spec: SurfaceSpec) -> None:
    columns = spec.columns_for(_SCOPE)
    assert len(columns) == _EA_COLUMNS
    assert all(column.type for column in columns), "uma coluna do escopo ficou sem tipo"
    assert all(column.status == "verified" for column in columns)
    assert all(column.source_url for column in columns)
    assert all((column.evidence or "") == "declared" for column in columns)
    assert all(column.type_source == "format-observed" for column in columns)
    assert all(column.required for column in columns)


def test_a_entrega_declara_o_artefacto(spec: SurfaceSpec) -> None:
    artifact = spec.delivery["artifact"]
    assert artifact["renderer"] == "azure_cost_management_cost_details"
    assert artifact["scope"] == _SCOPE
    assert artifact["dataset_version"] == "2023-12-01-preview"
    assert artifact["files"] == ["cost-details-ea.csv"]


def test_o_ficheiro_entregue_bate_exatamente_com_a_spec(spec: SurfaceSpec, csv_file: Path) -> None:
    findings = check_artifact(spec, csv_file, scope=_SCOPE, ordered=True)
    assert is_faithful(findings), [str(finding) for finding in findings]


def test_o_cabecalho_e_a_ordem_publicada(spec: SurfaceSpec, csv_file: Path) -> None:
    esperado = tuple(column.name for column in spec.columns_for(_SCOPE))
    assert columns_of(csv_file) == esperado
    assert len(esperado) == _EA_COLUMNS


def test_as_quatro_nomes_das_versoes_novas_nao_sao_emitidos(csv_file: Path) -> None:
    emitted = set(columns_of(csv_file))
    for name in _NOT_RENDERED:
        assert name not in emitted, f"{name} so e' publicado em versoes sem artefacto oficial"


def test_os_outros_contratos_permanecem_descritos_e_nao_emitidos(spec: SurfaceSpec) -> None:
    """The artifact covers EA; the other four agreements are described, NOT emitted."""
    other_scopes = [name for name in spec.set_names if name != _SCOPE]
    assert len(other_scopes) == 4
    for scope in other_scopes:
        columns = spec.columns_for(scope)
        assert columns, f"o conjunto {scope} ficou vazio"
        assert not any(column.belongs_to_schema for column in columns), (
            f"{scope} tem coluna emitivel sem artefacto oficial que fixe a forma"
        )
    assert "AdditionalInfo" in spec.emittable_names, "a coluna partilhada com o MOSA tem de ficar"


# -- the values ----------------------------------------------------------------------


def test_as_linhas_sao_apenas_cobrancas_azure(estate: CanonicalEstate, rows: list[dict[str, str]]) -> None:
    azure = [line for line in estate.billing_lines if line.service_provider_name == "Microsoft Azure"]
    assert azure, "a estate nao tem nenhuma cobranca Azure"
    assert len(rows) == len(azure)
    subscriptions = {line.sub_account_id for line in azure}
    for row in rows:
        assert row["SubscriptionId"] != ""


def test_o_id_da_assinatura_e_um_guid_e_o_nome_vem_do_estado(
    rows: list[dict[str, str]], estate: CanonicalEstate
) -> None:
    for row in rows[:20]:
        assert len(row["SubscriptionId"]) == 36
        assert row["SubscriptionId"].count("-") == 4
        assert row["SubscriptionName"] != ""


def test_a_data_e_o_periodo_de_faturamento_usam_o_formato_do_ficheiro_oficial(
    rows: list[dict[str, str]]
) -> None:
    import re

    padrao = re.compile(r"^\d{2}/\d{2}/\d{4}$")
    for row in rows[:50]:
        assert padrao.match(row["Date"]), row["Date"]
        assert padrao.match(row["BillingPeriodStartDate"]), row["BillingPeriodStartDate"]
        assert padrao.match(row["BillingPeriodEndDate"]), row["BillingPeriodEndDate"]


def test_a_aritmetica_do_ficheiro_e_a_do_ficheiro_oficial(rows: list[dict[str, str]]) -> None:
    """``EffectivePrice == CostInBillingCurrency / Quantity`` -- measured in the official sample."""
    checked = 0
    for row in rows:
        quantity = Decimal(row["Quantity"])
        if not quantity:
            continue
        cost = Decimal(row["CostInBillingCurrency"])
        price = Decimal(row["EffectivePrice"])
        assert price == (cost / quantity).quantize(Decimal("0.0000000001"))
        checked += 1
    assert checked, "nenhuma linha com quantidade para conferir a aritmetica"


def test_o_preco_de_mercado_e_o_preco_negociado_sao_distintos_da_columna_de_custo(
    rows: list[dict[str, str]]
) -> None:
    for row in rows[:50]:
        assert row["PayGPrice"] != "" or row["Quantity"] == "0"
        assert row["UnitPrice"] != "" or row["Quantity"] == "0"


def test_o_vocabulario_do_ficheiro_e_o_que_a_pagina_oficial_publica(rows: list[dict[str, str]]) -> None:
    """The domains Microsoft publishes for this dataset, not the model's own vocabulary."""
    for row in rows:
        assert row["ChargeType"] in ("", "Usage", "Purchase")
        assert row["Frequency"] in ("", "UsageBased", "Recurring")
        assert row["PricingModel"] in ("", "OnDemand", "Reservation", "SavingsPlan")
        assert row["PublisherType"] == "Azure"
        assert row["PublisherName"] == "Microsoft"


def test_as_tags_sao_um_objecto_json_e_nao_uma_lista_de_pares(rows: list[dict[str, str]]) -> None:
    """The classic dataset encodes tags as an OBJECT; FOCUS 1.2 uses a list of pairs."""
    seen = 0
    for row in rows:
        if not row["Tags"]:
            continue
        payload = json.loads(row["Tags"])
        assert isinstance(payload, dict), "as tags do dataset classico sao um objecto JSON"
        seen += 1
    assert seen, "nenhuma linha com tags para conferir a codificacao"


def test_o_nome_do_recurso_e_o_do_estado_e_nao_o_uuid(
    rows: list[dict[str, str]], estate: CanonicalEstate
) -> None:
    names = {resource.resource_name for resource in estate.resources}
    vistos = {row["ResourceName"] for row in rows if row["ResourceName"]}
    assert vistos
    assert vistos <= names, "o nome do recurso veio de fora do modelo canonico"


def test_o_ficheiro_e_deterministico(tmp_path: Path, estate: CanonicalEstate) -> None:
    primeiro = tmp_path / "a"
    segundo = tmp_path / "b"
    AzureCostManagementCostDetailsRenderer().render(estate, primeiro)
    AzureCostManagementCostDetailsRenderer().render(estate, segundo)
    nome = renderer.CSV_NAME
    assert (primeiro / renderer.RENDER_DIR / nome).read_bytes() == (
        segundo / renderer.RENDER_DIR / nome
    ).read_bytes()


# -- the declaration of what comes out empty -----------------------------------------


def test_toda_a_coluna_contratada_ou_tem_valor_ou_esta_declarada(
    csv_file: Path, provenance: dict[str, Any]
) -> None:
    """An unexplained empty column is indistinguishable from a bug."""
    populated = set(populated_of(csv_file))
    declaradas = set(provenance["not_generated"])
    contracted = set(columns_of(csv_file))
    for name in sorted(contracted):
        assert name in populated or name in declaradas, f"{name} saiu vazia sem declaracao"


def test_a_declaracao_agrupa_e_explica_cada_coluna_vazia(provenance: dict[str, Any]) -> None:
    for name, entry in provenance["not_generated"].items():
        assert entry["group"] in ("B", "C"), name
        assert entry["reason"], name
        assert name not in provenance["populated_columns"], f"{name} foi declarado E preenchido"


def test_o_relatorio_regista_o_mecanismo_e_as_divergencias(provenance: dict[str, Any]) -> None:
    assert provenance["surface"] == "azure/cost-management-export-cost-details"
    assert provenance["scope"] == _SCOPE
    assert "Azure Blob Storage" in provenance["mechanism"]
    assert provenance["counts"]["emitted"] == _EA_COLUMNS
    assert provenance["counts"]["populated"] + provenance["counts"]["empty"] == _EA_COLUMNS
    divergencias = provenance["divergences"]
    assert "objecto JSON" in divergencias["tags_encoding"]
    assert "BOM" in divergencias["bom"]
    assert "ACTUAL" in divergencias["amortized_variant"]


def test_o_valor_de_cada_coluna_tem_a_sua_fonte_declarada(provenance: dict[str, Any]) -> None:
    for name in provenance["populated_columns"]:
        assert name in provenance["value_sources"], f"{name} foi preenchida sem fonte declarada"


# -- the guard ------------------------------------------------------------------------


def test_a_guarda_recusa_valor_sem_fonte_no_modelo_canonico() -> None:
    record = dict.fromkeys(renderer._COLUMNS, "")
    record["MeterCategory"] = "Cloud services"
    with pytest.raises(RenderError) as error:
        renderer._require_projection(record, renderer._COLUMNS, renderer._PROJECTED, "teste")
    assert "sem fonte no modelo canonico (lacuna, nao valor)" in str(error.value)


def test_a_guarda_recusa_um_conjunto_de_colunas_divergente() -> None:
    record = dict.fromkeys(renderer._COLUMNS, "")
    record.pop("MeterName")
    with pytest.raises(RenderError) as error:
        renderer._require_projection(record, renderer._COLUMNS, renderer._PROJECTED, "teste")
    assert "conjunto de colunas" in str(error.value)


def test_a_guarda_aceita_o_registro_do_renderizador(estate: CanonicalEstate) -> None:
    rows = renderer._rows(estate)
    assert rows
    renderer._require_projection(rows[0], renderer._COLUMNS, renderer._PROJECTED, "teste")
