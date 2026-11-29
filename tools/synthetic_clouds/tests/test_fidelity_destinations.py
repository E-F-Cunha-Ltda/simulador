"""O mapa de destinos: onde cada superficie chega ao consumidor.

A matriz de fidelidade mede FIDELIDADE DE ARTEFATO. Este arquivo mede
**DISPONIBILIDADE** -- e as duas se confundem com facilidade, porque um
artefato fiel, provado contra a documentacao, que morre no diretorio de saida
nao chega a ninguem.

Os testes aqui sao invariantes, nao relatorios. Um projeto que afirma ter
cobertura de ingestao precisa poder provar a cobertura, do mesmo modo que
prova a fidelidade.
"""

from __future__ import annotations

import json
from pathlib import Path

from tools.synthetic_clouds.fidelity import destinations, matrix
from tools.synthetic_clouds.fidelity.spec import DEFAULT_SPECS_ROOT


def _specs() -> tuple[Path, ...]:
    return tuple(sorted(DEFAULT_SPECS_ROOT.glob("*/*.schema.json")))


def test_toda_superficie_da_matriz_tem_destino_declarado() -> None:
    """Nenhuma superficie pode ficar sem mapa -- seria um buraco silencioso."""
    destinos = destinations.load_destinations()
    problemas = destinations.undeclared(destinos)

    assert not problemas, "destino nao declarado:\n" + "\n".join(problemas)


def test_o_mapa_cobre_todas_as_superficies_da_matriz() -> None:
    destinos = destinations.load_destinations()

    assert len(destinos) == len(matrix.SURFACES)


def test_toda_superficie_declara_o_teu_bloco_delivery() -> None:
    """Sem `delivery`, nao ha destino: a spec nao diz onde o artefato vai."""
    sem_delivery = []
    for caminho in _specs():
        dados = json.loads(caminho.read_text(encoding="utf-8"))
        if not dados.get("delivery"):
            sem_delivery.append(dados.get("surface", caminho.name))
        elif not dados["delivery"].get("kind"):
            sem_delivery.append(f"{dados.get('surface')}: delivery sem 'kind'")

    assert not sem_delivery, "superficie sem destino declarado:\n" + "\n".join(sem_delivery)


def test_o_mapa_deriva_do_bloco_delivery_e_nao_o_repete() -> None:
    """O mapa tem que ACOMPANHAR a spec, nunca divergir dela."""
    destinos = {item.surface: item for item in destinations.load_destinations()}

    for caminho in _specs():
        dados = json.loads(caminho.read_text(encoding="utf-8"))
        entrega = dados["delivery"]
        item = destinos[dados["surface"]]

        assert item.kind == entrega["kind"], (
            f"{dados['surface']}: o mapa diz kind={item.kind!r} e a spec diz "
            f"{entrega['kind']!r}. O mapa deriva da spec; se divergem, a spec mudou "
            "e o mapa nao acompanhou."
        )


def test_uma_superficie_publicada_esta_publicada_de_verdade() -> None:
    """O que o entregador declara e o que o entregador faz."""
    from tools.synthetic_clouds.deliver import core

    declaradas = set(core.PUBLISHED_SURFACES)
    destinos = destinations.load_destinations()

    for item in destinos:
        if item.published:
            assert item.surface in declaradas, f"{item.surface}: marcada como publicada sem estar na lista"
        else:
            assert item.surface not in declaradas, (
                f"{item.surface}: o entregador declara publicar, mas a lista de "
                "publicados nao a contem"
            )


def test_lacuna_de_entrega_exige_loja_que_a_pilha_tem() -> None:
    """Uma lacuna de entrega so existe onde a pilha TEM a loja.

    Sem esta regra, uma superficie cujo destino e um servico fora da pilha
    (Cloud Logging, Log Analytics, Event Hubs) seria contada como falha de
    entrega -- e o numero passaria a dizer mais do que a evidencia sustenta.
    """
    for item in destinations.gaps(destinations.load_destinations()):
        assert item.store is not None, f"{item.surface}: lacuna sem loja"
        assert item.path == destinations.PATH_ARTIFACT
        assert not item.blocked, (
            f"{item.surface}: bloqueada pela documentacao nao e lacuna de entrega "
            "-- nao ha artefato para publicar"
        )


def test_superficie_bloqueada_nao_conta_como_lacuna() -> None:
    """A recusa deliberada e uma recusa, nao um atraso."""
    bloqueadas = {
        coverage.surface
        for coverage in matrix.SURFACES
        if coverage.status == matrix.STATUS_BLOCKED
    }
    lacunas = {item.surface for item in destinations.gaps(destinations.load_destinations())}

    assert not (bloqueadas & lacunas)


def test_toda_superficie_do_registro_tem_um_caminho_de_consumo() -> None:
    """Toda superficie e lida ao viva, ou lida por artefato, ou esta fora da pilha.

    Uma superficie que nao se encaixa em nenhum dos tres e um buraco no
    raciocinio: nao se sabe quem a consome.
    """
    validos = {
        destinations.PATH_LIVE_API,
        destinations.PATH_ARTIFACT,
        destinations.PATH_OUT_OF_STACK,
    }
    for item in destinations.load_destinations():
        assert item.path in validos, f"{item.surface}: caminho desconhecido {item.path!r}"


def test_rota_ao_viva_declara_o_emulador_que_a_serve() -> None:
    """Uma rota ao viva sem emulador declarado e uma afirmacao sem responsavel."""
    for superficie, (emulador, rota, _nota) in destinations.LIVE_API_SURFACES.items():
        assert emulador and emulador != "?", f"{superficie}: sem emulador declarado"
        assert rota and rota != "?", f"{superficie}: sem rota declarada"


