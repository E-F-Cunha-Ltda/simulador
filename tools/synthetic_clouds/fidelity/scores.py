"""A nota de fidelidade do simulador, no formato que o AWS Emulator publica.

O AWS Emulator publica, em cada release, um ``scores.json.gz``: um placar de
fidelidade por servico, com as unidades que passaram e as que falharam. O
formato e simples de proposito -- envelope com quatro chaves, uma lista de
unidades, e cada unidade com o que era esperado, o que veio, e em que passo
divergiu -- e e simples o bastante para comparar duas medicoes.

Este modulo produz a **mesma forma** para o simulador-nuvem, para que a
comparacao com o placar da AWS seja direta, e para que duas revisoes deste
repositorio sejam comparaveis entre si.

A escolha do formato nao e decorativa: e o que torna a medicao auditavel por
terceiros. Um placar que so o autor sabe ler e um numero; um placar com as
unidades, o motivo e o passo que falhou e uma evidencia.

O que uma unidade e, aqui, difere do que e la. La, uma unidade e um
**comportamento**: "criar um bucket e entao le-lo devolve o objeto". Aqui, uma
unidade e uma **conferencia**: a spec e valida, o artefato carrega as colunas
documentadas e nenhum campo a mais, ha registro, ha valor nos caminhos
documentados, existe teste golden que confronta o artefato com a spec, e o
destino nativo da superficie chega ao consumidor.

Cada conferencia e uma afirmacao que o motor de fidelidade **ja faz** -- o
auditor, a matriz, o relatorio de cobertura golden e o mapa de destinos. Nada
e medido duas vezes: o placar agrega o que ja foi medido, e nao mede por
conta propria. Uma medicao que se duplica diverge da original, e a divergencia
depois precisa ser investigada, e o placar deixaria de ser a fonte.

O envelope:

.. code-block:: json

    {
      "commit": "dd23ded2",
      "schemaVersion": 1,
      "scoredAt": "2026-11-27T18:42:48.123456+00:00",
      "units": [
        {
          "detail": {"expected": {...}, "actual": {...}, "steps": [...]},
          "kind": "columns",
          "outcome": "pass",
          "services": ["synthetic.aws#aws/bcm-data-exports-cur2"],
          "unitId": "aws-bcm-data-exports-cur2-columns"
        }
      ]
    }

O prefixo ``synthetic.`` no nome do servico e deliberado: o nome do servico
do AWS Emulator e o namespace do modelo Smithy (``com.amazonaws.ec2#AmazonEC2``)
e o nosso nao tem equivalente, porque nao ha modelo. Usar o mesmo formato sem
o prefixo faria o arquivo parecer uma medicao da AWS quando nao e.
"""

from __future__ import annotations

import gzip
import json
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from tools.synthetic_clouds.fidelity import matrix, report
from tools.synthetic_clouds.fidelity.audit_renderers import SurfaceAudit, audit
from tools.synthetic_clouds.fidelity.destinations import (
    PATH_ARTIFACT,
    PATH_LIVE_API,
    PATH_OUT_OF_STACK,
    load_destinations,
)
from tools.synthetic_clouds.fidelity.revision import detect_revision
from tools.synthetic_clouds.fidelity.spec import (
    DEFAULT_SPECS_ROOT,
    SpecError,
    load_spec,
    validate_spec,
)

#: O envelope do AWS Emulator usa ``schemaVersion`` 1. O nosso tem o mesmo
#: formato e a mesma semantica: um campo novo entra com a versao subindo.
SCHEMA_VERSION = 1

OUTCOME_PASS = "pass"  # noqa: S105 - o valor do placar, nao uma senha
OUTCOME_FAIL = "fail"
OUTCOME_SKIPPED = "skipped"

#: Asurem que compoem uma unidade.
KIND_SPEC = "spec"
KIND_COVERAGE = "coverage"
KIND_COLUMNS = "columns"
KIND_RECORDS = "records"
KIND_VALUES = "values"
KIND_GOLDEN = "golden"
KIND_DELIVERY = "delivery"

