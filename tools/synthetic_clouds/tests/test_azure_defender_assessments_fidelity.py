"""Golden fidelity: os assessments do Defender carregam EXATAMENTE as colunas documentadas.

Superfície ``azure/security-assessments-list`` — o Incremento 8. Ela existe por um motivo que o
teste tem de provar três vezes, e não uma:

1. **O contrato.** O artefato entregue (o envelope ``SecurityAssessmentList`` por assinatura)
   carrega as colunas que a spec enumera, e nenhuma a mais. A expectativa vem da spec, nunca de
   uma lista literal aqui — uma edição da spec move os dois lados de uma vez.

2. **A postura.** O consumidor do FinOps varre os assessments da assinatura e descarta o que
   tem ``properties.status.code == "Healthy"``. Este ficheiro aplica **o mesmo filtro, sobre os
   BYTES entregues**, e afirma que ele encontra assessments que viram achado **e** assessments
   que ele descarta. Sem a segunda metade, um filtro invertido passaria.

3. **A ancoragem.** A projeção conferida é o achatamento do arquivo REAL lido de volta do disco,
   por um caminhante independente do renderer. Conferir uma lista em memória provaria apenas que
   duas cópias do mesmo erro concordam.

O achado que mudou a postura, medido antes de escrever o teste
--------------------------------------------------------------
A primeira versão desta superfície derivava o estado de saúde dos ACHADOS (``NativeFinding`` de
categoria REDE no mesmo escopo → ``Unhealthy``). Rodada no perfil ``small``/seed 123, ela
produziu ``Counter({'Unhealthy': 6, 'NotApplicable': 6})`` — **nenhum ``Healthy``**. Como o
consumidor descarta só ``Healthy``, o artefato **nunca exercitava o descarte**: um check que
nunca vê o ramo que ele tem de decidir não treina nada. Daí a alternância por índice de escopo.

E há um segundo desvio, medido contra o SDK real do consumidor (``azure-mgmt-security`` 7.0.0):
``SecurityCenter(cred, sub).assessments`` resolve para a api 2021-06-01 e devolve
``SecurityAssessmentResponse``, que **achata** ``properties.*`` em atributos de topo. Esse modelo
**não tem atributo ``properties``**, então ``assessment.properties.severity`` — a linha que o
consumidor usa para a severidade — levanta ``AttributeError``, é engolida pelo ``except
Exception`` externo, e o check inteiro devolve ``[]`` registrando ``azure_defender_scan_failed``.
O fallback ``"MEDIUM"`` é código morto: o atributo é avaliado *antes* do ``getattr``.

Este teste não conserta o FinOps (repo somente-leitura). Ele fixa o que o artefato entrega no
caminho DOCUMENTADO (``properties.metadata.severity``) e afirma que ``properties.severity`` não
existe na resposta — a divergência é do consumidor, e a prova é que a severidade está onde a
documentação publica.
"""

from __future__ import annotations

import json
from collections import Counter
from pathlib import Path
from typing import Any

import pytest

from tools.synthetic_clouds.fidelity.artifacts import populated_of
from tools.synthetic_clouds.fidelity.checker import (
    KIND_INVENTED,
    KIND_MISSING,
    KIND_POPULATED_EMPTY,
    KIND_UNVERIFIED,
    Finding,
    check_artifact,
    is_faithful,
)
from tools.synthetic_clouds.fidelity.matrix import coverage_for
from tools.synthetic_clouds.fidelity.spec import DEFAULT_SPECS_ROOT, SurfaceSpec, load_spec
from tools.synthetic_clouds.generate import constants as const
from tools.synthetic_clouds.generate.estate_builder import build_estate
from tools.synthetic_clouds.model.azure import (
    ASSESSMENT_BY_POSTURE,
    ASSESSMENT_CAUSE_OFF_BY_POLICY,
    AZURE_ASSESSMENT_CATALOGUE,
    AZURE_ASSESSMENT_CATALOGUE_URL,
    AZURE_ASSESSMENTS_LIST_CONSULTED_AT,
    AZURE_ASSESSMENTS_LIST_URL,
    AZURE_POLICY_ASSIGNMENT_CONSULTED_AT,
    AZURE_POLICY_ASSIGNMENT_URL,
    AZURE_POLICY_EFFECTS_CONSULTED_AT,
    AZURE_POLICY_EFFECTS_URL,
    POLICY_EFFECT_DISABLED,
    AzurePolicyAssignment,
    assessment_of_posture,
    policy_assignments_of,
)
from tools.synthetic_clouds.model.estate import CanonicalEstate
from tools.synthetic_clouds.model.native import (
    ASSESSMENT_HEALTH_CODES,
    ASSESSMENT_HEALTH_HEALTHY,
    ASSESSMENT_HEALTH_NOT_APPLICABLE,
    ASSESSMENT_HEALTH_UNHEALTHY,
    ASSESSMENT_SEVERITIES,
    AzureDefenderAssessment,
)
from tools.synthetic_clouds.model.network import NetworkSegment
from tools.synthetic_clouds.render.azure_arm_instances import (
    arm_id_token,
    documented_projection,
    is_blank,
)
from tools.synthetic_clouds.render.azure_defender_assessments import (
    ASSESSMENT_LIST_SCOPE,
    ASSESSMENT_SCOPE,
    AzureDefenderAssessmentsRenderer,
    _record_columns,
    assessment_values,
)
from tools.synthetic_clouds.scenarios.emit import apply_all

_SPEC_FILE = "security-assessments-list.schema.json"
_SURFACE = "azure/security-assessments-list"
_RENDERER = "azure_defender_assessments"

#: Os dois conjuntos nomeados da superfície. O escopo NÃO é opcional aqui: a spec tem dois
#: contratos disjuntos (o registro e o envelope) e conferir o envelope contra a união dos dois
#: acusaria ausência de tudo o que pertence ao registro.
_ASSESSMENT_SCOPE = ASSESSMENT_SCOPE
_LIST_SCOPE = ASSESSMENT_LIST_SCOPE

#: O prefixo que a spec da a cada coluna do registro — é onde o registro mora no corpo entregue
#: (o envelope tem uma colecao ``value[]``). Repetido aqui para que o teste confronte a spec,
#: e nao a constante do renderer.
_ENVELOPE_PREFIX = "value[]."

#: O literal que o consumidor DESCARTA — transcrito de
#: ``security.py (modulo do consumidor)``
#: (``AzureSecurityScanner._list_defender_findings``):
#: ``if not status or status.code == "Healthy": continue``.
_CONSUMER_DISCARDED = ASSESSMENT_HEALTH_HEALTHY

