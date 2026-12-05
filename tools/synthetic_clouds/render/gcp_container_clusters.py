"""Kubernetes Engine ``projects.locations.clusters.list``: the ``ListClustersResponse``.

This surface is an API response, and the artifact IS the response
-----------------------------------------------------------------------
``specs/gcp/container-clusters.md`` says it in its own words: *"Isso **nao e um export de
arquivo**: e uma resposta de API do plano de controle"*. The Kubernetes Engine API publishes no
durable export: no blob, no partition, no compression, no manifest. What it publishes is the
response body of

``GET https://container.googleapis.com/v1/{parent=projects/*/locations/*}/clusters``

("If successful, the response body contains an instance of ListClustersResponse"), in
``application/json``. An API response is an artifact like any other: the sibling surfaces
``gcp/compute-instances-rest`` and ``aws/ec2-describe-instances`` are responses too, and both
have a renderer whose output the golden test confronts with the specification.

The artifacts, and where each value comes from
------------------------------------------------
Four files, and they are ONE response split by set -- never assembled in parallel, so they
cannot disagree:

============================  =====================================================
file                         set
============================  =====================================================
``clusters-response.json``   ``list-clusters-response`` -- the envelope
``clusters.json``            ``cluster`` -- one record per cluster
``master-auth.json``         ``master-auth`` -- the ``MasterAuth`` object, flattened
``request-parameters.json``   ``request-parameters`` -- the ``parent`` each envelope answers
============================  =====================================================

The envelope is emitted **per project**, with the location ``"-"`` -- the form the method
publishes ("Location \\"-\\" matches all zones and all regions"), so one envelope carries every
cluster of the project and each record says which location it is in. The ``parent`` in
``request-parameters.json`` is the request that envelope answers, in the published form
``projects/<project>/locations/<location>``.

===========================  =====================================================
documented member           canonical source
===========================  =====================================================
``name``                    ``Resource.resource_name`` (verbatim)
``selfLink``                the canonical resource NAME, built from the estate:
                            ``projects/<project>/locations/<region>/clusters/<name>``
``endpoint``                ``<uuid>.container.googleapis.com`` (a host, no scheme) -- derived
``location``                ``Resource.region_id``
``masterAuth``              the ``MasterAuth`` object, with ONE member
``clusterCaCertificate``    a synthetic Ed25519 X.509 certificate, derived from the uuid
===========================  =====================================================

Two divergences from the published wording are DECLARED, not silent (both are written in the
spec, in its ``notes`` and in ``unverified``):

* ``endpoint`` is published as *"Output only. The IP address of this cluster's master
  endpoint"*. The estate carries no address for a cluster, so the simulator publishes a HOST
  name derived from the resource's uuid, with no scheme: the same paragraph shows the endpoint
  being used at ``https://username:password@endpoint/``, i.e. the client adds the scheme, and
  CloudPilot does exactly that (``f"https://{endpoint}"``). Until 2026-12-04 the value carried
  ``https://`` and every GKE read of the consumer dialled ``https://https://...`` (measured by the
  FEAT-006 contract) -- stable between calls, unique per cluster;
* ``selfLink`` is published as *"Output only. Server-defined URL for the resource"*. What is
  published is the resource NAME, which is the form the method's own path template publishes
  (``{parent=projects/*/locations/*}/clusters/{cluster}``) and every segment of which the estate
  carries. It is a name, not a URL, and the page consulted publishes no URL form to copy.

The CA certificate is a real certificate, and it is deterministic
----------------------------------------------------------------
Ed25519 is used because its signature is deterministic by construction (RFC 8032): a certificate
signed with ECDSA or RSA carries a random nonce and would differ byte for byte between two runs,
and the contract asks for a per-cluster deterministic value. The private key is derived from the
resource uuid, used to sign the certificate and dropped: what the API publishes is the *public*
root of the cluster's trust, and a key is not part of the contract. The validity window is a
fixed range, so the certificate does not depend on the clock either.

``cryptography`` is not a declared dependency of this package, so it is imported inside the
function that needs it -- the core of the renderer does not depend on it (``fidelity/artifacts.py``
does the same with pyarrow).

Provenance never rides inside the artifact: an ingester that reads ``clusters.json`` must see
cloud fields only.
"""

from __future__ import annotations

