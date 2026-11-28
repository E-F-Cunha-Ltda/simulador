"""O placar de fidelidade, no formato que o AWS Emulator publica.

O placar e uma MEDICAO, nao um portao. Por isso os testes aqui nao exigem que
ele passe: exigem que ele seja **exato** sobre o que mede, e **honesto** sobre
o que nao mede.

A distincao que os testes protegem e a que mais importa: uma superficie
bloqueada pela documentacao tem todas as suas unidades PULADAS, e nao 0%. Um
placar que contasse a recusa como falha diria que o projeto falhou num lugar
onde ele decidiu, com razao, nao fazer.
"""

from __future__ import annotations

import gzip
import json
from pathlib import Path

from tools.synthetic_clouds.fidelity import matrix, scores
from tools.synthetic_clouds.fidelity.destinations import load_destinations
from tools.synthetic_clouds.fidelity.spec import DEFAULT_SPECS_ROOT


def _placar_de_subset(subset: tuple[str, ...]) -> scores.Score:
    return scores.compute_scores(
        work_dir=Path(".tmp") / "scores-test",
        only=subset,
        scored_at="2026-11-27T00:00:00+00:00",
    )


def test_o_envelope_tem_a_mesma_forma_do_aws_emulator() -> None:
    """O envelope e o contrato com o placar da AWS: quatro chaves, e nada mais."""
    placar = _placar_de_subset(("aws/s3",))
    envelope = placar.to_json()

    assert set(envelope) == {"commit", "schemaVersion", "scoredAt", "units"}
    assert envelope["schemaVersion"] == scores.SCHEMA_VERSION
    assert envelope["scoredAt"] == "2026-11-27T00:00:00+00:00"
    assert envelope["commit"]


def test_cada_unidade_tem_a_forma_do_aws_emulator() -> None:
    placar = _placar_de_subset(("aws/s3",))

    for unit in placar.units:
        carga = unit.to_json()
        assert set(carga) == {"detail", "kind", "outcome", "services", "unitId"}
        assert carga["outcome"] in {scores.OUTCOME_PASS, scores.OUTCOME_FAIL, scores.OUTCOME_SKIPPED}
        assert carga["kind"] in scores.KINDS
        assert carga["unitId"]
        assert carga["services"], "uma unidade sem servico nao pode ser agrupada"


def test_o_placar_grava_e_le_o_arquivo_comprimido() -> None:
    placar = _placar_de_subset(("aws/s3",))
    destino = Path(".tmp/scores-teste/scores.json.gz")

    caminho = scores.write_scores(placar, destino)
    assert caminho.exists()

    lido = scores.read_scores(caminho)
    assert lido["schemaVersion"] == scores.SCHEMA_VERSION
    assert len(lido["units"]) == len(placar.units)
    with gzip.open(caminho, "rt", encoding="utf-8") as handle:
        assert json.load(handle)["commit"] == placar.commit


def test_o_grupo_por_servico_permite_comparar_com_o_placar_da_aws() -> None:
    """O agrupamento e por SERVICO, com prefixo que nao se confunde com o da AWS."""
    placar = _placar_de_subset(("aws/s3",))
    agrupado = placar.by_service()

    assert agrupado
    for servico in agrupado:
        assert servico.startswith("synthetic."), (
            f"{servico}: o prefixo 'synthetic.' impede que o arquivo pareca uma "
            "medicao da AWS, que usa o namespace do modelo Smithy"
        )


def test_uma_superficie_bloqueada_e_pulada_e_nao_reprovada() -> None:
    """A recusa deliberada nao vira 0%: ela vira pulada."""
    placar = _placar_de_subset(("gcp/container-clusters",))
    bloqueadas = [
        coverage
        for coverage in matrix.SURFACES
        if coverage.surface.startswith("gcp/container-clusters")
        and coverage.status == matrix.STATUS_BLOCKED
    ]
    if not bloqueadas:
        return

    unidades = [unit for unit in placar.units if unit.kind == scores.KIND_COVERAGE]
    assert unidades
    for unit in unidades:
        assert unit.outcome == scores.OUTCOME_SKIPPED, (
            f"{unit.unit_id}: superficie bloqueada pela documentacao foi marcada "
            f"como {unit.outcome!r}; o esperado e 'skipped'"
        )


def test_a_nota_ignora_unidades_puladas() -> None:
    """Uma unidade pulada nao conta nem a favor nem contra."""
    do_aws = scores.Score(
        commit="x",
        scored_at="t",
        units=(
            scores.Unit("a", "spec", scores.OUTCOME_PASS, ("synthetic.aws#a",), {}),
            scores.Unit("b", "spec", scores.OUTCOME_FAIL, ("synthetic.aws#b",), {}),
        ),
    )
    com_pulado = scores.Score(
        commit="x",
        scored_at="t",
        units=(
            scores.Unit("a", "spec", scores.OUTCOME_PASS, ("synthetic.aws#a",), {}),
            scores.Unit("b", "spec", scores.OUTCOME_FAIL, ("synthetic.aws#b",), {}),
            scores.Unit("c", "spec", scores.OUTCOME_SKIPPED, ("synthetic.aws#c",), {}),
        ),
    )

    assert scores.Score.rate(do_aws.units) == 50.0
    assert scores.Score.rate(com_pulado.units) == 50.0


