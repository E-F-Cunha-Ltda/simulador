"""Export the billing rows of each seeded cluster, as the generator renders them (run with the GENERATOR venv).

The contract test runs in the CloudPilot interpreter, which cannot import the generator. This script writes, into
``deploy/k8s-kwok/.state/contract/billing/`` (git-ignored), what the cost path of each cloud reads:

* ``aws.json``   the FOCUS 1.2 records (``render/focus_aws.py::_record`` + ``_tag_json``) of the billing lines of the
  seeded EKS cluster: the columns CloudPilot's ingestion maps into ``focus_cost_records`` and that
  ``cur_cluster_cost`` reads (ServiceName, EffectiveCost, ChargePeriodStart, ResourceId, SubAccountId, Tags);
* ``gcp.json``   the renderer's OWN ``CREATE SCHEMA`` / ``CREATE TABLE`` of the resource-level billing export and
  its ``INSERT`` statements restricted to the lines of the seeded GKE cluster (``gcp_bigquery_topology``), which
  the harness executes in the BigQuery emulator, with the fully-qualified table name and the row count;
* `live-<cloud>.json` the seeded cluster as the seeder wrote it (bundle + add-ons, KWOK phases, tick usage), the
  source of every per-namespace expectation (`_expected.py`).

The rows are the renderer's, never recomputed here; the cluster is the one the bundle selected.

    D:\\Projetos\\Simulador\\.venv\\Scripts\\python.exe tests\\contract_cloudpilot\\export_billing.py
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))

from tools.synthetic_clouds.generate.estate_builder import build_estate  # noqa: E402
from tools.synthetic_clouds.generate.k8s_content import HML_ACCOUNTS, select_cluster  # noqa: E402
from tools.synthetic_clouds.k8s_content.bundle import HML_PROFILE, HML_SEED  # noqa: E402
from tools.synthetic_clouds.render import focus_aws  # noqa: E402
from tools.synthetic_clouds.render import gcp_bigquery_topology as topo  # noqa: E402

OUT = REPO / "deploy" / "k8s-kwok" / ".state" / "contract" / "billing"


def _aws() -> list[dict[str, object]]:
    estate = build_estate(HML_SEED, HML_PROFILE["aws"], "USD")
    cluster = select_cluster(estate, HML_ACCOUNTS["aws"], "aws")
    lookups = focus_aws._Lookups(estate)
    rows = []
    for line in focus_aws._aws_lines(estate):
        if line.resource_uuid != cluster.identity.uuid:
            continue
        record = focus_aws._record(line, lookups)
        record["Tags"] = focus_aws._tag_json(line, lookups)
        rows.append({k: record[k] for k in (
            "ServiceName", "EffectiveCost", "BilledCost", "ChargePeriodStart", "ChargePeriodEnd", "ChargeCategory",
            "ResourceId", "SubAccountId", "Tags", "BillingPeriodStart",
        )})
    return rows


def _gcp() -> tuple[str, list[str], int, dict[str, float]]:
    estate = build_estate(HML_SEED, HML_PROFILE["gcp"], "USD")
    cluster = select_cluster(estate, HML_ACCOUNTS["gcp"], "gcp")
    renderer = topo.GcpBigQueryTopologyRenderer()
    names = topo._resolve_names(estate, renderer.project, renderer.user_dataset, renderer.location)
    fields = topo.fields_for("detailed")
    lines = topo._gcp_lines(estate)
    credits = topo._allocate_credits(estate, lines, names)
    resource_names = topo._resource_name_by_uuid(estate)
    sources = topo._value_sources(estate)
    clusters = topo.gke_cluster_uuids(estate)
    rows = [
        topo.build_row(fields, topo.detailed_values(
            line, topo._standard_values(line, estate, credits, resource_names, renderer.location, sources),
            resource_names, clusters,
        ))
        for line in lines
        if line.resource_uuid == cluster.identity.uuid
    ]
    statements = [
        topo._create_schema(names.user_dataset, names.project),
        topo._create_resource_table(names.resource_table),
        *topo._insert_statements(names.resource_table, fields, rows),
    ]
    # What CloudPilot's GKE query sums per day (SUM(cost) + SUM(credits.amount), providers/gcp.py), from the rows.
    net: dict[str, float] = {}
    for row in rows:
        day = row["usage_start_time"].date().isoformat()
        net[day] = net.get(day, 0.0) + row["cost"] + sum(c["amount"] for c in row["credits"])
    return names.resource_table, statements, len(rows), {d: round(v, 6) for d, v in sorted(net.items())}


def _live(cluster_dir: str) -> dict[str, object]:
    """What the seeded cluster holds, by the seeder's OWN code: the bundle's pods plus the add-ons
    (``k8s_seed.seed.with_addons``), each pod's phase as KWOK leaves it (a Job pod is completed by KWOK, FEAT-002
    finding c, and a completed pod has no live metrics), and the usage the seeder annotated at the tick instant
    (``k8s_seed.seed.expected_usage``, the clock in ``.state/<cluster>/tick.txt``)."""
    from datetime import datetime

    from tools.synthetic_clouds.k8s_seed.seed import expected_usage, with_addons

    state = REPO / "deploy" / "k8s-kwok" / ".state" / cluster_dir
    bundle = json.loads((state / "bundle" / "bundle.json").read_text(encoding="utf-8"))
    at = datetime.fromisoformat((state / "tick.txt").read_text(encoding="utf-8").strip().replace("Z", "+00:00"))
    full = with_addons(bundle)
    usage = expected_usage(bundle, at)
    pods = []
    for pod in full["pods"]:
        completed = (pod.get("owner") or {}).get("kind") == "Job"
        pods.append({
            "namespace": pod["namespace"], "name": pod["name"], "owner": pod.get("owner"),
            "phase": "Succeeded" if completed else pod["phase"], "containers": pod["containers"],
            "usage": None if completed else {c: list(v) for c, v in usage[(pod["namespace"], pod["name"])].items()},
        })
    workloads = [{k: w[k] for k in ("kind", "namespace", "name", "labels", "containers")} for w in full["workloads"]]
    return {"tick": at.isoformat(), "pods": pods, "workloads": workloads}


def deliver_cur(endpoint: str, bucket: str) -> int:
    """Render the legacy CUR of the HML AWS estate and publish it with the REAL deliverer (FEAT-006 decision 4).

    ``deliver.surfaces_delivery.deliver_aws_surface`` with the ``aws/cur-legacy`` row of the delivery table: the
    same keys the daily delivery writes in HML (``DELIVERY_AWS_ENDPOINT=http://aws-sim:8086``).
    """
    from tools.synthetic_clouds.deliver import surfaces, surfaces_delivery
    from tools.synthetic_clouds.render.cur_legacy_aws import AwsCurLegacyRenderer

    render_root = OUT.parent / "render"
    estate = build_estate(HML_SEED, HML_PROFILE["aws"], "USD")
    AwsCurLegacyRenderer().render(estate, render_root)
    entry = next(row for row in surfaces.AWS_SURFACES if row.surface == "aws/cur-legacy")
    return surfaces_delivery.deliver_aws_surface(entry, render_root, endpoint=endpoint, bucket=bucket)


def main() -> int:
    if len(sys.argv) == 4 and sys.argv[1] == "--deliver-cur":
        print(f"cur-legacy objects delivered: {deliver_cur(sys.argv[2], sys.argv[3])}")
        return 0
    OUT.mkdir(parents=True, exist_ok=True)
    aws = _aws()
    (OUT / "aws.json").write_text(json.dumps(aws, indent=1, sort_keys=True) + "\n", encoding="utf-8", newline="\n")
    table, statements, count, net = _gcp()
    gcp = {"table": table, "rows": count, "net_cost_by_day": net, "statements": statements}
    (OUT / "gcp.json").write_text(json.dumps(gcp, indent=1) + "\n", encoding="utf-8", newline="\n")
    for cloud, cluster_dir in (("aws", "eks"), ("azure", "aks"), ("gcp", "gke")):
        (OUT / f"live-{cloud}.json").write_text(json.dumps(_live(cluster_dir), indent=1, sort_keys=True) + "\n", encoding="utf-8", newline="\n")
    print(f"aws: {len(aws)} FOCUS rows; gcp: {count} rows into {table}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