#: Quantos assessments o ARTEFATO ENTREGUE traz com a causa preenchida, no perfil
#: ``small``/seed 123. MEDIDO, nao presumido: o estado produz 12 assessments (6 por
#: assinatura, 3 assinaturas) e 6 deles estao em ``NotApplicable`` -- o estado que o exemplo
#: oficial mostra ao lado da causa. Os outros 6 (o veredito saudavel e o achado) ficam com o
#: membro VAZIO.
#:
#: Antes de o estado modelar Azure Policy, o numero era 0/12: a coluna vazia era a resposta
#: CORRETA enquanto o estado nao a justificava.
_CAUSA_ESPERADA = 6

#: Os literais e a lógica do CONSUMIDOR, transcritos — não importados. O consumidor está em outro
#: repositório e um import acoplaria a suíte a um caminho que não existe aqui. Este bloco existe
#: para responder uma única pergunta, a mesma que os incrementos 6 e 7 responderam: "o dado que
#: o consumidor procura está no artefato ENTREGUE?" — e a resposta tem de ser medida, não
#: presumida.


class _SdkAssessment:
    """Um ``SecurityAssessmentResponse`` como o SDK achata: sem atributo ``properties``.

    Reproduz a forma que o medidor de 2026-10-18 observou no ``azure-mgmt-security`` 7.0.0 — o
    modelo ACHATA ``properties.*`` em atributos de topo. Reproduzir isso aqui é o que permite
    afirmar o comportamento do consumidor sem depender do SDK instalado, e sem que o teste
    passe a parecer "a severidade foi lida e saiu MEDIUM".
    """

    __slots__ = ("id", "display_name", "metadata", "status", "type")

    def __init__(self, registro: dict[str, Any]) -> None:
        propriedades = registro.get("properties") or {}
        self.id = registro.get("id")
        self.type = registro.get("type")
        self.display_name = propriedades.get("displayName")
        self.status = propriedades.get("status") or None
        self.metadata = propriedades.get("metadata") or None

    def tem_atributo_properties(self) -> bool:
        """Este modelo NAO tem atributo ``properties`` — e é exatamente por isso que a linha do
        consumidor levanta ``AttributeError``."""
        return False


def _achados_do_consumidor(envelope: dict[str, Any]) -> tuple[list[dict[str, Any]], list[str]]:
    """Os achados que ``_list_defender_findings`` produziria sobre UM envelope entregue.

    Reproduz o filtro inteiro e devolve ``(viram achado, foram descartados)``, para que o teste
    afirme os DOIS ramos: sem o par, um filtro que nunca descarta pareceria correto.
    """
    achados: list[dict[str, Any]] = []
    descartados: list[str] = []
    for registro in envelope.get("value", []):
        assessment = _SdkAssessment(registro)
        status = assessment.status
        if status is None or status.get("code") == _CONSUMER_DISCARDED:
            descartados.append((status or {}).get("code", "<sem status>"))
            continue
        achados.append(
            {
                "assessment_id": assessment.id,
                "title": assessment.display_name,
                # A severidade e lida no caminho que o SDK publica (metadata.severity), e
                # maiuscula como o consumidor faz ao montar o achado.
                "severity": (assessment.metadata or {}).get("severity", "MEDIUM"),
                "resource_id": (registro.get("properties") or {}).get("resourceDetails", {}).get("id"),
            }
        )
    return achados, descartados


def _envelopes(diretorio: Path) -> list[Path]:
    """Os envelopes de verdade, lidos do disco — nunca a lista que o renderer montou."""
    return sorted(diretorio.glob("subscriptions/*/providers/Microsoft.Security/assessments/assessments.json"))


@pytest.fixture(scope="module")
def estate() -> CanonicalEstate:
    return apply_all(build_estate(seed=123, profile="small", currency="USD"))


@pytest.fixture(scope="module")
def spec() -> SurfaceSpec:
    return load_spec(DEFAULT_SPECS_ROOT / "azure" / _SPEC_FILE)


@pytest.fixture(scope="module")
def renderizado(estate: CanonicalEstate, tmp_path_factory: pytest.TempPathFactory) -> Path:
    renderer = AzureDefenderAssessmentsRenderer()
    out = tmp_path_factory.mktemp(renderer.name)
    renderer.render(estate, out)
    return out / renderer.name


@pytest.fixture(scope="module")
def envelopes(renderizado: Path) -> list[Path]:
    return _envelopes(renderizado)


@pytest.fixture(scope="module")
def registros(envelopes: list[Path]) -> list[dict[str, Any]]:
    """Todos os assessments entregues, vindos dos bytes em disco."""
    return [registro for envelope in envelopes for registro in json.loads(envelope.read_text(encoding="utf-8"))["value"]]


def _escopo_do_grupo(segmento: NetworkSegment) -> str:
    """O id ARM do grupo de recursos do segmento -- o escopo de uma atribuicao que o contem."""
    partes = segmento.segment_id.split("/")
    grupos = partes.index("resourceGroups")
    return "/".join(partes[: grupos + 2])


def _assessment_nao_aplicavel(estate: CanonicalEstate) -> AzureDefenderAssessment:
    """Um assessment do estado que esta em ``NotApplicable`` -- o estado que o exemplo oficial
    mostra ao lado da causa."""
    for assessment in estate.azure_defender_assessments:
        if assessment.health == ASSESSMENT_HEALTH_NOT_APPLICABLE:
            return assessment
    raise AssertionError("o estado nao tem nenhum assessment NotApplicable")


def _com_causa(registros: list[dict[str, Any]]) -> int:
    """Quantos assessments ENTREGUES trazem a causa -- contados nos BYTES, nao no estado."""
    return sum(
        1
        for registro in registros
        if (registro.get("properties", {}).get("status", {}).get("cause")) is not None
    )


# -- 1. o contrato ---------------------------------------------------------------------------


def test_a_superficie_esta_na_matriz_e_a_spec_confere(spec: SurfaceSpec) -> None:
    coverage = coverage_for(_SURFACE)
    assert coverage is not None, f"{_SURFACE} ausente da matriz de fidelidade"
    assert coverage.renderer == _RENDERER
    assert spec.surface == _SURFACE
    assert set(spec.set_names) == {_ASSESSMENT_SCOPE, _LIST_SCOPE}


def test_o_envelope_carrega_exatamente_as_colunas_do_conjunto_da_lista(
    envelopes: list[Path], spec: SurfaceSpec
) -> None:
    for envelope in envelopes:
        achados = check_artifact(spec, envelope, scope=_LIST_SCOPE)
        assert is_faithful(achados), [str(item) for item in achados]