import base64
import datetime as dt
import hashlib
import json
from functools import lru_cache
from pathlib import Path
from typing import Any

from tools.synthetic_clouds.fidelity.spec import DEFAULT_SPECS_ROOT, SurfaceSpec, load_spec
from tools.synthetic_clouds.model.estate import CanonicalEstate
from tools.synthetic_clouds.model.resource import Resource
from tools.synthetic_clouds.render.base import RenderError

#: A spec de origem, sob ``specs/`` (nunca editada aqui).
_SPEC_FILE = "gcp/container-clusters.schema.json"

#: A superficie que este renderer produz, como a spec a nomeia.
SURFACE = "gcp/container-clusters"

#: O diretorio renderizado sob ``out_dir``.
RENDER_DIR = "gcp_container_clusters"

#: O relatorio de proveniencia, escrito ao lado dos dados (nunca dentro deles).
PROVENANCE_PATH = "_provenance.json"

#: Os quatro artefatos, um por conjunto da spec citada.
RESPONSE_FILE = "clusters-response.json"
CLUSTERS_FILE = "clusters.json"
MASTER_AUTH_FILE = "master-auth.json"
REQUEST_FILE = "request-parameters.json"

# Os conjuntos da spec citada, pelo nome.
RESPONSE_SCOPE = "list-clusters-response"
CLUSTER_SCOPE = "cluster"
MASTER_AUTH_SCOPE = "master-auth"
REQUEST_SCOPE = "request-parameters"

#: O tipo de recurso do estate para um cluster do Kubernetes Engine.
CLUSTER_TYPE = "gke_cluster"

#: A chave operacional do provedor (``ResourceIdentity.provider``), em minusculas.
PROVIDER = "gcp"

#: O host sob o qual a Kubernetes Engine API e servida.
ENDPOINT_HOST = "container.googleapis.com"

#: A localizacao que casa com todas as zonas e todas as regioes. Publicada no metodo:
#: "Location '-' matches all zones and all regions".
ALL_LOCATIONS = "-"

#: A janela de validade do certificado: uma faixa fixa, para que o certificado nao dependa
#: do relogio (um restart nao pode mudar um valor publicado).
NOT_BEFORE = dt.datetime(2026, 1, 1, tzinfo=dt.UTC)
NOT_AFTER = dt.datetime(2036, 1, 1, tzinfo=dt.UTC)

#: A organizacao a que pertence a CA sintetica do cluster.
CA_ORGANIZATION = "synthetic-clouds"

_spec: SurfaceSpec | None = None


def specification() -> SurfaceSpec:
    """Load (once) the cited specification for ``gcp/container-clusters``."""
    global _spec
    if _spec is None:
        _spec = load_spec(DEFAULT_SPECS_ROOT / _SPEC_FILE)
    return _spec


def _names_of(scope: str) -> tuple[str, ...]:
    """Return a set's column names in documentation order, refusing to drop one.

    A column the documentation describes without contracting it must never reach an artifact,
    and a documented column must never be dropped: both are hard errors.
    """
    columns = specification().columns_for(scope)
    refused = tuple(column.name for column in columns if not column.belongs_to_schema)
    if refused:
        raise RenderError(
            f"{RENDER_DIR}: o conjunto {scope!r} da especificacao {SURFACE} marcou colunas "
            f"documentadas como fora do formato: {list(refused)}"
        )
    return tuple(column.name for column in columns)


# The four sets, in documentation order -- derived, not retyped.
_RESPONSE_COLUMNS: tuple[str, ...] = _names_of(RESPONSE_SCOPE)
_CLUSTER_COLUMNS: tuple[str, ...] = _names_of(CLUSTER_SCOPE)
_MASTER_AUTH_COLUMNS: tuple[str, ...] = _names_of(MASTER_AUTH_SCOPE)
_REQUEST_COLUMNS: tuple[str, ...] = _names_of(REQUEST_SCOPE)

#: The columns each set can actually carry a VALUE in, derived from the model and not from a
#: literal. Everything else belongs to the format and must be emitted EMPTY -- a documented
#: member that never reaches the artifact is as unfaithful as one that carries a value nothing
#: in the model supports.
_RESPONSE_PROJECTED: frozenset[str] = frozenset({"clusters"})
_CLUSTER_PROJECTED: frozenset[str] = frozenset({"name", "selfLink", "endpoint", "location", "masterAuth"})
_MASTER_AUTH_PROJECTED: frozenset[str] = frozenset({"clusterCaCertificate"})
_REQUEST_PROJECTED: frozenset[str] = frozenset({"parent"})