def test_superficie_na_matriz_e_na_lista_de_rotas_ao_viva() -> None:
    """Toda rota ao viva precisa ser uma superficie da matriz."""
    da_matriz = {coverage.surface for coverage in matrix.SURFACES}

    assert set(destinations.LIVE_API_SURFACES) <= da_matriz


def test_alternativa_ao_viva_aponta_para_uma_superficie_de_rota() -> None:
    """A alternativa precisa ser REAL: uma rota ao viva de verdade."""
    for superficie, alternativa in destinations.ALTERNATIVE_LIVE.items():
        assert alternativa in destinations.LIVE_API_SURFACES, (
            f"{superficie}: a alternativa {alternativa} nao e uma rota ao viva"
        )


def test_o_relatorio_nomeia_cada_lacuna() -> None:
    """O relatorio tem que dizer WHICH surface, nao apenas quantas sao."""
    destinos = destinations.load_destinations()
    linhas = "\n".join(destinations.report(destinos))

    for item in destinations.gaps(destinos):
        assert item.surface in linhas, f"{item.surface}: ausente do relatorio"


def test_o_relatorio_tem_a_coluna_do_consumidor() -> None:
    """O mapa diz onde a PILHA entrega; a coluna diz se o CONSUMIDOR le.

    As duas colunas nao se substituem -- sao perguntas diferentes, com fontes
    diferentes -- e por isso a do consumidor fica **ao lado** do mapa.
    """
    destinos = destinations.load_destinations()
    linhas = "\n".join(destinations.report(destinos))

    assert "consumidor" in linhas
    for item in destinos:
        assert item.consumer is not None, f"{item.surface}: sem veredito de consumidor"
        assert item.consumer.label in linhas, (
            f"{item.surface}: o veredito {item.consumer.label!r} ausente do mapa"
        )


def test_o_mapa_e_a_coluna_do_consumidor_cobrem_as_mesmas_superficies() -> None:
    """Duas colunas da mesma tabela, o mesmo conjunto de linhas."""
    destinos = destinations.load_destinations()

    assert {item.surface for item in destinos} == set(destinations.CONSUMER_SURFACES)


def test_as_tres_rotas_pendentes_estao_marcadas_e_ainda_nao_sao_ao_vivo() -> None:
    """A regra que garante que uma rota pendente nao e' declarada ao viva.

    As tres (Security Hub no aws-sim, Cloud Logging no gcp-sim, Log Analytics +
    Event Hubs + Logic Apps no azure-sim) foram emuladas em 2026-11-27, e a
    tabela de pendentes ficou vazia. A **regra** e' que se importa e continua
    viva: uma superficie que ainda esta a ser emulada nao pode estar declarada
    como rota ao viva, e o veredito do consumidor dela e' 'ainda nao emulado' --
    decidir por uma rota que ainda nao existe seria inventar.

    O que fica declarado e' que as tres JA ESTAO emuladas, com a rota que cada
    emulador serve.
    """
    pendentes = destinations.PENDING_LIVE_ROUTES

    for superficie, rota in pendentes.items():
        assert superficie not in destinations.LIVE_API_SURFACES, (
            f"{superficie}: a rota ainda esta a ser emulada, e ja foi declarada ao viva"
        )
        assert "ainda nao emulado" in rota, (
            f"{superficie}: a nota da rota pendente nao diz que ela ainda nao esta "
            f"emulada: {rota!r}"
        )
        consumidor = destinations.CONSUMER_SURFACES.get(superficie)
        assert consumidor is not None, f"{superficie}: sem veredito de consumidor"
        assert consumidor.verdict == destinations.CONSUMER_NOT_EMULATED, (
            f"{superficie}: a rota ainda nao existe, e o veredito do consumidor "
            f"e {consumidor.verdict!r}"
        )


def test_as_tres_superficies_cujas_rotas_foram_emuuladas_estao_ao_viva() -> None:
    """As tres que eram 'fora da pilha' ja tem servico emulado (2026-11-27).

    A rota emulada e' uma rota ao viva; o **veredito do consumidor** e' outra
    coisa -- uma rota emulada nao e' uma leitura do consumidor, e a medicao do
    D3 (2026-10-14) nao encontrou leitura de ASFF nem de OCSF no produto.
    """
    emuladas = {
        "aws/security-hub-asff": "aws-sim",
        "gcp/vpc-flow-logs-bigquery": "gcp-sim",
        "azure/defender-for-cloud-continuous-export": "azure-sim",
    }
    for superficie, emulador in emuladas.items():
        assert superficie in destinations.LIVE_API_SURFACES, (
            f"{superficie}: a rota foi emulada e devia estar declarada ao viva"
        )
        assert destinations.LIVE_API_SURFACES[superficie][0] == emulador
        consumidor = destinations.CONSUMER_SURFACES.get(superficie)
        assert consumidor is not None
        assert consumidor.verdict != destinations.CONSUMER_NOT_EMULATED, (
            f"{superficie}: a rota ja existe -- 'ainda nao emulado' ja nao e' o veredito"
        )


def test_superficie_sob_demanda_nao_e_publicada_nem_lacuna() -> None:
    """Opt-in is a third state: not in the daily run, not a delivery gap."""
    from tools.synthetic_clouds.deliver import core

    destinos = {item.surface: item for item in destinations.load_destinations()}
    for superficie in core.OPT_IN_SURFACES:
        item = destinos[superficie]
        assert item.opt_in
        assert not item.published
        assert not item.is_gap
    assert not destinations.gaps(tuple(destinos.values()))
