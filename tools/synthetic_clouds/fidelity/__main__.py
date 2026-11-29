"""CLI de auditoria das especificacoes de export.

Le todas as ``specs/<provider>/*.schema.json``, valida a estrutura e a
evidencia, e imprime um relatorio por superficie. Falha (exit 1) se qualquer
especificacao estiver malformada ou sem comprovacao -- uma spec invalida nao
pode virar codigo.

Uso:
    python -m tools.synthetic_clouds.fidelity            # audita as specs
    python -m tools.synthetic_clouds.fidelity --matrix   # o que falta gerar
    python -m tools.synthetic_clouds.fidelity --golden   # o que falta provar
    python -m tools.synthetic_clouds.fidelity --audit    # renderiza e mede tudo
    python -m tools.synthetic_clouds.fidelity --ready    # aceitacao: specs + golden + entrega
    python -m tools.synthetic_clouds.fidelity --destinations  # onde cada superficie CHEGA
    python -m tools.synthetic_clouds.fidelity --consumers    # o que o CONSUMIDOR le
    python -m tools.synthetic_clouds.fidelity --state IAM # retrospectivo das regras de IAM
"""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path
from typing import Any

from tools.synthetic_clouds.fidelity import matrix, report
from tools.synthetic_clouds.fidelity.audit_renderers import audit, render_report
from tools.synthetic_clouds.fidelity.revision import detect_revision
from tools.synthetic_clouds.fidelity.spec import (
    DEFAULT_SPECS_ROOT,
    SpecError,
    load_all_specs,
    load_spec,
    validate_spec,
)


def _print_revision() -> None:
    """Imprime a revisao medida, junto do resultado (D8).

    A revisao vai na SAIDA, e nao num documento: os numeros por superficie mudam a cada
    commit, e um relatorio sem a revisao que o produziu nao e comparavel com o proximo.
    Ver ``fidelity/revision.py`` para o motivo de cada campo.
    """
    print(f"\n{detect_revision().describe()}")


def _surface_files(root: Path) -> list[Path]:
    if not root.is_dir():
        return []
    return sorted(root.glob("*/*.schema.json"))


def _print_matrix() -> int:
    """Imprime o que ja e gerado, o que falta e o que a documentacao nao sustenta."""
    resumo = matrix.summary()
    rotulos = {
        matrix.STATUS_IMPLEMENTED: "GERADO",
        matrix.STATUS_PENDING: "FALTA",
        matrix.STATUS_BLOCKED: "BLOQUEADO PELA DOC",
    }
    for status in (matrix.STATUS_IMPLEMENTED, matrix.STATUS_PENDING, matrix.STATUS_BLOCKED):
        entradas = matrix.by_status(status)
        print(f"\n=== {rotulos[status]} ({len(entradas)}) ===")
        for coverage in entradas:
            origem = f"  <- {coverage.renderer}" if coverage.renderer else ""
            print(f"  {coverage.surface}{origem}")
            print(f"      {coverage.note}")

    print(
        f"\ngerado={resumo[matrix.STATUS_IMPLEMENTED]}  "
        f"falta={resumo[matrix.STATUS_PENDING]}  "
        f"bloqueado={resumo[matrix.STATUS_BLOCKED]}  "
        f"total={len(matrix.SURFACES)}"
    )
    _report_staleness()
    _report_untyped_required()
    _report_unmapped()
    _print_revision()
    return 0


def _report_staleness() -> None:
    """Mostra onde a matriz contradiz as especificacoes de hoje.

    A logica vive em ``fidelity/report.py`` porque a suite tambem a exige: aqui
    ela e informacao, la e invariante.
    """
    problemas = report.staleness()
    if not problemas:
        print("\nmatriz coerente com as especificacoes.")
        return

    print(f"\nmatriz desatualizada em {len(problemas)} superficie(s):")
    for item in problemas:
        print(f"  ! {item}")


def _report_untyped_required() -> None:
    """Nomeia o residual que faz o auditor acusar `missing` num renderer correto."""
    linhas = report.untyped_required()
    if not linhas:
        print("\nnenhuma coluna obrigatoria sem tipo publicado.")
        return

    print(f"\ncolunas obrigatorias sem tipo publicado (residual da spec, nao do gerador): {len(linhas)}")
    for item in linhas:
        print(f"  - {item}")


def _report_unmapped() -> None:
    """Renderers registrados que nenhuma superficie especificada reivindica."""
    linhas = report.unmapped_renderers()
    if not linhas:
        print("todo renderer registrado tem superficie na matriz.")
        return

    print("\nrenderer sem superficie especificada:")
    for item in linhas:
        print(f"  ! {item}")