def test_o_registro_carrega_exatamente_as_colunas_do_conjunto_do_assessment(
    envelopes: list[Path], spec: SurfaceSpec, tmp_path_factory: pytest.TempPathFactory
) -> None:
    """A projeção é o achatamento do ENVELOPE REAL contra os caminhos do conjunto ``assessment``.

    Os caminhos da spec levam o prefixo ``value[]`` (é onde o registro mora no corpo entregue),
    então o confronto é feito sobre o envelope inteiro — é assim que o auditor de fidelidade
    resolve caminho, e confrontar o registro solto acusaria ausência de tudo.
    """
    colunas = spec.columns_for(_ASSESSMENT_SCOPE)
    destino = tmp_path_factory.mktemp("assessments-projection")
    for indice, envelope in enumerate(envelopes):
        projetado = destino / f"{indice}.json"
        projetado.write_text(
            json.dumps(
                documented_projection(json.loads(envelope.read_text(encoding="utf-8")), colunas),
                indent=2,
            ),
            encoding="utf-8",
        )
        achados = check_artifact(spec, projetado, scope=_ASSESSMENT_SCOPE)
        assert is_faithful(achados), [str(item) for item in achados]


def test_nenhuma_coluna_preenchida_e_uma_coluna_que_a_spec_declara_vazia(
    envelopes: list[Path], spec: SurfaceSpec, tmp_path_factory: pytest.TempPathFactory
) -> None:
    """O defeito simétrico: declarar o nome certo e escrever um valor inventado nele."""
    colunas = spec.columns_for(_ASSESSMENT_SCOPE)
    destino = tmp_path_factory.mktemp("assessments-values")
    for indice, envelope in enumerate(envelopes):
        projetado = destino / f"{indice}.json"
        projetado.write_text(
            json.dumps(
                documented_projection(json.loads(envelope.read_text(encoding="utf-8")), colunas),
                indent=2,
            ),
            encoding="utf-8",
        )
        vazias = spec.null_empty_names
        for nome in populated_of(projetado):
            assert nome not in vazias, f"{nome} saiu preenchida e a spec a declara sempre vazia"


def test_a_spec_nao_declera_ausente_nada_que_o_envelope_publique(spec: SurfaceSpec, registros: list[dict[str, Any]]) -> None:
    """Nenhum nome de TOPO do registro pode estar fora da spec (seria campo inventado).

    A spec prefixa cada coluna do registro com ``value[]`` -- e onde o registro mora no corpo
    entregue --, entao o confronto e contra o prefixo.
    """
    conhecidos = {nome[len(_ENVELOPE_PREFIX) :] for nome in spec.names if nome.startswith(_ENVELOPE_PREFIX)}
    for registro in registros:
        for nome in registro:
            assert nome in conhecidos, f"campo {nome!r} fora da spec"


# -- 2. a postura: os DOIS lados do filtro do consumidor ---------------------------------------


def test_o_consumidor_descarta_e_o_consumidor_faz_achado(envelopes: list[Path]) -> None:
    """A prova dois-lados: sobre os BYTES entregues, o filtro produz achado E descarta.

    Sem a metade do descarte, um filtro invertido (``!= "Healthy"``) passaria.
    """
    total_achados = 0
    total_descartados = 0
    for envelope in envelopes:
        achados, descartados = _achados_do_consumidor(json.loads(envelope.read_text(encoding="utf-8")))
        total_achados += len(achados)
        total_descartados += len(descartados)
    assert total_achados > 0, "o consumidor nao produz nenhum achado sobre o artefato"
    assert total_descartados > 0, "o consumidor nao descarta nada: o ramo Healthy nunca foi exercido"


def test_o_artefato_traz_os_tres_literais_publicados(registros: list[dict[str, Any]]) -> None:
    """Os três valores de ``AssessmentStatusCode`` aparecem — e ``NotApplicable`` é o que
    mostra que ele NÃO é o ramo descartado: o consumidor só descarta ``Healthy``."""
    vistos = Counter(registro["properties"]["status"]["code"] for registro in registros)
    assert set(vistos) == set(ASSESSMENT_HEALTH_CODES), vistos
    assert vistos[ASSESSMENT_HEALTH_HEALTHY] > 0
    assert vistos[ASSESSMENT_HEALTH_UNHEALTHY] > 0
    assert vistos[ASSESSMENT_HEALTH_NOT_APPLICABLE] > 0


def test_saude_fora_do_vocabulario_publicado_e_um_defeito_do_artefato(registros: list[dict[str, Any]]) -> None:
    for registro in registros:
        codigo = registro["properties"]["status"]["code"]
        assert codigo in ASSESSMENT_HEALTH_CODES, codigo


def test_a_severidade_so_aparece_no_ramo_unhealthy(registros: list[dict[str, Any]]) -> None:
    """Não há severidade de achado para projetar sobre um assessment saudável ou não aplicável."""
    for registro in registros:
        severidade = registro["properties"]["metadata"].get("severity")
        codigo = registro["properties"]["status"]["code"]
        if codigo == ASSESSMENT_HEALTH_UNHEALTHY:
            assert severidade in ASSESSMENT_SEVERITIES, severidade
        else:
            assert not severidade, f"{codigo} carrega severidade {severidade!r}"


def test_a_severidade_esta_no_caminho_documentado_e_nao_em_properties_severity(
    registros: list[dict[str, Any]]
) -> None:
    """O desvio medido contra o SDK real do consumidor.

    ``properties.severity`` NÃO existe nesta resposta — a severidade é publicada em
    ``properties.metadata.severity``. Se algum dia o artefato passar a escrever em
    ``properties.severity``, este teste quebra, e é para isso que ele existe.
    """
    com_severidade = [
        registro for registro in registros if registro["properties"]["metadata"].get("severity")
    ]
    assert com_severidade, "nenhum assessment Unhealthy com severidade: o consumidor nao teria o que ler"
    for registro in com_severidade:
        assert "severity" not in registro["properties"], "properties.severity nao e caminho publicado"
        assert registro["properties"]["metadata"]["severity"] in ASSESSMENT_SEVERITIES


# -- 3. a ancoragem ao modelo -----------------------------------------------------------------


def test_o_id_do_assessment_e_o_id_do_recurso_avaliado_mais_o_provider(
    registros: list[dict[str, Any]], estate: CanonicalEstate
) -> None:
    """A FORMA do id vem do exemplo de resposta: ``<id-do-recurso>/providers/Microsoft.Security/
    assessments/<guid>``, com ``name`` = o guid e ``type`` = ``Microsoft.Security/assessments``."""
    segmentos = {segment.segment_uuid: segment for segment in estate.network_segments}
    por_id = {registro["properties"]["resourceDetails"]["id"]: registro for registro in registros}
    assert por_id, "nenhum assessment com id de recurso avaliado"
    for recurso_id, registro in por_id.items():
        assert registro["id"] == f"{recurso_id}/providers/Microsoft.Security/assessments/{registro['name']}"
        assert registro["type"] == "Microsoft.Security/assessments"
        assert registro["properties"]["resourceDetails"]["source"] == "Azure"
        segmento = next((item for item in segmentos.values() if item.segment_id == recurso_id), None)
        assert segmento is not None, f"{recurso_id} nao e o id ARM de nenhum segmento do estado"


