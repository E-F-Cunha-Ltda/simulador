"""A entrega das dez superfícies que faltavam — o F1.

O que se prova aqui:

* **a chave é a do render** — a entrega não reescreve o caminho, porque
  reescrever é inventar um namespace, e a entrega que publica sob um nome
  que ninguém lê é a entrega muda;
* **o material de conferência não sai** — o `_provenance.json` e o
  `field_projection/` são o andaime deste projecto, e nenhuma nuvem os
  publica;
* **a reexecução não duplica** — no S3 e no Blob, a chave é determinística
  e sobrescreve; no BigQuery, o `insertAll` é append-only e por isso o dia
  é apagado antes, **pela coluna que cada superfície usa**;
* **o material de auditoria do ES */
"""

from __future__ import annotations

import json
import tempfile
from pathlib import Path

import pytest

from tools.synthetic_clouds.deliver import surfaces, surfaces_delivery

# --------------------------------------------------------------------------
# a tabela
# --------------------------------------------------------------------------


def test_a_tabela_cobre_as_dez_lacunas_de_entrega() -> None:
    """Every surface that was a delivery gap has a row in the table."""
    esperadas = {
        "aws/aws-config-snapshot-s3",
        "aws/bcm-data-exports-cur2",
        "aws/security-hub-ocsf-export",
        "aws/vpc-flow-logs-s3",
        "azure/nsg-flow-logs-v2",
        "azure/vnet-flow-logs",
        "gcp/billing-export-pricing",
        "gcp/cloud-asset-inventory-compute-instance",
        "gcp/security-command-center-findings-bigquery",
    }
    assert esperadas <= set(surfaces.by_surface())


def test_nenhuma_superficie_publicada_fica_de_fora_da_tabela() -> None:
    """A table and the published list say the same thing.

    ``PUBLISHED_SURFACES`` is the single source of truth for "what reaches
    the consumer", and the delivery table is what the delivery reads. If a
    surface is published but has no row, the delivery silently skips it and
    the measurement counts a delivery that never happened.
    """
    from tools.synthetic_clouds.deliver import core

    # as superficies que NAO vao por esta tabela: as duas de billing do GCP
    # (que o `deliver_gcp` de sempre entrega, pelas tabelas do billing) e as
    # tres de cost management da Azure (que o exportador do proprio azure-sim
    # publica no Azurite).
    fora_da_tabela = {
        "gcp/billing-export-standard",
        "gcp/billing-export-detailed",
        "azure/cost-management-export-focus12",
        "azure/cost-management-export-manifest",
        "azure/cost-management-export-cost-details",
    }
    for superficie in core.PUBLISHED_SURFACES:
        if superficie in fora_da_tabela:
            continue
        assert superficie in surfaces.by_surface(), superficie


# --------------------------------------------------------------------------
# o que se publica e o que nao
# --------------------------------------------------------------------------


def _arvore(tmp_path: Path) -> Path:
    """A render tree with the audit material and the artefact."""
    raiz = tmp_path / "render"
    (raiz / "vpc_flow_logs" / "vpc-flow-logs" / "AWSLogs" / "1").mkdir(parents=True)
    (raiz / "vpc_flow_logs" / "vpc-flow-logs" / "AWSLogs" / "1" / "a.log.gz").write_bytes(b"x")
    (raiz / "vpc_flow_logs" / "_provenance.json").write_text("{}", encoding="utf-8")
    (raiz / "vpc_flow_logs" / "field_projection").mkdir()
    (raiz / "vpc_flow_logs" / "field_projection" / "p.json").write_text("{}", encoding="utf-8")
    return raiz


def test_a_proveniencia_nunca_e_publicada(tmp_path: Path) -> None:
    """The `_provenance.json` is this project's scaffolding, not an artefact."""
    raiz = _arvore(tmp_path)
    entrada = surfaces.by_surface()["aws/vpc-flow-logs-s3"]

    publicados = dict(surfaces_delivery._artefactos(raiz, entrada))

    assert "AWSLogs/1/a.log.gz" in publicados
    assert not any(chave.startswith("_provenance") for chave in publicados)
    assert not any("field_projection" in chave for chave in publicados)


def test_a_chave_e_a_do_render_com_o_prefixo_da_superficie(tmp_path: Path) -> None:
    """The key is the renderer's own path, under the surface's prefix."""
    raiz = _arvore(tmp_path)
    entrada = surfaces.by_surface()["aws/vpc-flow-logs-s3"]

    publicados = list(surfaces_delivery._artefactos(raiz, entrada))

    assert publicados == [("AWSLogs/1/a.log.gz", publicados[0][1])]
    assert surfaces_delivery._chave_s3(entrada, publicados[0][0]) == (
        "vpc-flow-logs/AWSLogs/1/a.log.gz"
    )


