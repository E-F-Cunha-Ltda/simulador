"""Renderers of the GCP read-API surfaces closed by FEAT-003.

* ``gcp/compute-disks-aggregated-list`` -- ``disks.aggregatedList`` per project
* ``gcp/sqladmin-instances-list``       -- ``instances.list`` (Cloud SQL Admin v1beta4) per project

One JSON document per project, at the path the documented URI addresses, built by the module
the gcp-sim emulator also imports (:mod:`._gcp_read_api`). Members the estate cannot source are
``unverified`` in the specs and absent; ``_require_projection`` fails closed on a member outside
the spec or a value outside the projected set.
"""
from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

from tools.synthetic_clouds.fidelity.spec import SurfaceSpec, load_spec
from tools.synthetic_clouds.model.estate import CanonicalEstate
from tools.synthetic_clouds.render import _gcp_read_api as api
from tools.synthetic_clouds.render.base import RenderError

_SPECS = Path(__file__).resolve().parents[3] / "specs" / "gcp"


def _spec(slug: str) -> SurfaceSpec:
    return load_spec(_SPECS / f"{slug}.schema.json")


def _require_projection(
    spec: SurfaceSpec, scope: str, record: dict[str, Any], projected: frozenset[str], where: str
) -> None:
    """Fail closed on a member outside the spec set, or a value outside the projected set."""
    documented = {c.name for c in spec.columns_for(scope) if c.belongs_to_schema}
    unknown = sorted(set(record) - documented)
    if unknown:
        raise RenderError(f"{spec.surface}: {where} emitiu membros fora da spec: {unknown}")
    unsourced = sorted(k for k, v in record.items() if v is not None and k not in projected)
    if unsourced:
        raise RenderError(
            f"{spec.surface}: {where} preencheu colunas sem fonte no modelo canonico (lacuna, nao valor): {unsourced}"
        )


def _write(path: Path, payload: Any) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return path


class _ProjectDocumentRenderer:
    """Common shape: one document per project, one ``_provenance.json``."""

    name: str
    slug: str
    resource_type: str
    path_template: str  # ``{project}`` placeholder
    response_name: str
    top_scope: str
    item_scope: str
    top_projected: frozenset[str]
    item_projected: frozenset[str]
    endpoint: str
    derivations: list[dict[str, str]]

    def _document(self, estate: CanonicalEstate, project: str) -> dict[str, Any]:  # pragma: no cover
        raise NotImplementedError

    def _items(self, document: dict[str, Any]) -> list[dict[str, Any]]:  # pragma: no cover
        raise NotImplementedError

    def render(self, estate: CanonicalEstate, out_dir: Path) -> list[Path]:
        spec = _spec(self.slug)
        target = out_dir / self.name
        written: list[Path] = []
        counts: dict[str, int] = {}
        for project in api.project_ids(estate, self.resource_type):
            document = self._document(estate, project)
            _require_projection(spec, self.top_scope, document, self.top_projected, f"projeto {project}")
            items = self._items(document)
            for index, item in enumerate(items):
                _require_projection(spec, self.item_scope, item, self.item_projected, f"{project} item {index}")
            counts[project] = len(items)
            written.append(_write(target / self.path_template.format(project=project), document))
        written.append(
            _write(
                target / "_provenance.json",
                {
                    "kind": "provenance",
                    "surface": spec.surface,
                    "spec": f"specs/gcp/{self.slug}.schema.json",
                    "renderer": self.name,
                    "mechanism": {"kind": "read_api", "endpoint": self.endpoint, "artifact_format": "json"},
                    "counts": {"projects": len(counts), "items": sum(counts.values()), "by_project": counts},
                    "columns": {s.name: [c.name for c in s.columns] for s in spec.sets},
                    "model_gaps": [{"field": item.name, "reason": item.reason} for item in spec.unverified_fields],
                    "not_generated": [],
                    "derivations": self.derivations,
                },
            )
        )
        return written


class GcpComputeDisksAggregatedListRenderer(_ProjectDocumentRenderer):
    """``disks.aggregatedList``: one ``DiskAggregatedList`` per project."""

    name = "gcp_compute_disks_aggregated_list"
    slug = "compute-disks-aggregated-list"
    resource_type = api.DISK
    path_template = "projects/{project}/aggregated/disks.json"
    top_scope = "aggregated-list"
    item_scope = "disk"
    top_projected = frozenset({"kind", "items", "nextPageToken"})
    item_projected = frozenset({"kind", "name", "type", "status", "labels", "sizeGb", "users"})
    endpoint = "GET https://compute.googleapis.com/compute/v1/projects/{project}/aggregated/disks"
    derivations = [
        {"field": "status", "reason": "o estado so fatura disco que existe; READY e a leitura do enum documentado para disco faturado (o estado nao modela estados intermediarios)."},
        {"field": "type", "reason": "SKU gcp-pd-ssd -> diskTypes/pd-ssd, mapa fechado do catalogo do gerador; a zona e derivada da regiao + letra estavel do uuid, e e a da instancia quando o disco esta anexado (um disco so anexa dentro da propria zona)."},
        {"field": "sizeGb", "reason": "a capacidade do DiskProfile do estado (catalogo 20/100/500 GiB escolhido pelo hash do uuid do disco); escrita como string, o formato int64 do discovery."},
        {"field": "users", "reason": "a instancia do DiskProfile, na forma projects/<projeto>/zones/<zona>/instances/<nome> que a pagina documenta; ausente num disco que o perfil afirma desanexado."},
    ]

    def _document(self, estate: CanonicalEstate, project: str) -> dict[str, Any]:
        return api.aggregated_disks(estate, project)

    def _items(self, document: dict[str, Any]) -> list[dict[str, Any]]:
        return [disk for scoped in document["items"].values() for disk in scoped["disks"]]


class GcpSqladminInstancesListRenderer(_ProjectDocumentRenderer):
    """``instances.list``: one ``InstancesListResponse`` per project."""

    name = "gcp_sqladmin_instances_list"
    slug = "sqladmin-instances-list"
    resource_type = api.CLOUD_SQL
    path_template = "sql/v1beta4/projects/{project}/instances.json"
    top_scope = "instances-list"
    item_scope = "database-instance"
    top_projected = frozenset({"kind", "items"})
    item_projected = frozenset({"kind", "name", "project", "region", "state", "databaseVersion", "settings"})
    endpoint = "GET https://sqladmin.googleapis.com/sql/v1beta4/projects/{project}/instances"
    derivations = [
        {"field": "state", "reason": "o estado so fatura instancia que existe; RUNNABLE e a leitura do enum documentado para instancia faturada."},
        {"field": "databaseVersion", "reason": "o SqlInstanceProfile do estado: um valor do enum SqlDatabaseVersion (MYSQL_5_7, MYSQL_8_0, MYSQL_8_4) escolhido pelo hash do uuid da instancia."},
        {"field": "settings", "reason": "apenas settings.tier, do SqlInstanceProfile (exemplo db-custom-1-3840 da pagina de instances); os demais membros de Settings ficam em unverified."},
    ]

    def _document(self, estate: CanonicalEstate, project: str) -> dict[str, Any]:
        return api.sql_instances_list(estate, project)

    def _items(self, document: dict[str, Any]) -> list[dict[str, Any]]:
        return list(document["items"])


#: Kept so a reader (and the tests) can see the full set at a glance.
RENDERERS: tuple[Callable[[], Any], ...] = (
    GcpComputeDisksAggregatedListRenderer,
    GcpSqladminInstancesListRenderer,
)