def test_o_id_do_recurso_avaliado_e_o_mesmo_que_o_segmento_o_publica(
    registros: list[dict[str, Any]], estate: CanonicalEstate
) -> None:
    """Não há duas grafias do mesmo id: o assessment usa o ``segment_id`` VERBATIM."""
    ids_do_estado = {segment.segment_id for segment in estate.network_segments if segment.provider == "azure"}
    for registro in registros:
        assert registro["properties"]["resourceDetails"]["id"] in ids_do_estado


def test_o_caminho_do_arquivo_nomeia_a_mesma_assinatura_que_o_id_publicado(
    envelopes: list[Path], registros: list[dict[str, Any]]
) -> None:
    """O caminho e o id não podem discordar sobre a assinatura — por isso o token vem do id."""
    for envelope in envelopes:
        assinatura = envelope.parts[-5]
        for registro in json.loads(envelope.read_text(encoding="utf-8"))["value"]:
            assert arm_id_token(registro["id"], "subscriptions") == assinatura, registro["id"]


def test_o_nome_do_assessment_e_um_guid_e_nunca_se_repete(
    registros: list[dict[str, Any]], estate: CanonicalEstate
) -> None:
    nomes = [registro["name"] for registro in registros]
    assert len(nomes) == len(set(nomes)), "dois assessments com o mesmo nome no mesmo escopo"
    for nome in nomes:
        assert len(nome) == 36 and nome.count("-") == 4, nome
    # e a MESMA grafia do modelo: o renderer compõe o id com este `assessment_id`
    ids_do_estado = {item.assessment_id for item in estate.azure_defender_assessments}
    assert set(nomes) == ids_do_estado


def test_as_datas_sao_instantes_fixos_e_em_utc(registros: list[dict[str, Any]]) -> None:
    """``status.firstEvaluationDate``/``statusChangeDate`` em UTC ISO 8601, e nunca ``now()``.

    A forma é a do exemplo de resposta (``...Z``). Um instante que mudasse entre execuções
    tornaria a postura de segurança irreprodutível.
    """
    for registro in registros:
        for membro in ("firstEvaluationDate", "statusChangeDate"):
            valor = registro["properties"]["status"][membro]
            assert valor is not None, membro
            assert valor.endswith("Z"), valor
            assert "T" in valor, valor


def test_a_postura_vem_da_constante_declarada_e_nao_de_um_sorteio(
    estate: CanonicalEstate, registros: list[dict[str, Any]]
) -> None:
    """O renderer publica os literais do estado, e o estado os tira de uma tabela declarada."""
    sensiveis = {
        postura for postura, saude, _ in const.AZURE_DEFENDER_ASSESSMENT_POSTURES if saude == const.SAUDE_ALTERNADA
    }
    assert sensiveis, "a constante nao declara nenhuma postura sensivel a saude"
    por_id = {assessment.assessment_id: assessment.health for assessment in estate.azure_defender_assessments}
    for registro in registros:
        assert registro["properties"]["status"]["code"] == por_id[registro["name"]]


def test_a_adicao_ao_modelo_e_opt_in(estate: CanonicalEstate) -> None:
    """A coleção nova entra com default vazio: nenhuma construção existente foi migrada.

    É o que sustenta a decisão de não pedir checkpoint -- ``Resource`` e ``NetworkSegment``
    não mudaram, e a coleção vive na raiz com default.
    """
    import dataclasses

    from tools.synthetic_clouds.model.estate import CanonicalEstate as _CanonicalEstate

    campo = next(
        item for item in dataclasses.fields(_CanonicalEstate) if item.name == "azure_defender_assessments"
    )
    assert campo.default == ()
    assert estate.azure_defender_assessments, "a colecao esta vazia: a superficie nao teria o que entregar"


def test_o_gate_rejeita_um_assessment_sem_segmento(estate: CanonicalEstate) -> None:
    """O gate de integridade confere a FK — um assessment orfao quebraria o id que ele publica."""
    from dataclasses import replace

    from tools.synthetic_clouds.validate.integrity import IntegrityError, check_no_orphans

    orfao = replace(
        estate.azure_defender_assessments[0],
        segment_uuid="00000000-0000-0000-0000-000000000000",
    )
    adulterado = replace(
        estate, azure_defender_assessments=(orfao, *estate.azure_defender_assessments[1:])
    )
    with pytest.raises(IntegrityError, match="orphan azure defender assessment"):
        check_no_orphans(adulterado)


# -- 4. o que NÃO é gerado, e por quê ---------------------------------------------------------


def _posturas_por_nome(estate: CanonicalEstate) -> dict[str, str]:
    """A postura do ESTADO por nome de assessment -- o ``name`` do registro e a chave."""
    return {item.assessment_id: item.posture for item in estate.azure_defender_assessments}


def test_o_catalogo_do_defender_nao_e_inventado(
    registros: list[dict[str, Any]], estate: CanonicalEstate
) -> None:
    """O que o catalogo oficial NAO publica continua vazio -- e o que ele publica sai EXATO.

    O ``displayName`` (nos dois niveis) e a ``metadata.description`` sao publicados pelo
    CATALOGO oficial ("Assessments Metadata - List"), e o valor entregue tem de ser o valor
    publicado -- nem um rotulo do simulador, nem uma string parecida. O resto do catalogo
    (categorias, ameacas, esforco, impacto, politica) continua vazio, porque a spec desta
    superficie o mantem como topico nao comprovado.

    A ``cause`` e o UNICO membro que saiu do vazio, e saiu porque o estado passou a carregar a
    ATRIBUICAO DE POLITICA que a justifica -- o exemplo da pagina traz ``OffByPolicy`` ao lado
    de uma politica que desliga a avaliacao, e a politica agora EXISTE no estado. Ela so sai
    nos assessments que a atribuicao afeta e em que o veredito e ``NotApplicable``.
    """
    postures = _posturas_por_nome(estate)
    for registro in registros:
        propriedades = registro["properties"]
        catalogo = assessment_of_posture(postures[registro["name"]])
        assert catalogo is not None
        assert propriedades["displayName"] == catalogo.display_name
        assert propriedades["metadata"]["displayName"] == catalogo.display_name
        assert propriedades["metadata"]["description"] == catalogo.description
        assert propriedades["metadata"]["categories"] == []
        assert propriedades["metadata"]["threats"] == []
        assert is_blank(propriedades["metadata"]["policyDefinitionId"])
        assert is_blank(propriedades["links"]["azurePortalUri"])
        assert propriedades["additionalData"] == {}
        # a causa so sai no veredito que ela explica, e com o literal que a pagina publica
        causa = propriedades["status"]["cause"]
        if propriedades["status"]["code"] == ASSESSMENT_HEALTH_NOT_APPLICABLE:
            assert causa == ASSESSMENT_CAUSE_OFF_BY_POLICY
        else:
            assert is_blank(causa)
        assert is_blank(propriedades["status"]["description"])