def _report_golden_coverage() -> None:
    """Mostra superficie declarada como gerada que nenhum teste confronta.

    A logica vive em ``fidelity/report.py`` porque a suite tambem a exige: aqui
    ela e informacao, la e invariante.
    """
    problemas = report.golden_gaps()
    if not problemas:
        print("\ncobertura golden: toda superficie gerada tem teste que confronta o artefato com a spec.")
        return

    print(f"\ncobertura golden incompleta em {len(problemas)} superficie(s) gerada(s):")
    for item in problemas:
        print(f"  ! {item}")


def _run_state_review(argumento: str) -> int:
    """O diagnostico RETROSPECTIVO de um estado: "o que a tela mostraria hoje?".

    ``--state IAM`` e o unico estado com diagnostico por enquanto, porque as tres regras de
    identidade sao as unicas que passaram de ``INSUFFICIENT_DATA`` por LACUNA DE MODELO -- e
    a lacuna de modelo e a causa que so um retrospectivo consegue fechar, porque nao ha
    veredito nenhum para olhar antes de fechar.
    """
    from tools.synthetic_clouds.fidelity import review

    if argumento.upper() != "IAM":
        print(f"estado sem diagnostico: {argumento!r}. Estados disponiveis: IAM")
        return 1

    from tools.synthetic_clouds.generate.estate_builder import build_estate

    estate = build_estate(seed=123, profile="small", currency="USD")
    diagnosticos = review.diagnose_iam(estate)
    print(review.describe(diagnosticos))

    lacunas = sum(1 for item in diagnosticos if item.current_compliance_type == "INSUFFICIENT_DATA")
    mudancas = sum(1 for item in diagnosticos if item.would_change)
    print(f"\nregras IAM={len(diagnosticos)}  ainda INSUFFICIENT_DATA={lacunas}  mudariam de veredito={mudancas}")
    _print_revision()
    return 1 if lacunas else 0


def _run_audit(argv: list[str]) -> int:
    """Renderiza cada superficie gerada e confronta o artefato com a spec."""
    prefixos = [item for item in argv if not item.startswith("-")]
    with tempfile.TemporaryDirectory(prefix="audit-renderers-") as pasta:
        resultados = audit(work_dir=Path(pasta), only=prefixos or None)
        for linha in render_report(resultados):
            print(linha)

    com_erro = [item for item in resultados if item.error]
    vazias = [item for item in resultados if not item.error and not item.records]
    inventadas = [item for item in resultados if item.invented]
    print(
        f"\nsuperficies={len(resultados)}  com erro={len(com_erro)}  "
        f"sem registro={len(vazias)}  com coluna inventada={len(inventadas)}"
    )
    _print_revision()
    return 1 if com_erro or inventadas else 0


def _spec_problems(root: Path) -> list[str]:
    """Problemas de contrato de TODAS as specs, sem imprimir nada.

    Existe separada de ``main`` para o ``--ready`` poder herdar a mesma checagem:
    um aceitador que confere a entrega mas nao o contrato aceitaria um artefato
    fiel a uma especificacao invalida.
    """
    problemas: list[str] = []
    for path in _surface_files(root):
        try:
            spec = load_spec(path)
        except SpecError as exc:
            problemas.append(str(exc))
            continue
        problemas.extend(validate_spec(spec))
    return problemas


def _run_ready(argv: list[str]) -> int:
    """O veredito unico: contrato das specs, cobertura golden e entrega medida."""
    from tools.synthetic_clouds.fidelity.audit_renderers import readiness

    prefixos = [item for item in argv if not item.startswith("-")]
    problemas = [f"spec: {item}" for item in _spec_problems(DEFAULT_SPECS_ROOT)]
    problemas.extend(f"matriz: {item}" for item in report.staleness())
    problemas.extend(report.golden_gaps())
    with tempfile.TemporaryDirectory(prefix="ready-") as pasta:
        resultados = audit(work_dir=Path(pasta), only=prefixos or None)
        for linha in render_report(resultados):
            print(linha)
        problemas.extend(readiness(resultados))

    print(f"\nsuperficies avaliadas: {len(resultados)}")
    if problemas:
        print(f"IMPEDIMENTOS ({len(problemas)}):")
        for item in problemas:
            print(f"  - {item}")
        _print_revision()
        return 1
    print(
        f"PRONTO: {len(resultados)} superficies com registro, sem coluna inventada e com teste "
        f"que confronta a spec; contrato das specs e da matriz sem problema."
    )
    _print_revision()
    return 0