def test_a_conferencia_de_colunas_nao_acusa_recusa_declarada() -> None:
    """Coluna `unverified` NAO e um campo do artefato.

    O conjunto `regional-access-block-configuration` do
    `s3-get-public-access-block` tem oito colunas, todas nao comprovadas. O
    renderer que as omite esta obeying the contract. Contar a ausencia delas
    como falha acusaria um renderer correto -- que foi o que aconteceu na
    primeira versao deste placar.
    """
    from tools.synthetic_clouds.fidelity.spec import load_spec

    spec = load_spec(DEFAULT_SPECS_ROOT / "aws" / "s3-get-public-access-block.schema.json")
    nao_comprovadas = {
        column.name
        for conjunto in spec.sets
        for column in conjunto.columns
        if not column.has_contract
    }
    assert nao_comprovadas, "o caso de teste precisa de colunas nao contratadas"

    # O conjunto inteiro e nao comprovado: nenhuma das 8 e do artefato. A
    # conferencia de colunas nao pode acusar a ausencia delas.
    placar = scores.compute_scores(
        work_dir=Path(".tmp/scores-test"),
        only=("aws/s3-get-public-access-block",),
        scored_at="2026-11-27T00:00:00+00:00",
    )
    unidades = [u for u in placar.units if u.kind == scores.KIND_COLUMNS]
    assert unidades
    for unidade in unidades:
        assert unidade.outcome == scores.OUTCOME_PASS, (
            f"{unidade.unit_id}: acusou coluna fora da spec onde o conjunto e "
            "inteiramente nao comprovado"
        )
        assert not unidade.detail["actual"]["invented"]


def test_o_marcador_de_falha_aparece_so_quando_a_unidade_falha() -> None:
    """O AWS Emulator so carrega `mismatch` quando a unidade falha."""
    passou = scores.Unit("a", "spec", scores.OUTCOME_PASS, ("synthetic.aws#a",), {"mismatch": "x"})
    falhou = scores.Unit("b", "spec", scores.OUTCOME_FAIL, ("synthetic.aws#b",), {"mismatch": "x"})

    assert "mismatch" not in passou.to_json()["detail"]
    assert "mismatch" in falhou.to_json()["detail"]


def test_a_conferencia_de_entrega_reproduz_o_mapa_de_destinos() -> None:
    """A unidade de entrega tem que concordar com o mapa, e nao com uma copia."""
    placar = _placar_de_subset(("aws/",))
    destinos = {item.surface: item for item in load_destinations()}

    conferidas = 0
    for unit in placar.units:
        if unit.kind != scores.KIND_DELIVERY:
            continue
        # O servico carrega a superficie; nao e preciso remontar o id.
        superficie = unit.services[0].split("#", 1)[1]
        candidato = destinos[superficie]
        conferidas += 1

        if candidato.is_gap:
            assert unit.outcome == scores.OUTCOME_FAIL, (
                f"{superficie}: lacuna de entrega medida como {unit.outcome!r}"
            )
        elif candidato.published:
            assert unit.outcome == scores.OUTCOME_PASS, (
                f"{superficie}: publicada medida como {unit.outcome!r}"
            )

    assert conferidas, "nenhuma unidade de entrega conferida -- o teste nao provou nada"


def test_o_placar_nao_inventa_coluna_inventada() -> None:
    """O placar nao pode acusar coluna inventada onde o auditor nao acusa."""
    placar = _placar_de_subset(("aws/s3",))

    for unit in placar.units:
        if unit.kind != scores.KIND_COLUMNS:
            continue
        if unit.outcome != scores.OUTCOME_FAIL:
            continue
        inventadas = unit.detail.get("actual", {}).get("invented") or []
        assert not inventadas, (
            f"{unit.unit_id}: o placar acusa coluna inventada {inventadas}, mas o "
            "auditor nao acusa nenhuma -- as duas medicoes divergiram"
        )


def test_a_pontuacao_e_reproduzivel_com_o_mesmo_carimbo() -> None:
    """Duas execucoes com o mesmo `scored_at` dao o mesmo placar."""
    primeiro = _placar_de_subset(("aws/s3",))
    segundo = _placar_de_subset(("aws/s3",))

    assert primeiro.to_json()["units"] == segundo.to_json()["units"]


def test_o_envelope_e_compativel_com_o_do_aws_emulator() -> None:
    """O envelope precisa bater com o que o AWS Emulator publica.

    O AWS Emulator publica, por release, um ``scores.json.gz`` com o envelope
    ``{commit, schemaVersion, scoredAt, units}``, e cada unidade com
    ``{detail, kind, outcome, services, unitId}``. A compatibilidade do
    ENVELOPE e o que permite ler os dois arquivos com o mesmo leitor e
    comparar sem passo de traducao.

    O ``kind`` e especifico de cada projeto -- o AWS Emulator mede
    comportamento e wire, o simulador mede as sete conferencias do contrato --
    e nao precisa bater. O que precisa bater sao as chaves, os tipos e o
    conjunto de desfechos.
    """
    placar = _placar_de_subset(("aws/s3",))
    envelope = placar.to_json()

    # As chaves de topo do AWS Emulator, release v1.0.665 (2026-11-27).
    assert set(envelope) == {"commit", "schemaVersion", "scoredAt", "units"}
    assert envelope["schemaVersion"] == 1

    unidade = envelope["units"][0]
    assert set(unidade) == {"detail", "kind", "outcome", "services", "unitId"}
    assert isinstance(unidade["services"], list)
    assert isinstance(unidade["detail"], dict)

    # Os tres desfechos que o AWS Emulator usa.
    assert {unit.outcome for unit in placar.units} <= {
        scores.OUTCOME_PASS,
        scores.OUTCOME_FAIL,
        scores.OUTCOME_SKIPPED,
    }
