"""Golden fidelity for ``gcp/container-clusters``.

The point of this module is to confront the DELIVERED artifact with
``specs/gcp/container-clusters.schema.json`` -- names, values and the empty contract -- and to
hold the judgements this surface makes, which are the ones a cluster-listing surface invites
getting quietly wrong:

1. **the envelope has EXACTLY two members.** ``ListClustersResponse`` publishes ``clusters[]``
   and ``missingZones[]``, and nothing else. A third member would be a member the provider does
   not publish;
2. **``missingZones`` is published EMPTY.** The field says the returned list "may be missing
   those zones"; the estate models no zone the emulator failed to answer, so a non-empty list
   would claim a gap in the answer that never happened;
3. **a cluster carries FIVE published members and no more.** The API publishes 87 members on
   ``Cluster``; the estate answers for five. A member the estate does not model is ABSENT from
   the artifact -- and the 82 others are registered one by one in the spec's ``unverified``, so
   that no published member is silently omitted from the accounting;
4. **``endpoint`` is NOT an IP address.** The page publishes "The IP address of this cluster's
   master endpoint"; the estate carries no address, so the simulator publishes the HTTPS URL the
   same paragraph shows the endpoint being used at. The divergence is declared;
5. **``selfLink`` is a NAME, not a URL.** The page publishes "Server-defined URL for the
   resource"; what is published is the canonical resource name, the form the method's own path
   template publishes. The divergence is declared;
6. **the CA certificate is a PUBLIC certificate and it is deterministic.** It is derived from the
   resource's uuid, it never carries a private key, and the same cluster carries the same
   certificate in every run and every restart;
7. **the granularity is the PROJECT, with the published wildcard location.** One envelope per
   project, carrying every cluster of that project, and the ``parent`` that names it.

The one shared-file change this surface still needs is the matrix registration
(``implemented`` + renderer ``gcp_container_clusters``). Until it lands, ``report.staleness()``
is what denounces it -- the spec authorizes columns and the matrix still calls the surface
blocked -- and that is the intended signal, not a defect of this test.
"""

from __future__ import annotations

import base64
import json
from pathlib import Path
from typing import Any

import pytest

from tools.synthetic_clouds.fidelity.artifacts import columns_of
from tools.synthetic_clouds.fidelity.checker import check_artifact, is_faithful
from tools.synthetic_clouds.fidelity.spec import DEFAULT_SPECS_ROOT, SurfaceSpec, load_spec
from tools.synthetic_clouds.generate.estate_builder import build_estate
from tools.synthetic_clouds.model.estate import CanonicalEstate
from tools.synthetic_clouds.render import gcp_container_clusters as mod
from tools.synthetic_clouds.render.base import RenderError, registered_names

_SPEC_FILE = "gcp/container-clusters.schema.json"
_SPEC_PATH = DEFAULT_SPECS_ROOT / _SPEC_FILE

#: The four artifacts, with the set each one carries.
_SCOPES: tuple[tuple[str, str], ...] = (
    (mod.RESPONSE_FILE, mod.RESPONSE_SCOPE),
    (mod.CLUSTERS_FILE, mod.CLUSTER_SCOPE),
    (mod.MASTER_AUTH_FILE, mod.MASTER_AUTH_SCOPE),
    (mod.REQUEST_FILE, mod.REQUEST_SCOPE),
)


@pytest.fixture(scope="module")
def estate() -> CanonicalEstate:
    return build_estate(seed=123, profile="small", currency="USD")


@pytest.fixture(scope="module")
def spec() -> SurfaceSpec:
    return load_spec(_SPEC_PATH)


@pytest.fixture(scope="module")
def tree(estate: CanonicalEstate, tmp_path_factory: pytest.TempPathFactory) -> Path:
    written = mod.GcpContainerClustersRenderer().render(estate, tmp_path_factory.mktemp("gke_clusters"))
    assert written
    return written[0].parent


