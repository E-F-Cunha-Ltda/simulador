"""Deliver one simulated day to the cloud emulators (FR-22, daily cadence).

The daily generator writes ``out/daily/<day>/...`` and, until this module, that
was the end of the road: the emulators that stand in for AWS/GCP/Azure (the ones
the CloudPilot ingestion actually reads through its production connectors) never
saw the day. This module closes that gap with the same delivery shape each real
cloud uses:

* **AWS** -- the FOCUS 1.2 export is uploaded to the S3 store under
  ``{prefix}/{export_name}/data/billing_period=YYYY-MM/<execution>/...``, which is
  the key layout the BCM Data Export reader lists. Upload order is chronological,
  so the newest execution of the period carries the newest ``LastModified``.
  The bucket and the export segment default to ``DEFAULT_AWS_BUCKET`` /
  ``DEFAULT_AWS_EXPORT_NAME`` -- the name the renderer emits, which is also the
  name the CloudPilot CUR reader is configured with. Publishing under a name
  nobody reads is not a partial delivery: it is a silent one.
* **GCP** -- the day's BigQuery detailed-export rows are streamed into the
  ``all_billing_data`` tables with ``tabledata.insertAll``: the same API a real
  billing export populates. Only the target day's rows are sent (the export is
  append-only), so re-running a day does not grow the table with duplicates.
* **Azure** -- Cost Management is served from the simulator's generated estate.
  Delivery means extending that estate's window to the day; the estate is
  deterministic on ``(seed, profile, currency, day)``, so the refreshed data is
  the same data the daily render produced.

The transport is stdlib ``urllib`` on purpose: the delivery runs inside the
scheduled task's interpreter and must not add a runtime dependency to the
package. Every call is a plain HTTP request against the emulator endpoint.
"""

from __future__ import annotations

import csv
import gzip
import json
import re
import urllib.error
import urllib.request
from collections.abc import Iterable, Iterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

from tools.synthetic_clouds.deliver import cluster_names
from tools.synthetic_clouds.deliver import surfaces as _tabela

#: Canonical first day of the simulated estate (the generator's epoch).
EPOCH = date(2026, 1, 1)

#: The surfaces this module actually puts where the CloudPilot reads them.
#:
#: This is the single source of truth for "what reaches the consumer". It is
#: declared here, next to the code that does the publishing, because the
#: alternative -- a list kept in a document or in the fidelity package -- drifts
#: the first time a delivery target is added or a namespace is renamed. The
#: fidelity engine reads THIS (see ``fidelity/destinations.py``) and reports a
#: surface whose destination is a store the stack has but no deliverer
#: publishes, so the gap is named instead of being invisible.
#:
#: The AWS surfaces delivered into the S3 store.
#:
#: The FOCUS 1.2 export was the only one delivered until 2026-11-27. The
#: CUR 2.0 export, the Config snapshot, the VPC flow logs and the Security
#: Hub OCSF export are rendered, proved against their specs, and were
#: published nowhere -- the ``--destinations`` measurement named them as
#: delivery gaps. They are delivered now, by ``deliver/surfaces_delivery.py``,
#: each to the key its spec declares.
AWS_PUBLISHED_SURFACES: tuple[str, ...] = (
    "aws/bcm-data-exports-focus12",
    "aws/bcm-data-exports-cur2",
    "aws/cur-legacy",
)

#: The GCP surfaces delivered into the BigQuery emulator: the standard and the
#: detailed billing export tables, plus the pricing table, the asset
#: inventory and the SCC findings.
GCP_PUBLISHED_SURFACES: tuple[str, ...] = (
    "gcp/billing-export-standard",
    "gcp/billing-export-detailed",
    "gcp/billing-export-pricing",
    "gcp/cloud-asset-inventory-compute-instance",
    "gcp/security-command-center-findings-bigquery",
)

#: The Azure surfaces. The Azure plane publishes through its OWN exporter (the
#: simulator writes the FOCUS export and its manifest into Azurite); delivery
#: extends the estate window that the exporter reads. The two flow logs are
#: delivered to Blob Storage, in the ``insights-logs-*`` containers their
#: specs declare.
#:
#: The classic cost and usage details file is published by that SAME exporter
#: (``azure_sim.exporter``), in its own folder of the same run: it is a second
#: DATASET of the Cost Management export, not a second export mechanism. That is
#: why it is declared here and NOT in ``deliver/surfaces.py`` -- that table is
#: for the surfaces the delivery reads from the render tree.
AZURE_PUBLISHED_SURFACES: tuple[str, ...] = (
    "azure/cost-management-export-focus12",
    "azure/cost-management-export-manifest",
    "azure/cost-management-export-cost-details",
)