def test_o_config_snapshot_nao_leva_prefixo(tmp_path: Path) -> None:
    """Its path template starts at `AWSLogs/`, so the bucket root is its root."""
    entrada = surfaces.by_surface()["aws/aws-config-snapshot-s3"]
    assert entrada.prefix == ""
    assert entrada.include == "AWSLogs"


def test_o_content_type_mente_menos_que_o_antigo() -> None:
    """A gzip is not `application/json`, and the metadata says so."""
    assert surfaces_delivery._content_type(Path("a.log.gz")) == "application/gzip"
    assert surfaces_delivery._content_type(Path("a.parquet")) == "application/vnd.apache.parquet"
    assert surfaces_delivery._content_type(Path("a.jsonl")) == "application/x-ndjson"
    assert surfaces_delivery._content_type(Path("a.json")) == "application/json"


# --------------------------------------------------------------------------
# o dia, a chave natural e a idempotencia: o ponto onde se perde em silencio
# --------------------------------------------------------------------------
#
# Os factos deste bloco foram medidos contra um **BigQuery emulator vivo**
# (docker/Kiri, `ghcr.io/jjviscomi/bqemulator`, 2026-11-27). A medicao que os
# forçou: a segunda execucao da entrega duplicava as linhas em silencio
# (10 -> 20), porque o `insertAll` e *append-only* e nao reclama.


def test_cada_superficie_bigquery_tem_a_sua_coluna_do_dia() -> None:
    """The three BigQuery surfaces do not agree on the day column.

    A delete that filters on the wrong column deletes **nothing**, and the
    re-execution duplicates the rows in silence -- ``insertAll`` does not
    complain.

    The asset inventory has **no day column at all**: it is a snapshot of the
    whole estate, so every row belongs to the delivery.
    """
    assert (
        surfaces_delivery._coluna_do_dia(surfaces.by_surface()["gcp/billing-export-pricing"])
        == "pricing_as_of_time"
    )
    assert (
        surfaces_delivery._coluna_do_dia(
            surfaces.by_surface()["gcp/security-command-center-findings-bigquery"]
        )
        == "event_time"
    )
    assert (
        surfaces_delivery._coluna_do_dia(
            surfaces.by_surface()["gcp/cloud-asset-inventory-compute-instance"]
        )
        == ""
    )


def test_cada_superficie_bigquery_tem_a_sua_chave_natural() -> None:
    """The key that names a row is **not** the column that carries the day.

    The findings are stamped by ``event_time`` but identified by
    ``finding_id``; the asset inventory has no day and is identified by the
    asset ``name``. The delete names the rows by this key, so that the rows
    removed are exactly the rows inserted.
    """
    assert (
        surfaces_delivery._chave_natural(surfaces.by_surface()["gcp/billing-export-pricing"])
        == "pricing_as_of_time"
    )
    assert (
        surfaces_delivery._chave_natural(
            surfaces.by_surface()["gcp/security-command-center-findings-bigquery"]
        )
        == "finding_id"
    )
    assert (
        surfaces_delivery._chave_natural(
            surfaces.by_surface()["gcp/cloud-asset-inventory-compute-instance"]
        )
        == "name"
    )


def test_as_tabelas_bigquery_sao_as_que_o_servico_nomeia() -> None:
    """The table names are the service's, not ours.

    The asset inventory names its table ``<table>_<assetType>`` with the
    non-alphanumerics replaced by ``_``; publishing into ``assets`` would
    publish into a table the service does not create.
    """
    assert (
        surfaces_delivery._tabela_de(
            surfaces.by_surface()["gcp/cloud-asset-inventory-compute-instance"]
        )
        == "assets_compute_googleapis_com_Instance"
    )
    assert (
        surfaces_delivery._tabela_de(
            surfaces.by_surface()["gcp/security-command-center-findings-bigquery"]
        )
        == "findings"
    )
    assert (
        surfaces_delivery._tabela_de(surfaces.by_surface()["gcp/billing-export-pricing"])
        == "cloud_pricing_export"
    )


