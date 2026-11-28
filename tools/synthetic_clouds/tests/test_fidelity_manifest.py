"""O índice das medições publicadas: ``manifest.jsonl``.

O que se prova aqui é o que faz o índice valer: **a linha descreve o ficheiro
que está em disco**, e o índice é um log append-only que sobrevive a uma
execução interrompida. Um índice que discordasse do `.gz` que indexa seria
pior do que nenhum índice.
"""

from __future__ import annotations

import gzip
import json
from pathlib import Path

import pytest

from tools.synthetic_clouds.fidelity import manifest, scores


def _placar_de_exemplo() -> scores.Score:
    """Um placar pequeno, com os três desfechos, para o índice descrever."""
    unidades = (
        scores.Unit(
            unit_id="aws-x-spec",
            kind=scores.KIND_SPEC,
            outcome=scores.OUTCOME_PASS,
            services=("synthetic.aws#aws/x",),
            detail={"mismatch": None},
        ),
        scores.Unit(
            unit_id="aws-y-columns",
            kind=scores.KIND_COLUMNS,
            outcome=scores.OUTCOME_FAIL,
            services=("synthetic.aws#aws/y",),
            detail={"mismatch": "coluna inventada"},
        ),
        scores.Unit(
            unit_id="gcp-z-spec",
            kind=scores.KIND_SPEC,
            outcome=scores.OUTCOME_SKIPPED,
            services=("synthetic.gcp#gcp/z",),
            detail={"mismatch": None},
        ),
    )
    return scores.Score(
        commit="abc1234",
        scored_at="2026-11-27T18:00:00+00:00",
        units=unidades,
    )


def _publica(pasta: Path, nome: str = "scores.json.gz") -> Path:
    """Grava um placar de exemplo e devolve o caminho."""
    placar = _placar_de_exemplo()
    destino = pasta / nome
    scores.write_scores(placar, destino)
    return destino


def test_a_linha_descreve_o_ficheiro_que_esta_em_disco(tmp_path: Path) -> None:
    """A linha carrega o checksum e o tamanho reais do ``.gz`` publicado."""
    caminho = _publica(tmp_path)
    documento = scores.read_scores(caminho)

    entrada = manifest.entry_for(caminho, score_document=documento, surfaces=3)

    assert entrada.score_path == "scores.json.gz"
    assert entrada.score_bytes == caminho.stat().st_size
    assert entrada.score_sha256 == manifest.sha256_de(caminho)
    assert entrada.commit == "abc1234"


def test_a_linha_conta_os_desfechos_a_partir_do_documento_publicado(tmp_path: Path) -> None:
    """Os contadores vêm do ficheiro publicado, não de uma segunda medição."""
    caminho = _publica(tmp_path)
    documento = scores.read_scores(caminho)

    entrada = manifest.entry_for(caminho, score_document=documento)

    assert (entrada.units_total, entrada.units_passed) == (2, 1)
    assert entrada.units_failed == 1
    assert entrada.units_skipped == 1
    assert entrada.rate == 50.0


def test_a_linha_carrega_a_taxa_que_o_placar_reporta(tmp_path: Path) -> None:
    """A taxa da linha é a mesma que o placar imprime — as duas não divergem."""
    placar = _placar_de_exemplo()
    caminho = tmp_path / "scores.json.gz"
    scores.write_scores(placar, caminho)

    entrada = manifest.entry_for(caminho, score_document=scores.read_scores(caminho))

    assert entrada.rate == round(scores.Score.rate(placar.units), 2)


def test_o_indice_e_append_only_e_a_ultima_linha_e_a_medicao_mais_recente(tmp_path: Path) -> None:
    """Duas medições, duas linhas; a última é a mais recente."""
    indice = tmp_path / manifest.MANIFEST_NAME

    primeira = _publica(tmp_path, "scores-1.json.gz")
    manifest.append_entry(
        indice,
        manifest.entry_for(primeira, score_document=scores.read_scores(primeira)),
    )
    segunda = _publica(tmp_path, "scores-2.json.gz")
    manifest.append_entry(
        indice,
        manifest.entry_for(segunda, score_document=scores.read_scores(segunda)),
    )

    entradas = manifest.read_entries(indice)
    assert len(entradas) == 2
    assert entradas[0]["score"]["path"] == "scores-1.json.gz"
    assert entradas[1]["score"]["path"] == "scores-2.json.gz"
    ultima = manifest.latest_entry(indice)
    assert ultima is not None
    assert ultima["score"]["path"] == "scores-2.json.gz"


def test_o_indice_aceita_uma_medicao_repetida(tmp_path: Path) -> None:
    """Reexecutar com a mesma revisão acrescenta uma linha igual: é um log."""
    indice = tmp_path / manifest.MANIFEST_NAME
    caminho = _publica(tmp_path)
    entrada = manifest.entry_for(caminho, score_document=scores.read_scores(caminho))

    manifest.append_entry(indice, entrada)
    manifest.append_entry(indice, entrada)

    assert len(manifest.read_entries(indice)) == 2


