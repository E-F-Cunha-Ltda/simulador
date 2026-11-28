"""The classic cost details export: its own folder, its own file, its own contract.

The FOCUS export and the cost details export are TWO DATASETS of the same Cost
Management export. This file proves that the second one is published by the
same mechanism, without disturbing the first:

* **(a)** the export writes its DATA FILE and its MANIFEST into the run folder,
  under its OWN export name -- not the FOCUS sibling's ``focus-cost``;
* **(b)** the folder tree follows the published path template
  (``StorageContainer/StorageDirectory/ExportName/[YYYYMMDD-YYYYMMDD]/[RunID]/``),
  with the window and the ``runId`` of the plan;
* **(c)** the CSV's header carries the **55 columns of the Enterprise Agreement
  contract, in the published order** -- the SPECIFICATION is the source of truth
  here, not the renderer, so the test cannot pass by two copies of the same
  mistake agreeing;
* **(d)** the run is DETERMINISTIC: two executions give the same ``runId`` and
  the same bytes;
* **(e)** the FOCUS export is NOT changed by the new dataset.

And one more, because it is the whole point of reusing the renderer: the bytes
published are the bytes the shared renderer wrote -- there is no second
implementation of the 55-column layout anywhere in the emulator.

The blob writer is faked (as in ``test_runner.py``): it records every
``write_run`` call, so the assertions are about what the exporter WOULD write
to Azurite, without an emulator.
"""

from __future__ import annotations

import csv
import dataclasses
import io
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest

from azure_sim.config import Settings, load_settings
from azure_sim.estate import build_simulated_estate
from azure_sim.exporter.cost_details_export import (
    COST_DETAILS_AGREEMENT,
    COST_DETAILS_COLUMNS,
    COST_DETAILS_DATASET_VERSION,
    COST_DETAILS_EXPORT_NAME,
    COST_DETAILS_EXPORT_TYPE,
    COST_DETAILS_FILE_NAME,
)
from azure_sim.exporter.focus_export import LaidOutPart
from azure_sim.exporter.layout import manifest_blob_name, part_blob_name
from azure_sim.exporter.runner import plan_runs, run_export

#: The scope the artifact delivers: the EA contract at the version the official
#: artifact fixes (``EA-Cost-Actual.csv``'s header, 55 columns).
_SCOPE = "Enterprise Agreement (EA) [2023-12-01-preview]"

#: The specification of the surface -- the source of truth for the column list.
_SPEC = (
    Path(__file__).resolve().parents[4]
    / "specs"
    / "azure"
    / "cost-management-export-cost-details.schema.json"
)

#: The official sample's header has 55 columns. A spec edit that changes this
#: number is exactly the event this file exists to surface.
_EA_COLUMNS = 55


@dataclass
class FakeWriter:
    """Records each run write for assertions (Azurite is never touched)."""

    calls: list[dict[str, Any]] = field(default_factory=list)

    def write_run(
        self, *, container: str, run_prefix: str, parts: list[LaidOutPart], manifest: dict[str, Any]
    ) -> None:
        self.calls.append(
            {"container": container, "run_prefix": run_prefix, "parts": parts, "manifest": manifest}
        )


@pytest.fixture(scope="module")
def estate():
    """The gated estate -- built once: it is the expensive part of this file."""
    return build_simulated_estate(seed=42, profile="small", currency="USD")


@pytest.fixture(scope="module")
def settings() -> Settings:
    """One window (the prior month), one format: a single run of each dataset."""
    return load_settings(env={}, schedule="monthly", format="csv")


@pytest.fixture(scope="module")
def calls(estate, settings) -> list[dict[str, Any]]:
    """Every ``write_run`` of one export run."""
    writer = FakeWriter()
    run_export(estate, settings, writer)
    return writer.calls