#: A ordem em que as conferencias aparecem no placar. A ordem e fixa porque o
#: placar e comparado entre revisoes: uma superficie que falha na primeira
#: conferencia e a mesma, com o mesmo passo, em qualquer execucao.
KINDS = (
    KIND_SPEC,
    KIND_COVERAGE,
    KIND_COLUMNS,
    KIND_RECORDS,
    KIND_VALUES,
    KIND_GOLDEN,
    KIND_DELIVERY,
)


@dataclass(frozen=True, slots=True)
class Unit:
    """Uma conferencia medida sobre uma superficie."""

    unit_id: str
    kind: str
    outcome: str
    services: tuple[str, ...]
    detail: dict[str, Any]

    def to_json(self) -> dict[str, Any]:
        detail = dict(self.detail)
        if self.outcome != OUTCOME_FAIL:
            # O AWS Emulator so carrega o campo ``mismatch`` quando a unidade
            # falha; mantem o arquivo compativel sem carregar chaves vazias.
            detail.pop("mismatch", None)
        return {
            "detail": detail,
            "kind": self.kind,
            "outcome": self.outcome,
            "services": list(self.services),
            "unitId": self.unit_id,
        }


@dataclass(frozen=True, slots=True)
class Score:
    """O placar completo, no envelope do AWS Emulator."""

    commit: str
    scored_at: str
    units: tuple[Unit, ...]

    def to_json(self) -> dict[str, Any]:
        return {
            "commit": self.commit,
            "schemaVersion": SCHEMA_VERSION,
            "scoredAt": self.scored_at,
            "units": [unit.to_json() for unit in self.units],
        }

    def by_service(self) -> dict[str, list[Unit]]:
        """Unidades agrupadas pelo servico, como o placar da AWS e agrupado.

        O agrupamento e por servico, nao por superficie: e o que permite
        comparar o placar de uma superficie nossa com o placar de um servico
        da AWS, que e a unica comparacao que interessa.
        """
        agrupado: dict[str, list[Unit]] = {}
        for unit in self.units:
            for servico in unit.services:
                agrupado.setdefault(servico, []).append(unit)
        return agrupado

    @staticmethod
    def rate(units: Sequence[Unit]) -> float:
        """Percentual de Approval nas unidades que contam.

        Uma unidade ``skipped`` nao conta nem a favor nem contra: ela nao foi
        medida. Uma superficie bloqueada pela documentacao tem todas as suas
        unidades puladas, e nao pode virar 0% -- seria uma medida de uma coisa
        que o projeto decidiu nao fazer.
        """
        contadas = [unit for unit in units if unit.outcome != OUTCOME_SKIPPED]
        if not contadas:
            return 100.0
        aprovadas = sum(1 for unit in contadas if unit.outcome == OUTCOME_PASS)
        return aprovadas / len(contadas) * 100.0

    def failures(self) -> tuple[Unit, ...]:
        return tuple(unit for unit in self.units if unit.outcome == OUTCOME_FAIL)


def _slug(surface: str) -> str:
    return surface.replace("/", "-").replace("_", "-")


def _service(provider: str, surface: str) -> str:
    return f"synthetic.{provider}#{surface}"


def _unit(
    surface: str,
    provider: str,
    kind: str,
    outcome: str,
    *,
    expected: Any,
    actual: Any,
    steps: list[dict[str, Any]] | None = None,
    mismatch: str | None = None,
    services: Sequence[str] | None = None,
) -> Unit:
    detail: dict[str, Any] = {"expected": expected, "actual": actual}
    if steps is not None:
        detail["steps"] = steps
        detail["totalSteps"] = len(steps)
    if mismatch:
        detail["mismatch"] = mismatch
    return Unit(
        unit_id=f"{_slug(surface)}-{kind}",
        kind=kind,
        outcome=outcome,
        services=tuple(services or (_service(provider, surface),)),
        detail=detail,
    )


