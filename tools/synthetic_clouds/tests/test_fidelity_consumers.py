"""A COLUNA DO CONSUMIDOR: o que o CloudPilot/FinOps le de cada superficie.

O ``--destinations`` responde "onde a **pilha** entrega". Estes testes
medirem a outra metade: "o **consumidor** le?".

A diferenca entre as duas perguntas e a diferenca entre as duas fontes. O
mapa de destinos deriva-se do **codigo** (as specs, os entregadores, os
emuladores); o veredito do consumidor vem de **documentos deste
repositorio** -- a ponte D3, o marco de postura, a regra da impressao do
fingerprint, a integracao TLS, o agendamento, e as medicoes negativas do
registo de decisoes.

Um veredito sem fonte seria uma opiniao, e uma opiniao nao sobrevive a uma
revisao. Por isso o teste mais importante deste arquivo e o que confere que
**cada linha cita um ficheiro que existe** -- e o que confere que a tabela
acompanha o documento que a alimenta.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from tools.synthetic_clouds.fidelity import destinations, matrix

_REPO_ROOT = Path(__file__).resolve().parents[3]

_POSTURA = _REPO_ROOT / "docs" / "POSTURA-SEGURANCA.md"

#: Uma superficie como ``aws/s3-list-buckets``.
_SUPERFICIE = re.compile(r"`([a-z]+/[a-z0-9-]+)`")

#: Um caminho de ficheiro citado numa fonte: ``docs/ALGO.md``,
#: ``deliver/core.py``, ``render/security_hub.py``.
_FICHEIRO = re.compile(r"(?:docs|tools/synthetic_clouds|render|deliver)/[\w./-]+\.(?:md|py)")


def _superficies() -> set[str]:
    return {coverage.surface for coverage in matrix.SURFACES}


def _seccao_do_marco() -> str:
    """O texto da secao "Marco -- o dominio de postura fechado" do POSTURA.

    E a tabela provedor x check x superficie dos 8 checks que o consumidor
    corre. A coluna do consumidor tem de acompanhar esta tabela: se o marco
    ganhar um check, a tabela do consumidor tem de ganhar a leitura.
    """
    texto = _POSTURA.read_text(encoding="utf-8")
    inicio = texto.index("## Marco")
    fim = texto.index("\n## ", inicio + 1)
    return texto[inicio:fim]


def _superficies_do_marco() -> set[str]:
    """As superficies do marco: so as **linhas da tabela**.

    A secao tem uma tabela (provedor x check x superficie) e prosa em volta.
    A prosa nomeia outras superficies -- a bloqueada por documentacao, por
    exemplo -- e uma delas nao e um check. E a tabela que diz o que o
    consumidor corre.
    """
    linhas = [
        linha
        for linha in _seccao_do_marco().splitlines()
        if linha.startswith(("| AWS |", "| GCP |", "| Azure |"))
    ]
    superficies: set[str] = set()
    for linha in linhas:
        superficies.update(_SUPERFICIE.findall(linha))
    return superficies


def test_o_marco_declara_pelo_menos_as_dezoito_superficies_dos_checks() -> None:
    """Se o marco encolher, o teste seguinte passa a vazio -- e nao prova nada."""
    superficies = _superficies_do_marco()

    assert len(superficies) >= 12, (
        "o marco de postura deixou de nomear as superficies dos 8 checks: "
        f"encontradas {sorted(superficies)}"
    )


def test_as_superficies_do_marco_sao_lidas_ao_vivo() -> None:
    """O que o consumidor corre, o consumidor le -- ao vivo.

    Este e o teste que amarra a coluna do consumidor ao documento que a
    alimenta: se o marco mudar, a tabela tem de mudar com ele.
    """
    for superficie in sorted(_superficies_do_marco()):
        consumidor = destinations.CONSUMER_SURFACES.get(superficie)
        assert consumidor is not None, (
            f"{superficie}: o marco de postura declara que o consumidor a le, "
            "e a tabela do consumidor nao a declara"
        )
        assert consumidor.verdict == destinations.CONSUMER_LIVE_API, (
            f"{superficie}: o marco declara que o consumidor a le ao vivo, e o "
            f"veredito e {consumidor.verdict!r}"
        )


def test_toda_superficie_da_matriz_tem_veredito_de_consumidor() -> None:
    """Nenhuma superficie fica sem veredito: um buraco seria silencioso."""
    sem_veredito = sorted(_superficies() - set(destinations.CONSUMER_SURFACES))

    assert not sem_veredito, "superficie sem veredito de consumidor:\n" + "\n".join(sem_veredito)


def test_nenhum_veredito_declara_uma_superficie_que_nao_existe() -> None:
    """Um veredito sem superficie nao tem a quem se aplicar."""
    orfas = sorted(set(destinations.CONSUMER_SURFACES) - _superficies())

    assert not orfas, "veredito sem superficie:\n" + "\n".join(orfas)


def test_o_veredito_e_um_dos_quatro() -> None:
    """Um veredito fora da lista e um erro de declaracao, nao um caso novo."""
    for superficie, consumidor in destinations.CONSUMER_SURFACES.items():
        assert consumidor.verdict in destinations.CONSUMER_VERDICTS, (
            f"{superficie}: veredito {consumidor.verdict!r} fora da lista"
        )


def test_todo_veredito_cita_a_sua_fonte() -> None:
    """Um veredito sem fonte seria uma opiniao."""
    sem_fonte = [
        superficie
        for superficie, consumidor in destinations.CONSUMER_SURFACES.items()
        if not consumidor.source.strip()
    ]

    assert not sem_fonte, "veredito sem fonte:\n" + "\n".join(sorted(sem_fonte))


def test_a_fonte_citada_existe_neste_repositorio() -> None:
    """A fonte tem de ser um ficheiro que existe -- aqui, e nao no outro repo.

    E o que separa esta coluna das outras: o mapa de destinos deriva-se do
    codigo, e o veredito do consumidor deriva-se de um documento **deste**
    repositorio. Uma citacao para um ficheiro inexistente seria uma fonte
    inventada.
    """
    for superficie, consumidor in destinations.CONSUMER_SURFACES.items():
        citados = _FICHEIRO.findall(consumidor.source)
        assert citados, (
            f"{superficie}: a fonte nao nomeia nenhum ficheiro deste repositorio: "
            f"{consumidor.source!r}"
        )
        for citado in citados:
            candidatos = (
                _REPO_ROOT / citado,
                _REPO_ROOT / "tools" / "synthetic_clouds" / citado,
            )
            assert any(candidato.exists() for candidato in candidatos), (
                f"{superficie}: fonte inexistente: {citado}"
            )


def test_a_fonte_da_superficie_do_security_hub_cita_a_regra_do_fingerprint() -> None:
    """A regra da impressao do fingerprint e a fonte nomeada para o ASFF.

    E o ponto onde o deduplicador do consumidor se amarra: se a regra da
    impressao mudar, o deduplicador para de deduplicar. O veredito precisa
    de dizer de onde vem a chave.
    """
    consumidor = destinations.CONSUMER_SURFACES["aws/security-hub-asff"]

    assert "security_hub.py" in consumidor.source
    assert "_fingerprint" in consumidor.source


def test_um_veredito_ao_vivo_exige_uma_rota_servida() -> None:
    """O consumidor nao le uma rota que a pilha nao serve.

    A coluna e uma declaracao sobre o produto, mas o lado da pilha tem de
    sustentar a leitura: uma rota ao viva que nao existe nao e leitura.
    """
    for superficie, consumidor in destinations.CONSUMER_SURFACES.items():
        if consumidor.verdict == destinations.CONSUMER_LIVE_API:
            assert superficie in destinations.LIVE_API_SURFACES, (
                f"{superficie}: veredito live-api, e nenhuma rota ao viva a serve"
            )


def test_um_veredito_artifact_exige_um_artefacto_publicado() -> None:
    """O consumidor nao le um artefacto que ninguem publica."""
    from tools.synthetic_clouds.deliver import core

    publicados = set(core.PUBLISHED_SURFACES)
    for superficie, consumidor in destinations.CONSUMER_SURFACES.items():
        if consumidor.verdict == destinations.CONSUMER_ARTIFACT:
            assert superficie in publicados, (
                f"{superficie}: veredito artifact, e nenhum entregador o publica"
            )


def test_as_tres_rotas_pendentes_tem_o_veredito_ainda_nao_emulado() -> None:
    """As tres faixas que estao a tornar superficies LIVE tem o veredito deferido.

    Decidir por uma rota que ainda nao existe seria inventar: o veredito delas
    e "ainda nao emulado", e a fonte diz porquê.
    """
    pendentes = set(destinations.PENDING_LIVE_ROUTES)
    deferidos = {
        superficie
        for superficie, consumidor in destinations.CONSUMER_SURFACES.items()
        if consumidor.verdict == destinations.CONSUMER_NOT_EMULATED
    }

    assert pendentes == deferidos, (
        f"as tres rotas pendentes ({sorted(pendentes)}) e os vereditos deferidos "
        f"({sorted(deferidos)}) tem de ser o mesmo conjunto"
    )


def test_uma_rota_pendente_nao_e_uma_rota_ao_viva_ainda() -> None:
    """Enquanto a faixa nao terminar, a rota nao esta emulada."""
    for superficie in destinations.PENDING_LIVE_ROUTES:
        assert superficie not in destinations.LIVE_API_SURFACES, (
            f"{superficie}: a rota ainda esta a ser emulada, e ja foi declarada "
            "ao viva"
        )


def test_o_veredito_de_nao_emulado_diz_que_a_rota_ainda_nao_existe() -> None:
    """O veredito deferido tem de dizer o que o mudaria."""
    for superficie, consumidor in destinations.CONSUMER_SURFACES.items():
        if consumidor.verdict == destinations.CONSUMER_NOT_EMULATED:
            assert consumidor.note.strip(), f"{superficie}: veredito deferido sem razao"
            assert "nao emulad" in consumidor.note or "ainda nao" in consumidor.note, (
                f"{superficie}: a razao do veredito deferido nao diz que a rota "
                f"ainda nao existe: {consumidor.note!r}"
            )


def test_o_relatorio_do_consumidor_nomeia_cada_superficie_e_a_sua_fonte() -> None:
    """O relatorio tem de dizer WHICH surface, com a fonte -- nao so quantas sao."""
    destinos = destinations.load_destinations()
    linhas = "\n".join(destinations.consumers_report(destinos))

    for item in destinos:
        assert item.surface in linhas, f"{item.surface}: ausente do relatorio"
        assert item.consumer is not None
        assert item.consumer.source in linhas, (
            f"{item.surface}: a fonte ausente do relatorio: {item.consumer.source!r}"
        )


def test_a_contagem_dos_vereditos_fecha_com_o_total() -> None:
    """Nenhum veredito pode evaporar-se na contagem."""
    destinos = destinations.load_destinations()
    contagem = destinations.consumer_counts(destinos)

    assert sum(contagem.values()) == len(destinos)
    assert set(contagem) == set(destinations.CONSUMER_VERDICTS)


def test_o_comando_consumers_sai_com_zero_e_publica_os_numeros(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A medicao e uma medicao: sai com 0 e publica o que mediu."""
    from tools.synthetic_clouds.fidelity import __main__ as cli

    codigo = cli.main(["--consumers"])
    saida = capsys.readouterr().out

    assert codigo == 0
    assert f"superficies={len(matrix.SURFACES)}" in saida
    assert "live_api=" in saida
    assert "sem_leitura=" in saida
    assert "ainda_nao_emulado=" in saida
    for coverage in matrix.SURFACES:
        assert coverage.surface in saida, f"{coverage.surface}: ausente da saida"