#: Every surface this module publishes, across every target.
PUBLISHED_SURFACES: tuple[str, ...] = (
    *AWS_PUBLISHED_SURFACES,
    *GCP_PUBLISHED_SURFACES,
    *AZURE_PUBLISHED_SURFACES,
)

#: Surfaces the table (``deliver/surfaces.py``) can deliver but the DAILY run
#: skips: no CloudPilot reader (``--consumers``: "sem leitura") and, for the VPC
#: flow logs, ~10 700 objects per day -- ~94 % of the measured delivery time
#: (``.agents/tasks/cloudpilot-phase2/block4-timings.md``). They are rendered,
#: proved against their specs and deliverable on demand with
#: ``--include-opt-in``. They are NOT in ``PUBLISHED_SURFACES``: the daily
#: delivery does not publish them, and ``--destinations`` reports them as
#: opt-in, neither published nor a delivery gap. The decision lives in the
#: delivery table (``SurfaceDelivery.opt_in``), not in the spec ``delivery``
#: block, which states where the provider delivers.
OPT_IN_SURFACES: tuple[str, ...] = tuple(
    entrada.surface for entrada in _tabela.SURFACES if entrada.opt_in
)

#: Rows per ``insertAll`` request: the same 500 the GCP provisioner uses.
_BULK_BATCH = 500

#: Resource table the CloudPilot GCP connector reads, and the standard export.
_RESOURCE_TABLE = "gcp_billing_export_resource_v1_ba_gcp_1"
_STANDARD_TABLE = "gcp_billing_export_v1_ba_gcp_1"

#: Namespace the CloudPilot CUR reader is configured with: the bucket it lists
#: and the export segment it expects under the prefix. It is the name the
#: renderer itself emits (``render/focus_aws.py``), NOT a delivery-only alias.
#: A delivery that publishes under a different name writes into a namespace no
#: reader looks at: the objects land in S3, the ingestion reports success, and
#: the day never reaches the consumer. Measured in S4b3-B.
DEFAULT_AWS_BUCKET = "synthetic-focus12-daily-full"
DEFAULT_AWS_EXPORT_NAME = "synthetic-focus12-daily-full"


@dataclass(slots=True)
class DeliveryResult:
    """What one delivery run did, per target."""

    day: str
    aws_objects: int = 0
    gcp_rows: int = 0
    azure_days: int | None = None
    azure_blobs: int = 0
    errors: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.errors

    def as_dict(self) -> dict[str, Any]:
        return {
            "day": self.day,
            "aws_objects": self.aws_objects,
            "gcp_rows": self.gcp_rows,
            "azure_days": self.azure_days,
            "azure_blobs": self.azure_blobs,
            "errors": list(self.errors),
            "ok": self.ok,
        }


def _request(
    url: str,
    *,
    method: str,
    data: bytes | None = None,
    timeout: float = 60.0,
    content_type: str | None = None,
) -> bytes:
    """Send one HTTP request and return the body; raise on a non-2xx answer.

    The ``Content-Type`` follows the **body**, not a fixed guess. The old
    delivery sent ``application/json`` for everything, which is a lie for a
    parquet (the FOCUS export) and for a gzip (the flow logs): the bytes
    land either way, but the object's metadata says the wrong thing.
    """
    request = urllib.request.Request(url, data=data, method=method)
    if data is not None:
        request.add_header("Content-Type", content_type or "application/octet-stream")
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310 - operator-configured emulator URL
            corpo: bytes = response.read()
            return corpo
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", "replace")[:400]
        raise RuntimeError(f"{method} {url} -> HTTP {exc.code}: {body}") from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"{method} {url} -> {exc.reason}") from exc


def _content_type_of(path: Path) -> str:
    """The content type of one artefact, by its extension."""
    from tools.synthetic_clouds.deliver.surfaces_delivery import _content_type

    return _content_type(path)


def _run_render_dir(daily_root: Path, day: date) -> Path:
    """Return ``out/daily/<day>/<seed>-<profile>-<currency>/render`` for the day."""
    candidates = sorted((daily_root / day.isoformat()).glob("*/render"))
    if not candidates:
        raise FileNotFoundError(
            f"no render directory under {daily_root / day.isoformat()} (was the day generated?)"
        )
    return candidates[0]


