"""A matriz de cobertura do CloudPilot (``docs/COBERTURA-CLOUDPILOT*.md``) nao diverge da tabela.

Confere as duas pontas de cada leitura declarada em ``fidelity/cloudpilot_reads.py``:

* o lado do **Simulador**: o arquivo citado existe, e o token (rota/acao) aparece nele;
* o lado do **CloudPilot** (somente leitura): o ``arquivo:linha`` contem o simbolo citado.
  Sem o repositorio, o teste e pulado. Nada e escrito la.

E confere o documento: ids, estados e contagens iguais nas duas linguas.
"""
from __future__ import annotations

import os
import re
from pathlib import Path

import pytest

from tools.synthetic_clouds.fidelity import cloudpilot_reads as reads

REPO = Path(__file__).resolve().parents[3]
CLOUDPILOT_ROOT = Path(os.environ.get("CLOUDPILOT_ROOT", r"D:\Projetos\cloudpilot-deploy"))
DOCS = (REPO / "docs" / "COBERTURA-CLOUDPILOT.md", REPO / "docs" / "COBERTURA-CLOUDPILOT.en.md")
_COUNTS_RE = re.compile(r"<!-- counts: covered=(\d+) partial=(\d+) missing=(\d+) not-needed=(\d+) total=(\d+) -->")
_FORMS_RE = re.compile(r"<!-- forms: strict=(\d+) broad=(\d+) generated=(\d+) -->")
_FORM_STRICT_RE = re.compile(r"<form|useForm\(|<Form")
_FORM_BROAD_RE = re.compile(r"<input|<select|<textarea|onSubmit|FormCard|FormField|<Input|<Select|<Textarea")
_NON_FORM_FILE_RE = re.compile(r"\.(test|spec|stories)\.")


def _doc_rows(doc: Path) -> dict[str, str]:
    """``id -> estado`` das linhas de tabela do documento."""
    rows: dict[str, str] = {}
    for line in doc.read_text(encoding="utf-8").splitlines():
        match = re.match(r"\| `([a-z0-9-]+)` \|", line)
        if match:
            cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
            rows[match.group(1)] = cells[4]
    return rows


def test_ids_unicos_e_estados_validos() -> None:
    ids = [read.id for read in reads.READS]
    assert len(ids) == len(set(ids))
    for read in reads.READS:
        assert read.status in reads.STATUSES, read.id
        assert read.area in reads.AREAS, read.id
        assert read.cloud in {"aws", "azure", "gcp"}, read.id


def test_referencias_do_simulador_existem_e_contem_o_token() -> None:
    for read in reads.READS:
        for ref in read.simulator_refs:
            path, _, token = ref.partition("::")
            target = REPO / path
            assert target.is_file(), f"{read.id}: {path} nao existe"
            if token:
                text = target.read_text(encoding="utf-8")
                assert token in text, f"{read.id}: {token!r} nao aparece em {path}"


def test_estado_e_coerente_com_as_referencias() -> None:
    for read in reads.READS:
        if read.status in (reads.STATUS_COVERED, reads.STATUS_PARTIAL):
            assert read.simulator_refs, f"{read.id}: {read.status} sem referencia do Simulador"
            assert read.evidence_test, f"{read.id}: {read.status} sem teste de fidelidade"
        if read.status == reads.STATUS_MISSING:
            assert not read.simulator_refs, f"{read.id}: missing com referencia do Simulador"
            assert read.note_pt and read.note_en, f"{read.id}: missing exige nota (motivo)"
        if read.evidence_test:
            assert (REPO / read.evidence_test).is_file(), f"{read.id}: {read.evidence_test} nao existe"


def test_covered_exige_teste_de_contrato_ou_esta_pendente() -> None:
    covered_without_contract = {
        read.id for read in reads.READS if read.status == reads.STATUS_COVERED and read.contract_test is None
    }
    assert covered_without_contract == set(reads.PENDING_CONTRACT_TEST)
    for read in reads.READS:
        if read.contract_test:
            assert (REPO / read.contract_test).is_file(), f"{read.id}: {read.contract_test} nao existe"