def _de_custo(calls: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The calls of the cost details dataset (the FOCUS ones are the others)."""
    return [call for call in calls if call["manifest"]["exportName"] == COST_DETAILS_EXPORT_NAME]


def _de_focus(calls: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [call for call in calls if call["manifest"]["exportName"] == "focus-cost"]


def _cabecalho(dados: bytes) -> list[str]:
    reader = csv.reader(io.StringIO(dados.decode("utf-8"), newline=""))
    return next(iter(reader))


def _colunas_publicadas() -> list[str]:
    """The EA column list of the specification, in the specification's order."""
    from tools.synthetic_clouds.fidelity.spec import load_spec

    spec = load_spec(_SPEC)
    return [column.name for column in spec.columns_for(_SCOPE) if column.belongs_to_schema]


# -- (a) o ficheiro e o manifesto, na pasta do run, com o nome CERTO --------------


def test_a_exportacao_escreve_o_ficheiro_e_o_manifesto_na_pasta_do_run(calls) -> None:
    """The run writes the data file AND the manifest, in the run's own folder."""
    custo = _de_custo(calls)
    assert custo, "a exportacao de cost details nao escreveu nada"
    call = custo[0]
    prefix = call["run_prefix"]

    assert call["container"] == "exports"
    # The data file and the manifest are siblings INSIDE the run folder.
    assert part_blob_name(prefix, COST_DETAILS_FILE_NAME) == f"{prefix}/{COST_DETAILS_FILE_NAME}"
    assert manifest_blob_name(prefix) == f"{prefix}/manifest.json"
    # The manifest names the data file that sits next to it.
    assert call["manifest"]["blobs"] == [
        {"blobName": COST_DETAILS_FILE_NAME, "byteCount": len(call["parts"][0].data)}
    ]
    assert call["parts"][0].file_name == COST_DETAILS_FILE_NAME


def test_o_nome_do_export_e_o_seu_e_nao_o_do_focus(calls) -> None:
    """The cost details export has ITS OWN name -- it is not the FOCUS folder."""
    custo = _de_custo(calls)
    assert custo
    call = custo[0]

    assert COST_DETAILS_EXPORT_NAME != "focus-cost"
    assert call["manifest"]["exportName"] == COST_DETAILS_EXPORT_NAME
    assert f"/{COST_DETAILS_EXPORT_NAME}/" in call["run_prefix"]
    assert "focus-cost" not in call["run_prefix"]


def test_o_manifesto_declara_o_contrato_deste_dataset(calls) -> None:
    """Name, type, dataset version, agreement and columns -- the dataset's own."""
    call = _de_custo(calls)[0]
    manifest = call["manifest"]

    assert manifest["exportType"] == COST_DETAILS_EXPORT_TYPE
    assert manifest["exportType"] in ("focus", "actual", "amortized")
    assert manifest["format"] == "csv"
    assert manifest["schema"]["datasetVersion"] == COST_DETAILS_DATASET_VERSION
    assert manifest["schema"]["datasetVersion"] == "2023-12-01-preview"
    assert manifest["agreement"] == COST_DETAILS_AGREEMENT
    assert manifest["schema"]["columns"] == list(COST_DETAILS_COLUMNS)
    assert manifest["synthetic"] is True
    # The fingerprint carries the dataset's own identity, not the FOCUS one's.
    assert manifest["schemaFingerprint"] == (
        f"synth:{COST_DETAILS_EXPORT_TYPE}:{COST_DETAILS_AGREEMENT}:"
        f"{COST_DETAILS_DATASET_VERSION}:42:small:USD"
    )


# -- (b) a arvore de pastas segue o path_template --------------------------------


def test_a_arvore_de_pastas_segue_o_path_template(calls, settings) -> None:
    """``<rootDirectory>/<exportName>/<YYYYMMDD>-<YYYYMMDD>/<runId>``."""
    call = _de_custo(calls)[0]
    segmentos = call["run_prefix"].split("/")

    assert len(segmentos) == 4
    assert segmentos[0] == settings.root_directory
    assert segmentos[1] == COST_DETAILS_EXPORT_NAME
    assert re.fullmatch(r"\d{8}-\d{8}", segmentos[2])
    assert re.fullmatch(r"[0-9a-f]{16}", segmentos[3])


def test_a_janela_e_o_runid_sao_os_do_plano(calls, estate, settings) -> None:
    """The dataset is a folder OF the run, not a run of its own."""
    plan = plan_runs(estate, settings)[0]
    call = _de_custo(calls)[0]
    segmentos = call["run_prefix"].split("/")

    assert segmentos[2] == plan.period.folder_segment()
    assert segmentos[3] == plan.run_id
    assert call["manifest"]["runId"] == plan.run_id
    assert call["manifest"]["billingPeriodStart"] == plan.period.start.isoformat()
    assert call["manifest"]["billingPeriodEnd"] == plan.period.end.isoformat()


def test_o_run_id_nao_vem_do_relogio(calls, estate, settings) -> None:
    """The run id is derived from the plan, never from the container clock."""
    plan = plan_runs(estate, settings)[0]
    call = _de_custo(calls)[0]

    assert call["manifest"]["runId"] == plan.run_id
    assert len(plan.run_id) == 16


# -- (c) as 55 colunas, na ordem publicada ---------------------------------------


def test_o_csv_tem_as_55_colunas_na_ordem_publicada(calls) -> None:
    """The header IS the specification's EA list, in the specification's order."""
    dados = _de_custo(calls)[0]["parts"][0].data
    cabecalho = _cabecalho(dados)
    publicadas = _colunas_publicadas()

    assert len(publicadas) == _EA_COLUMNS
    assert len(cabecalho) == _EA_COLUMNS
    assert cabecalho == publicadas


def test_o_manifesto_declara_as_mesmas_colunas_do_csv(calls) -> None:
    """The manifest's column list and the file's header are the same list."""
    call = _de_custo(calls)[0]
    cabecalho = _cabecalho(call["parts"][0].data)

    assert call["manifest"]["schema"]["columns"] == cabecalho
    assert tuple(cabecalho) == COST_DETAILS_COLUMNS


def test_o_ficheiro_tem_linhas_de_dados(calls) -> None:
    """The run of a non-empty window carries the window's charges."""
    call = _de_custo(calls)[0]
    dados = call["parts"][0].data.decode("utf-8")
    linhas = list(csv.reader(io.StringIO(dados, newline="")))

    assert len(linhas) > 1, "o ficheiro de custo nao tem linhas de dados"


# -- (d) o run e determinista ----------------------------------------------------


def test_o_run_e_determinista(estate, settings) -> None:
    """Two executions: the same runId, the same bytes, the same manifest."""
    primeira, segunda = FakeWriter(), FakeWriter()
    run_export(estate, settings, primeira)
    run_export(estate, settings, segunda)

    custo_a = _de_custo(primeira.calls)[0]
    custo_b = _de_custo(segunda.calls)[0]

    assert custo_a["run_prefix"] == custo_b["run_prefix"]
    assert custo_a["parts"][0].file_name == custo_b["parts"][0].file_name
    assert custo_a["parts"][0].data == custo_b["parts"][0].data
    assert custo_a["manifest"] == custo_b["manifest"]


def test_os_bytes_publicados_sao_os_do_renderizador(estate, settings, calls, tmp_path: Path) -> None:
    """The published bytes are the renderer's bytes -- no second implementation.

    The renderer is asked for the artifact again, in a scratch directory, and
    the file it wrote is compared with the one the exporter published. If the
    emulator ever grew its own copy of the 55-column layout, this fails.
    """
    from tools.synthetic_clouds.render import azure_cost_management_cost_details as renderer

    plan = plan_runs(estate, settings)[0]
    slice_estate = dataclasses.replace(estate, billing_lines=plan.lines)
    renderer.AzureCostManagementCostDetailsRenderer().render(slice_estate, tmp_path)
    esperado = (tmp_path / renderer.RENDER_DIR / renderer.CSV_NAME).read_bytes()

    publicado = _de_custo(calls)[0]["parts"][0].data
    assert publicado == esperado


# -- (e) o FOCUS nao se altera ----------------------------------------------------


def test_a_exportacao_do_focus_continua_a_ser_o_que_era(calls, settings) -> None:
    """The FOCUS dataset is untouched: its name, its parts, its fingerprint."""
    focus = _de_focus(calls)
    assert focus, "a exportacao de FOCUS desapareceu"

    for call in focus:
        manifest = call["manifest"]
        assert manifest["exportType"] == "focus"
        assert manifest["format"] == "csv"
        assert manifest["schema"]["datasetVersion"] == "1.2"
        assert manifest["schemaFingerprint"] == f"synth:focus:{settings.agreement}:1.2:42:small:USD"
        assert [part.file_name for part in call["parts"]] == ["part_focus_0001.csv.gz"]
        assert "/focus-cost/" in call["run_prefix"]


def test_o_focus_e_o_cost_details_partilham_o_mesmo_run(calls, estate, settings) -> None:
    """Two datasets of ONE run: the same window, the same runId."""
    plan = plan_runs(estate, settings)[0]
    focus = _de_focus(calls)[0]
    custo = _de_custo(calls)[0]

    assert focus["manifest"]["runId"] == custo["manifest"]["runId"] == plan.run_id
    assert focus["run_prefix"].split("/")[2] == custo["run_prefix"].split("/")[2]
    assert focus["run_prefix"].split("/")[1] == "focus-cost"
    assert custo["run_prefix"].split("/")[1] == COST_DETAILS_EXPORT_NAME


def test_o_numero_de_runs_e_o_esperado(calls, settings) -> None:
    """One FOCUS run per format, plus ONE cost details run, per window."""
    assert len(_de_focus(calls)) == len(settings.formats)
    assert len(_de_custo(calls)) == 1
    assert len(calls) == len(settings.formats) + 1