def _source_export_dir(focus_root: Path) -> Path:
    """Return the renderer's own export folder under ``aws_focus/focus12-full``."""
    children = sorted(p for p in focus_root.iterdir() if p.is_dir())
    if not children:
        raise FileNotFoundError(f"no export directory under {focus_root}")
    return children[0]


def deliver_aws(
    day: date,
    *,
    daily_root: Path,
    endpoint: str,
    bucket: str,
    prefix: str,
    export_name: str,
) -> int:
    """Upload the day's FOCUS 1.2 export to the S3 store; return objects written."""
    render_root = _run_render_dir(daily_root, day)
    _refuse_stale_aws(render_root)
    focus_root = render_root / "aws_focus" / "focus12-full"
    source = _source_export_dir(focus_root)
    written = 0
    for path in sorted(source.rglob("*"), key=lambda item: item.as_posix()):
        if not path.is_file():
            continue
        relative = path.relative_to(source).as_posix()
        # Rewrite the export_name segment: a real S3 delivery is keyed by the
        # name the reader was configured with, not by the renderer's folder.
        # By default the two are the same string (the renderer emits the name
        # the reader reads); the rewrite still matters when an operator
        # overrides ``DELIVERY_AWS_EXPORT_NAME``.
        key = f"{prefix}/{export_name}/{relative}"
        url = f"{endpoint.rstrip('/')}/{bucket}/{key}"
        _request(
            url,
            method="PUT",
            data=path.read_bytes(),
            content_type=_content_type_of(path),
        )
        written += 1
    return written


def _iter_day_rows(path: Path, day: str) -> Iterator[dict[str, Any]]:
    """Yield the rows of a topology JSON payload whose usage day is ``day``."""
    with path.open(encoding="utf-8") as handle:
        rows = json.load(handle)
    for row in rows:
        if not isinstance(row, dict):
            continue
        stamp = str(row.get("usage_start_time") or row.get("charge_period_start") or "")
        if stamp[:10] == day:
            yield row


def _insert_rows(
    endpoint: str, project: str, dataset: str, table: str, rows: Iterable[dict[str, Any]]
) -> int:
    """Stream ``rows`` into one BigQuery table with ``tabledata.insertAll``."""
    url = (
        f"{endpoint.rstrip('/')}/bigquery/v2/projects/{project}"
        f"/datasets/{dataset}/tables/{table}/insertAll"
    )
    written = 0
    batch: list[dict[str, Any]] = []
    for row in rows:
        batch.append({"json": row})
        if len(batch) >= _BULK_BATCH:
            _request(url, method="POST", data=json.dumps({"rows": batch}).encode("utf-8"))
            written += len(batch)
            batch = []
    if batch:
        _request(url, method="POST", data=json.dumps({"rows": batch}).encode("utf-8"))
        written += len(batch)
    return written


def _delete_day(endpoint: str, project: str, dataset: str, table: str, day: str) -> None:
    """Remove ``day``'s rows from one table before re-inserting them.

    ``insertAll`` is append-only: re-running a day (``tick --force``) would
    otherwise stack a second copy of the same rows in the export. The emulator
    accepts the DML ``DELETE`` (verified), so delivery is idempotent per day.
    """
    url = f"{endpoint.rstrip('/')}/bigquery/v2/projects/{project}/queries"
    sql = (
        f"DELETE FROM `{project}.{dataset}.{table}` "
        f"WHERE DATE(usage_start_time) = '{day}'"
    )
    _request(url, method="POST", data=json.dumps({"query": sql, "useLegacySql": False}).encode("utf-8"))


#: The GKE cluster name label the DETAILED export carries on the rows billed to a GKE
#: cluster (the renderer injects it -- see render/gcp_bigquery_topology.py). The
#: CloudPilot splits the GKE cost by this label, so an artifact without it publishes an
#: export the consumer cannot allocate by cluster.
GKE_CLUSTER_LABEL = "goog-k8s-cluster-name"

#: The name of a GKE cluster as the naming contract renders it (gke-cluster-0077).
_GKE_CLUSTER_NAME = re.compile(r"^gke-cluster-\d+$")

#: The legacy name of a GKE cluster (gke_cluster-0077): the naming contract hyphenates
#: it. An artifact that still carries the underscore name was rendered before the change.
_LEGACY_GKE_CLUSTER_NAME = re.compile(r"^gke_cluster-\d+$")