#: The ``null-empty`` columns of the spec, by their own word rather than this module's docstring.
_NULL_EMPTY: frozenset[str] = specification().null_empty_names


def _is_empty(value: Any) -> bool:
    """True when ``value`` is this artifact's shape for "no value" (never for zero).

    Zero and ``False`` are REAL values, so treating them as empty would hide a member that the
    API actually returns.
    """
    return value is None or value == "" or value == {} or value == []


def _require_projection(
    record: dict[str, Any],
    columns: tuple[str, ...],
    projected: frozenset[str],
    where: str,
) -> None:
    """Fail closed when a document is not exactly the set's members, or fills a gap.

    Two failures: a divergent member set (a documented member dropped, or a key no
    documentation defines) and a non-null value outside the model-backed ``projected`` names.
    The second is the fabrication rule of this package expressed in code.
    """
    fields = set(record)
    expected = set(columns)
    if fields != expected:
        raise RenderError(
            f"{RENDER_DIR}: {where} com campos diferentes do conjunto emitido: "
            f"sobram={sorted(fields - expected)} faltam={sorted(expected - fields)}"
        )
    filled = sorted(name for name in _NULL_EMPTY & fields if not _is_empty(record[name]))
    if filled:
        raise RenderError(f"{RENDER_DIR}: colunas null-empty receberam valor: {filled}")
    invented = sorted(name for name in fields if not _is_empty(record[name]) and name not in projected)
    if invented:
        raise RenderError(
            f"{RENDER_DIR}: {where} preencheu colunas sem fonte no modelo canonico "
            f"(lacuna, nao valor): {invented}"
        )


def _endpoint(resource: Resource) -> str:
    """The cluster's master endpoint: a host name (no scheme) derived from the resource's uuid.

    Derived, not read: the estate carries no address for the cluster. The uuid makes the value
    unique per cluster and stable across calls, and the host is the one the Kubernetes Engine
    API is served under.
    """
    return f"{resource.identity.uuid}.{ENDPOINT_HOST}"


def _self_link(resource: Resource, project_id: str) -> str:
    """The canonical resource NAME of the cluster.

    The method's own path template publishes the shape -- ``{parent=projects/*/locations/*}/
    clusters/{cluster}`` -- and every segment of it is a field the estate carries: the project
    that owns the cluster (``Resource.parent_scope_id``), the region it sits in
    (``Resource.region_id``) and its own name (``Resource.resource_name``). It is a NAME and not a
    URL; the divergence from the published wording ("Server-defined URL for the resource") is
    declared in the specification.
    """
    return f"projects/{project_id}/locations/{resource.region_id}/clusters/{resource.resource_name}"


@lru_cache(maxsize=512)
def _ca_certificate_pem(resource_uuid: str) -> str:
    """The PEM of the cluster's CA certificate: deterministic, and keyless.

    The private key is derived from the uuid, used to sign the certificate and dropped: what the
    API publishes is the public certificate, and a published key would be a secret the provider
    never published. Ed25519 keeps the signature deterministic, so the same cluster carries the
    same certificate in every process and every restart.
    """
    # Import local: o nucleo do renderer nao depende de ``cryptography``.
    from cryptography import x509
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import ed25519
    from cryptography.x509.oid import NameOID

    seed = hashlib.sha256(f"{resource_uuid}:gke-cluster-ca".encode()).digest()
    key = ed25519.Ed25519PrivateKey.from_private_bytes(seed)
    name = x509.Name(
        [
            x509.NameAttribute(NameOID.ORGANIZATION_NAME, CA_ORGANIZATION),
            x509.NameAttribute(NameOID.COMMON_NAME, f"gke-cluster-ca-{resource_uuid}"),
        ]
    )
    serial = int.from_bytes(hashlib.sha256(f"{resource_uuid}:serial".encode()).digest()[:16], "big")
    certificate = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(serial)
        .not_valid_before(NOT_BEFORE)
        .not_valid_after(NOT_AFTER)
        .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
        .add_extension(
            x509.KeyUsage(
                digital_signature=True,
                content_commitment=False,
                key_encipherment=False,
                data_encipherment=False,
                key_agreement=False,
                key_cert_sign=True,
                crl_sign=True,
                encipher_only=False,
                decipher_only=False,
            ),
            critical=True,
        )
        .sign(key, None)
    )
    return str(certificate.public_bytes(serialization.Encoding.PEM).decode("ascii"))


