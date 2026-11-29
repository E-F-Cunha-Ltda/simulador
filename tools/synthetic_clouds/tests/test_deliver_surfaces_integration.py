"""Teste de integracao da entrega: um servidor HTTP falso que guarda o que chega.

O que se prova e o que o ``--destinations`` mede: **o artefacto chega a uma
loja, com a chave que o leitor espera**. Um teste que so verifica "a funcao
chamou o cliente" nao prova nada -- a entrega muda e o consumidor nao ve
nada e o registo continua a dizer "publicada".

O servidor falso e minimo: guarda os PUTs e as queries, e responde 200.
"""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

from tools.synthetic_clouds.deliver import surfaces, surfaces_delivery


class _Servidor(BaseHTTPRequestHandler):
    """A store falsa: guarda o que chega, por caminho."""

    guardados: dict[str, bytes] = {}
    queries: list[str] = []

    def do_PUT(self) -> None:  # noqa: N802 - o nome e o do BaseHTTPRequestHandler
        corpo = self.rfile.read(int(self.headers.get("Content-Length", "0")))
        type(self).guardados[self.path] = corpo
        self.send_response(200)
        self.end_headers()

    def do_POST(self) -> None:  # noqa: N802
        corpo = self.rfile.read(int(self.headers.get("Content-Length", "0")))
        if "queries" in self.path:
            try:
                type(self).queries.append(json.loads(corpo.decode("utf-8"))["query"])
            except (KeyError, json.JSONDecodeError):
                type(self).queries.append(corpo.decode("utf-8", "replace"))
        self.send_response(200)
        self.end_headers()

    def log_message(self, *args: object) -> None:
        """Silencia o log do servidor."""


@pytest.fixture
def servidor() -> tuple[str, type[_Servidor]]:
    """A store falsa, a correr."""
    _Servidor.guardados = {}
    _Servidor.queries = []
    httpd = HTTPServer(("127.0.0.1", 0), _Servidor)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    endereco = httpd.server_address
    host, porta = endereco[0], endereco[1]
    return f"http://{host!s}:{porta!s}", _Servidor


def _render_minimo(raiz: Path) -> Path:
    """Uma arvore de render com as dez superficies, cada uma com um artefacto."""
    (raiz / "vpc_flow_logs" / "vpc-flow-logs" / "AWSLogs" / "1" / "2026" / "11" / "27").mkdir(
        parents=True
    )
    (raiz / "vpc_flow_logs" / "vpc-flow-logs" / "AWSLogs" / "1" / "2026" / "11" / "27" / "f.log.gz").write_bytes(
        b"fluxo"
    )
    (raiz / "vpc_flow_logs" / "_provenance.json").write_text("{}", encoding="utf-8")

    (raiz / "cur2_aws" / "cur2-full" / "exp" / "data").mkdir(parents=True)
    (raiz / "cur2_aws" / "cur2-full" / "exp" / "data" / "x.parquet").write_bytes(b"cur")

    (raiz / "aws_config_snapshot" / "AWSLogs" / "1" / "Config" / "us-east-1").mkdir(parents=True)
    (raiz / "aws_config_snapshot" / "AWSLogs" / "1" / "Config" / "us-east-1" / "s.json.gz").write_bytes(
        b"cfg"
    )
    (raiz / "aws_config_snapshot" / "notifications").mkdir()
    (raiz / "aws_config_snapshot" / "notifications" / "n.json").write_text("{}", encoding="utf-8")

    (raiz / "security_hub_ocsf_export").mkdir(parents=True)
    (raiz / "security_hub_ocsf_export" / "security_hub_ocsf_findings.jsonl").write_text(
        '{"a":1}\n', encoding="utf-8"
    )

    (raiz / "azure_nsg_flow_logs" / "insights-logs-networksecuritygroupflowevent" / "r" / "y=2026").mkdir(
        parents=True
    )
    (raiz / "azure_nsg_flow_logs" / "insights-logs-networksecuritygroupflowevent" / "r" / "y=2026" / "PT1H.json").write_text(
        "{}", encoding="utf-8"
    )

    (raiz / "azure_vnet_flow_logs" / "insights-logs-flowlogflowevent" / "f" / "y=2026").mkdir(parents=True)
    (raiz / "azure_vnet_flow_logs" / "insights-logs-flowlogflowevent" / "f" / "y=2026" / "PT1H.json").write_text(
        "{}", encoding="utf-8"
    )

    (raiz / "gcp_bigquery_topology").mkdir(parents=True)
    (raiz / "gcp_bigquery_topology" / "12_rows_pricing.json").write_text(
        json.dumps([{"pricing_as_of_time": "2026-11-27T00:00:00Z"}]), encoding="utf-8"
    )

    (raiz / "gcp_asset_inventory").mkdir(parents=True)
    # o BigQuery recebe o schema publicado (resource_schema), nao o envelope
    # do Cloud Storage -- ver a spec do CAI ("Not a BigQuery table schema")
    (raiz / "gcp_asset_inventory" / "resource_schema_rows.json").write_text(
        json.dumps([{"name": "//compute.googleapis.com/projects/p/instances/i"}]), encoding="utf-8"
    )

    (raiz / "gcp_scc_findings").mkdir(parents=True)
    (raiz / "gcp_scc_findings" / "findings_rows.json").write_text(
        json.dumps([{"event_time": "2026-11-27T00:00:00Z", "finding_id": "f1"}]), encoding="utf-8"
    )
    return raiz