@pytest.mark.parametrize("doc", DOCS, ids=lambda p: p.name)
def test_documento_tem_as_mesmas_contagens_e_linhas_da_tabela(doc: Path) -> None:
    text = doc.read_text(encoding="utf-8")
    counts = reads.counts()
    found = _COUNTS_RE.search(text)
    assert found, f"{doc.name}: sem o marcador <!-- counts: ... -->"
    covered, partial, missing, not_needed, total = (int(group) for group in found.groups())
    assert {
        "covered": covered,
        "partial": partial,
        "missing": missing,
        "not-needed": not_needed,
        "total": total,
    } == counts
    forms = _FORMS_RE.search(text)
    assert forms, f"{doc.name}: sem o marcador <!-- forms: ... -->"
    assert tuple(int(group) for group in forms.groups()) == (
        reads.FORM_FILES_STRICT,
        reads.FORM_FILES_BROAD,
        reads.FORM_FILES_GENERATED,
    )
    assert _doc_rows(doc) == {read.id: read.status for read in reads.READS}


def test_documentos_citam_o_arquivo_e_a_linha_do_cloudpilot() -> None:
    for doc in DOCS:
        text = doc.read_text(encoding="utf-8")
        for read in reads.READS:
            if read.cloudpilot_ref != "none":
                assert f"`{read.cloudpilot_ref}`" in text, f"{doc.name}: {read.id} sem {read.cloudpilot_ref}"


def test_linha_do_cloudpilot_contem_o_simbolo_citado() -> None:
    if not CLOUDPILOT_ROOT.is_dir():
        pytest.skip(f"CLOUDPILOT_ROOT ausente: {CLOUDPILOT_ROOT}")
    drifted: list[str] = []
    for read in reads.READS:
        if read.cloudpilot_ref == "none":
            assert read.status == reads.STATUS_NOT_NEEDED, f"{read.id}: sem leitura so vale para not-needed"
            continue
        rel, _, line_text = read.cloudpilot_ref.rpartition(":")
        target = CLOUDPILOT_ROOT / rel
        if not target.is_file():
            drifted.append(f"{read.id}: {rel} nao existe")
            continue
        lines = target.read_text(encoding="utf-8", errors="replace").splitlines()
        number = int(line_text)
        if number > len(lines) or read.cloudpilot_symbol not in lines[number - 1]:
            drifted.append(f"{read.id}: {read.cloudpilot_symbol!r} nao esta em {read.cloudpilot_ref}")
    assert not drifted, "CloudPilot mudou desde a medicao (reler e atualizar a tabela):\n" + "\n".join(drifted)


def test_contagem_de_formularios_confere_com_o_frontend() -> None:
    frontend = CLOUDPILOT_ROOT / "frontend" / "src"
    if not frontend.is_dir():
        pytest.skip(f"CLOUDPILOT_ROOT ausente: {CLOUDPILOT_ROOT}")
    strict = broad = generated = 0
    for path in frontend.rglob("*.tsx"):
        if _NON_FORM_FILE_RE.search(path.name):
            continue
        content = path.read_text(encoding="utf-8", errors="replace")
        strict += bool(_FORM_STRICT_RE.search(content))
        is_broad = bool(_FORM_BROAD_RE.search(content))
        broad += is_broad
        generated += is_broad and path.parent.name == "generated"
    assert (strict, broad, generated) == (
        reads.FORM_FILES_STRICT,
        reads.FORM_FILES_BROAD,
        reads.FORM_FILES_GENERATED,
    )

_FINAL_RE = re.compile(r"<!-- final: total=(\d+) covered=(\d+) partial=(\d+) missing=(\d+) not-needed=(\d+) -->")


def test_every_covered_or_partial_row_has_a_named_contract_test() -> None:
    """FEAT-004: each read that is covered/partial names a contract test file that mentions its id."""
    for read in reads.READS:
        if read.status not in (reads.STATUS_COVERED, reads.STATUS_PARTIAL):
            continue
        assert read.contract_test, f"{read.id}: sem teste de contrato"
        text = (REPO / read.contract_test).read_text(encoding="utf-8")
        assert read.id in text, f"{read.id}: nao aparece em {read.contract_test}"
    assert not reads.PENDING_CONTRACT_TEST


@pytest.mark.parametrize("doc", DOCS, ids=lambda p: p.name)
def test_final_report_section_has_the_exact_counts_of_the_table(doc: Path) -> None:
    """FEAT-004: the 'Relatorio final' counts equal the table, in both languages."""
    found = _FINAL_RE.search(doc.read_text(encoding="utf-8"))
    assert found, f"{doc.name}: sem o marcador <!-- final: ... -->"
    total, covered, partial, missing, not_needed = (int(group) for group in found.groups())
    assert {
        "covered": covered,
        "partial": partial,
        "missing": missing,
        "not-needed": not_needed,
        "total": total,
    } == reads.counts()
