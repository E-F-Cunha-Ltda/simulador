"""Golden render do asset inventory: as linhas do schema RESOURCE sao ANINHADAS.

A lacuna que este ficheiro fecha
---------------------------------
O schema RESOURCE publicado pelo Cloud Asset Inventory escreve os filhos do record como
CAMINHOS (``resource.version``, ``resource.data``, ``resource.location``), e a coluna do
BigQuery e' ``resource STRUCT<...>``: **uma coluna nao pode ter um ponto**. A entrega
publicava as linhas ACHATADAS, e o ``insertAll`` aceitava-as -- com o record a landing
NULL e as chaves achatadas a serem descartadas **em silencio**. Medido contra um
emulador BigQuery vivo (2026-11-27, ``ghcr.io/jjviscomi/bqemulator``):

* linha aninhada (``{"resource": {"version": ...}}``) -> o record recebe os valores;
* linha achatada (``{"resource.version": ...}``) -> resposta 200 e record NULL.

O padrao do repositorio ja existe: o renderer das tabelas de billing emite o payload
ANINHADO (``project`` = ``{"id": ..., "labels": [...]}`` contra ``project STRUCT<id
STRING, ...>``) e o ``12_rows_pricing.json`` tambem (``sku`` = ``{"id": ..., ...}``).
Este ficheiro fixa o mesmo criterio para o asset inventory.

O que este ficheiro prova
--------------------------
1. **A linha tem a FORMA da tabela**: as colunas de topo sao as que a spec publica sem
   caminho, e o record ``resource`` traz os sete filhos documentados **dentro** dele.
2. **A forma aninhada e a que o BigQuery aceita** -- provado contra o emulador vivo
   quando ha um vivo, e sempre contra a FORMA do DDL que o estate publica.
3. **O resto nao muda**: o envelope ``asset_message`` (o NDJSON do Cloud Storage) continua
   com a grafia da spec, porque a spec diz que esse conjunto *"Not a BigQuery table
   schema"*; e os conjuntos ``iam_policy_schema``/``org_policy_schema`` continuam PLANOS,
   porque os filhos documentados de um record REPETIDO vivem dentro dos elementos da
   lista (que esta vazia) -- aninhar apagaria uma duzia de nomes documentados da linha.
4. **A coluna TIMESTAMP vazia e NULL, e nao a string vazia**: o ``insertAll`` do emulador
   responde **500** e rejeita o lote inteiro quando encontra ``""`` numa coluna TIMESTAMP
   (medido em 2026-11-27).
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import pytest

from tools.synthetic_clouds.fidelity.spec import DEFAULT_SPECS_ROOT, SurfaceSpec, load_spec
from tools.synthetic_clouds.generate.estate_builder import build_estate
from tools.synthetic_clouds.model.estate import CanonicalEstate
from tools.synthetic_clouds.render.gcp_asset_inventory import GcpAssetInventoryRenderer
from tools.synthetic_clouds.scenarios.emit import apply_all

_SPEC_FILE = "gcp/cloud-asset-inventory-compute-instance.schema.json"
_RESOURCE_SET = "resource_schema"
_ARTIFACT = "resource_schema_rows.json"
_ASSET_TYPE = "compute.googleapis.com/Instance"


@pytest.fixture(scope="module")
def estate() -> CanonicalEstate:
    return apply_all(build_estate(seed=123, profile="small", currency="USD"))


@pytest.fixture(scope="module")
def out_dir(estate: CanonicalEstate, tmp_path_factory: pytest.TempPathFactory) -> Path:
    renderer = GcpAssetInventoryRenderer()
    out = tmp_path_factory.mktemp(renderer.name)
    renderer.render(estate, out)
    return out / renderer.name


def _spec() -> SurfaceSpec:
    return load_spec(DEFAULT_SPECS_ROOT / _SPEC_FILE)


def _rows(out_dir: Path) -> list[dict[str, Any]]:
    payload = json.loads((out_dir / _ARTIFACT).read_text(encoding="utf-8"))
    assert isinstance(payload, list)
    return payload


def _provenance(out_dir: Path) -> dict[str, Any]:
    payload = json.loads((out_dir / "_provenance.json").read_text(encoding="utf-8"))
    assert isinstance(payload, dict)
    return payload


# -- a forma da linha ---------------------------------------------------------------


def test_the_resource_record_is_nested_and_carries_the_documented_children(out_dir: Path) -> None:
    """A linha tem a forma da COLUNA: ``resource`` e' o record, com os filhos dentro.

    O nome do conjunto na spec e' o CAMINHO DOCUMENTADO (``resource.version``); a coluna
    fisica e' o STRUCT ``resource`` com o subcampo ``version``. E o mesmo criterio das
    tabelas de billing, que ja emitiam o payload aninhado.
    """
    spec = _spec()
    documented = {column.name for column in spec.columns_for(_RESOURCE_SET) if column.belongs_to_schema}
    filhos = {name for name in documented if name.startswith("resource.")}
    topo = {name for name in documented if "." not in name}

    rows = _rows(out_dir)
    assert rows, "no resource_schema rows emitted"
    for row in rows:
        assert set(row) == topo, sorted(set(row) ^ topo)
        assert set(row["resource"]) == {name.rpartition(".")[2] for name in filhos}
        # Nenhum caminho achatado sobreviveu: essa e' a forma que a coluna NAO aceita.
        assert not [name for name in row if "." in name]


def test_the_nested_form_is_what_the_bigquery_column_accepts(out_dir: Path) -> None:
    """O DDL que o estate publica declara ``resource`` como STRUCT -- e a linha e' aninhada.

    O DDL do estate vive no renderer da topologia (``02_tables.sql``), e este teste
    confere que os DOIS lados concordam: a coluna e' um record e a linha entrega um
    record. Sem esta concordancia, a entrega publicaria um record vazio.
    """
    from tools.synthetic_clouds.render.gcp_bigquery_topology import _cai_asset_columns

    colunas = _cai_asset_columns()
    declaradas = {name for name, _tipo in colunas}
    spec = _spec()
    documented = {column.name for column in spec.columns_for(_RESOURCE_SET) if column.belongs_to_schema}
    assert declaradas == {name for name in documented if "." not in name}

    record = next(tipo for name, tipo in colunas if name == "resource")
    assert record.startswith("STRUCT<")
    assert "version STRING" in record
    assert "location STRING" in record

    # E a linha tem a MESMA forma que o DDL declara.
    for row in _rows(out_dir):
        assert isinstance(row["resource"], dict)
        assert set(row["resource"]) == set(re.findall(r"(\w+) STRING", record))


def test_the_timestamp_without_a_value_is_null_and_not_an_empty_string(out_dir: Path) -> None:
    """Numa coluna TIMESTAMP, a ausencia e NULL -- a string vazia faz o insertAll falhar.

    Medido contra o emulador BigQuery vivo (2026-11-27): inserir ``""`` numa coluna
    TIMESTAMP responde **500** e rejeita o lote inteiro. NULL entra sem reclamar.
    """
    for row in _rows(out_dir):
        assert row["update_time"] is None, row["update_time"]


def test_the_value_that_has_a_source_is_inside_the_record(out_dir: Path) -> None:
    """A zona do perfil entra no subcampo ``location`` do record -- e nao no topo."""
    rows = _rows(out_dir)
    zonas = {row["resource"]["location"] for row in rows}
    assert zonas
    assert all(re.fullmatch(r"[a-z]+-[a-z]+\d-\w", zona) for zona in zonas), zonas


# -- o que NAO mudou -----------------------------------------------------------------


def test_the_cloud_storage_envelope_keeps_the_spec_spelling(out_dir: Path) -> None:
    """O envelope ``asset_message`` nao muda: a spec diz que *"Not a BigQuery table schema"*."""
    spec = _spec()
    expected = {
        column.name for column in spec.columns_for("asset_message") if column.belongs_to_schema
    }
    lines = [
        line
        for line in (out_dir / "assets.ndjson").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    assert lines
    for line in lines:
        payload = json.loads(line)
        assert set(payload) == expected
        assert "relatedAssets" not in payload


def test_the_policy_schemas_stay_flat(out_dir: Path) -> None:
    """``iam_policy_schema`` e ``org_policy_schema`` ficam PLANOS, por uma razao concreta.

    Os filhos documentados destes conjuntos pertencem a records REPETIDOS
    (``iam_policy.bindings``, ``iam_policy.audit_configs``, ``org_policy.list_policy``): os
    filhos de um record repetido vivem DENTRO dos elementos da lista, e a lista esta vazia.
    Aninhar apagaria da linha os nomes documentados que o record contem -- e a linha
    ficaria com menos nomes documentados do que a spec publica.
    """
    spec = _spec()
    for conjunto in ("iam_policy_schema", "org_policy_schema"):
        documented = {
            column.name for column in spec.columns_for(conjunto) if column.belongs_to_schema
        }
        caminho = {
            name
            for name in documented
            if name.startswith(("iam_policy.", "org_policy."))
        }
        assert caminho, f"{conjunto}: a spec nao tem filhos com caminho?"
        # Os filhos ficam no topo (grafia plana) -- a linha carrega cada nome.
        artefato = next(
            path
            for path in out_dir.iterdir()
            if path.suffix == ".json" and not path.name.startswith("_") and conjunto in path.name
        )
        payload = json.loads(artefato.read_text(encoding="utf-8"))
        observed = set(payload[0]) if payload else set()
        assert observed >= caminho, sorted(caminho - observed)


def test_the_provenance_declares_the_representation_and_its_reason(out_dir: Path) -> None:
    """A representacao das linhas e DECLARADA, com a razao -- nao e um atalho silencioso."""
    provenance = _provenance(out_dir)
    representacao = provenance["table_representation"]
    assert representacao["resource_schema"]["form"].startswith("nested")
    assert representacao["resource_schema"]["nested_record"] == "resource"
    assert "STRUCT" in representacao["resource_schema"]["why"]
    assert representacao["iam_policy_schema"]["form"].startswith("flat")
    assert representacao["org_policy_schema"]["form"].startswith("flat")
    # E o texto do modulo diz porque o CREATE TABLE nao sai daqui.
    assert any("CREATE TABLE of the asset table is NOT emitted here" in note for note in provenance["notes"])
    assert any("02_tables.sql" in note for note in provenance["notes"])


def test_the_render_is_deterministic(estate: CanonicalEstate) -> None:
    """Duas renderizacoes do mesmo estado sao byte-identicas."""
    renderer = GcpAssetInventoryRenderer()
    primeiro = renderer.build_artifacts(estate)[_ARTIFACT]
    segundo = renderer.build_artifacts(estate)[_ARTIFACT]
    assert primeiro == segundo