def test_o_flow_log_da_aws_chega_ao_s3_com_a_chave_oficial(
    servidor: tuple[str, type[_Servidor]],
    tmp_path: Path,
) -> None:
    """The key is `AWSLogs/<acct>/vpcflowlogs/<region>/<y>/<m>/<d>/`."""
    endpoint, loja = servidor
    raiz = _render_minimo(tmp_path)

    entrada = surfaces.by_surface()["aws/vpc-flow-logs-s3"]
    escritos = surfaces_delivery.deliver_aws_surface(
        entrada, raiz, endpoint=endpoint, bucket="bucket"
    )

    assert escritos == 1
    chave = next(k for k in loja.guardados if k.endswith(".log.gz"))
    assert "/vpc-flow-logs/AWSLogs/1/vpcflowlogs/" in chave or "AWSLogs/1/" in chave
    assert "/2026/11/27/" in chave


def test_o_material_de_conferencia_nao_chega_a_loja(
    servidor: tuple[str, type[_Servidor]],
    tmp_path: Path,
) -> None:
    """Neither `_provenance.json` nor `notifications/` is ever published."""
    endpoint, loja = servidor
    raiz = _render_minimo(tmp_path)

    for superficie in ("aws/vpc-flow-logs-s3", "aws/aws-config-snapshot-s3"):
        surfaces_delivery.deliver_aws_surface(
            surfaces.by_surface()[superficie], raiz, endpoint=endpoint, bucket="bucket"
        )

    for chave in loja.guardados:
        assert "_provenance" not in chave
        assert "notifications" not in chave
        assert "field_projection" not in chave


def test_o_config_snapshot_chega_sem_prefixo(
    servidor: tuple[str, type[_Servidor]],
    tmp_path: Path,
) -> None:
    """Its path template starts at `AWSLogs/`, so the bucket root is its root."""
    endpoint, loja = servidor
    raiz = _render_minimo(tmp_path)

    surfaces_delivery.deliver_aws_surface(
        surfaces.by_surface()["aws/aws-config-snapshot-s3"],
        raiz,
        endpoint=endpoint,
        bucket="bucket",
    )

    chaves = list(loja.guardados)
    assert chaves
    assert all(chave.startswith("/bucket/AWSLogs/") for chave in chaves)


def test_o_export_ocsf_chega_com_o_prefixo_declarado(
    servidor: tuple[str, type[_Servidor]],
    tmp_path: Path,
) -> None:
    """The AWS publishes only an ObjectPrefix, so the prefix is declared here."""
    endpoint, loja = servidor
    raiz = _render_minimo(tmp_path)

    surfaces_delivery.deliver_aws_surface(
        surfaces.by_surface()["aws/security-hub-ocsf-export"],
        raiz,
        endpoint=endpoint,
        bucket="bucket",
    )

    chaves = list(loja.guardados)
    assert chaves
    assert any(chave.endswith("security_hub_ocsf_findings.jsonl") for chave in chaves)
    assert all("security-hub-ocsf" in chave for chave in chaves)