def _load(tree: Path, name: str) -> Any:
    return json.loads((tree / name).read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def responses(tree: Path) -> list[dict[str, Any]]:
    payload = _load(tree, mod.RESPONSE_FILE)
    assert isinstance(payload, list)
    return payload


@pytest.fixture(scope="module")
def clusters(tree: Path) -> list[dict[str, Any]]:
    payload = _load(tree, mod.CLUSTERS_FILE)
    assert isinstance(payload, list)
    return payload


@pytest.fixture(scope="module")
def requests(tree: Path) -> list[dict[str, Any]]:
    payload = _load(tree, mod.REQUEST_FILE)
    assert isinstance(payload, list)
    return payload


# -- the renderer is wired ----------------------------------------------------


def test_o_renderer_esta_registrado() -> None:
    assert mod.GcpContainerClustersRenderer.name == "gcp_container_clusters"
    assert "gcp_container_clusters" in registered_names()


def test_a_spec_cita_a_metodo_e_a_data_da_consulta(spec: SurfaceSpec) -> None:
    assert spec.surface == mod.SURFACE == "gcp/container-clusters"
    assert spec.provider == "gcp"
    assert spec.reference["url"].endswith("/rest/v1/projects.locations.clusters/list")
    assert spec.reference["consulted_at"] == "2026-10-27"
    assert spec.reference["reverified_at"] == "2026-11-27"


def test_a_spec_tem_os_quatro_conjuntos_documentados(spec: SurfaceSpec) -> None:
    assert [column_set.name for column_set in spec.sets] == [
        "list-clusters-response",
        "cluster",
        "master-auth",
        "request-parameters",
    ]
    # 2 + 5 + 1 + 1
    assert len(spec.names) == 9


def test_a_entrega_e_a_resposta_da_api(spec: SurfaceSpec) -> None:
    assert spec.delivery["kind"] == "rest-api"
    assert spec.delivery["format"] == "json"
    assert spec.delivery["response_wrapper"] == "ListClustersResponse"
    assert spec.delivery["item_element"] == "clusters[]"
    assert spec.delivery["export_mechanism_exists"] is False


def test_a_superficie_nao_publica_export_duravel(spec: SurfaceSpec) -> None:
    """The Kubernetes Engine API publishes no durable export: the response IS the artifact."""
    nota = str(spec.delivery["export_mechanism_note"]).lower()
    assert "blob" in nota
    assert "nao publica export duravel" in nota


# -- THE GOLDEN PART: artifact fields against the spec ------------------------


@pytest.mark.parametrize(("file_name", "scope"), _SCOPES)
def test_cada_artefato_carrega_exatamente_os_campos_do_seu_conjunto(
    spec: SurfaceSpec, tree: Path, file_name: str, scope: str
) -> None:
    """The artifact, not the renderer's intent, has to match the specification."""
    findings = check_artifact(spec, tree / file_name, scope=scope)
    assert is_faithful(findings), [f"{f.kind}: {f.detail}" for f in findings]


def test_o_envelope_publica_exatamente_dois_membros(responses: list[dict[str, Any]]) -> None:
    """``clusters`` and ``missingZones``, and nothing else."""
    assert responses
    for envelope in responses:
        assert set(envelope) == {"clusters", "missingZones"}


def test_missing_zones_sai_vazio(responses: list[dict[str, Any]]) -> None:
    """The estate models no zone the emulator failed to answer."""
    for envelope in responses:
        assert envelope["missingZones"] == []


def test_o_item_publica_exatamente_os_cinco_membros(clusters: list[dict[str, Any]]) -> None:
    """Five of the 87 published members of ``Cluster``, and no more."""
    assert clusters
    for cluster in clusters:
        assert set(cluster) == {"name", "selfLink", "endpoint", "location", "masterAuth"}


def test_o_master_auth_publica_exatamente_o_certificado(tree: Path) -> None:
    """``MasterAuth`` publishes six members; the estate answers for one."""
    payload = _load(tree, mod.MASTER_AUTH_FILE)
    assert isinstance(payload, list)
    assert payload
    for master_auth in payload:
        assert set(master_auth) == {"clusterCaCertificate"}


def test_nenhum_membro_publicado_e_nao_modelado_sai_no_artefato(
    spec: SurfaceSpec, clusters: list[dict[str, Any]]
) -> None:
    """The 82 members the estate does not model are absent -- and registered in the spec.

    A cluster that carried a plausible-looking ``status`` would be asserting a control-plane
    state the estate never had.
    """
    proibidos = {
        "status",
        "statusMessage",
        "currentMasterVersion",
        "currentNodeVersion",
        "nodePools",
        "nodeConfig",
        "network",
        "subnetwork",
        "createTime",
        "id",
        "zone",
        "clusterIpv4Cidr",
        "description",
        "locations",
        "conditions",
    }
    for cluster in clusters:
        assert not proibidos & set(cluster), f"membro nao modelado no cluster: {proibidos & set(cluster)}"
    # E todo membro registrado como nao comprovado e proibido no artefato.
    for name in sorted(spec.unverified):
        assert name in spec.forbidden_names, name
        assert name not in clusters[0], name


# -- the values come from the estate -------------------------------------------


def test_os_valores_vem_do_estado(clusters: list[dict[str, Any]], estate: CanonicalEstate) -> None:
    """``name``, ``location`` and ``selfLink`` are the estate's own fields, verbatim."""
    do_estado = {
        (row.parent_scope_id, row.resource_name): row
        for row in estate.resources
        if row.identity.provider == "gcp" and row.resource_type == mod.CLUSTER_TYPE
    }
    assert do_estado, "o estate nao tem clusters do Kubernetes Engine"
    for cluster in clusters:
        partes = cluster["selfLink"].split("/")
        projeto, regiao, nome = partes[1], partes[3], partes[5]
        row = do_estado[(projeto, nome)]
        assert cluster["name"] == row.resource_name
        assert cluster["location"] == row.region_id
        assert regiao == row.region_id
        assert cluster["endpoint"] == f"{row.identity.uuid}.{mod.ENDPOINT_HOST}"


def test_o_nome_do_cluster_e_publicado_verbatim(clusters: list[dict[str, Any]], estate: CanonicalEstate) -> None:
    """The estate's names may be off-standard; the contract publishes them as they are.

    Mangling them would be its own infidelity, and the artifact would stop matching the route.
    """
    nomes = {row.resource_name for row in estate.resources if row.resource_type == mod.CLUSTER_TYPE}
    assert {cluster["name"] for cluster in clusters} <= nomes


def test_o_self_link_e_o_nome_do_recurso_e_nao_uma_url(clusters: list[dict[str, Any]]) -> None:
    """The published wording is "URL"; what is published is the canonical resource NAME.

    The divergence is declared in the spec, in its notes and in the unverified entry about the
    selfLink wording -- and this test is what keeps the declaration true.
    """
    for cluster in clusters:
        assert cluster["selfLink"].startswith("projects/")
        assert cluster["selfLink"].count("/") == 5
        assert "://" not in cluster["selfLink"]


def test_o_endpoint_e_um_host_sem_esquema_e_nao_um_ip(clusters: list[dict[str, Any]]) -> None:
    """The published wording is "The IP address of this cluster's master endpoint"."""
    for cluster in clusters:
        # A host, no scheme: the client dials https://<endpoint>/ (FEAT-006, CloudPilot providers/gcp.py).
        assert "://" not in cluster["endpoint"]
        assert cluster["endpoint"].endswith(f".{mod.ENDPOINT_HOST}")


# -- the certificate ----------------------------------------------------------


def test_o_certificado_e_publico_base64_e_nao_publica_chave(clusters: list[dict[str, Any]]) -> None:
    """A PUBLIC certificate, base64-encoded, with no private key anywhere in it."""
    assert clusters
    for cluster in clusters:
        bruto = base64.b64decode(cluster["masterAuth"]["clusterCaCertificate"], validate=True).decode("ascii")
        assert bruto.startswith("-----BEGIN CERTIFICATE-----")
        assert "PRIVATE KEY" not in bruto


def test_o_certificado_e_deterministico(
    estate: CanonicalEstate, tmp_path: Path, clusters: list[dict[str, Any]]
) -> None:
    """The same cluster carries the same certificate in every render.

    Ed25519 is deterministic by construction (RFC 8032), so this is a property of the algorithm
    and not luck -- a certificate that changed on every run would make the artifact
    irreproducible.
    """
    primeiro = mod.GcpContainerClustersRenderer().render(estate, tmp_path / "a")
    segundo = mod.GcpContainerClustersRenderer().render(estate, tmp_path / "b")
    assert [path.name for path in primeiro] == [path.name for path in segundo]
    for a, b in zip(primeiro, segundo, strict=True):
        assert a.read_bytes() == b.read_bytes(), a.name
    outro = json.loads((tmp_path / "a" / mod.RENDER_DIR / mod.CLUSTERS_FILE).read_text(encoding="utf-8"))
    assert [row["masterAuth"]["clusterCaCertificate"] for row in outro] == [
        row["masterAuth"]["clusterCaCertificate"] for row in clusters
    ]


# -- the granularity is the project --------------------------------------------


def test_a_lista_e_por_projeto_e_a_localizacao_e_o_curinga_publicado(
    responses: list[dict[str, Any]], requests: list[dict[str, Any]], estate: CanonicalEstate
) -> None:
    """One envelope per PROJECT, with the location ``"-"`` the method publishes.

    "Location '-' matches all zones and all regions" -- so one envelope carries every cluster of
    the project, and each record says which location it is in.
    """
    projetos = {
        project.project_id
        for org in estate.gcp_orgs
        for folder in org.folders
        for project in folder.projects
    }
    assert len(responses) == len(projetos)
    assert len(requests) == len(responses)
    for request in requests:
        assert request["parent"].endswith(f"/locations/{mod.ALL_LOCATIONS}")
        assert request["parent"].startswith("projects/")
        assert request["parent"].split("/")[1] in projetos


def test_o_envelope_carrega_exatamente_os_clusters_do_projeto(
    responses: list[dict[str, Any]], clusters: list[dict[str, Any]], estate: CanonicalEstate
) -> None:
    """The flattened artifact is DERIVED from the envelope, never assembled in parallel."""
    por_projeto: dict[str, set[str]] = {}
    for resource in estate.resources:
        if resource.identity.provider != "gcp" or resource.resource_type != mod.CLUSTER_TYPE:
            continue
        por_projeto.setdefault(resource.parent_scope_id, set()).add(resource.resource_name)
    assert len(responses) == len(por_projeto)
    for envelope in responses:
        if not envelope["clusters"]:
            assert envelope["clusters"] == []
            continue
        projeto = envelope["clusters"][0]["selfLink"].split("/")[1]
        assert {cluster["name"] for cluster in envelope["clusters"]} == por_projeto[projeto]
    assert len(clusters) == sum(len(rows) for rows in por_projeto.values())


def test_o_parametro_deprecated_nao_e_enviado(requests: list[dict[str, Any]]) -> None:
    """``projectId`` and ``zone`` are deprecated; the method replaced both with ``parent``."""
    for request in requests:
        assert set(request) == {"parent"}


# -- the provenance ------------------------------------------------------------


def test_a_proveniencia_registra_as_lacunas_e_as_derivacoes(tree: Path) -> None:
    """The reasons live beside the data -- never inside it.

    An ingestor of ``clusters.json`` must not see a key no cloud documents, so the gaps are
    reported in ``_provenance.json``.
    """
    report = _load(tree, mod.PROVENANCE_PATH)
    assert report["kind"] == "provenance"
    assert report["surface"] == mod.SURFACE
    assert report["spec"] == f"specs/{_SPEC_FILE}"
    lacunas = {entry["field"] for entry in report["model_gaps"]}
    assert any("82 published members" in field for field in lacunas)
    assert all(entry["reason"].strip() for entry in report["model_gaps"])
    derivacoes = {entry["field"] for entry in report["derivations"]}
    assert {"endpoint", "selfLink", "masterAuth.clusterCaCertificate"} <= derivacoes
    assert all(entry["reason"].strip() for entry in report["derivations"])
    assert report["mechanism"]["is_export"] is False


# -- the guard fails closed ----------------------------------------------------


def test_a_prova_de_projecao_recusa_coluna_sem_fonte_no_modelo() -> None:
    """``_require_projection`` fails closed: a value with no model source is an error.

    ``missingZones`` is the real case: the estate models no zone the emulator failed to answer,
    so filling it would be inventing a gap in the answer.
    """
    with pytest.raises(RenderError, match="sem fonte no modelo canonico"):
        mod._require_projection(
            {"clusters": [], "missingZones": ["us-central1-a"]},
            mod._RESPONSE_COLUMNS,
            mod._RESPONSE_PROJECTED,
            "envelope de resposta",
        )


def test_a_prova_de_projecao_recusa_membro_faltante() -> None:
    """A documented member that never reaches the artifact is also a hard error."""
    with pytest.raises(RenderError):
        mod._require_projection({"name": "n"}, mod._CLUSTER_COLUMNS, mod._CLUSTER_PROJECTED, "Cluster")


def test_o_artefato_nao_declara_membro_que_a_doc_nao_publica(spec: SurfaceSpec, tree: Path) -> None:
    """The artifact's member set is the spec's, name for name.

    ``columns_of`` reads the DELIVERED file, not the renderer's intent: a renderer that declared
    the right column and wrote another would pass a test that only looked at the code.
    """
    assert set(columns_of(tree / mod.CLUSTERS_FILE)) == {column.name for column in spec.columns_for(mod.CLUSTER_SCOPE)}
    assert set(columns_of(tree / mod.RESPONSE_FILE)) == {"clusters", "missingZones"}
    assert set(columns_of(tree / mod.MASTER_AUTH_FILE)) == {"clusterCaCertificate"}
    assert set(columns_of(tree / mod.REQUEST_FILE)) == {"parent"}