def _step(key: str, outcome: str, detail: str = "") -> dict[str, Any]:
    step: dict[str, Any] = {"key": key, "outcome": outcome}
    if detail:
        step["detail"] = detail
    return step


def _spec_unit(surface: str, provider: str, problems: Sequence[str]) -> Unit:
    return _unit(
        surface,
        provider,
        KIND_SPEC,
        OUTCOME_PASS if not problems else OUTCOME_FAIL,
        expected="spec valida: toda coluna com evidencia, tipo e URL oficial",
        actual={"problems": list(problems)},
        steps=[_step("validate_spec", OUTCOME_PASS if not problems else OUTCOME_FAIL, "; ".join(problems))],
        mismatch="spec" if problems else None,
    )


def _coverage_unit(surface: str, provider: str, status: str, nota: str) -> Unit:
    if status == matrix.STATUS_BLOCKED:
        return _unit(
            surface,
            provider,
            KIND_COVERAGE,
            OUTCOME_SKIPPED,
            expected="renderer que produz o artefato conferivel contra a spec",
            actual={"status": status, "note": nota},
            steps=[_step("coverage", OUTCOME_SKIPPED, nota)],
        )
    passou = status == matrix.STATUS_IMPLEMENTED
    return _unit(
        surface,
        provider,
        KIND_COVERAGE,
        OUTCOME_PASS if passou else OUTCOME_FAIL,
        expected="renderer que produz o artefato conferivel contra a spec",
        actual={"status": status, "note": nota},
        steps=[_step("coverage", OUTCOME_PASS if passou else OUTCOME_FAIL, nota)],
        mismatch=None if passou else "coverage",
    )


def _columns_unit(surface: str, provider: str, item: SurfaceAudit | None, spec: Any) -> Unit:
    """A regra inviolavel: nenhuma coluna fora de qualquer spec.

    A verificacao de **presenca** -- toda coluna documentada aparece no
    artefato -- NAO entra como veredito aqui, e a razao e concreta: o
    proprio auditor declara que uma parte da contagem pode ser POSICIONAL e
    nao ausencia real. Acontece no NSG da Azure, em que a spec modela as treze
    posicoes do ``flowTuples`` como caminhos proprios e o artefato entrega o
    campo como uma string separada por virgula; acontece nos flow logs da
    Azure, cujas colunas sao caminhos aninhados que a extracao de nomes de
    topo nao ve; acontece no FOCUS do GCP, cujas colunas aninhadas
    (``service.id``, ``sku.description``) aparecem sob o nome do pai.

    Transformar essa ambiguidade em 0 ou 1 faria o placar mentir: ele diria
    que o renderer falhou num caso em que o renderer esta obeying the
    contract. A conferencia autoritativa de presenca continua sendo o teste
    golden, que confronta o artefato com a spec arquivo a arquivo -- e que
    passa.

    A presenca por conjunto e PUBLICADA no detalhe, com a ressalva: e uma
    medida honesta, ambigua por natureza, e ambigua precisa ser dita.
    """
    if item is None:
        return _unit(
            surface,
            provider,
            KIND_COLUMNS,
            OUTCOME_SKIPPED,
            expected="nenhuma coluna fora de qualquer spec",
            actual={"reason": "a superficie nao foi renderizada"},
            steps=[_step("render", OUTCOME_SKIPPED)],
        )
    if item.error:
        return _unit(
            surface,
            provider,
            KIND_COLUMNS,
            OUTCOME_FAIL,
            expected="nenhuma coluna fora de qualquer spec",
            actual={"error": item.error},
            steps=[_step("render", OUTCOME_FAIL, item.error)],
            mismatch="render",
        )
    inventadas = list(item.invented)
    return _unit(
        surface,
        provider,
        KIND_COLUMNS,
        OUTCOME_PASS if not inventadas else OUTCOME_FAIL,
        expected="nenhuma coluna fora de qualquer spec",
        actual={
            "invented": inventadas,
            "presence": [
                {"conjunto": c, "presentes": p, "total": t} for c, p, t in item.per_set
            ],
            "presence_note": (
                "a presenca por conjunto e informativa: uma parte da contagem pode ser "
                "posicional, e nao ausencia real. A conferencia autoritativa de presenca "
                "e o teste golden, que confronta o artefato com a spec."
            ),
        },
        steps=[
            _step("render", OUTCOME_PASS),
            _step("columns", OUTCOME_PASS if not inventadas else OUTCOME_FAIL, ", ".join(inventadas)),
        ],
        mismatch="columns" if inventadas else None,
    )