def _acrescenta_indice(caminho: Path, placar: Any) -> Path | None:
    """Acrescenta a medicao publicada ao ``manifest.jsonl`` do directorio.

    O indice fica ao lado do ``scores.json.gz``: e um log append-only, uma
    linha por medicao, e a ultima linha e a medicao mais recente. Sem o
    indice, o consumidor teria de adivinhar o nome do ficheiro -- e o
    simulador produz uma nota por dia, ao contrario do AWS Emulator, que
    publica uma por release e usa o proprio release como indice.
    """
    from tools.synthetic_clouds.fidelity import manifest
    from tools.synthetic_clouds.fidelity import scores as scores_mod

    try:
        documento = scores_mod.read_scores(caminho)
    except (OSError, ValueError):
        return None

    try:
        superficies = len({u.services[0].split("#")[-1] for u in placar.units})
    except (AttributeError, IndexError):
        superficies = 0

    entrada = manifest.entry_for(caminho, score_document=documento, surfaces=superficies)
    return manifest.append_entry(caminho.parent / manifest.MANIFEST_NAME, entrada)


def _run_scores(argv: list[str]) -> int:
    """Mede o placar de fidelidade e publica o ``scores.json.gz``.

    O placar e uma MEDICAO, nao um portao: ele sai com 0 mesmo quando ha
    falhas, porque o placar existe para public-las. O ``--strict`` e quem
    transforma a medicao em portao -- e ele falha quando alguma unidade falha.

    O padrao do AWS Emulator e o mesmo: o release traz o placar e a lista do
    que ainda nao funciona, lado a lado.
    """
    import tempfile

    from tools.synthetic_clouds.fidelity import scores

    estrito = "--strict" in argv
    destino: Path | None = None
    destino_texto: str | None = None
    for indice, item in enumerate(argv):
        if item == "--out" and indice + 1 < len(argv):
            destino_texto = argv[indice + 1]
            destino = Path(destino_texto)

    # Os prefixos de superficie sao os argumentos que nao sao opcao. O valor de
    # `--out` e o caminho de saida, nao um prefixo -- e a comparacao precisa
    # ser entre as DUAS Strings, porque `Path` nunca e igual a `str`.
    prefixos = [
        item
        for item in argv
        if not item.startswith("-") and item != destino_texto and item != "--out"
    ]

    with tempfile.TemporaryDirectory(prefix="fidelity-scores-") as pasta:
        placar = scores.compute_scores(
            work_dir=Path(pasta),
            only=prefixos or None,
        )

    for linha in scores.scoreboard(placar):
        print(linha)

    if destino is not None:
        caminho = scores.write_scores(placar, destino)
        print(f"\nplacar gravado em {caminho}")
        caminho_indice = _acrescenta_indice(caminho, placar)
        if caminho_indice is not None:
            print(f"índice acrescentado em {caminho_indice}")

    falhas = placar.failures()
    if falhas:
        print(f"\nunidades que falharam ({len(falhas)}):")
        for unit in falhas:
            print(f"  ! {unit.unit_id}: {unit.detail.get('mismatch', '?')}")
    _print_revision()
    return 1 if estrito and falhas else 0


def _run_destinations(argv: list[str]) -> int:
    """Mostra onde cada superficie chega ao consumidor -- e onde nao chega."""
    from tools.synthetic_clouds.fidelity import destinations

    destinos = destinations.load_destinations()
    for linha in destinations.report(destinos):
        print(linha)

    lacunas = destinations.gaps(destinos)
    fora = destinations.out_of_stack(destinos)
    problemas = destinations.undeclared(destinos)

    print(
        f"\nsuperficies={len(destinos)}  publicadas={sum(1 for d in destinos if d.published)}  "
        f"sob_demanda={sum(1 for d in destinos if d.opt_in)}  "
        f"rotas_ao_viva={sum(1 for d in destinos if d.path == destinations.PATH_LIVE_API)}  "
        f"lacunas_de_entrega={len(lacunas)}  fora_da_pilha={len(fora)}"
    )

    if lacunas:
        print(f"\nLACUNAS DE ENTREGA ({len(lacunas)}) -- o destino e uma loja que a pilha tem,")
        print("e nenhum entregador publica nela:")
        for item in lacunas:
            extra = (
                f"  [alternativa ao viva: {item.alternative_live}]"
                if item.alternative_live
                else ""
            )
            print(f"  - {item.surface} -> {item.store}{extra}")

    if fora:
        print(f"\nFORA DA PILHA ({len(fora)}) -- o destino nativo e um servico que o simulador")
        print("nao emula; nao e lacuna de entrega, e limite declarado:")
        for item in fora:
            print(f"  - {item.surface} -> {item.kind}")

    if problemas:
        print(f"\nDESTINOS NAO DECLARADOS ({len(problemas)}):")
        for saida in problemas:
            print(f"  ! {saida}")
        _print_revision()
        return 1

    _print_revision()
    return 0