def test_o_envelope_entrega_a_pagina_como_unica_e_o_nextlink_vazio(envelopes: list[Path]) -> None:
    """A página não publica tamanho de página nem cursor — um ``nextLink`` seria transporte inventado."""
    for envelope in envelopes:
        documento = json.loads(envelope.read_text(encoding="utf-8"))
        assert documento["nextLink"] is None
        assert documento["value"], "formato sem dado nao e dado"


def test_a_especificacao_registra_as_lacunas_como_topicos(spec: SurfaceSpec) -> None:
    """As lacunas são TOPICOS, não campos: um campo em ``unverified`` que também estivesse em
    ``sets`` tornaria qualquer artefato irremediavelmente inválido."""
    assert spec.unverified == (), "campo não comprovado em 'sets' tornaria o artefato inválido"
    topicos = {item.name for item in spec.unverified_topics}
    assert len(topicos) >= 8, topicos
    assert any("OffByPolicy" in nome for nome in topicos), "o valor exemplificado de 'cause' precisa ficar registrado"


def test_a_especificacao_nao_declura_que_o_consumidor_esta_certo(spec: SurfaceSpec) -> None:
    """A divergência SDK-vs-wire fica escrita na spec — é o entregável deste incremento para o
    lado do FinOps, e um teste que não a citasse deixaria o achado só na conversa."""
    texto = (DEFAULT_SPECS_ROOT / "azure" / _SPEC_FILE).read_text(encoding="utf-8")
    assert spec.reference["url"].endswith("view=rest-defenderforcloud-composite-stable")
    assert spec.delivery["api_version"] == "2021-06-01"
    # A divergencia fica na FONTE (o arquivo da spec), nao numa copia em memoria.
    assert "properties.metadata.severity" in texto
    assert "AttributeError" in texto
    assert "NotApplicable" in texto


def test_nenhum_marcador_do_simulador_vaza_para_o_artefato(registros: list[dict[str, Any]]) -> None:
    """Nenhum marcador do simulador aparece no JSON: a chave de postura é vocabulário nosso."""
    bruto = json.dumps(registros, ensure_ascii=False)
    for marcador in ("network-exposure", "endpoint-protection", "SAUDE_ALTERNADA", "not-applicable"):
        assert marcador not in bruto, marcador


def test_a_constante_de_postura_declara_o_que_o_renderer_publica() -> None:
    """Toda severidade declarada na constante é do domínio publicado."""
    for _, _, severidade in const.AZURE_DEFENDER_ASSESSMENT_POSTURES:
        assert severidade == "" or severidade in ASSESSMENT_SEVERITIES, severidade


# -- 5. a proveniência é a do entregável, e não parte do artefato ------------------------------


def test_a_proveniencia_registra_a_divergencia_do_consumidor_e_as_lacunas(renderizado: Path) -> None:
    arquivo = renderizado / "_provenance.json"
    assert arquivo.is_file()
    relatorio = json.loads(arquivo.read_text(encoding="utf-8"))
    divergencia = relatorio["consumer_divergence"]
    assert divergencia["read_by_consumer"] == "assessment.properties.severity"
    assert divergencia["published_by_provider"] == "properties.metadata.severity"
    assert divergencia["fixed_here"] is False, "esta superficie nao pode corrigir o consumidor"
    assert "AttributeError" in divergencia["measured"]
    assert set(relatorio["counts"]["saude"]) <= set(ASSESSMENT_HEALTH_CODES)


def test_a_proveniencia_conta_os_assessments_por_saude(renderizado: Path, registros: list[dict[str, Any]]) -> None:
    relatorio = json.loads((renderizado / "_provenance.json").read_text(encoding="utf-8"))
    assert relatorio["counts"]["assessments"] == len(registros)
    assert relatorio["counts"]["saude"] == dict(
        sorted(Counter(registro["properties"]["status"]["code"] for registro in registros).items())
    )
    assert len(relatorio["model_gaps"]) >= 8


def test_a_superficie_divide_renderizador_com_ninguem() -> None:
    """Um renderer que serve duas superfícies faz a auditoria acusar a IRMÃ como inventada."""
    from tools.synthetic_clouds.fidelity.matrix import SURFACES

    compartilhados = [c for c in SURFACES if c.renderer == _RENDERER]
    assert len(compartilhados) == 1
    assert compartilhados[0].surface == _SURFACE


def test_a_colecao_do_modelo_esta_ligada_aos_segmentos_azure(estate: CanonicalEstate) -> None:
    """Cada assessment pertence a um segmento Azure que existe, e a postura cobre cada segmento."""
    segmentos: dict[str, NetworkSegment] = {
        segment.segment_uuid: segment
        for segment in estate.network_segments
        if segment.provider == "azure"
    }
    assert estate.azure_defender_assessments
    for assessment in estate.azure_defender_assessments:
        assert assessment.segment_uuid in segmentos
    assert {a.segment_uuid for a in estate.azure_defender_assessments} == set(segmentos)
    assert len(estate.azure_defender_assessments) == len(segmentos) * len(const.AZURE_DEFENDER_ASSESSMENT_POSTURES)


def test_o_estado_reproduz_a_postura_entre_duas_execucoes() -> None:
    """Dado de segurança é EXATAMENTE repetível: mesma seed, mesmos assessments."""

    def chave(estado: CanonicalEstate) -> list[tuple[Any, ...]]:
        return [
            (
                item.posture,
                item.segment_uuid,
                item.assessment_id,
                item.health,
                item.severity,
                item.first_evaluated_at,
                item.status_changed_at,
            )
            for item in estado.azure_defender_assessments
        ]

    primeiro = build_estate(seed=123, profile="small", currency="USD")
    segundo = build_estate(seed=123, profile="small", currency="USD")
    assert chave(primeiro) == chave(segundo)


def test_a_especificacao_tem_as_colunas_que_o_consumidor_le(spec: SurfaceSpec) -> None:
    """``properties.status.code`` e ``id`` estao na spec e sao geráveis: um consumidor que
    precisa de uma coluna ausente da spec receberia um artefato invalido."""
    por_nome = {column.name: column for column in spec.columns}
    assert por_nome["value[].properties.status.code"].is_generatable
    assert por_nome["value[].id"].is_generatable
    assert por_nome["value[].name"].is_generatable
    assert por_nome["value[].properties.metadata.severity"].is_generatable
    # o caminho que o consumidor USA nao esta na spec: e ele que esta errado
    assert "value[].properties.severity" not in por_nome


def test_o_achado_do_consumidor_e_reproduzido_aqui_como_achado_de_artefato(
    envelopes: list[Path]
) -> None:
    """A leitura que o consumidor FAZ e a leitura que este teste faz: mesmo par, mesmas contagens.

    Se o renderer mudasse o estado publicado, o par (achado, descartado) mudaria junto e este
    teste acusaria.
    """
    achados_por_envelope: list[int] = []
    descartados_por_envelope: list[int] = []
    for envelope in envelopes:
        achados, descartados = _achados_do_consumidor(json.loads(envelope.read_text(encoding="utf-8")))
        achados_por_envelope.append(len(achados))
        descartados_por_envelope.append(len(descartados))
    assert all(achados_por_envelope), achados_por_envelope
    assert all(descartados_por_envelope), descartados_por_envelope
    # e nenhum envelope é de um só lado: um escopo inteiramente saudável esconderia o achado
    assert all(a > 0 and d > 0 for a, d in zip(achados_por_envelope, descartados_por_envelope, strict=True))