def _records_unit(surface: str, provider: str, item: SurfaceAudit | None) -> Unit:
    if item is None or item.error:
        return _unit(
            surface,
            provider,
            KIND_RECORDS,
            OUTCOME_SKIPPED,
            expected="artefato com ao menos um registro",
            actual={"reason": "a superficie nao foi renderizada"},
            steps=[_step("render", OUTCOME_SKIPPED)],
        )
    passou = item.records > 0
    return _unit(
        surface,
        provider,
        KIND_RECORDS,
        OUTCOME_PASS if passou else OUTCOME_FAIL,
        expected="artefato com ao menos um registro",
        actual={"records": item.records, "artifacts": item.artifacts},
        steps=[_step("records", OUTCOME_PASS if passou else OUTCOME_FAIL, f"{item.records} registro(s)")],
        mismatch=None if passou else "records",
    )


def _values_unit(surface: str, provider: str, item: SurfaceAudit | None) -> Unit:
    if item is None or item.error:
        return _unit(
            surface,
            provider,
            KIND_VALUES,
            OUTCOME_SKIPPED,
            expected="valor em ao menos um caminho que a spec enumera",
            actual={"reason": "a superficie nao foi renderizada"},
            steps=[_step("render", OUTCOME_SKIPPED)],
        )
    passou = item.documented > 0
    return _unit(
        surface,
        provider,
        KIND_VALUES,
        OUTCOME_PASS if passou else OUTCOME_FAIL,
        expected="valor em ao menos um caminho que a spec enumera",
        actual={
            "documented_paths": item.documented,
            "populated_top_level": item.populated,
            "required_empty": list(item.required_empty),
        },
        steps=[_step("values", OUTCOME_PASS if passou else OUTCOME_FAIL, f"{item.documented} caminho(s) com valor")],
        mismatch=None if passou else "values",
    )


def _golden_unit(surface: str, provider: str, coberta: bool | None, motivo: str) -> Unit:
    if coberta is None:
        return _unit(
            surface,
            provider,
            KIND_GOLDEN,
            OUTCOME_SKIPPED,
            expected="teste que confronta o artefato com a spec",
            actual={"reason": "a superficie nao e gerada"},
            steps=[_step("golden", OUTCOME_SKIPPED, "a superficie nao e gerada")],
        )
    return _unit(
        surface,
        provider,
        KIND_GOLDEN,
        OUTCOME_PASS if coberta else OUTCOME_FAIL,
        expected="teste que confronta o artefato com a spec",
        actual={"covered": coberta, "detail": motivo},
        steps=[_step("golden", OUTCOME_PASS if coberta else OUTCOME_FAIL, motivo)],
        mismatch=None if coberta else "golden",
    )