def gcp_artifact_problems(rows: Iterable[dict[str, Any]]) -> list[str]:
    """Why the GCP artifact of a day must not be delivered (empty: deliverable).

    Two shapes of a stale artifact are refused, both rendered before the current
    renderer: a row of a GKE cluster whose resource.name still uses the legacy
    underscore name, and a row of a GKE cluster WITHOUT the goog-k8s-cluster-name
    label. Publishing either delivers an export the CloudPilot cannot read as a GKE
    cluster, so the day is regenerated instead of delivered.
    """
    problems: list[str] = []
    for row in rows:
        resource = row.get("resource") or {}
        name = str(resource.get("name") or "")
        if not name:
            continue
        if _LEGACY_GKE_CLUSTER_NAME.match(name):
            problems.append(f"resource.name {name!r} uses the legacy GKE cluster name")
            continue
        if _GKE_CLUSTER_NAME.match(name):
            keys = {str(entry.get("key")) for entry in (row.get("labels") or [])}
            if GKE_CLUSTER_LABEL not in keys:
                problems.append(f"resource.name {name!r} carries no {GKE_CLUSTER_LABEL} label")
    return problems


def deliver_gcp(
    day: date,
    *,
    daily_root: Path,
    endpoint: str,
    project: str,
    dataset: str,
) -> int:
    """Insert the day's billing-export rows into BigQuery; return rows written."""
    topology = _run_render_dir(daily_root, day) / "gcp_bigquery_topology"
    day_text = day.isoformat()
    written = 0
    for filename, table in (
        ("09_rows_resource.json", _RESOURCE_TABLE),
        ("08_rows_standard.json", _STANDARD_TABLE),
    ):
        path = topology / filename
        if path.exists():
            rows = list(_iter_day_rows(path, day_text))
            problems = gcp_artifact_problems(rows)
            if problems:
                detail = "; ".join(problems[:5])
                raise ValueError(
                    f"{filename}: refusing to deliver a stale GCP artifact ({detail}); "
                    "regenerate the day with the current renderer"
                )
            _delete_day(endpoint, project, dataset, table, day_text)
            written += _insert_rows(endpoint, project, dataset, table, rows)
    return written


#: The AWS billing surfaces of a day: the directory each renderer writes into
#: the render tree, and which reader of the cluster name that surface carries.
_AWS_BILLING_DIRS: tuple[tuple[str, str], ...] = (
    ("cur_legacy_aws", "legacy"),
    ("aws_focus", "focus"),
    ("cur2_aws", "cur2"),
)


def _parquet_column(path: Path, column: str) -> list[str]:
    """One column of a parquet file, as strings (empty for a null).

    A file that is not a readable parquet, or that has no such column, yields
    nothing: the artifact carries no cluster name the guard could judge. The
    guard refuses a NAME, not a file it cannot read -- the delivery of the day
    is what decides whether the file itself is acceptable.
    """
    import pyarrow.parquet as pq

    try:
        table = pq.read_table(path, columns=[column])
    except (OSError, ValueError, KeyError):
        return []
    return ["" if value is None else str(value) for value in table.column(column).to_pylist()]


def _aws_cluster_names(path: Path, kind: str) -> Iterator[str]:
    """Every ``aws:eks:cluster-name`` value the AWS billing artifact carries.

    The three AWS billing surfaces carry the tag in three shapes: a column of the
    legacy CUR (``resourceTags/aws:eks:cluster-name``), the FOCUS ``Tags`` list of
    pairs, and the CUR 2.0 ``resource_tags`` / ``tags`` maps.
    """
    tag = cluster_names.EKS_CLUSTER_NAME_TAG
    if kind == "legacy":
        column = f"resourceTags/{tag}"
        try:
            with gzip.open(path, "rt", encoding="utf-8", newline="") as handle:
                for row in csv.DictReader(handle):
                    value = row.get(column)
                    if value:
                        yield value
        except (OSError, UnicodeDecodeError, csv.Error):
            return
        return
    if kind == "focus":
        for raw in _parquet_column(path, "Tags"):
            for key, value in cluster_names.tag_pairs(raw):
                if key == tag:
                    yield value
        return
    for column in ("resource_tags", "tags"):
        for raw in _parquet_column(path, column):
            try:
                decoded = json.loads(raw or "{}")
            except ValueError:
                continue
            if not isinstance(decoded, dict):
                continue
            for key, value in decoded.items():
                if key in (tag, f"resourceTags/{tag}"):
                    yield value