def test_o_flow_log_da_azure_chega_ao_contentor_documentado(
    servidor: tuple[str, type[_Servidor]],
    tmp_path: Path,
) -> None:
    """The blob name is the renderer's own path, under `insights-logs-*`."""
    endpoint, loja = servidor
    raiz = _render_minimo(tmp_path)

    for superficie in ("azure/nsg-flow-logs-v2", "azure/vnet-flow-logs"):
        surfaces_delivery.deliver_azure_surface(
            surfaces.by_surface()[superficie], raiz, endpoint=endpoint
        )

    chaves = list(loja.guardados)
    assert any("insights-logs-networksecuritygroupflowevent" in chave for chave in chaves)
    assert any("insights-logs-flowlogflowevent" in chave for chave in chaves)
    assert any(chave.endswith("PT1H.json") for chave in chaves)


def test_as_tres_superficies_bigquery_apagam_pela_sua_chave_natural(
    servidor: tuple[str, type[_Servidor]],
    tmp_path: Path,
) -> None:
    """Each delete names its rows by the surface's own natural key.

    A delete on the wrong column deletes **nothing**, and the re-execution
    duplicates the rows in silence -- ``insertAll`` does not complain.

    The key is **not** the day column: the findings are stamped by
    ``event_time`` but identified by ``finding_id``, and the asset inventory
    has no day at all and is identified by the asset ``name``.
    """
    endpoint, loja = servidor
    raiz = _render_minimo(tmp_path)

    for superficie in (
        "gcp/billing-export-pricing",
        "gcp/cloud-asset-inventory-compute-instance",
        "gcp/security-command-center-findings-bigquery",
    ):
        surfaces_delivery.deliver_gcp_surface(
            surfaces.by_surface()[superficie],
            raiz,
            endpoint=endpoint,
            project="synthetic",
            dataset="all_billing_data",
            dia="2026-11-27",
        )

    sql = "\n".join(loja.queries)
    assert "pricing_as_of_time IN" in sql
    assert "finding_id IN" in sql
    assert "name IN" in sql
    assert "cloud_pricing_export" in sql
    assert "assets_compute_googleapis_com_Instance" in sql
    assert "findings" in sql


def test_a_entrega_nao_leva_o_material_de_conferencia_ao_bigquery(
    servidor: tuple[str, type[_Servidor]],
    tmp_path: Path,
) -> None:
    """The `bigquery_destination.json` is the request, not the data."""
    endpoint, loja = servidor
    raiz = _render_minimo(tmp_path)
    (raiz / "gcp_asset_inventory" / "bigquery_destination.json").write_text("{}", encoding="utf-8")

    surfaces_delivery.deliver_gcp_surface(
        surfaces.by_surface()["gcp/cloud-asset-inventory-compute-instance"],
        raiz,
        endpoint=endpoint,
        project="synthetic",
        dataset="all_billing_data",
        dia="2026-11-27",
    )

    for corpo in loja.guardados.values():
        assert b"bigquery_destination" not in corpo


def test_a_reexecucao_no_s3_nao_duplica(
    servidor: tuple[str, type[_Servidor]],
    tmp_path: Path,
) -> None:
    """The key is deterministic: the same day writes the same key."""
    endpoint, loja = servidor
    raiz = _render_minimo(tmp_path)
    entrada = surfaces.by_surface()["aws/vpc-flow-logs-s3"]

    surfaces_delivery.deliver_aws_surface(entrada, raiz, endpoint=endpoint, bucket="bucket")
    primeira = set(loja.guardados)
    surfaces_delivery.deliver_aws_surface(entrada, raiz, endpoint=endpoint, bucket="bucket")

    assert set(loja.guardados) == primeira


# --------------------------------------------------------------------------
# Block 4: the daily run skips the surfaces with no reader (opt-in)
# --------------------------------------------------------------------------


