"""The GCP delivery refuses an artifact a stale renderer produced.

SIM-K8S-F2: ten days of the HML window carried no ``goog-k8s-cluster-name`` label and
the legacy ``gke_cluster-XXXX`` resource name. The current renderer emits neither, but
the artifact on disk wins over the code (the day directory already existed, so the day
was never regenerated). The delivery therefore CHECKS the artifact it is about to publish
and refuses a stale one, so the day is regenerated instead of published.
"""
from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any

import pytest

from tools.synthetic_clouds.deliver import core

DAY = "2026-12-06"


class _BigQuery(BaseHTTPRequestHandler):
    """A BigQuery stand-in: records the deletes and the inserts."""

    deletes: list[str] = []
    inserts: list[dict[str, Any]] = []

    def do_POST(self) -> None:  # noqa: N802 - the name is the BaseHTTPRequestHandler one
        body = self.rfile.read(int(self.headers.get("Content-Length", "0")))
        if "insertAll" in self.path:
            type(self).inserts.extend(json.loads(body.decode("utf-8"))["rows"])
        else:
            type(self).deletes.append(json.loads(body.decode("utf-8"))["query"])
        self.send_response(200)
        self.end_headers()

    def log_message(self, *args: object) -> None:
        """Silences the server log."""


@pytest.fixture
def bigquery() -> str:
    _BigQuery.deletes = []
    _BigQuery.inserts = []
    httpd = HTTPServer(("127.0.0.1", 0), _BigQuery)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    host, port = httpd.server_address[0], httpd.server_address[1]
    return f"http://{host!s}:{port!s}"


def _row(name: str, labels: list[dict[str, str]] | None = None) -> dict[str, Any]:
    return {
        "usage_start_time": f"{DAY}T00:00:00Z",
        "cost": 1.0,
        "labels": labels if labels is not None else [],
        "resource": {"name": name, "global_name": name},
    }


def _day(tmp_path: Path, resource_rows: list[dict[str, Any]]) -> Path:
    """A day render tree with the GCP topology the delivery reads."""
    topology = tmp_path / "daily" / DAY / "run" / "render" / "gcp_bigquery_topology"
    topology.mkdir(parents=True)
    (topology / "09_rows_resource.json").write_text(
        json.dumps(resource_rows), encoding="utf-8"
    )
    (topology / "08_rows_standard.json").write_text(
        json.dumps([{"usage_start_time": f"{DAY}T00:00:00Z", "cost": 1.0, "labels": []}]),
        encoding="utf-8",
    )
    return tmp_path / "daily"


def test_the_legacy_cluster_name_is_refused() -> None:
    """The name the naming contract hyphenates (``gke-cluster-0077``) is the current one."""
    problems = core.gcp_artifact_problems([_row("gke_cluster-0077")])
    assert problems
    assert "gke_cluster-0077" in problems[0]


def test_a_cluster_row_without_the_label_is_refused() -> None:
    """The CloudPilot allocates the GKE cost by this label."""
    problems = core.gcp_artifact_problems([_row("gke-cluster-0077")])
    assert problems
    assert core.GKE_CLUSTER_LABEL in problems[0]


def test_the_current_artifact_has_no_problem() -> None:
    rows = [
        _row("gke-cluster-0077", [{"key": core.GKE_CLUSTER_LABEL, "value": "gke-cluster-0077"}]),
        _row("bigquery_0005"),
        _row("gke-gke-cluster-0077-default-pool-abc"),
    ]
    assert core.gcp_artifact_problems(rows) == []


def test_a_stale_artifact_is_not_published(bigquery: str, tmp_path: Path) -> None:
    """Nothing reaches BigQuery: the day is refused, not published half-way."""
    daily = _day(tmp_path, [_row("gke_cluster-0077")])
    with pytest.raises(ValueError) as erro:
        core.deliver_gcp(
            core.date.fromisoformat(DAY),
            daily_root=daily,
            endpoint=bigquery,
            project="synthetic",
            dataset="all_billing_data",
        )
    assert "gke_cluster-0077" in str(erro.value)
    assert _BigQuery.inserts == []
    assert _BigQuery.deletes == []


def test_the_current_artifact_is_published(bigquery: str, tmp_path: Path) -> None:
    daily = _day(
        tmp_path,
        [_row("gke-cluster-0077", [{"key": core.GKE_CLUSTER_LABEL, "value": "gke-cluster-0077"}])],
    )
    written = core.deliver_gcp(
        core.date.fromisoformat(DAY),
        daily_root=daily,
        endpoint=bigquery,
        project="synthetic",
        dataset="all_billing_data",
    )
    assert written == 2  # the resource row and the standard row of the day
    assert len(_BigQuery.inserts) == 2