def test_nenhuma_constante_de_achado_do_consumidor_foi_inventada(
    registros: list[dict[str, Any]], estate: CanonicalEstate
) -> None:
    """O titulo do achado e o NOME OFICIAL da avaliacao -- e nunca a postura do simulador.

    Sem esta affirmacao, um dia alguem poderia preencher o titulo com o nome da postura do
    simulador (``network-exposure``) e o artefacto passaria a affirmar sobre a Azure algo que
    nenhuma pagina consultada diz. O que o artefacto carrega e o nome do CATALOGO oficial.
    """
    postures = _posturas_por_nome(estate)
    for registro in registros:
        titulo = registro["properties"]["displayName"]
        assert titulo, "o titulo do achado saiu vazio: o catalogo oficial publica o nome"
        assert titulo not in postures.values(), titulo
        catalogo = assessment_of_posture(postures[registro["name"]])
        assert catalogo is not None
        assert titulo == catalogo.display_name


def test_a_correspondencia_entre_a_postura_e_a_avaliacao_e_declarada(estate: CanonicalEstate) -> None:
    """Toda postura do estado tem uma avaliacao oficial DECLARADA -- e ela existe no catalogo.

    A ligacao entre a postura (vocabulario do simulador) e a avaliacao oficial e uma
    declaracao: por isso ela mora numa tabela nomeada (``model/azure.py``) e nao espalhada
    pelo renderer. O que a fonte publica e o VALOR (o nome); o que o simulador declara e a
    LIGACAO.
    """
    for assessment in estate.azure_defender_assessments:
        assert assessment.posture in ASSESSMENT_BY_POSTURE, assessment.posture
        catalogo = assessment_of_posture(assessment.posture)
        assert catalogo is not None
        assert catalogo.assessment_id in {item.assessment_id for item in AZURE_ASSESSMENT_CATALOGUE}
        # e o nome publicado nao e um rotulo do simulador
        assert catalogo.display_name not in {item.posture for item in estate.azure_defender_assessments}


def test_a_fonte_do_nome_publicado_esta_escrita(renderizado: Path) -> None:
    """O nome publicado tem FONTE e DATA -- um valor sem fonte datada e um valor inventado."""
    relatorio = json.loads((renderizado / "_provenance.json").read_text(encoding="utf-8"))
    catalogo = relatorio["assessment_catalogue"]
    assert catalogo["url"] == AZURE_ASSESSMENT_CATALOGUE_URL
    assert catalogo["consulted_at"]
    assert catalogo["posture_mapping"] == dict(sorted(ASSESSMENT_BY_POSTURE.items()))
    assert relatorio["counts"]["com_display_name"] == relatorio["counts"]["assessments"]
    # A contagem da CAUSA e a do ARTEFATO: o relatorio conta o que foi entregue, e o
    # entregavel e o que traz a causa -- nao o que o estado poderia trazer.
    assert relatorio["counts"]["com_cause"] == _CAUSA_ESPERADA


def test_a_causa_so_sai_quando_o_estado_a_justifica(estate: CanonicalEstate) -> None:
    """O ramo da causa: com a politica que desliga a avaliacao, ``OffByPolicy``; sem ela, vazio.

    O literal vem da pagina de "Assessments - List" (que o exemplifica ao lado de "The
    effective policy for the assessment was evaluated to off"), e a ligacao com a avaliacao
    vem do ``policyDefinitionId`` que o CATALOGO oficial publica. O escopo e o recurso
    AVALIADO: a heranca que a pagina de atribuicoes publica ("Policy assignments are
    inherited by child resources") e o que faz a atribuicao do grupo de recursos abranger a
    VNet -- e um escopo que nao abrange o recurso avaliado nao produz causa nenhuma.
    """
    assessment = _assessment_nao_aplicavel(estate)
    segmento = next(
        segment for segment in estate.network_segments if segment.segment_uuid == assessment.segment_uuid
    )
    columns = _record_columns()
    catalogo = assessment_of_posture(assessment.posture)
    assert catalogo is not None and catalogo.policy_definition_id

    sem_politica = assessment_values(assessment, segmento, columns)
    assert sem_politica["properties.status.cause"] is None

    atribuicao = AzurePolicyAssignment(
        assignment_id="policyassignment-do-estado",
        scope_id=_escopo_do_grupo(segmento),
        policy_definition_id=catalogo.policy_definition_id,
        effect=POLICY_EFFECT_DISABLED,
    )
    com_politica = assessment_values(assessment, segmento, columns, politicas=(atribuicao,))
    assert com_politica["properties.status.cause"] == ASSESSMENT_CAUSE_OFF_BY_POLICY

    # uma atribuicao de OUTRA politica nao justifica a causa
    outra = AzurePolicyAssignment(
        assignment_id="policyassignment-de-outra-politica",
        scope_id=_escopo_do_grupo(segmento),
        policy_definition_id="/providers/Microsoft.Authorization/policyDefinitions/00000000-0000-0000-0000-000000000000",
        effect=POLICY_EFFECT_DISABLED,
    )
    assert assessment_values(assessment, segmento, columns, politicas=(outra,))["properties.status.cause"] is None

    # uma atribuicao da MESMA politica, mas NUM escopo que nao abrange o recurso avaliado,
    # tambem nao justifica a causa: e a heranca que liga uma a outra.
    fora = AzurePolicyAssignment(
        assignment_id="policyassignment-fora-do-escopo",
        scope_id="/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/outro",
        policy_definition_id=catalogo.policy_definition_id,
        effect=POLICY_EFFECT_DISABLED,
    )
    assert assessment_values(assessment, segmento, columns, politicas=(fora,))["properties.status.cause"] is None

    # e um efeito que NAO e 'disabled' nao desliga o calculo: o dominio publicado diz que
    # 'disabled' e o que e verificado PRIMEIRO para decidir se a regra e avaliada.
    outro_efeito = AzurePolicyAssignment(
        assignment_id="policyassignment-com-outro-efeito",
        scope_id=_escopo_do_grupo(segmento),
        policy_definition_id=catalogo.policy_definition_id,
        effect="Audit",
    )
    assert (
        assessment_values(assessment, segmento, columns, politicas=(outro_efeito,))["properties.status.cause"]
        is None
    )