def _delivery_unit(surface: str, provider: str, destino: Any) -> Unit:
    if destino.path == PATH_LIVE_API:
        return _unit(
            surface,
            provider,
            KIND_DELIVERY,
            OUTCOME_PASS,
            expected="o consumidor alcanca a superficie",
            actual={"path": destino.path, "route": destino.describe()},
            steps=[_step("delivery", OUTCOME_PASS, destino.describe())],
        )
    if destino.path == PATH_OUT_OF_STACK:
        return _unit(
            surface,
            provider,
            KIND_DELIVERY,
            OUTCOME_SKIPPED,
            expected="o consumidor alcanca a superficie",
            actual={"path": destino.path, "detail": destino.note},
            steps=[_step("delivery", OUTCOME_SKIPPED, destino.note)],
        )
    if destino.blocked:
        return _unit(
            surface,
            provider,
            KIND_DELIVERY,
            OUTCOME_SKIPPED,
            expected="o consumidor alcanca a superficie",
            actual={"path": destino.path, "detail": "bloqueada pela documentacao: nao ha artefato"},
            steps=[_step("delivery", OUTCOME_SKIPPED, "bloqueada pela documentacao")],
        )
    if destino.opt_in:
        return _unit(
            surface,
            provider,
            KIND_DELIVERY,
            OUTCOME_SKIPPED,
            expected="o consumidor alcanca a superficie",
            actual={"path": destino.path, "store": destino.store, "opt_in": True},
            steps=[_step("delivery", OUTCOME_SKIPPED, "sob demanda: sem leitor, fora da entrega diaria")],
        )
    if destino.published:
        return _unit(
            surface,
            provider,
            KIND_DELIVERY,
            OUTCOME_PASS,
            expected="o consumidor alcanca a superficie",
            actual={"path": destino.path, "store": destino.store, "published": True},
            steps=[_step("delivery", OUTCOME_PASS, f"publicada em {destino.store}")],
        )
    detalhe = f"destino {destino.store} nao publicado por nenhum entregador"
    if destino.alternative_live:
        detalhe += f"; alternativa ao viva: {destino.alternative_live}"
    return _unit(
        surface,
        provider,
        KIND_DELIVERY,
        OUTCOME_FAIL,
        expected="o consumidor alcanca a superficie",
        actual={"path": destino.path, "store": destino.store, "published": False},
        steps=[_step("delivery", OUTCOME_FAIL, detalhe)],
        mismatch="delivery",
        services=(_service(provider, surface), _service(provider, destino.alternative_live))
        if destino.alternative_live
        else None,
    )


def compute_scores(
    *,
    work_dir: Path,
    only: Iterable[str] | None = None,
    specs_root: Path | None = None,
    scored_at: str | None = None,
) -> Score:
    """Mede o placar completo.

    ``scored_at`` e injetavel para que a suite possa provar que o placar e
    reproduzivel -- um placar com dois carimbos de tempo diferentes nao e
    compativel com o outro.
    """
    root = specs_root or DEFAULT_SPECS_ROOT
    filtro = tuple(only) if only else None

    auditoria = audit(work_dir=work_dir, only=filtro)
    por_superficie = {item.surface: item for item in auditoria}

    destinos = {item.surface: item for item in load_destinations(root)}
    golden = report.golden_coverage(specs_root=root)

    unidades: list[Unit] = []
    for coverage in matrix.SURFACES:
        if filtro and not coverage.surface.startswith(filtro):
            continue
        provider = coverage.surface.split("/")[0]
        auditor = por_superficie.get(coverage.surface)

        try:
            spec = load_spec(root / f"{coverage.surface}.schema.json")
            problemas = validate_spec(spec)
        except SpecError as exc:
            problemas = [str(exc)]

        destino = destinos.get(coverage.surface)
        if destino is None:
            destino = _sem_destino(coverage.surface, provider)

        unidades.extend(
            (
                _spec_unit(coverage.surface, provider, problemas),
                _coverage_unit(coverage.surface, provider, coverage.status, coverage.note),
                _columns_unit(coverage.surface, provider, auditor, spec),
                _records_unit(coverage.surface, provider, auditor),
                _values_unit(coverage.surface, provider, auditor),
                _golden_unit(
                    coverage.surface,
                    provider,
                    golden.get(coverage.surface, (None, ""))[0]
                    if coverage.status == matrix.STATUS_IMPLEMENTED
                    else None,
                    golden.get(coverage.surface, (None, ""))[1],
                ),
                _delivery_unit(coverage.surface, provider, destino),
            )
        )

    return Score(
        commit=detect_revision().commit,
        scored_at=scored_at or datetime.now(UTC).isoformat(),
        units=tuple(unidades),
    )