def test_um_indice_que_nao_existe_le_vazio(tmp_path: Path) -> None:
    """Um índice ausente não é um erro: é um log ainda sem entradas."""
    assert manifest.read_entries(tmp_path / "manifest.jsonl") == []
    assert manifest.latest_entry(tmp_path / "manifest.jsonl") is None


def test_uma_linha_quebrada_e_recusada_com_o_numero_da_linha(tmp_path: Path) -> None:
    """Uma linha inválida é recusada — o índice não se pode ler a meias."""
    indice = tmp_path / manifest.MANIFEST_NAME
    indice.write_text('{"commit": "a"}\nisto nao e json\n', encoding="utf-8")

    with pytest.raises(ValueError, match=r":2:"):
        manifest.read_entries(indice)


def test_verificar_a_entrada_detecta_o_ficheiro_trocado(tmp_path: Path) -> None:
    """A verificação apanha o ``.gz`` que mudou sem o índice mudar."""
    indice = tmp_path / manifest.MANIFEST_NAME
    caminho = _publica(tmp_path)
    manifest.append_entry(
        indice,
        manifest.entry_for(caminho, score_document=scores.read_scores(caminho)),
    )

    entrada = manifest.latest_entry(indice)
    assert entrada is not None
    ok, motivo = manifest.verify_entry(indice, entrada)
    assert ok, motivo

    # Um ficheiro diferente no mesmo sítio: mesmo nome, conteúdo trocado.
    caminho.write_bytes(b"outro conteudo, com outro checksum")
    trocada = manifest.latest_entry(indice)
    assert trocada is not None
    ok, motivo = manifest.verify_entry(indice, trocada)
    assert not ok
    assert "checksum diverge" in motivo


def test_verificar_a_entrada_detecta_o_ficheiro_em_falta(tmp_path: Path) -> None:
    """A verificação apanha o ``.gz`` que já não está ao lado do índice."""
    indice = tmp_path / manifest.MANIFEST_NAME
    caminho = _publica(tmp_path)
    manifest.append_entry(
        indice,
        manifest.entry_for(caminho, score_document=scores.read_scores(caminho)),
    )
    caminho.unlink()

    faltante = manifest.latest_entry(indice)
    assert faltante is not None
    ok, motivo = manifest.verify_entry(indice, faltante)
    assert not ok
    assert "não existe" in motivo


def test_a_linha_leva_o_prefixo_do_servico_do_simulador(tmp_path: Path) -> None:
    """Os provedores listados são os do placar — nunca os da AWS."""
    caminho = _publica(tmp_path)
    entrada = manifest.entry_for(caminho, score_document=scores.read_scores(caminho))

    assert set(entrada.services) == {"aws", "gcp"}


def test_a_linha_e_um_json_de_uma_linha(tmp_path: Path) -> None:
    """JSON Lines: uma medição por linha, o que permite ler linha a linha."""
    caminho = _publica(tmp_path)
    entrada = manifest.entry_for(caminho, score_document=scores.read_scores(caminho))

    linha = entrada.to_line()
    assert "\n" not in linha
    assert json.loads(linha)["kind"] == manifest.MANIFEST_KIND


def test_a_versao_do_formato_vai_no_campo_certo(tmp_path: Path) -> None:
    """A versão do formato está na linha — um campo novo entra com ela a subir."""
    caminho = _publica(tmp_path)
    entrada = manifest.entry_for(caminho, score_document=scores.read_scores(caminho))

    assert entrada.schema_version == manifest.MANIFEST_SCHEMA_VERSION
    assert entrada.to_json()["schemaVersion"] == manifest.MANIFEST_SCHEMA_VERSION


def test_o_clique_acrescenta_a_linha_ao_indice(tmp_path: Path) -> None:
    """O ``--scores --out`` deixa o índice ao lado do ``.gz``."""
    from tools.synthetic_clouds.fidelity import __main__ as cli

    destino = tmp_path / "scores.json.gz"
    placar = _placar_de_exemplo()
    scores.write_scores(placar, destino)

    caminho = cli._acrescenta_indice(destino, placar)

    assert caminho is not None
    assert caminho.name == manifest.MANIFEST_NAME
    assert caminho.parent == tmp_path
    entradas = manifest.read_entries(caminho)
    assert len(entradas) == 1
    assert entradas[0]["commit"] == "abc1234"


def test_o_indice_publicado_e_compativel_com_o_gz(tmp_path: Path) -> None:
    """O índice aponta para um ficheiro que abre e tem o envelope do placar."""
    caminho = _publica(tmp_path)
    manifest.append_entry(
        tmp_path / manifest.MANIFEST_NAME,
        manifest.entry_for(caminho, score_document=scores.read_scores(caminho)),
    )

    with gzip.open(caminho, "rt", encoding="utf-8") as handle:
        documento = json.load(handle)

    assert documento["commit"] == "abc1234"
    ultima = manifest.latest_entry(tmp_path / manifest.MANIFEST_NAME)
    assert ultima is not None
    assert ultima["score"]["sha256"] == manifest.sha256_de(caminho)