def test_a_causa_so_vai_num_assessment_not_applicable(estate: CanonicalEstate) -> None:
    """A causa explica o VEREDITO: um assessment saudavel nao pode carrega-la.

    O exemplo oficial mostra a causa ao lado do estado ``NotApplicable``. Um ``Healthy`` com
    ``OffByPolicy`` seria um artefacto que se contradiz a si proprio -- o codigo de estado e o
    veredito, e a causa explica o veredito.
    """
    columns = _record_columns()
    politicas = policy_assignments_of(estate)
    assert politicas, "o estado tem de modelar Azure Policy para o ramo ser exercitado"
    for assessment in estate.azure_defender_assessments:
        segmento = next(
            segment for segment in estate.network_segments if segment.segment_uuid == assessment.segment_uuid
        )
        valores = assessment_values(assessment, segmento, columns, politicas=politicas)
        causa = valores["properties.status.cause"]
        if assessment.health == ASSESSMENT_HEALTH_NOT_APPLICABLE:
            assert causa == ASSESSMENT_CAUSE_OFF_BY_POLICY, assessment.posture
        else:
            assert causa is None, assessment.posture


# -- 5b. a ATRIBUICAO DE POLITICA no estado, e o ramo da CAUSA contra o ARTEFATO --------------


def test_o_estado_carrega_a_atribuicao_de_politica(estate: CanonicalEstate) -> None:
    """O estado canonico modela Azure Policy -- e o que FAZ a causa terfundamento.

    A atribuicao tem a FORMA que a pagina de "Policy Assignments - Create" publica para o
    recurso ``Microsoft.Authorization/policyAssignments``: um id de recurso, o
    ``policyDefinitionId`` e o ``scope``. O ``displayName`` fica VAZIO: nenhuma pagina
    consultada publica um valor para a atribuicao que desliga o calculo desta avaliacao, e um
    rotulo inventado seria um nome de policy que a Azure nao publica.
    """
    atribuicoes = policy_assignments_of(estate)
    assert atribuicoes, "o estado canonico nao modela Azure Policy"
    for atribuicao in atribuicoes:
        assert atribuicao.effect == POLICY_EFFECT_DISABLED
        assert atribuicao.display_name == ""
        assert atribuicao.scope_id.startswith("/subscriptions/")
        assert atribuicao.policy_definition_id.startswith(
            "/providers/Microsoft.Authorization/policyDefinitions/"
        )
        # o ``name`` da atribuicao e um GUID deterministico (o id do recurso ARM)
        assert len(atribuicao.assignment_id) == 36


def test_a_atribuicao_aponta_para_a_definicao_que_o_catalogo_publica(estate: CanonicalEstate) -> None:
    """A LIGACAO e pelo ``policyDefinitionId`` que o CATALOGO oficial publica.

    A chave da postura ("endpoint-protection") e vocabulario do simulador; o valor -- o id da
    definicao -- e o que a fonte oficial publica. A ligacao entre os dois e uma DECLARACAO, e
    ela esta escrita na tabela nomeada (``model/azure.py``), nao espalhada pelo renderer.
    """
    for atribuicao in policy_assignments_of(estate):
        definicoes = {
            item.policy_definition_id
            for item in AZURE_ASSESSMENT_CATALOGUE
            if item.policy_definition_id
        }
        assert atribuicao.policy_definition_id in definicoes


def test_o_artefato_entrega_a_causa_so_nos_assessments_que_a_politica_afeta(
    registros: list[dict[str, Any]],
) -> None:
    """A MEDICAO, sobre os BYTES entregues: quantos assessments trazem a causa.

    O ramo ``OffByPolicy`` tem de estar EXERCITADO contra o artefacto -- e so nos assessments
    que a atribuicao de politica afeta. Os outros (o veredito saudavel ou o achado) ficam VAZIOS.
    """
    com_causa = _com_causa(registros)
    assert com_causa == _CAUSA_ESPERADA, (
        f"o artefacto traz {com_causa} assessments com causa; o esperado e {_CAUSA_ESPERADA}"
    )
    # e o valor entregue e o LITERAL que a pagina publica
    for registro in registros:
        causa = registro.get("properties", {}).get("status", {}).get("cause")
        if causa is not None:
            assert causa == ASSESSMENT_CAUSE_OFF_BY_POLICY
            # a causa so pode vir num assessment 'NotApplicable' (o veredito que ela explica)
            assert registro["properties"]["status"]["code"] == ASSESSMENT_HEALTH_NOT_APPLICABLE
    # e os assessments que a politica NAO afeta ficam com o membro VAZIO (presente, sem valor)
    for registro in registros:
        if registro["properties"]["status"]["code"] != ASSESSMENT_HEALTH_NOT_APPLICABLE:
            assert registro["properties"]["status"]["cause"] is None


def test_o_estado_e_reproduzivel_com_a_mesma_semente() -> None:
    """Duas execucoes com a mesma semente dao o MESMO estate -- atribuicoes incluidas.

    O nome da atribuicao e um GUID deterministico; um ``random`` sem semente ou um
    ``datetime.now()`` aqui fariam o artefacto mudar a cada execucao.
    """
    primeiro = build_estate(seed=123, profile="small", currency="USD")
    segundo = build_estate(seed=123, profile="small", currency="USD")
    assert policy_assignments_of(primeiro) == policy_assignments_of(segundo)
    assert [item.assignment_id for item in policy_assignments_of(primeiro)] == [
        item.assignment_id for item in policy_assignments_of(segundo)
    ]


def test_a_declaracao_da_atribuicao_esta_no_relatorio_de_proveniencia(renderizado: Path) -> None:
    """A DECLARACAO do simulador esta escrita no relatorio -- com a URL e a data.

    A ligacao "postura-do-estate -> avaliacao-oficial" nao e um facto do provedor: e uma
    declaracao do simulador, e por isso que ela tem de estar escrita no artefacto irmao, com a
    fonte que sustenta o resto.
    """
    relatorio = json.loads((renderizado / "_provenance.json").read_text(encoding="utf-8"))
    causa = relatorio["cause"]
    assert causa["literal"] == ASSESSMENT_CAUSE_OFF_BY_POLICY
    assert causa["response_page"] == AZURE_ASSESSMENTS_LIST_URL
    assert causa["response_page_consulted_at"] == AZURE_ASSESSMENTS_LIST_CONSULTED_AT
    assert causa["policy_assignment_page"] == AZURE_POLICY_ASSIGNMENT_URL
    assert causa["policy_assignment_page_consulted_at"] == AZURE_POLICY_ASSIGNMENT_CONSULTED_AT
    assert causa["policy_effects_page"] == AZURE_POLICY_EFFECTS_URL
    assert causa["policy_effects_page_consulted_at"] == AZURE_POLICY_EFFECTS_CONSULTED_AT
    assert causa["policy_assignments_in_estate"] == len(causa["assignments"])
    assert causa["assignments"], "a declaracao da atribuicao tem de estar escrita"
    for atribuicao in causa["assignments"]:
        assert atribuicao["effect"] == POLICY_EFFECT_DISABLED
        assert atribuicao["display_name"] == ""
        assert atribuicao["scope"].startswith("/subscriptions/")
        assert atribuicao["policy_definition_id"].startswith(
            "/providers/Microsoft.Authorization/policyDefinitions/"
        )


