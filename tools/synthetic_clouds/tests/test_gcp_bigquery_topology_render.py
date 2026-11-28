"""Golden render da topologia BigQuery do estate: as DUAS tabelas que a entrega publica.

A lacuna que este ficheiro fecha
---------------------------------
A entrega publica tres superficies GCP em BigQuery. Duas delas -- o snapshot do Cloud Asset
Inventory (``assets_<assetType>``) e as findings do Security Command Center (``findings``)
-- nao tinham tabela: o estate nao as criava, e a entrega respondia **404** (*"Not found:
table:..."*). A lacuna esta declarada em ``docs/DECISOES-PENDENTES.md`` (F1, "O que a prova
contra os emuladores nao fechou").

**O DDL e' do ESTATE, e nao do renderer do export.** O ``ExportAssets`` cria a tabela no
servico real ("If this table does not exist, a new table with the given name will be
created"), pelo que o mecanismo documentado NAO tem DDL de cliente -- e
``render/gcp_asset_inventory.py`` diz isso sem rodeios. Mas o estate e' um ATOR
DIFERENTE do cliente: e' o estate que provisiona o BigQuery dele (o contentor
``gcp-bq-provision`` executa o ``02_tables.sql`` deste renderer), e por isso o DDL das
duas tabelas vive aqui.

O que este ficheiro prova
--------------------------
1. **As duas tabelas existem no ``02_tables.sql``** -- e com o NOME que o servico da
   (``<table>_<assetType with non-alphanumerics replaced by _>``).
2. **O conjunto de colunas e' DERIVADO DA SPEC**, nunca escrito a mao: o leitor
   normativo (``fidelity.spec.load_spec``) e' a fonte, e a confera-se aqui contra a spec
   -- nome a nome.
3. **O record e' um STRUCT**: ``resource`` STRUCT no asset inventory, ``finding`` STRUCT
   nas findings (com os 68 campos documentados do objeto Finding dentro), que e' a forma
   que a coluna aceita e a forma que as linhas entregues usam.
4. **O que a documentacao NAO publica fica declarado**: os tipos das seis colunas da
   tabela ``findings`` nao sao publicados (a spec regista isso em ``unverified``), e o DDL
   declara-as como folhas opacas ``STRING`` -- o NOME documentado sem afirmar um tipo
   inventado.
5. **A tabela nasce VAZIA**: e' a ENTREGA que publica as linhas, e o manifest diz
   ``expected_rows: 0`` para as duas.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from tools.synthetic_clouds.fidelity.spec import DEFAULT_SPECS_ROOT, SurfaceSpec, load_spec
from tools.synthetic_clouds.generate.estate_builder import build_estate
from tools.synthetic_clouds.model.estate import CanonicalEstate
from tools.synthetic_clouds.render.gcp_bigquery_topology import (
    PROVENANCE_FILENAME,
    GcpBigQueryTopologyRenderer,
)
from tools.synthetic_clouds.scenarios.emit import apply_all

_CAI_SPEC = "gcp/cloud-asset-inventory-compute-instance.schema.json"
_SCC_SPEC = "gcp/security-command-center-findings-bigquery.schema.json"
_CAI_SET = "resource_schema"
_ASSET_TYPE = "compute.googleapis.com/Instance"
_EXPECTED_ASSET_TABLE = "assets_compute_googleapis_com_Instance"

_CREATE_TABLE_RE = re.compile(r"CREATE TABLE `([^`]+)` \(\n(.*?)\n\);", re.S)


def _split_top_level(body: str) -> list[str]:
    """Divide a lista de colunas nas virgendas de NIVEL DE TOPO (``<...>`` aninha)."""
    parts: list[str] = []
    depth = 0
    current: list[str] = []
    for char in body:
        if char == "<":
            depth += 1
        elif char == ">":
            depth -= 1
        if char == "," and depth == 0:
            parts.append("".join(current).strip())
            current = []
        else:
            current.append(char)
    parts.append("".join(current).strip())
    return [part for part in parts if part]


def _parse_fields(body: str) -> list[tuple[str, str]]:
    """As colunas declaradas num bloco de DDL: ``(nome, tipo)``, na ordem."""
    out: list[tuple[str, str]] = []
    for part in _split_top_level(body):
        name, _, tipo = part.partition(" ")
        out.append((name.strip("`"), tipo.strip()))
    return out


def _record_fields(tipo: str) -> list[tuple[str, str]]:
    """Os subcampos de um ``STRUCT<...>``: ``(nome, tipo)``, na ordem."""
    assert tipo.startswith("STRUCT<") and tipo.endswith(">"), tipo
    return _parse_fields(tipo[len("STRUCT<") : -1])


@pytest.fixture(scope="module")
def estate() -> CanonicalEstate:
    return apply_all(build_estate(seed=123, profile="small", currency="USD"))


@pytest.fixture(scope="module")
def topology_dir(estate: CanonicalEstate, tmp_path_factory: pytest.TempPathFactory) -> Path:
    out = tmp_path_factory.mktemp("fidelity_topology")
    GcpBigQueryTopologyRenderer().render(estate, out)
    return out / "gcp_bigquery_topology"


@pytest.fixture(scope="module")
def ddl(topology_dir: Path) -> str:
    return (topology_dir / "02_tables.sql").read_text(encoding="utf-8")


@pytest.fixture(scope="module")
def blocks(ddl: str) -> dict[str, str]:
    return {match.group(1): match.group(2) for match in _CREATE_TABLE_RE.finditer(ddl)}


def _fields(block: str) -> dict[str, str]:
    """As colunas declaradas num bloco de DDL: nome -> tipo."""
    return dict(_parse_fields(block))


def _spec(path: str) -> SurfaceSpec:
    return load_spec(DEFAULT_SPECS_ROOT / path)


# -- as duas tabelas existem ---------------------------------------------------------


def test_the_two_delivery_tables_are_provisioned(blocks: dict[str, str]) -> None:
    """O estate cria as duas tabelas que a entrega publica -- a lacuna do 404 fica fechada."""
    asset = [fqtn for fqtn in blocks if fqtn.endswith(f".{_EXPECTED_ASSET_TABLE}")]
    findings = [fqtn for fqtn in blocks if fqtn.endswith(".findings")]
    assert len(asset) == 1, asset
    assert len(findings) == 1, findings


def test_the_asset_table_carries_the_name_the_service_gives(blocks: dict[str, str]) -> None:
    """``<table>_<assetType with non-alphanumerics replaced by _>`` -- a regra do servico."""
    fqtn = next(fqtn for fqtn in blocks if fqtn.endswith(f".{_EXPECTED_ASSET_TABLE}"))
    assert fqtn.endswith(".assets_" + "".join(
        char if char.isalnum() else "_" for char in _ASSET_TYPE
    ))


# -- o conjunto de colunas e' DERIVADO DA SPEC ----------------------------------------


def test_the_asset_columns_are_the_published_resource_schema(blocks: dict[str, str]) -> None:
    """O schema RESOURCE publicado, com ``resource`` como STRUCT -- nunca escrito a mao."""
    spec = _spec(_CAI_SPEC)
    documented = [column for column in spec.columns_for(_CAI_SET) if column.belongs_to_schema]
    fqtn = next(fqtn for fqtn in blocks if fqtn.endswith(f".{_EXPECTED_ASSET_TABLE}"))
    declared = _fields(blocks[fqtn])

    # As colunas de topo sao exatamente as que a spec publica sem caminho.
    expected_top = [column.name for column in documented if "." not in column.name]
    assert list(declared) == expected_top, list(declared)

    # O record e' um STRUCT com os sete filhos documentados.
    record = declared["resource"]
    assert record.startswith("STRUCT<")
    subcampos = _record_fields(record)
    expected_filhos = [
        column.name.rpartition(".")[2] for column in documented if "." in column.name
    ]
    assert [name for name, _tipo in subcampos] == expected_filhos
    # E `ancestors` e' a unica REPETIDA do conjunto (a spec publica o `mode` REPEATED).
    assert declared["ancestors"] == "ARRAY<STRING>"
    assert declared["update_time"] == "TIMESTAMP"


def test_the_repeated_columns_are_exactly_the_ones_the_spec_marks_repeated(
    blocks: dict[str, str]
) -> None:
    """O conjunto REPETIDO do DDL e' o que a spec publica -- e nao o que o nome sugere.

    A spec publica o ``mode`` (NULLABLE/REPEATED) por coluna BigQuery, mas o leitor
    normativo (``fidelity.spec.Column``) NAO expoe esse campo -- o mesmo limite que a
    tabela ``_REPEATED_RECORDS`` do renderer das tabelas de billing resolve do outro
    lado. Por isso o DDL FIXA o conjunto, e este teste o confronta com o ``mode`` que a
    spec publica, lido do ficheiro da spec.
    """
    bruto = json.loads((DEFAULT_SPECS_ROOT / _CAI_SPEC).read_text(encoding="utf-8"))
    conjunto = next(item for item in bruto["sets"] if item["name"] == _CAI_SET)
    published = {
        column["name"] for column in conjunto["columns"] if column.get("mode") == "REPEATED"
    }
    assert published == {"ancestors"}, published

    fqtn = next(fqtn for fqtn in blocks if fqtn.endswith(f".{_EXPECTED_ASSET_TABLE}"))
    declaradas = {
        nome for nome, tipo in _fields(blocks[fqtn]).items() if tipo.startswith("ARRAY<")
    }
    assert declaradas == published, declaradas


def test_the_findings_columns_are_the_published_table(blocks: dict[str, str]) -> None:
    """As seis colunas da tabela ``findings``, com ``finding`` como o RECORD que as hospeda."""
    spec = _spec(_SCC_SPEC)
    fqtn = next(fqtn for fqtn in blocks if fqtn.endswith(".findings"))
    declared = _fields(blocks[fqtn])

    table_columns = [
        column.name for column in spec.columns if "." not in column.name
    ]
    assert list(declared) == table_columns, list(declared)

    # O record hospeda os 68 campos documentados do objeto Finding.
    record = declared["finding"]
    assert record.startswith("STRUCT<")
    subcampos = _record_fields(record)
    expected = [
        column.name.rpartition(".")[2]
        for column in spec.columns
        if column.name.startswith("finding.") and column.belongs_to_schema
    ]
    assert [name for name, _tipo in subcampos] == expected
    assert len(subcampos) == 68
    # E os campos REPETIDOS do objeto Finding sao `ARRAY<...>` (o colchete da grafia
    # documentada fica no nome, entre aspas invertidas).
    repetidos = {name for name, tipo in subcampos if tipo.startswith("ARRAY<")}
    assert "connections[]" in repetidos
    assert all(tipo == "ARRAY<STRING>" for name, tipo in subcampos if name in repetidos)


def test_the_types_the_documentation_does_not_publish_are_declared_as_leaves(
    blocks: dict[str, str]
) -> None:
    """Os tipos das seis colunas da tabela ``findings`` nao sao publicados: folha opaca.

    A spec regista em ``unverified`` *"BigQuery types of the 6 findings-table columns"*. O
    DDL declara-as como ``STRING`` -- uma folha que mantem o NOME documentado sem
    afirmar um tipo que a documentacao nao publica. Um tipo inventado seria uma mentira
    em silencio; um tipo ausente seria uma coluna que o BigQuery nao aceita.
    """
    spec = _spec(_SCC_SPEC)
    assert "BigQuery types of the 6 findings-table columns" in spec.unverified
    fqtn = next(fqtn for fqtn in blocks if fqtn.endswith(".findings"))
    declared = _fields(blocks[fqtn])
    for name in ("source_id", "finding_id", "event_time", "bulk_export_id", "resource"):
        assert declared[name] == "STRING", (name, declared[name])


# -- a proveniencia declara o que a documentacao nao publica -------------------------


def test_the_manifest_declares_the_provenance_of_the_two_tables(topology_dir: Path) -> None:
    """O relatorio diz de que spec veio cada tabela, e o que ficou por comprovar."""
    manifest = json.loads((topology_dir / PROVENANCE_FILENAME).read_text(encoding="utf-8"))
    tabelas = manifest["delivery_tables"]
    assert tabelas["asset_inventory"]["spec"] == f"specs/{_CAI_SPEC}"
    assert tabelas["asset_inventory"]["set"] == _CAI_SET
    assert tabelas["asset_inventory"]["repeated_pinned"] == ["ancestors"]
    assert "resource" in tabelas["asset_inventory"]["columns"]
    assert tabelas["findings"]["spec"] == f"specs/{_SCC_SPEC}"
    assert "finding" in tabelas["findings"]["columns"]
    assert "NOT their BigQuery types" in tabelas["findings"]["not_published"]


def test_the_two_tables_are_provisioned_empty(topology_dir: Path) -> None:
    """O estate cria o SCHEMA; as linhas chegam pela ENTREGA (que as apaga e reinsere)."""
    manifest = json.loads((topology_dir / PROVENANCE_FILENAME).read_text(encoding="utf-8"))
    assert manifest["tables"]["asset_inventory"]["expected_rows"] == 0
    assert manifest["tables"]["findings"]["expected_rows"] == 0


def test_the_render_is_deterministic(estate: CanonicalEstate) -> None:
    """Duas renderizacoes do mesmo estado sao byte-identicas."""
    renderer = GcpBigQueryTopologyRenderer()
    assert renderer.build_scripts(estate)[1] == renderer.build_scripts(estate)[1]