def aws_artifact_problems(render_root: Path) -> list[str]:
    """Why the AWS billing artifacts of a day must not be delivered (empty: deliverable).

    SIM-K8S-F3: the artifact on disk wins over the code (the day directory already
    existed, so the day was never regenerated), so the delivery CHECKS the artifact it
    is about to publish. A cluster name the estate does not publish -- the legacy
    underscore form, a decorated off-standard name, or the name of a cluster that does
    not exist -- would deliver a cost the CloudPilot cannot attribute to a cluster, so
    the day is regenerated instead of published.
    """
    problems: list[str] = []
    for directory, kind in _AWS_BILLING_DIRS:
        base = render_root / directory
        if not base.is_dir():
            continue
        paths = sorted(base.rglob("*.csv.gz")) if kind == "legacy" else sorted(base.rglob("*.parquet"))
        for path in paths:
            for value in _aws_cluster_names(path, kind):
                if not cluster_names.is_published_cluster_name(cluster_names.EKS_CLUSTER_TYPE, value):
                    relative = path.relative_to(render_root).as_posix()
                    problems.append(
                        f"{relative}: {cluster_names.EKS_CLUSTER_NAME_TAG} {value!r} "
                        "is not a published EKS cluster name"
                    )
    return problems


def _refuse_stale_aws(render_root: Path) -> None:
    """Refuse to publish a day whose AWS billing artifact a stale renderer produced."""
    problems = aws_artifact_problems(render_root)
    if problems:
        detail = "; ".join(problems[:5])
        raise ValueError(
            f"refusing to deliver a stale AWS artifact ({detail}); "
            "regenerate the day with the current renderer"
        )


def deliver_azure(day: date, *, endpoint: str) -> int:
    """Extend the azure-sim estate window through ``day`` (never below today).

    The Cost Management reader windows on the **UTC** day
    (``billing_window``: ``[today-1, today+1)``), so an estate that stops at
    the generated day (D-1) answers ``no_rows`` when the UTC clock has already
    rolled over. A real cloud has current-day cost data; the window therefore
    covers at least the UTC today, not only the delivered day.
    """
    today = datetime.now(UTC).date()
    through = max(day, today)
    window_days = (through - EPOCH).days + 1
    url = f"{endpoint.rstrip('/')}/admin/estate/refresh?days={window_days}"
    _request(url, method="POST", data=b"{}", timeout=300.0)
    return window_days


def deliver_day(
    day: date,
    *,
    daily_root: Path,
    targets: Iterable[str] = ("aws", "gcp", "azure"),
    aws_endpoint: str = "http://localhost:9090",
    aws_bucket: str = DEFAULT_AWS_BUCKET,
    aws_prefix: str = "focus12-full",
    aws_export_name: str = DEFAULT_AWS_EXPORT_NAME,
    gcp_endpoint: str = "http://localhost:9050",
    gcp_project: str = "synthetic",
    gcp_dataset: str = "all_billing_data",
    azure_endpoint: str = "http://localhost:8080",
    azurite_endpoint: str = "http://localhost:10000",
    include_opt_in: bool = False,
) -> DeliveryResult:
    """Deliver ``day`` to every requested target; never raises for one target.

    ``include_opt_in`` adds the surfaces of ``OPT_IN_SURFACES`` (no CloudPilot
    reader), which the daily run skips. Targets run concurrently.
    """
    result = DeliveryResult(day=day.isoformat())

    def _aws() -> None:
        result.aws_objects = deliver_aws(
            day,
            daily_root=daily_root,
            endpoint=aws_endpoint,
            bucket=aws_bucket,
            prefix=aws_prefix,
            export_name=aws_export_name,
        )
        result.aws_objects += deliver_aws_surfaces(
            day,
            daily_root=daily_root,
            endpoint=aws_endpoint,
            bucket=aws_bucket,
            include_opt_in=include_opt_in,
        )

    def _gcp() -> None:
        result.gcp_rows = deliver_gcp(
            day,
            daily_root=daily_root,
            endpoint=gcp_endpoint,
            project=gcp_project,
            dataset=gcp_dataset,
        )
        result.gcp_rows += deliver_gcp_surfaces(
            day,
            daily_root=daily_root,
            endpoint=gcp_endpoint,
            project=gcp_project,
            dataset=gcp_dataset,
            include_opt_in=include_opt_in,
        )

    def _azure() -> None:
        result.azure_days = deliver_azure(day, endpoint=azure_endpoint)
        result.azure_blobs = deliver_azure_surfaces(
            day,
            daily_root=daily_root,
            endpoint=azurite_endpoint,
            include_opt_in=include_opt_in,
        )

    runners = {"aws": _aws, "gcp": _gcp, "azure": _azure}
    errors: dict[str, str] = {}

    def _run(target: str) -> None:
        try:
            runners[target]()
        except Exception as exc:  # noqa: BLE001 - one target must not stop the others
            errors[target] = f"{target}: {type(exc).__name__}: {exc}"

    ordered = list(targets)
    for target in ordered:
        if target not in runners:
            errors[target] = f"unknown target {target!r}"
    known = [target for target in ordered if target in runners]
    # The three stores are independent: each target runs in its own thread, so
    # the day takes as long as the slowest store, not the sum of the three.
    if known:
        with ThreadPoolExecutor(max_workers=len(known)) as pool:
            list(pool.map(_run, known))
    result.errors.extend(errors[target] for target in ordered if target in errors)
    return result


