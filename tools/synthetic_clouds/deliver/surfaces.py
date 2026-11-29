"""Onde cada superfície vai, e o que se escreve lá — a tabela da entrega.

Este módulo é a **tabela** que a camada de entrega (``deliver/core.py``)
consulta: para cada superfície, o directório do render, a chave/caminho
relativo que o artefacto ocupa, e o que **não** se publica.

**A regra que a tabela impõe.** O render escreve, ao lado do artefacto, os
ficheiros de conferência — ``_provenance.json``, ``field_projection/``,
``notifications/``, ``extracted/``, ``shape/``, ``NTANetAnalytics.json`` —
que **nenhuma nuvem publica**. Uma entrega que copiasse a árvore inteira
publicaria ficheiros que não são do provedor, e o ``_provenance.json`` (que o
próprio repositório chama *"scaffolding, never presented as a provider
artifact"*) ficaria no bucket. Por isso cada superfície declara **o que se
publica** e **o que fica de fora**, e a regra de exclusão é a mesma para
todas: um directório ou ficheiro de conferência nunca sai.

**O caminho relativo não é reescrito.** A chave que o leitor usa é a que o
render produziu: o renderer do flow log da AWS já emite
``AWSLogs/<conta>/vpcflowlogs/<região>/<ano>/<mês>/<dia>/`` (o template
oficial), e o da Azure já emite o contentor ``insights-logs-*`` com o
``resourceId=`` do registo. Reescrever o caminho seria inventar um namespace
— e a entrega que publica sob um nome que ninguem lê é a entrega muda que o
``tests/test_deliver_namespace.py`` existe para apanhar.

**O prefixo.** As quatro superfícies AWS que publicam sob um prefixo
próprio (o ``focus12-full``, o ``cur2-full``, o ``vpc-flow-logs``) são
prefixos **do render** (``render/focus_aws.py::S3_PREFIX`` e companhia), e
não nomes de entrega: são o que o renderizador emite, e por isso o que o
leitor configured espera. As que publicam na raiz do bucket não levam
prefixo nenhum.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class SurfaceDelivery:
    """Where one surface goes, and what is written there."""

    #: The surface id, as the specs name it (``aws/vpc-flow-logs-s3``).
    surface: str

    #: The directory the renderer writes, relative to the render root.
    render_dir: str

    #: The key prefix, relative to the bucket root. Empty means the bucket
    #: root -- which is what the Config snapshot and the Security Hub exports
    #: use, because their path templates start at ``AWSLogs/``.
    prefix: str = ""

    #: The path, relative to ``render_dir``, of the artefact to publish.
    #: Empty means "the whole tree under render_dir".
    include: str = ""

    #: Directories and files that are audit material and are never published.
    exclude: tuple[str, ...] = ()

    #: The store this surface goes to: ``s3``, ``azure-blob-storage`` or
    #: ``bigquery``.
    store: str = "s3"

    #: Why the surface is published the way it is -- one line, for the
    #: provenance of the decision.
    note: str = ""
    #: ``True`` when the surface is NOT part of the daily delivery: it has no
    #: CloudPilot reader (``--consumers``: "sem leitura"), so publishing it every
    #: day only costs time. It stays rendered, proved and deliverable on demand
    #: (``--include-opt-in``). The spec ``delivery`` block is NOT changed: it states
    #: where the PROVIDER delivers, not this project's cadence.
    #: Five other sem leitura artifact surfaces (BCM CUR 2.0, GCP pricing,
    #: asset inventory, SCC findings, Azure cost-details) STAY daily on purpose:
    #: measured at ~0.15 s together, the cost does not justify the exclusion,
    #: and their tables/exports are what HML screens would read next.
    opt_in: bool = False
    #: ``True`` when the upload order is part of the contract (the BCM reader
    #: takes the newest ``LastModified`` of a period), so the objects go up
    #: serially, in sorted order. ``False`` objects are independent keys and go
    #: up in parallel.
    ordered: bool = False


#: Audit material that is never published, whatever the surface. The
#: `_provenance.json` is this project's own scaffolding: it records how the
#: artefact was produced, and no cloud publishes it.
AUDIT_MATERIAL: tuple[str, ...] = (
    "_provenance.json",
    "field_projection",
    "notifications",
    "extracted",
    "shape",
    "NTANetAnalytics.json",
    "NTAIpDetails.json",
    "export_request.json",
    "bigquery_destination.json",
    "gcs_destination.json",
    "partition_extra_columns.json",
    "partition_key_enum.json",
    "iam_policy_schema_rows.json",
    "org_policy_schema_rows.json",
    "resource_messages.json",
)


#: The AWS surfaces, and where each one goes.
AWS_SURFACES: tuple[SurfaceDelivery, ...] = (
    SurfaceDelivery(
        surface="aws/bcm-data-exports-focus12",
        ordered=True,
        render_dir="aws_focus/focus12-full",
        prefix="focus12-full",
        exclude=AUDIT_MATERIAL,
        note="the FOCUS 1.2 export; the key layout is the one the BCM reader lists",
    ),
    SurfaceDelivery(
        surface="aws/bcm-data-exports-cur2",
        ordered=True,
        render_dir="cur2_aws/cur2-full",
        prefix="cur2-full",
        exclude=AUDIT_MATERIAL,
        note="the CUR 2.0 export; the key is data/BILLING_PERIOD=YYYY-MM/<exec>/",
    ),
    SurfaceDelivery(
        surface="aws/cur-legacy",
        ordered=True,
        render_dir="cur_legacy_aws/cur-legacy",
        prefix="cur-legacy",
        exclude=AUDIT_MATERIAL,
        note="the legacy CUR; the key is <name>/yyyymmdd-yyyymmdd/<assemblyId>/ (report versioning)",
    ),
    SurfaceDelivery(
        surface="aws/vpc-flow-logs-s3",
        opt_in=True,
        render_dir="vpc_flow_logs/vpc-flow-logs",
        prefix="vpc-flow-logs",
        exclude=AUDIT_MATERIAL,
        note="the flow logs; the key is AWSLogs/<acct>/vpcflowlogs/<region>/<y>/<m>/<d>/",
    ),
    SurfaceDelivery(
        surface="aws/aws-config-snapshot-s3",
        opt_in=True,
        render_dir="aws_config_snapshot",
        prefix="",
        include="AWSLogs",
        exclude=AUDIT_MATERIAL,
        note="the Config snapshot; the key is AWSLogs/<acct>/Config/<region>/<y>/<m>/<d>/",
    ),
    SurfaceDelivery(
        surface="aws/security-hub-ocsf-export",
        opt_in=True,
        render_dir="security_hub_ocsf_export",
        prefix="security-hub-ocsf",
        include="security_hub_ocsf_findings.jsonl",
        exclude=AUDIT_MATERIAL,
        note="the OCSF export; the AWS publishes only an ObjectPrefix, so the prefix is declared here",
    ),
)


#: The Azure surfaces: the flow logs, into their own storage accounts.
AZURE_SURFACES: tuple[SurfaceDelivery, ...] = (
    SurfaceDelivery(
        surface="azure/nsg-flow-logs-v2",
        opt_in=True,
        render_dir="azure_nsg_flow_logs",
        prefix="",
        include="insights-logs-networksecuritygroupflowevent",
        exclude=AUDIT_MATERIAL,
        store="azure-blob-storage",
        note="the NSG flow logs; the blob path is the resourceId= of the record",
    ),
    SurfaceDelivery(
        surface="azure/vnet-flow-logs",
        opt_in=True,
        render_dir="azure_vnet_flow_logs",
        prefix="",
        include="insights-logs-flowlogflowevent",
        exclude=AUDIT_MATERIAL,
        store="azure-blob-storage",
        note="the VNet flow logs; the blob document itself is empty -- the layout is the artefact",
    ),
)


#: The GCP surfaces: into BigQuery tables.
GCP_SURFACES: tuple[SurfaceDelivery, ...] = (
    SurfaceDelivery(
        surface="gcp/billing-export-pricing",
        render_dir="gcp_bigquery_topology",
        prefix="",
        include="12_rows_pricing.json",
        exclude=AUDIT_MATERIAL,
        store="bigquery",
        note="the pricing table; the day is pricing_as_of_time, not usage_start_time",
    ),
    SurfaceDelivery(
        surface="gcp/cloud-asset-inventory-compute-instance",
        render_dir="gcp_asset_inventory",
        prefix="",
        include="resource_schema_rows.json",
        exclude=AUDIT_MATERIAL,
        store="bigquery",
        note=(
            "the asset inventory; the table is assets_<assetType>, as the service names it, "
            "and the rows are the RESOURCE content type -- the schema the provider publishes "
            "for BigQuery. The asset_message envelope (assets.ndjson) is the Cloud Storage "
            "file, not a table schema"
        ),
    ),
    SurfaceDelivery(
        surface="gcp/security-command-center-findings-bigquery",
        render_dir="gcp_scc_findings",
        prefix="",
        include="findings_rows.json",
        exclude=AUDIT_MATERIAL,
        store="bigquery",
        note=(
            "the SCC findings; the day is event_time and the row is finding_id, so the "
            "export appends without stacking on a re-run"
        ),
    ),
)


#: Every surface this table describes.
SURFACES: tuple[SurfaceDelivery, ...] = (
    *AWS_SURFACES,
    *AZURE_SURFACES,
    *GCP_SURFACES,
)


def by_surface() -> dict[str, SurfaceDelivery]:
    """Return the table indexed by surface id."""
    return {entrada.surface: entrada for entrada in SURFACES}


def is_audit_material(relative: str) -> bool:
    """True when the path, relative to the artefact root, is audit material.

    The check is on the **first** path segment: ``field_projection/x.json``
    is audit material, and ``AWSLogs/.../notifications.json`` is not -- the
    Config snapshot has a ``notifications/`` directory of its own, and it is
    a documented part of that surface (the SNS payload), not audit material.
    The per-surface ``exclude`` list is what decides that.
    """
    primeiro = relative.replace("\\", "/").split("/", 1)[0]
    return primeiro in AUDIT_MATERIAL


__all__ = [
    "AUDIT_MATERIAL",
    "AWS_SURFACES",
    "AZURE_SURFACES",
    "GCP_SURFACES",
    "SURFACES",
    "SurfaceDelivery",
    "by_surface",
    "is_audit_material",
]