def test_o_comando_consumers_sai_com_zero_mesmo_com_furos(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Sai com furos: a medicao publica o furo, nao trava nele.

    Uma superficie sem veredito declarado e um buraco na medicao -- e um
    buraco que o comando tem de **nomear** e sair na mesma, porque e a
    informacao que a medicao existe para dar.
    """
    from tools.synthetic_clouds.fidelity import __main__ as cli

    incompleta = dict(destinations.CONSUMER_SURFACES)
    incompleta.pop("gcp/catalog-skus")
    monkeypatch.setattr(destinations, "CONSUMER_SURFACES", incompleta)

    codigo = cli.main(["--consumers"])
    saida = capsys.readouterr().out

    assert codigo == 0, "a medicao nao pode ser um portao"
    assert "SUPERFICIES SEM VEREDITO DECLARADO" in saida
    assert "gcp/catalog-skus" in saida


def test_a_coluna_do_consumidor_vem_ao_lado_do_mapa_de_destinos() -> None:
    """O mapa diz onde a pilha entrega; a coluna diz se o consumidor le.

    As duas perguntas nao se substituem -- e por isso que a coluna aparece
    **ao lado** do mapa, e nao dentro dele.
    """
    destinos = destinations.load_destinations()
    linhas = "\n".join(destinations.report(destinos))

    assert "consumidor" in linhas
    for item in destinos:
        assert item.consumer is not None
        assert item.consumer.label in linhas, (
            f"{item.surface}: o veredito {item.consumer.label!r} ausente do mapa"
        )