def deliver_aws_surfaces(
    day: date,
    *,
    daily_root: Path,
    endpoint: str,
    bucket: str,
    include_opt_in: bool = False,
) -> int:
    """Publish the AWS surfaces the table declares; return objects written.

    The FOCUS 1.2 export goes through :func:`deliver_aws` (it has its own
    key layout, keyed by the export name the reader is configured with).
    The other four go through the delivery table, whose keys are the ones
    the renderers emitted.
    """
    from tools.synthetic_clouds.deliver import surfaces as tabela
    from tools.synthetic_clouds.deliver import surfaces_delivery

    raiz = _run_render_dir(daily_root, day)
    _refuse_stale_aws(raiz)
    escritos = 0
    for entrada in tabela.AWS_SURFACES:
        if entrada.surface == "aws/bcm-data-exports-focus12":
            continue  # ja entregue por deliver_aws, com o seu proprio layout
        if entrada.opt_in and not include_opt_in:
            continue  # sem leitor: so sob demanda
        escritos += surfaces_delivery.deliver_aws_surface(
            entrada,
            raiz,
            endpoint=endpoint,
            bucket=bucket,
        )
    return escritos


def deliver_gcp_surfaces(
    day: date,
    *,
    daily_root: Path,
    endpoint: str,
    project: str,
    dataset: str,
    include_opt_in: bool = False,
) -> int:
    """Publish the GCP surfaces the table declares; return rows written.

    The two billing tables go through :func:`deliver_gcp` (they have their
    own day column and their own tables). The other three go through the
    delivery table, each with its own table and its own day column.
    """
    from tools.synthetic_clouds.deliver import surfaces as tabela
    from tools.synthetic_clouds.deliver import surfaces_delivery

    raiz = _run_render_dir(daily_root, day)
    escritas = 0
    for entrada in tabela.GCP_SURFACES:
        if entrada.opt_in and not include_opt_in:
            continue
        escritas += surfaces_delivery.deliver_gcp_surface(
            entrada,
            raiz,
            endpoint=endpoint,
            project=project,
            dataset=dataset,
            dia=day.isoformat(),
        )
    return escritas


def deliver_azure_surfaces(
    day: date,
    *,
    daily_root: Path,
    endpoint: str,
    include_opt_in: bool = False,
) -> int:
    """Publish the Azure surfaces the table declares; return blobs written."""
    from tools.synthetic_clouds.deliver import surfaces as tabela
    from tools.synthetic_clouds.deliver import surfaces_delivery

    raiz = _run_render_dir(daily_root, day)
    escritos = 0
    for entrada in tabela.AZURE_SURFACES:
        if entrada.opt_in and not include_opt_in:
            continue
        escritos += surfaces_delivery.deliver_azure_surface(
            entrada,
            raiz,
            endpoint=endpoint,
        )
    return escritos


__all__ = [
    "DEFAULT_AWS_BUCKET",
    "DEFAULT_AWS_EXPORT_NAME",
    "EPOCH",
    "OPT_IN_SURFACES",
    "DeliveryResult",
    "deliver_aws",
    "deliver_azure",
    "deliver_day",
    "deliver_gcp",
]