def _ca_certificate(resource: Resource) -> str:
    """The base64-encoded CA certificate, as the reference publishes it."""
    return base64.b64encode(_ca_certificate_pem(resource.identity.uuid).encode("ascii")).decode("ascii")


def _master_auth(resource: Resource) -> dict[str, Any]:
    """The ``MasterAuth`` object, with the ONE member the estate answers for.

    The other five members of ``MasterAuth`` are not emitted: ``clientKey`` is a PRIVATE key
    (the simulator derives one to sign the certificate and never publishes it), ``username`` and
    ``password`` are deprecated and the estate models no basic-authentication account, and
    ``clientCertificate``/``clientCertificateConfig`` require a client-certificate configuration
    the estate does not carry. All five are registered in ``unverified``.
    """
    record: dict[str, Any] = {"clusterCaCertificate": _ca_certificate(resource)}
    _require_projection(record, _MASTER_AUTH_COLUMNS, _MASTER_AUTH_PROJECTED, f"masterAuth de {resource.resource_name}")
    return record


def _cluster(resource: Resource, project_id: str) -> dict[str, Any]:
    """The five published members of ``Cluster`` that the route serves."""
    record: dict[str, Any] = {
        "name": resource.resource_name,
        "selfLink": _self_link(resource, project_id),
        "endpoint": _endpoint(resource),
        "location": resource.region_id,
        "masterAuth": _master_auth(resource),
    }
    _require_projection(record, _CLUSTER_COLUMNS, _CLUSTER_PROJECTED, f"cluster {resource.resource_name}")
    return record


def _gcp_projects(estate: CanonicalEstate) -> tuple[str, ...]:
    """Every GCP project the estate carries, in estate order.

    A project the estate carries but that owns no cluster still gets an envelope: the route
    answers an empty ``clusters[]`` for it, and an estate that hid the project would hide the
    fact that it owns no cluster.
    """
    return tuple(
        project.project_id
        for org in estate.gcp_orgs
        for folder in org.folders
        for project in folder.projects
    )


def _clusters_by_project(estate: CanonicalEstate) -> dict[str, list[Resource]]:
    """The estate's GKE clusters, grouped by the project that owns them.

    Ordering is by ``resource_name``, which is the order the route publishes (the emulator's
    ``scope.resources_of_type`` sorts the same way): the estate's own order is by uuid, which no
    wire shape sorts by.
    """
    grouped: dict[str, list[Resource]] = {}
    for resource in estate.resources:
        if resource.identity.provider != PROVIDER or resource.resource_type != CLUSTER_TYPE:
            continue
        grouped.setdefault(resource.parent_scope_id, []).append(resource)
    return {project: sorted(rows, key=lambda item: item.resource_name) for project, rows in sorted(grouped.items())}


def _request(project_id: str) -> dict[str, Any]:
    """The request an envelope answers, in the published ``parent`` form.

    The location is ``"-"`` -- the wildcard the method publishes ("Location '-' matches all
    zones and all regions") -- because the envelope carries every cluster of the project. The
    two deprecated query parameters (``projectId`` and ``zone``) are not sent and not recorded:
    the method replaced both with ``parent``.
    """
    record: dict[str, Any] = {"parent": f"projects/{project_id}/locations/{ALL_LOCATIONS}"}
    _require_projection(record, _REQUEST_COLUMNS, _REQUEST_PROJECTED, f"request de {project_id}")
    return record