def _run_consumers(argv: list[str]) -> int:
    """A COLUNA DO CONSUMIDOR: o que o CloudPilot/FinOps le de cada superficie.

    O ``--destinations`` responde "onde a **pilha** entrega"; este responde "o
    **consumidor** le?". Sao duas perguntas com fontes diferentes -- o mapa vem
    do codigo (specs, entregadores, emuladores), o veredito do consumidor vem
    de documentos deste repositorio -- e por isso sao dois comandos, com a
    coluna do consumidor a aparecer **ao lado** do mapa no ``--destinations``.

    E uma MEDICAO, nao um portao: sai com 0 mesmo com furos, porque o que
    interessa e publicar o furo. Uma superficie que ninguem le e uma
    informacao -- e nao um fracasso.
    """
    from tools.synthetic_clouds.fidelity import destinations

    destinos = destinations.load_destinations()
    for linha in destinations.consumers_report(destinos):
        print(linha)

    contagem = destinations.consumer_counts(destinos)
    print(
        f"\nsuperficies={len(destinos)}  "
        f"live_api={contagem[destinations.CONSUMER_LIVE_API]}  "
        f"artifact={contagem[destinations.CONSUMER_ARTIFACT]}  "
        f"sem_leitura={contagem[destinations.CONSUMER_NONE]}  "
        f"ainda_nao_emulado={contagem[destinations.CONSUMER_NOT_EMULATED]}"
    )

    furos = destinations.undeclared_consumers(destinos)
    if furos:
        print(f"\nSUPERFICIES SEM VEREDITO DECLARADO ({len(furos)}):")
        for saida in furos:
            print(f"  ! {saida}")

    _print_revision()
    return 0


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if "--state" in argv:
        restantes = [item for item in argv if item != "--state"]
        if not restantes:
            print("--state exige o estado, ex.: --state IAM")
            return 1
        return _run_state_review(restantes[0])
    if "--matrix" in argv:
        return _print_matrix()
    if "--golden" in argv:
        _report_golden_coverage()
        _print_revision()
        return 0
    if "--scores" in argv:
        return _run_scores([item for item in argv if item != "--scores"])
    if "--destinations" in argv:
        return _run_destinations([item for item in argv if item != "--destinations"])
    if "--consumers" in argv:
        return _run_consumers([item for item in argv if item != "--consumers"])
    if "--ready" in argv:
        return _run_ready([item for item in argv if item != "--ready"])
    if "--audit" in argv:
        return _run_audit([item for item in argv if item != "--audit"])
    root = Path(argv[0]) if argv else DEFAULT_SPECS_ROOT

    files = _surface_files(root)
    if not files:
        print(f"nenhuma especificacao encontrada em {root}")
        return 1

    problems: list[str] = []
    total_columns = 0
    total_generatable = 0
    total_unverified = 0
    total_format_observed = 0

    header = f"{'superficie':<48} {'conj':>4} {'cols':>5} {'gerav':>6} {'obrig':>6} {'n/ver':>6}  status"
    print(header)
    print("-" * len(header))

    for path in files:
        try:
            spec = load_spec(path)
        except SpecError as exc:
            problems.append(str(exc))
            print(f"{path.name:<48} {'-':>4} {'-':>5} {'-':>6} {'-':>6} {'-':>6}  INVALIDA")
            continue

        extra = validate_spec(spec)
        problems.extend(extra)

        columns = len(spec.columns)
        generatable = spec.generatable_count
        required = len(spec.required_names)
        unverified = len(spec.unverified_fields)
        total_columns += columns
        total_generatable += generatable
        total_unverified += unverified
        total_format_observed += sum(
            1 for column in spec.columns if (column.type_source or "") == "format-observed"
        )

        status = "OK" if not extra else "PROBLEMAS"
        print(
            f"{spec.surface:<48} {len(spec.sets):>4} {columns:>5} {generatable:>6} "
            f"{required:>6} {unverified:>6}  {status}"
        )

    print("-" * len(header))
    print(
        f"superficies={len(files)}  colunas={total_columns}  geraVEIS={total_generatable}  "
        f"nao_comprovadas={total_unverified}  problemas={len(problems)}"
    )
    print(
        f"tipo derivado do formato oficial (type_source=format-observed): {total_format_observed}"
    )

    for problem in problems:
        print(f"  ! {problem}")

    _print_revision()

    if problems:
        print("\nVEREDITO: especificacoes invalidas -- corrija antes de gerar codigo")
        return 1

    print("\nVEREDITO: todas as especificacoes estao estruturais e evidenciadas")
    return 0


def all_specs_count(root: Path | None = None) -> int:
    """Quantidade de especificacoes validas (auxiliar para os testes)."""
    return len(load_all_specs(root))


if __name__ == "__main__":
    sys.exit(main())
