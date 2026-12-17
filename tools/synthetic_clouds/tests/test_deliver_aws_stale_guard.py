"""The AWS delivery refuses an artifact a stale renderer produced.

SIM-K8S-F3: the HML billing still carried the cluster names the estate had before
SIM-K8S-F1 (FR-D3 was retired on 2026-12-16): the legacy underscore form
("eks_cluster-0171") and the decorated off-standard names ("TEMP-eks_cluster-0081",
"prodeks_cluster-0171COPY", "eks_cluster-0021_FINAL_v2",
"eks_cluster-0201 (do not delete)"). The artifact on disk wins over the code (the day
directory already existed, so the day was never regenerated), so the delivery CHECKS
the artifact it is about to publish and refuses a stale one, so the day is regenerated
instead of published.

The name the estate publishes is the one
tools.synthetic_clouds.generate.naming.resource_name builds ("eks-cluster-0171").
"""
from __future__ import annotations

import csv
import gzip
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any

import pytest

from tools.synthetic_clouds.deliver import core
from tools.synthetic_clouds.deliver.cluster_names import EKS_CLUSTER_NAME_TAG

DAY = "2026-12-10"

#: The name the estate publishes for the EKS cluster (the API serves this one).
PUBLISHED = "eks-cluster-0171"

#: The names the estate carried before SIM-K8S-F1.
STALE_NAMES = (
    "eks_cluster-0171",
    "eks_cluster-0201 (do not delete)",
    "eks_cluster-0021_FINAL_v2",
    "prodeks_cluster-0171COPY",
    "TEMP-eks_cluster-0081",
)


class _S3(BaseHTTPRequestHandler):
    """An S3 stand-in: records the objects the delivery writes."""

    written: list[str] = []

    def do_PUT(self) -> None:  # noqa: N802 - the name is the BaseHTTPRequestHandler one
        length = int(self.headers.get("Content-Length", "0"))
        if length:
            self.rfile.read(length)
        type(self).written.append(self.path)
        self.send_response(200)
        self.end_headers()

    def log_message(self, *args: object) -> None:
        """Silences the server log."""


@pytest.fixture
def s3() -> str:
    _S3.written = []
    httpd = HTTPServer(("127.0.0.1", 0), _S3)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    host, port = httpd.server_address[0], httpd.server_address[1]
    return f"http://{host!s}:{port!s}"


def _legacy(path: Path, value: str) -> Path:
    """The legacy CUR of a day: a CSV.gz with the cluster name in its own column."""
    path.parent.mkdir(parents=True, exist_ok=True)
    column = f"resourceTags/{EKS_CLUSTER_NAME_TAG}"
    with gzip.open(path, "wt", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=["lineItem/UsageType", column], lineterminator="\n")
        writer.writeheader()
        writer.writerow({"lineItem/UsageType": "BoxUsage:t3.medium", column: value})
    return path


def _parquet(path: Path, columns: dict[str, list[str]]) -> Path:
    """One parquet file with the given string columns."""
    import pyarrow as pa
    import pyarrow.parquet as pq

    path.parent.mkdir(parents=True, exist_ok=True)
    table = pa.table({name: pa.array(values, type=pa.string()) for name, values in columns.items()})
    pq.write_table(table, path)
    return path


def _focus(path: Path, value: str) -> Path:
    """The FOCUS 1.2 export of a day: the cluster name inside the Tags list."""
    return _parquet(path, {"Tags": [json.dumps([[EKS_CLUSTER_NAME_TAG, value]])]})


def _cur2(path: Path, value: str) -> Path:
    """The CUR 2.0 export of a day: the cluster name inside the two tag maps."""
    return _parquet(
        path,
        {
            "resource_tags": [json.dumps({EKS_CLUSTER_NAME_TAG: value})],
            "tags": [json.dumps({f"resourceTags/{EKS_CLUSTER_NAME_TAG}": value})],
        },
    )


def _render_root(tmp_path: Path, value: str) -> Path:
    """A day render tree with the three AWS billing artifacts."""
    root = tmp_path / DAY / "123-medium-USD" / "render"
    _legacy(root / "cur_legacy_aws" / "cur-legacy" / "cur" / "20261201-20261231" / "run" / "cur-1.csv.gz", value)
    _focus(root / "aws_focus" / "focus12-full" / "focus" / "data" / "billing_period=2026-12" / "run" / "focus-00001.snappy.parquet", value)
    _cur2(root / "cur2_aws" / "cur2-full" / "cur2" / "data" / "BILLING_PERIOD=2026-12" / "run" / "cur2-00001.snappy.parquet", value)
    return root


@pytest.mark.parametrize("name", STALE_NAMES)
def test_a_stale_cluster_name_is_refused(tmp_path: Path, name: str) -> None:
    """Every shape the estate carried before SIM-K8S-F1 is refused."""
    problems = core.aws_artifact_problems(_render_root(tmp_path, name))
    assert problems, name
    assert name in problems[0]


def test_the_published_cluster_name_has_no_problem(tmp_path: Path) -> None:
    """The name the API publishes is the one the delivery accepts."""
    assert core.aws_artifact_problems(_render_root(tmp_path, PUBLISHED)) == []


def test_an_unreadable_artifact_does_not_stop_the_judgement(tmp_path: Path) -> None:
    """A file the guard cannot read is skipped, not fatal.

    The guard refuses a NAME, not a file it cannot parse: a surface directory
    may hold a file that is not a readable parquet (the delivery of a surface
    uploads bytes, it does not validate them). Such a file carries no cluster
    name to judge, so the guard moves on -- and the stale name in the OTHER
    artifact of the same day is still refused.
    """
    root = _render_root(tmp_path, PUBLISHED)
    lixo = root / "cur2_aws" / "cur2-full" / "cur2" / "data" / "BILLING_PERIOD=2026-12" / "run" / "lixo.parquet"
    lixo.write_bytes(b"cur")
    stale = _render_root(tmp_path, "eks_cluster-0171")
    problemas = core.aws_artifact_problems(stale)
    assert problemas, "the stale name of the other artifact must still be refused"
    assert "eks_cluster-0171" in problemas[0]
    assert lixo.exists()


def test_a_stale_artifact_is_not_published(s3: str, tmp_path: Path) -> None:
    """Nothing reaches the S3 store: the day is refused, not published half-way."""
    daily = tmp_path
    _render_root(tmp_path, "eks_cluster-0171")
    with pytest.raises(ValueError) as erro:
        core.deliver_aws(
            core.date.fromisoformat(DAY),
            daily_root=daily,
            endpoint=s3,
            bucket=core.DEFAULT_AWS_BUCKET,
            prefix="focus12-full",
            export_name=core.DEFAULT_AWS_EXPORT_NAME,
        )
    assert "eks_cluster-0171" in str(erro.value)
    assert _S3.written == []


def test_the_current_artifact_is_published(s3: str, tmp_path: Path) -> None:
    """The current artifact goes to the S3 store."""
    daily = tmp_path
    root = _render_root(tmp_path, PUBLISHED)
    # The FOCUS export is the folder the delivery uploads; the tree above has it.
    written = core.deliver_aws(
        core.date.fromisoformat(DAY),
        daily_root=daily,
        endpoint=s3,
        bucket=core.DEFAULT_AWS_BUCKET,
        prefix="focus12-full",
        export_name=core.DEFAULT_AWS_EXPORT_NAME,
    )
    assert written == 1
    assert _S3.written
    assert root.is_dir()