class GcpContainerClustersRenderer:
    """Projects the canonical estate's GKE clusters as ``projects.locations.clusters.list`` returns them."""

    name = "gcp_container_clusters"

    def render(self, estate: CanonicalEstate, out_dir: Path) -> list[Path]:
        """Write the four artifacts under ``out_dir/gcp_container_clusters/``; return written paths."""
        target = out_dir / RENDER_DIR
        target.mkdir(parents=True, exist_ok=True)
        written: list[Path] = []

        by_project = _clusters_by_project(estate)
        projects = list(_gcp_projects(estate))
        for project in by_project:
            if project not in projects:
                projects.append(project)

        responses: list[dict[str, Any]] = []
        clusters: list[dict[str, Any]] = []
        master_auths: list[dict[str, Any]] = []
        requests: list[dict[str, Any]] = []

        for project_id in projects:
            records = [_cluster(resource, project_id) for resource in by_project.get(project_id, [])]
            response: dict[str, Any] = {"clusters": records, "missingZones": []}
            _require_projection(response, _RESPONSE_COLUMNS, _RESPONSE_PROJECTED, f"envelope de {project_id}")
            responses.append(response)
            requests.append(_request(project_id))
            # Everything derived comes out of the RECORD, never from the model in parallel: that
            # is what makes it impossible for the flattened artifacts to disagree with what is
            # inside the envelope's ``clusters``.
            for record in records:
                clusters.append(record)
                master_auths.append(record["masterAuth"])

        _write_json(target / RESPONSE_FILE, responses, written)
        _write_json(target / CLUSTERS_FILE, clusters, written)
        _write_json(target / MASTER_AUTH_FILE, master_auths, written)
        _write_json(target / REQUEST_FILE, requests, written)
        written.append(self._write_provenance(target, responses, clusters, requests))
        return written

    def _write_provenance(
        self,
        target: Path,
        responses: list[dict[str, Any]],
        clusters: list[dict[str, Any]],
        requests: list[dict[str, Any]],
    ) -> Path:
        """Write the sibling provenance report: the spec, the mechanism, the counts, the gaps.

        The reasons live HERE and not in the artifact: an ingester of ``clusters.json`` must not
        see a key no cloud documents. This file is what says which values are derivations and
        which are declared gaps.
        """
        spec = specification()
        relatorio: dict[str, Any] = {
            "kind": "provenance",
            "surface": SURFACE,
            "spec": f"specs/{_SPEC_FILE}",
            "artifacts": [RESPONSE_FILE, CLUSTERS_FILE, MASTER_AUTH_FILE, REQUEST_FILE],
            "mechanism": {
                "kind": "rest-api",
                "is_export": False,
                "is_export_note": (
                    "not an official export: this is the response body of the list method; the "
                    "Kubernetes Engine API publishes no durable export (no blob, no partition, no "
                    "compression, no manifest)"
                ),
                "get": (
                    "https://container.googleapis.com/v1/{parent=projects/*/locations/*}/clusters"
                ),
                "method_id": "container.projects.locations.clusters.list",
                "response_body": "the response body contains an instance of ListClustersResponse",
                "format": "application/json",
                "file_format": None,
                "file_format_note": (
                    "compression, delimiter and header are not documented: the surface is an API "
                    "response, not a batch file"
                ),
                "granularity": (
                    "one ListClustersResponse envelope per PROJECT, with the location '-' -- the "
                    "wildcard the method publishes ('Location \"-\" matches all zones and all "
                    "regions') -- so one envelope carries every cluster of the project and each "
                    "record says which location it is in"
                ),
                "item_order": "by cluster name, which is the order the route publishes",
                "live_api": {
                    "emulator": "gcp-sim",
                    "route": "GET /container/v1/projects/{project}/locations/{location}/clusters",
                    "host": "container.googleapis.com",
                },
            },
            "columns": {
                "documented": len(spec.names),
                "emitted_per_cluster": len(clusters[0]) if clusters else 0,
                "sets": [column_set.name for column_set in spec.sets],
            },
            "counts": {
                "projects": len(responses),
                "clusters": len(clusters),
                "master_auth_objects": len(clusters),
                "requests": len(requests),
            },
            "value_domains": {
                "name": "Resource.resource_name, published verbatim (the estate's names may be off-standard)",
                "selfLink": (
                    "the canonical resource NAME (projects/<project>/locations/<region>/clusters/"
                    "<name>), built from Resource.parent_scope_id, Resource.region_id and "
                    "Resource.resource_name. It is a NAME and not a URL: the divergence from the "
                    "published wording ('Server-defined URL for the resource') is declared in the "
                    "specification"
                ),
                "endpoint": (
                    "<uuid>.container.googleapis.com (a host, no scheme), derived from "
                    "Resource.identity.uuid. The published wording is 'The IP address of this "
                    "cluster's master endpoint'; the estate carries no address, so the simulator "
                    "publishes a host name in the place of the address, which the client dials as "
                    "https://<endpoint>/ (the same paragraph). Declared divergence"
                ),
                "location": "Resource.region_id",
                "masterAuth.clusterCaCertificate": (
                    "a synthetic Ed25519 X.509 certificate in PEM, base64-encoded as the page "
                    "publishes. It is NOT a certificate issued by the provider; the private key is "
                    "derived from the uuid, used to sign it and dropped, and the validity window "
                    "is fixed so the value does not depend on the clock"
                ),
                "missingZones": (
                    "always empty: the estate models no zone the emulator failed to answer, and a "
                    "non-empty list would claim a gap in the answer that never existed"
                ),
                "parent": (
                    "the request the envelope answers, in the published form "
                    "projects/<project>/locations/<location>, with the location '-'"
                ),
            },
            "model_gaps": [
                {
                    "field": "the 82 published members of Cluster the estate does not model",
                    "reason": (
                        "a cluster row carries a name, a region, a billed SKU and tags, and "
                        "nothing else. They are listed one by one in the spec's 'unverified' so "
                        "that no published member is silently omitted from the accounting"
                    ),
                },
                {
                    "field": "masterAuth.username, masterAuth.password",
                    "reason": (
                        "deprecated on the page, and the estate models no basic-authentication "
                        "account for a cluster; a published password would be a credential nobody "
                        "published"
                    ),
                },
                {
                    "field": "masterAuth.clientKey",
                    "reason": (
                        "a PRIVATE key: the simulator derives one to sign the CA certificate and "
                        "never publishes it"
                    ),
                },
                {
                    "field": "masterAuth.clientCertificate, masterAuth.clientCertificateConfig",
                    "reason": (
                        "the estate models no client-certificate configuration, and the page "
                        "publishes the certificate only if that configuration is set"
                    ),
                },
                {
                    "field": "status, statusMessage, conditions",
                    "reason": (
                        "the estate is a billing baseline, not a control-plane state machine: it "
                        "asserts that the cluster is billed for, not that it is RUNNING"
                    ),
                },
                {
                    "field": "currentMasterVersion, currentNodeVersion, nodePools, nodeConfig",
                    "reason": (
                        "the estate bills the cluster under a node SKU and models no Kubernetes "
                        "release and no pool inside it"
                    ),
                },
                {
                    "field": "network, subnetwork, clusterIpv4Cidr, servicesIpv4Cidr, ipAllocationPolicy",
                    "reason": "the estate models no VPC and no address plan for a cluster",
                },
                {
                    "field": "createTime, expireTime, id",
                    "reason": (
                        "the estate asserts no instant of creation and carries neither the "
                        "provider's numeric id nor a server-defined URL"
                    ),
                },
            ],
            "derivations": [
                {
                    "field": "endpoint",
                    "status": "DERIVADO",
                    "reason": (
                        "the host is derived from the resource's uuid: the estate carries no "
                        "address, and an invented IP would be a number the estate never asserted"
                    ),
                },
                {
                    "field": "selfLink",
                    "status": "DERIVADO",
                    "reason": (
                        "the canonical resource NAME, assembled from three fields the estate "
                        "carries; it is not a URL and the divergence is declared"
                    ),
                },
                {
                    "field": "masterAuth.clusterCaCertificate",
                    "status": "DERIVADO",
                    "reason": (
                        "a synthetic certificate derived from the uuid, deterministic by "
                        "construction (Ed25519, RFC 8032); it is not issued by the provider"
                    ),
                },
            ],
            "notes": [
                "the four artifacts are ONE response split by set; they are derived from the "
                "envelope and never assembled in parallel",
                "the endpoint and the selfLink diverge from the published wording, and both "
                "divergences are declared in the specification",
            ],
        }
        path = target / PROVENANCE_PATH
        path.write_text(json.dumps(relatorio, indent=2, sort_keys=True, ensure_ascii=False) + "\n", encoding="utf-8")
        return path


def _write_json(path: Path, payload: Any, written: list[Path]) -> None:
    """Write one artifact, deterministically, and record it in ``written``."""
    path.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    if path not in written:
        written.append(path)