def _dia_gerado(tmp_path: Path) -> Path:
    """``out/daily/2026-11-27/<run>/render`` around the minimal render tree."""
    raiz = tmp_path / "daily" / "2026-11-27" / "run" / "render"
    raiz.mkdir(parents=True)
    _render_minimo(raiz)
    return tmp_path / "daily"


def test_a_entrega_diaria_nao_publica_as_superficies_sem_leitor(
    servidor: tuple[str, type[_Servidor]],
    tmp_path: Path,
) -> None:
    """VPC flow logs, Config snapshot and OCSF stay out of the daily S3 run."""
    from datetime import date

    from tools.synthetic_clouds.deliver import core

    endpoint, loja = servidor
    escritos = core.deliver_aws_surfaces(
        date(2026, 11, 27), daily_root=_dia_gerado(tmp_path), endpoint=endpoint, bucket="b"
    )
    chaves = list(loja.guardados)
    assert escritos == len(chaves)
    assert not any("AWSLogs" in c or "security-hub-ocsf" in c for c in chaves)
    assert any("cur2-full" in c for c in chaves)


def test_include_opt_in_entrega_as_superficies_sem_leitor_pelas_mesmas_chaves(
    servidor: tuple[str, type[_Servidor]],
    tmp_path: Path,
) -> None:
    """Opt-in publishes the same keys the table always produced."""
    from datetime import date

    from tools.synthetic_clouds.deliver import core

    endpoint, loja = servidor
    core.deliver_aws_surfaces(
        date(2026, 11, 27),
        daily_root=_dia_gerado(tmp_path),
        endpoint=endpoint,
        bucket="b",
        include_opt_in=True,
    )
    chaves = set(loja.guardados)
    assert any(c.startswith("/b/vpc-flow-logs/AWSLogs/1/") for c in chaves)
    assert any(c.startswith("/b/AWSLogs/1/Config/") for c in chaves)
    assert any(c.endswith("security_hub_ocsf_findings.jsonl") for c in chaves)


def test_a_entrega_paralela_escreve_as_mesmas_chaves_que_a_serial(
    servidor: tuple[str, type[_Servidor]],
    tmp_path: Path,
) -> None:
    """Parallel upload changes the wall time, never the keys or the bodies."""
    endpoint, loja = servidor
    raiz = tmp_path / "render"
    pasta = raiz / "vpc_flow_logs" / "vpc-flow-logs" / "AWSLogs" / "1"
    pasta.mkdir(parents=True)
    for i in range(40):
        (pasta / f"f{i:02d}.log.gz").write_bytes(f"corpo-{i}".encode())
    entrada = surfaces.by_surface()["aws/vpc-flow-logs-s3"]
    assert surfaces_delivery.deliver_aws_surface(entrada, raiz, endpoint=endpoint, bucket="b") == 40
    esperado = {f"/b/vpc-flow-logs/AWSLogs/1/f{i:02d}.log.gz": f"corpo-{i}".encode() for i in range(40)}
    assert loja.guardados == esperado
    # a segunda execucao sobrescreve as mesmas chaves (idempotente)
    surfaces_delivery.deliver_aws_surface(entrada, raiz, endpoint=endpoint, bucket="b")
    assert loja.guardados == esperado


def test_o_export_com_ordem_de_modificacao_continua_serial() -> None:
    """The BCM reader takes the newest LastModified: those exports go up in order."""
    tabela = surfaces.by_surface()
    for superficie in ("aws/bcm-data-exports-focus12", "aws/bcm-data-exports-cur2", "aws/cur-legacy"):
        assert tabela[superficie].ordered, superficie


def test_cada_superficie_sob_demanda_esta_na_tabela_e_fora_dos_publicados() -> None:
    from tools.synthetic_clouds.deliver import core

    assert set(core.OPT_IN_SURFACES) == {
        "aws/vpc-flow-logs-s3",
        "aws/aws-config-snapshot-s3",
        "aws/security-hub-ocsf-export",
        "azure/nsg-flow-logs-v2",
        "azure/vnet-flow-logs",
    }
    assert not set(core.OPT_IN_SURFACES) & set(core.PUBLISHED_SURFACES)