def _sem_destino(surface: str, provider: str) -> Any:
    """Um destino provisorio para uma superficie sem mapa.

    Nao deveria acontecer: ``destinations.undeclared`` e o que denuncia. Mas
    o placar nao pode quebrar por causa de uma superficie recem-adicionada --
    ela aparece como falha de entrega, que e a leitura honesta.
    """
    from tools.synthetic_clouds.fidelity.destinations import Destination

    return Destination(
        surface=surface,
        provider=provider,
        kind="",
        path=PATH_ARTIFACT,
        store=None,
        path_template=None,
        format=None,
        source_url=None,
        published=False,
        blocked=False,
        note="destino nao declarado",
    )


def write_scores(score: Score, path: Path) -> Path:
    """Grava o placar em ``scores.json.gz``, no formato do AWS Emulator."""
    path.parent.mkdir(parents=True, exist_ok=True)
    bruto = json.dumps(score.to_json(), ensure_ascii=False, indent=2, sort_keys=True).encode("utf-8")
    with gzip.open(path, "wb") as handle:
        handle.write(bruto)
    return path


def read_scores(path: Path) -> dict[str, Any]:
    """Le o placar de um ``scores.json.gz``."""
    with gzip.open(path, "rt", encoding="utf-8") as handle:
        carregado: dict[str, Any] = json.load(handle)
        return carregado


def scoreboard(score: Score) -> list[str]:
    """O placar em texto: geral, por provedor e por superficie."""
    linhas: list[str] = []
    geral = score.units
    contadas = [unit for unit in geral if unit.outcome != OUTCOME_SKIPPED]
    aprovadas = sum(1 for unit in contadas if unit.outcome == OUTCOME_PASS)
    puladas = sum(1 for unit in geral if unit.outcome == OUTCOME_SKIPPED)
    falhadas = len(contadas) - aprovadas
    linhas.append(
        f"nota de fidelidade  revisao={score.commit}  medido em {score.scored_at}"
    )
    linhas.append(
        f"unidades={len(geral)}  contadas={len(contadas)}  "
        f"passou={aprovadas}  falhou={falhadas}  "
        f"pulado={puladas}  "
        f"nota={Score.rate(geral):.2f}%"
    )
    linhas.append("")

    provedores = sorted({unit.services[0].split("#")[0].split(".")[-1] for unit in geral})
    linhas.append(f"{'provedor':<12} {'unidades':>8} {'nota':>8}")
    linhas.append("-" * 30)
    for provedor in provedores:
        do_provedor = [
            unit for unit in geral if unit.services[0].split("#")[0].split(".")[-1] == provedor
        ]
        linhas.append(f"{provedor:<12} {len(do_provedor):>8} {Score.rate(do_provedor):>7.2f}%")
    linhas.append("")

    linhas.append(f"{'superficie':<52} {'unidades':>8} {'nota':>8}  falhas")
    linhas.append("-" * 96)
    agrupado = score.by_service()
    for servico in sorted(agrupado):
        superficie = servico.split("#", 1)[1]
        unidades = agrupado[servico]
        falhas = [unit.kind for unit in unidades if unit.outcome == OUTCOME_FAIL]
        marca = ", ".join(falhas) if falhas else "-"
        linhas.append(f"{superficie:<52} {len(unidades):>8} {Score.rate(unidades):>7.2f}%  {marca}")
    return linhas


__all__ = [
    "KIND_COLUMNS",
    "KIND_COVERAGE",
    "KIND_DELIVERY",
    "KIND_GOLDEN",
    "KIND_RECORDS",
    "KIND_SPEC",
    "KIND_VALUES",
    "KINDS",
    "OUTCOME_FAIL",
    "OUTCOME_PASS",
    "OUTCOME_SKIPPED",
    "SCHEMA_VERSION",
    "Score",
    "Unit",
    "compute_scores",
    "read_scores",
    "scoreboard",
    "write_scores",
]
