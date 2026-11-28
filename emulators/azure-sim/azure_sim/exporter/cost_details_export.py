"""Azure classic cost details export -- the sibling of the FOCUS export.

The FOCUS export and this one are TWO DATASETS OF THE SAME Cost Management
export: two folders of the same blob container, written by the same run, under
the same path template (``<container>/<rootDirectory>/<exportName>/
<YYYYMMDD>-<YYYYMMDD>/<runId>/``). What separates them is the CONTRACT, and
the contract is what this module carries:

* the FOCUS sibling writes the FOCUS 1.2 files, partitioned into parts;
* THIS export writes the classic **cost and usage details** file -- ONE file
  per run, the 55-column Enterprise Agreement header, the dataset version the
  provider's own artifact fixes (``2023-12-01-preview``).

THE BYTES ARE THE RENDERER'S BYTES
----------------------------------
This export does not re-implement the 55-column layout: it renders through the
SAME renderer the generator uses
(``tools/synthetic_clouds/render/azure_cost_management_cost_details.py``) and
publishes the file that renderer produced, byte for byte. One implementation,
two consumers -- the daily generator's output directory and the emulator's blob
container carry the same file, so the delivery cannot disagree with the
artifact it claims to deliver. The sibling report the renderer writes beside
the file (``_provenance.json``) is this project's scaffolding and does NOT
leave the emulator: no cloud publishes it, and the delivery table enforces the
same rule for the surfaces it delivers.

The manifest is the SAME builder the FOCUS export uses
(``exporter/manifest.py::build_manifest``), so the two runs differ only in
what the dataset IS: its name, its type, its version and its columns.

WHAT THE AGREEMENT FIELD SAYS, AND WHY
--------------------------------------
The classic dataset publishes a DIFFERENT column list per agreement type, and
only the Enterprise Agreement list has an official artifact fixing its form
(the provider's own ``EA-Cost-Actual.csv``). The artifact this export
publishes is therefore the EA one, and the manifest says ``ea`` -- whatever
the simulator's own ``agreement`` setting says. A manifest that named ``mca``
over an EA file would be a false statement about the bytes next to it.
"""

from __future__ import annotations

import csv
import io
import tempfile
from pathlib import Path

from tools.synthetic_clouds.model.estate import CanonicalEstate
from tools.synthetic_clouds.render import azure_cost_management_cost_details as cost_details

# ``LaidOutPart`` lives in ``focus_export`` because the blob writer's protocol
# is typed on it; the record itself is generic (a blob name and its bytes).
from azure_sim.exporter.focus_export import LaidOutPart
from azure_sim.exporter.partition import PartRef

#: The export name of THIS export. The FOCUS sibling uses ``focus-cost``; the
#: classic cost and usage details export is an export of its own, in a folder
#: of its own, under a name of its own.
COST_DETAILS_EXPORT_NAME = "cost-details"

#: The export type, in the manifest's own vocabulary (focus | actual |
#: amortized). The artifact published here is the ACTUAL cost and usage
#: details file of the EA contract; the amortized variant is DECLARED and not
#: rendered, because the canonical model does not model the amortized split
#: (the renderer's own report says so, under ``divergences``).
COST_DETAILS_EXPORT_TYPE = "actual"

#: The dataset version the provider's own artifact fixes: the header of
#: ``EA-Cost-Actual.csv`` reproduces the published 2023-12-01-preview column
#: list byte for byte.
COST_DETAILS_DATASET_VERSION = "2023-12-01-preview"

#: The contract of the published column list: the Enterprise Agreement (see
#: the module docstring for why the manifest says ``ea`` unconditionally).
COST_DETAILS_AGREEMENT = "ea"

#: The data file's name -- the renderer's own name, published as it is.
COST_DETAILS_FILE_NAME = cost_details.CSV_NAME

#: The emitted columns, in the published order. Taken from the renderer and
#: never retyped here -- the same way the FOCUS export takes its column tuple
#: from ``render/focus_azure.py``.
COST_DETAILS_COLUMNS: tuple[str, ...] = cost_details._COLUMNS


def render_cost_details_bytes(estate: CanonicalEstate) -> bytes:
    """Render ``estate`` through the shared renderer and return the file's bytes.

    The renderer's public entry point is used, so the bytes published are the
    bytes the renderer wrote -- including its header order, its encoding
    (UTF-8, no BOM) and its row order. The sibling report is written beside
    the file and left behind: it is scaffolding, not a deliverable.
    """
    with tempfile.TemporaryDirectory(prefix="azure-cost-details-") as scratch:
        out = Path(scratch)
        written = cost_details.AzureCostManagementCostDetailsRenderer().render(estate, out)
        csv_path = next(path for path in written if path.name == cost_details.CSV_NAME)
        return csv_path.read_bytes()


def data_row_count(data: bytes) -> int:
    """Return the number of DATA rows in a cost details CSV (the header is not one)."""
    reader = csv.reader(io.StringIO(data.decode("utf-8"), newline=""))
    rows = sum(1 for _ in reader)
    return max(rows - 1, 0)


def lay_out_cost_details_parts(estate: CanonicalEstate) -> list[LaidOutPart]:
    """Lay out the cost details export of one run: ONE part, the renderer's CSV.

    The classic dataset's granularity is *one file per run* (the spec's
    ``delivery.artifact.granularity``), so there is no partitioning here: the
    FOCUS export's ``part_<stem>_<NNNN>`` naming belongs to the FOCUS export.
    """
    return [LaidOutPart(file_name=COST_DETAILS_FILE_NAME, data=render_cost_details_bytes(estate))]


def cost_details_part_refs(parts: list[LaidOutPart]) -> list[PartRef]:
    """Build the manifest ``PartRef`` entries for the cost details parts.

    The single part spans every row of the run, so its row span is the whole
    file; an empty slice yields no parts and no refs (empty-slice rule,
    §4.4/§4.7).
    """
    refs: list[PartRef] = []
    for part in parts:
        refs.append(
            PartRef(
                file_name=part.file_name,
                byte_count=len(part.data),
                row_start=0,
                row_end=data_row_count(part.data),
            )
        )
    return refs