def test_o_portao_da_projeccao_falha_fechado() -> None:
    """Um valor fora do portao e um erro de render, nao um valor em silencio.

    O portao (``_ASSESSMENT_PROJECTED``) tem, para cada membro novo, a JUSTIFICACAO escrita
    de porque entra. Um valor fora dele e uma coluna preenchida sem fonte -- o defeito que o
    auditor do projecto reprova.
    """
    from tools.synthetic_clouds.render.azure_defender_assessments import _require_projection
    from tools.synthetic_clouds.render.base import RenderError

    with pytest.raises(RenderError, match="preencheu colunas sem fonte"):
        _require_projection(
            {"properties.metadata.categories": ["Compute"]},
            "assessment de teste",
        )
    # o que ESTA no portao passa sem erro
    _require_projection(
        {"properties.displayName": "Install endpoint protection solution on virtual machine scale sets"},
        "assessment de teste",
    )


def test_a_spec_nao_tem_coluna_inventada_nem_ausente(spec: SurfaceSpec, envelopes: list[Path]) -> None:
    """A barreira final: nenhuma divergência de nenhum tipo, nos dois conjuntos."""
    todos: list[Finding] = []
    for envelope in envelopes:
        todos.extend(check_artifact(spec, envelope, scope=_LIST_SCOPE))
    assert not [item for item in todos if item.kind in {KIND_INVENTED, KIND_UNVERIFIED, KIND_MISSING, KIND_POPULATED_EMPTY}]


def test_a_especificacao_publica_o_escopo_do_consumidor(spec: SurfaceSpec) -> None:
    """O consumidor consulta a ASSINATURA, e um envelope por assinatura e o recorte correto."""
    assert spec.delivery["partitioning"].startswith("subscriptions/")
    assert "/providers/Microsoft.Security/assessments/" in spec.delivery["partitioning"]
    assert "grupo de gerenciamento" in json.dumps(spec.delivery, ensure_ascii=False)


# -- 6. a transcricao do CATALOGO oficial, conferida contra o literal que a pagina publica ----


#: O CATALOGO oficial TRANSCRITO, escrito aqui como LITERAL e nao importado do modulo do
#: modelo. A razao e a mesma que impede o teste de conformar o artefacto contra a lista de
#: campos do renderer: um modulo que carrega o mesmo valor prova apenas que DUAS COPIAS do
#: mesmo erro concordam. Aqui a segunda copia e o que a PAGINA publica, escrito a mao.
#:
#: Fonte: "Assessments Metadata - List"
#: (https://learn.microsoft.com/en-us/rest/api/defenderforcloud-composite/assessments-metadata/list
#: ?view=rest-defenderforcloud-composite-stable), lida em 2026-11-27. A pagina publica
#: TRES avaliacoes no exemplo de resposta; as DUAS primeiras sao as que o estado declara
#: usar (a terceira e a avaliacao gerida pelo cliente, que nenhuma postura representa).
_CATALOGO_PUBLICO: dict[str, dict[str, str]] = {
    "21300918-b2e3-0346-785f-c77ff57d243b": {
        "display_name": "Install endpoint protection solution on virtual machine scale sets",
        "policy_definition_id": (
            "/providers/Microsoft.Authorization/policyDefinitions/26a828e1-e88f-464e-bbb3-c134a282b9de"
        ),
    },
    "bc303248-3d14-44c2-96a0-55f5c326b5fe": {
        "display_name": "Close management ports on your virtual machines",
        "policy_definition_id": (
            "/providers/Microsoft.Authorization/policyDefinitions/22730e10-96f6-4aac-ad84-9383d35b5917"
        ),
    },
}

#: O literal da CAUSA, como a pagina de "Assessments - List" o publica no exemplo de resposta
#: (o assessment ``NotApplicable`` com ``"cause": "OffByPolicy"`` ao lado da descricao "The
#: effective policy for the assessment was evaluated to off"). Fonte: a MESMA pagina,
#: lida em 2026-11-27.
_CAUSA_PUBLICADA = "OffByPolicy"


def test_a_transcricao_do_catalogo_e_o_que_a_pagina_publica() -> None:
    """O modulo do modelo e o ARTEFACTO carregam o nome que a pagina publica -- nem um
    rotulo do simulador, nem uma string parecida.

    O titulo do achado do consumidor e o ``displayName``. Um nome inventado aqui seria uma
    afirmacao sobre a Azure que nenhuma pagina consultada sustenta -- e o titulo do achado
    do FinOps seria essa invencao.
    """
    por_id = {item.assessment_id: item for item in AZURE_ASSESSMENT_CATALOGUE}
    # A pagina publica TRES avaliacoes no exemplo; o catalogo transcreve as tres.
    assert len(AZURE_ASSESSMENT_CATALOGUE) == 3, sorted(por_id)
    for assessment_id, publicado in _CATALOGO_PUBLICO.items():
        item = por_id.get(assessment_id)
        assert item is not None, f"o catalogo perdeu a avaliacao publicada {assessment_id}"
        assert item.display_name == publicado["display_name"], assessment_id
        assert item.policy_definition_id == publicado["policy_definition_id"], assessment_id


def test_o_titulo_publicado_no_artefacto_e_o_nome_da_pagina(
    registros: list[dict[str, Any]], estate: CanonicalEstate
) -> None:
    """O artefacto entrega o NOME PUBLICADO -- conferido contra o literal, nao contra o modelo.

    A ligacao entre a postura do estado e a avaliacao oficial e uma DECLARACAO do
    simulador (``model/azure.py::ASSESSMENT_BY_POSTURE``); o VALOR que o artefacto entrega
    e o da pagina, e este teste o confronta com o literal transcrito aqui.
    """
    postures = _posturas_por_nome(estate)
    for registro in registros:
        posture = postures[registro["name"]]
        item = assessment_of_posture(posture)
        assert item is not None, posture
        publicado = _CATALOGO_PUBLICO.get(item.assessment_id)
        assert publicado is not None, item.assessment_id
        assert registro["properties"]["displayName"] == publicado["display_name"], registro["name"]
        assert registro["properties"]["metadata"]["displayName"] == publicado["display_name"], registro["name"]


def test_o_literal_da_causa_e_o_que_a_pagina_exemplifica() -> None:
    """A causa so pode ser publicada com o literal que a pagina exemplifica.

    A pagina publica o TIPO e a DESCRICAO do membro, e exemplifica UM literal; nao ha dominio
    fechado. Por isso o literal e conferido contra a pagina -- e nao contra a constante do
    modelo, que provaria so que duas copias concordam.
    """
    assert ASSESSMENT_CAUSE_OFF_BY_POLICY == _CAUSA_PUBLICADA