def test_o_delete_nomeia_as_linhas_que_a_entrega_vai_inserir(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The delete names the rows by their natural key, with their values.

    Not by the day column: the findings span a range of days, and a delete
    by the day would leave the rows of the other days behind -- the
    re-execution would then double them.
    """
    pedidos: list[dict] = []

    def falso_request(url: str, **kwargs: object) -> bytes:
        dados = kwargs.get("data")
        if "queries" in url and isinstance(dados, bytes):
            pedidos.append(json.loads(dados.decode("utf-8")))
        return b""

    monkeypatch.setattr(surfaces_delivery, "_request", falso_request)

    surfaces_delivery.deliver_gcp_surface(
        surfaces.by_surface()["gcp/billing-export-pricing"],
        _arvore_com_preco(),
        endpoint="http://bq",
        project="synthetic",
        dataset="all_billing_data",
        dia="2026-11-27",
    )

    assert pedidos, "o delete nao foi emitido"
    sql = str(pedidos[0]["query"])
    assert "cloud_pricing_export" in sql
    assert "pricing_as_of_time IN" in sql
    assert "2026-11-27" in sql


def test_o_asset_inventory_nao_perde_linhas_por_nao_ter_dia() -> None:
    """A surface with no day column delivers **all** of its rows.

    Dropping them would publish nothing: the asset inventory is a snapshot
    of the whole estate, and its rows carry no stamp.
    """
    entrada = surfaces.by_surface()["gcp/cloud-asset-inventory-compute-instance"]
    linhas = [{"name": "a"}, {"name": "b"}]
    assert surfaces_delivery._linhas_do_dia(linhas, entrada, "2026-11-27") == linhas


def test_o_asset_inventory_publica_o_schema_publicado_do_bigquery() -> None:
    """The BigQuery rows are the ``resource_schema``, not the asset envelope.

    The specification says of the ``asset_message`` set that it is *"the
    envelope carried by BOTH destinations (each NDJSON line in Cloud Storage
    is one Asset). **Not a BigQuery table schema.**"* -- and of the
    ``resource_schema`` set that it is *"Published verbatim at
    exporting-to-bigquery#resource_schema"*. Publishing the envelope into
    the table would publish a shape the provider does not document for it.
    """
    entrada = surfaces.by_surface()["gcp/cloud-asset-inventory-compute-instance"]
    assert entrada.include == "resource_schema_rows.json"
    assert "resource_schema_rows.json" not in surfaces.AUDIT_MATERIAL


def _arvore_com_preco() -> Path:
    """A render tree with the pricing rows."""
    pasta = Path(tempfile.mkdtemp(prefix="preco-"))
    destino = pasta / "gcp_bigquery_topology"
    destino.mkdir(parents=True)
    (destino / "12_rows_pricing.json").write_text(
        json.dumps([{"pricing_as_of_time": "2026-11-27T00:00:00Z", "sku": "x"}]),
        encoding="utf-8",
    )
    return pasta


# --------------------------------------------------------------------------
# a assinatura do Azurite
# --------------------------------------------------------------------------
#
# Os factos deste bloco foram medidos contra um **Azurite vivo** (docker/Kiri,
# `mcr.microsoft.com/azure-storage/azurite`, 2026-11-27), e nao deduzidos: o
# emulador regista no `--debug` a `StringToSign` que calculou, e a assinatura
# que calcula e a que este codigo tem de produzir. Sem o emulador vivo, estes
# tres factos seriam adivinhacao -- e cada um deles, errado, daria **403**.


def test_a_assinatura_sharedkey_e_estavel() -> None:
    """The same request signs the same way: the emulator compares bytes."""
    cabecalhos = {
        "x-ms-date": "Fri, 27 Nov 2026 00:00:00 GMT",
        "x-ms-blob-type": "BlockBlob",
    }
    primeira = surfaces_delivery._shared_key_autorizacao(
        method="PUT",
        conta="devstoreaccount1",
        path="/devstoreaccount1/c/b.json",
        cabecalhos=cabecalhos,
    )
    segunda = surfaces_delivery._shared_key_autorizacao(
        method="PUT",
        conta="devstoreaccount1",
        path="/devstoreaccount1/c/b.json",
        cabecalhos=cabecalhos,
    )
    assert primeira == segunda
    assert primeira.startswith("SharedKey devstoreaccount1:")


def test_a_assinatura_muda_com_o_caminho() -> None:
    """A different path signs differently: the signature covers the resource."""
    cabecalhos = {"x-ms-date": "Fri, 27 Nov 2026 00:00:00 GMT", "x-ms-blob-type": "BlockBlob"}
    a = surfaces_delivery._shared_key_autorizacao(
        method="PUT",
        conta="devstoreaccount1",
        path="/devstoreaccount1/c/um.json",
        cabecalhos=cabecalhos,
    )
    b = surfaces_delivery._shared_key_autorizacao(
        method="PUT",
        conta="devstoreaccount1",
        path="/devstoreaccount1/c/outro.json",
        cabecalhos=cabecalhos,
    )
    assert a != b


def test_a_chave_e_descodificada_de_base64() -> None:
    """The HMAC key is the **raw bytes** of the account key.

    Signing with the base64 *text* produces a different digest, and the
    emulator answers 403. Measured against a live Azurite on 2026-11-27:
    signing with the text gives ``...LQoidx1blPg7ts327birCeWd1yi4A3ormU+Lf7p8sWo=``
    and the emulator computes ``...ejo0mpx0opjwWNUveZSUgPK0nc5h9WOs6Fe7Z97paFM=``.
    """
    import base64

    assert surfaces_delivery._AZURITE_KEY_BRUTA == base64.b64decode(surfaces_delivery.AZURITE_KEY)
    assert surfaces_delivery._AZURITE_KEY_BRUTA != surfaces_delivery.AZURITE_KEY.encode("utf-8")


def test_a_query_canonica_usa_dois_pontos() -> None:
    """The canonicalised query is ``name:value``, not ``name=value``.

    The emulator builds it as ``\\n`` + name + ``:`` + value, sorted by name.
    Getting this wrong is a 403 that looks like a key problem.
    """
    recurso = surfaces_delivery._canonicalised_resource(
        "devstoreaccount1", "/devstoreaccount1", "comp=list&restype=container"
    )
    assert recurso.startswith("/devstoreaccount1/devstoreaccount1")
    assert "\ncomp:list" in recurso
    assert "\nrestype:container" in recurso
    assert "comp=list" not in recurso


def test_a_conta_aparece_duas_vezes_no_recurso_canonico() -> None:
    """The Azurite URL is path-style, and the canonical resource prefixes it again."""
    recurso = surfaces_delivery._canonicalised_resource(
        "devstoreaccount1", "/devstoreaccount1/c/blob.json"
    )
    assert recurso == "/devstoreaccount1/devstoreaccount1/c/blob.json"


def test_a_cadeia_assinada_tem_a_forma_do_emulador() -> None:
    """The chain has the emulator's shape: verb, eleven fields, headers, resource.

    The eleven fixed fields are joined by newlines, and one more newline
    separates them from the canonicalised headers.
    """
    cabecalhos = {"x-ms-date": "Fri, 27 Nov 2026 00:00:00 GMT", "x-ms-version": "2021-12-02"}
    a_assinar = (
        "GET"
        + "\n"
        + "\n".join([""] * len(surfaces_delivery._CAMPOS_FIXOS))
        + "\n"
        + surfaces_delivery._cabecalhos_canonicos(cabecalhos)
        + "/devstoreaccount1/devstoreaccount1"
    )
    # o que a funcao assina tem de ser esta cadeia
    import base64
    import hashlib
    import hmac

    esperado = base64.b64encode(
        hmac.new(
            surfaces_delivery._AZURITE_KEY_BRUTA,
            a_assinar.encode("utf-8"),
            hashlib.sha256,
        ).digest()
    ).decode("ascii")
    obtido = surfaces_delivery._shared_key_autorizacao(
        method="GET",
        conta="devstoreaccount1",
        path="/devstoreaccount1",
        cabecalhos=cabecalhos,
    )
    assert obtido == f"SharedKey devstoreaccount1:{esperado}"


def test_o_content_length_zero_e_assinado_como_vazio() -> None:
    """A ``Content-Length`` of ``0`` signs as the empty string.

    The emulator has no body to describe, so it blanks that field.
    """
    com_zero = {"x-ms-date": "d", "Content-Length": "0"}
    sem_zero = {"x-ms-date": "d"}
    assert surfaces_delivery._valor_a_assinar(com_zero, "Content-Length") == ""
    assert surfaces_delivery._valor_a_assinar(sem_zero, "Content-Length") == ""


def test_o_contentor_dos_flow_logs_da_azure_e_o_documentado() -> None:
    """The container names are the ones the specs declare."""
    assert (
        surfaces.by_surface()["azure/nsg-flow-logs-v2"].include
        == "insights-logs-networksecuritygroupflowevent"
    )
    assert (
        surfaces.by_surface()["azure/vnet-flow-logs"].include == "insights-logs-flowlogflowevent"
    )
